"""Sources: syncing groups and members through a connector, and the review of a group's members."""
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rq.timeouts import JobTimeoutException

from users.models import User

from ..bundles import bundle_keys, due_date_for, open_due_reviews, open_first_reviews, open_review
from ..choices import DecisionChoices, FollowUpChoices, ScopeChoices
from ..jobs import close_done_follow_ups
from ..models import DirectoryAccount, DirectoryGroup, DirectoryMembership, ReviewPolicy, Source
from ..recording import complete_review, decide
from ..sources import Connector, connector_for
from ..sources.ad import AccountEntry, GroupEntry, GroupMembers
from ..sources.sync import add_groups, sync_source
from ..status import annotate
from .utils import make_user

GROUP = GroupEntry(
    object_guid=uuid.UUID(int=1), distinguished_name='CN=Admins,OU=Groups,DC=example,DC=test',
    name='Admins', description='Server admins', when_created=None,
)


def account(name, number):
    return AccountEntry(
        distinguished_name=f'CN={name},OU=Users,DC=example,DC=test', object_guid=uuid.UUID(int=100 + number),
        account_type='user', sam_account_name=name, display_name=name.title(), enabled=True,
    )


class FakeConnector(Connector):
    """Serves one group with the members in `members` (set by the test)."""
    kind = 'ad'
    members = []

    def __init__(self, source):
        self.source = source

    def find_groups(self, text):
        return [GROUP], False

    def fetch_group(self, external_id):
        return GROUP if external_id == str(GROUP.object_guid) else None

    def fetch_members(self, group):
        return GroupMembers(accounts=list(self.members))


