"""Sources: syncing groups and members through a connector, and the review of a group's members."""
import uuid
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rq.timeouts import JobTimeoutException

from ..bundles import bundle_keys, open_review
from ..choices import DecisionChoices, FollowUpChoices
from ..jobs import close_done_follow_ups
from ..models import DirectoryAccount, DirectoryGroup, DirectoryMembership, ReviewPolicy, Source
from ..recording import decide
from ..sources import Connector
from ..sources.ad import AccountEntry, GroupEntry, GroupMembers
from ..sources.sync import add_groups, sync_source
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
        self.assertEqual(result.members_removed, 1)
        self.assertEqual(self.source.last_error, '')
        self.assertEqual(close_done_follow_ups(), 1)
        bob.refresh_from_db()
        self.assertEqual(bob.follow_up, FollowUpChoices.DONE)
        self.assertIn('Removed from the group', bob.follow_up_note)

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