@mock.patch.dict('netbox_reviews.sources.CONNECTORS', {'ad': FakeConnector})
class SyncTests(TestCase):
    def setUp(self):
        self.source = Source.objects.create(name='Directory', kind='ad')
        self.policy = ReviewPolicy.objects.create(
            name='Group access', object_type=ContentType.objects.get_for_model(DirectoryMembership),
            interval_days=180, first_review_due=timezone.localdate(), bundle_by='group',
        )
        self.policy.filter = f'group_policy_id={self.policy.pk}&current=true'
        self.policy.save()
        FakeConnector.members = [account('alice', 1), account('bob', 2)]

    def test_add_group_syncs_members_and_bundles_by_group(self):
        groups, result = add_groups(self.source, [GROUP], policy=self.policy)
        self.assertEqual(result.groups_added, 1)
        self.assertEqual(result.members_added, 2)
        group = groups[0]
        self.assertIsNotNone(group.members_synced)
        self.assertEqual(bundle_keys(self.policy), [f'group:{group.pk}'])

    def test_removal_decided_in_review_closes_after_sync(self):
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        review = open_review(self.policy, f'group:{group.pk}')
        self.assertEqual(review.items.count(), 2)
        bob = review.items.get(object_id=group.memberships.get(account__sam_account_name='bob').pk)
        decide(bob, make_user(), DecisionChoices.REMOVE, 'Left the team')
        bob.refresh_from_db()
        self.assertEqual(bob.follow_up, FollowUpChoices.OPEN)

        # Not removed in the directory yet: the follow-up stays open.
        self.assertEqual(close_done_follow_ups(), 0)

        FakeConnector.members = [account('alice', 1)]
        result = sync_source(self.source)
        self.assertEqual((result.members_removed, result.follow_ups_closed), (1, 1))
        self.assertEqual(self.source.last_error, '')
        bob.refresh_from_db()
        self.assertEqual(bob.follow_up, FollowUpChoices.DONE)
        self.assertIn('Removed from the group', bob.follow_up_note)

    def test_removal_found_by_an_earlier_sync_closes_the_follow_up(self):
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        review = open_review(self.policy, f'group:{group.pk}')
        membership = group.memberships.get(account__sam_account_name='bob')
        bob = review.items.get(object_id=membership.pk)
        # The member is gone before the decision, so the next sync finds nothing new.
        FakeConnector.members = [account('alice', 1)]
        sync_source(self.source)
        decide(bob, make_user(), DecisionChoices.REMOVE, 'Left the team')
        result = sync_source(self.source)
        self.assertEqual((result.members_removed, result.follow_ups_closed), (0, 1))
        bob.refresh_from_db()
        self.assertEqual(bob.follow_up, FollowUpChoices.DONE)

    def test_removed_member_leaves_the_scope_after_a_sync(self):
        # Without a filter a policy covers every membership, but not the former ones.
        self.policy.filter = ''
        self.policy.save()
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        review = open_review(self.policy, f'group:{group.pk}')
        bob = review.items.get(object_id=group.memberships.get(account__sam_account_name='bob').pk)
        FakeConnector.members = [account('alice', 1)]
        self.assertEqual(sync_source(self.source).out_of_scope, 1)
        bob.refresh_from_db()
        self.assertEqual(bob.scope_state, ScopeChoices.REMOVED)
        # Nothing is left to decide about bob: the review can be submitted without it.
        user = make_user()
        decide(review.items.exclude(pk=bob.pk).get(), user, DecisionChoices.APPROVE)
        self.assertEqual(review.counts()['pending'], 0)
        self.assertEqual(complete_review(review, user).status, 'completed')
        self.assertEqual([str(obj) for obj in annotate(self.policy)], ['alice in Admins'])
        # A filter can still ask for them.
        self.policy.filter = 'current=false'
        self.assertEqual([str(obj) for obj in annotate(self.policy)], ['bob in Admins'])

    def test_summary_tells_which_groups_were_not_read(self):
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        self.assertIn('Member lists read: 1 of 1 groups', str(sync_source(self.source)))
        # Without a policy the members are not read, so a removal cannot be found.
        DirectoryGroup.objects.filter(pk=group.pk).update(policy=None)
        result = sync_source(self.source)
        self.assertIn('Member lists read: 0 of 1 groups', str(result))
        self.assertIn('Admins', result.not_read[0])

    def test_group_gone_from_directory(self):
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        DirectoryGroup.objects.filter(pk=group.pk).update(external_id=str(uuid.UUID(int=2)))
        result = sync_source(self.source)
        self.assertEqual(result.groups_missing, 1)
        group.refresh_from_db()
        self.assertFalse(group.in_directory)

    def test_unreadable_member_keeps_its_membership(self):
        """A member that can only be read by its DN is still the same member, before and after."""
        group = add_groups(self.source, [GROUP], policy=self.policy)[0][0]
        before = set(group.memberships.values_list('pk', flat=True))
        by_dn = AccountEntry(distinguished_name=account('bob', 2).distinguished_name)
        for bob in (by_dn, account('bob', 2)):
            FakeConnector.members = [account('alice', 1), bob]
            result = sync_source(self.source)
            self.assertEqual((result.members_added, result.members_removed), (0, 0))
        self.assertEqual(set(group.memberships.values_list('pk', flat=True)), before)
        self.assertTrue(DirectoryAccount.objects.filter(sam_account_name='bob', enabled=True).exists())

    def test_account_first_kept_by_dn_gets_its_id(self):
        FakeConnector.members = [AccountEntry(distinguished_name=account('bob', 2).distinguished_name)]
        add_groups(self.source, [GROUP], policy=self.policy)
        FakeConnector.members = [account('bob', 2)]
        self.assertEqual(sync_source(self.source).members_removed, 0)
        self.assertEqual(DirectoryAccount.objects.get().external_id, str(account('bob', 2).object_guid))

    def test_timeout_stops_the_sync_and_is_recorded(self):
        add_groups(self.source, [GROUP], policy=self.policy)
        with mock.patch.object(FakeConnector, 'fetch_members', side_effect=JobTimeoutException), \
                self.assertRaises(JobTimeoutException):
            sync_source(self.source)
        self.source.refresh_from_db()
        self.assertIn('sync_timeout', self.source.last_error)

    def post_group(self, **data):
        """Add the group on the Add Groups page as an administrator."""
        self.client.force_login(User.objects.create_user(username='admin', password='pw', is_superuser=True))
        url = reverse('plugins:netbox_reviews:source_add_groups', args=[self.source.pk])
        return self.client.post(f'{url}?q=adm', {'guid': str(GROUP.object_guid), 'policy': self.policy.pk, **data})

    def test_first_review_now(self):
        self.policy.first_review_due = timezone.localdate() + timedelta(days=300)
        self.policy.save()
        self.assertEqual(self.post_group(first_review='now').status_code, 302)
        review = self.policy.reviews.get()
        self.assertEqual((review.items.count(), review.opened_by), (2, 'admin'))
        self.assertEqual(review.due_date, timezone.localdate() + timedelta(days=self.policy.review_days))
        # The background job opens no second one.
        self.assertEqual(open_first_reviews(), [])

        # Once completed, the policy's interval counts.
        admin = User.objects.get(username='admin')
        for item in review.items.all():
            decide(item, admin, DecisionChoices.APPROVE)
        complete_review(review, admin)
        group = DirectoryGroup.objects.get()
        self.assertIsNone(group.first_review_at)
        self.assertEqual(due_date_for(self.policy, f'group:{group.pk}'), timezone.localdate() + self.policy.interval)

    def test_first_review_at_a_set_time(self):
        start = timezone.localtime() + timedelta(days=40)
        self.post_group(first_review='later', first_review_at=start.strftime('%Y-%m-%d %H:%M:%S'))
        # The policy's own date has come, but the group waits for its time.
        self.assertEqual(open_due_reviews(), [])
        self.assertEqual(open_first_reviews(), [])
        due = start.date() + timedelta(days=self.policy.review_days)
        self.assertEqual({row.review_due for row in annotate(self.policy)}, {due})

        DirectoryGroup.objects.update(first_review_at=timezone.now())
        self.assertEqual(len(open_first_reviews()), 1)

    def test_first_review_time_is_checked(self):
        for value in ('', '2020-01-01 08:00:00'):
            with self.subTest(value=value):
                User.objects.filter(username='admin').delete()
                response = self.post_group(first_review='later', first_review_at=value)
                self.assertTrue(response.context['add_form'].errors['first_review_at'])
                # The ticked group stays ticked.
                self.assertTrue(response.context['results'][0].picked)
        self.assertFalse(DirectoryGroup.objects.exists())

    def test_group_without_a_time_follows_the_policy(self):
        add_groups(self.source, [GROUP], policy=self.policy)
        self.assertEqual(open_first_reviews(), [])
        self.assertEqual(len(open_due_reviews()), 1)

    def test_pages_with_synced_data(self):
        self.post_group(first_review='later', first_review_at='2099-01-01 08:00:00')
        for page in (
            DirectoryGroup.objects.get().get_absolute_url(),
            DirectoryAccount.objects.first().get_absolute_url(),
            DirectoryMembership.objects.first().get_absolute_url(),
            reverse('plugins:netbox_reviews:directorygroup_list'),
            reverse('plugins:netbox_reviews:directoryaccount_list'),
            reverse('plugins:netbox_reviews:directorymembership_list'),
        ):
            with self.subTest(page=page):
                self.assertEqual(self.client.get(page).status_code, 200)


class ConnectionSettingsTests(TestCase):
    """Settings are found by the source's name. When none are, the message says where they belong."""
    AD = {'server_uri': 'ldaps://dc01.example.com', 'base_dn': 'DC=example,DC=com'}

    def problem(self, reviews, name='Directory', **other):
        source = Source.objects.get_or_create(name=name, kind='ad')[0]
        with override_settings(PLUGINS_CONFIG={'netbox_reviews': {'sources': {}, **reviews}, **other}):
            return ' '.join(connector_for(source).problems())

    def test_settings_found(self):
        self.assertNotIn('connection settings', self.problem({'sources': {'Directory': self.AD}}))
        # AD Group Review's settings, until they are moved.
        self.assertNotIn('connection settings', self.problem({}, 'Active Directory', netbox_group_review=self.AD))

    def test_settings_missing(self):
        self.assertIn("['sources']['Directory']", self.problem({}))
        # The old plugin is installed, but its settings were removed: only blank defaults are left.
        self.assertIn("['sources']['Active Directory']",
                      self.problem({}, 'Active Directory', netbox_group_review={'server_uri': '', 'base_dn': ''}))
        self.assertIn('only used for a source named', self.problem({}, netbox_group_review=self.AD))

    def test_wrong_key_or_format(self):
        self.assertIn('match no source: directory.', self.problem({'sources': {'directory': self.AD}}))
        self.assertIn('is ignored', self.problem({'sources': self.AD}))

    def test_renamed_source_is_visible_on_the_pages(self):
        self.client.force_login(User.objects.create_superuser('admin', password='pw'))
        source = Source.objects.create(name='Directory', kind='ad')
        edit = reverse('plugins:netbox_reviews:source_edit', args=[source.pk])
        sources = reverse('plugins:netbox_reviews:source_list')
        with override_settings(PLUGINS_CONFIG={'netbox_reviews': {'sources': {'Directory': self.AD}}}):
            self.assertContains(self.client.get(edit), 'are found by this name')
            self.assertNotContains(self.client.get(sources), 'connection settings')
            Source.objects.filter(pk=source.pk).update(name='Renamed')
            response = self.client.get(sources)
            self.assertContains(response, 'no source has that name')
            self.assertContains(response, 'Sources without connection settings')
            # Also when there is no source at all.
            source.delete()
            self.assertContains(self.client.get(sources), 'no source has that name')

    def test_failed_sync_records_the_same_message(self):
        source = Source.objects.create(name='Directory', kind='ad')
        sync_source(source)
        self.assertIn("['sources']['Directory']", source.last_error)
