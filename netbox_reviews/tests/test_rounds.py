"""Reviews with several objects: bundling, deciding, completing, scope, follow-up and notices."""
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from dcim.models import Device, Site
from extras.models import Notification
from users.models import Group, Owner

from ..bundles import bundle_keys, due_date_for, new_objects, open_due_reviews, open_review
from ..choices import (
    DecisionChoices,
    EventActionChoices,
    FollowUpChoices,
    ReviewStatusChoices,
    RoundStatusChoices,
    ScopeChoices,
)
from ..jobs import check_scope, close_done_follow_ups
from ..models import Review
from ..notices import follow_up_notices, review_notices
from ..recording import cancel_review, close_follow_up, complete_review, decide, reopen_review
from ..status import annotate, can_decide
from .utils import make_policy, make_site, make_user


class BundleTests(TestCase):
    def setUp(self):
        self.network = Owner.objects.create(name='Network team')
        self.servers = Owner.objects.create(name='Server team')
        self.a = make_site('Site A', owner=self.network)
        self.b = make_site('Site B', owner=self.network)
        self.c = make_site('Site C', owner=self.servers)
        self.d = make_site('Site D')
        # Due within its 30 days to review, so the schedule opens it today.
        self.policy = make_policy(bundle_by='owner', first_due_in_days=20, review_days=30)

    def test_one_review_per_owner(self):
        reviews = open_due_reviews()
        by_bundle = {review.bundle_repr: review for review in reviews}
        self.assertEqual(set(by_bundle), {'Network team', 'Server team', '(no owner)'})
        network = by_bundle['Network team']
        self.assertEqual(network.owner, self.network)
        self.assertEqual(set(network.items.values_list('object_id', flat=True)), {self.a.pk, self.b.pk})
        self.assertEqual(network.due_date, self.policy.first_review_due)
        # A bundle with an open review gets no second one.
        self.assertEqual(open_due_reviews(), [])

    def test_not_opened_before_its_time(self):
        self.policy.first_review_due = timezone.localdate() + timedelta(days=60)
        self.policy.save()
        self.assertEqual(open_due_reviews(), [])

    def test_open_review_keeps_its_bundle_when_the_policy_changes(self):
        """Changing a policy's grouping or object type leaves its open reviews usable."""
        def offered(bundle_by, changed_to, object_type=Site):
            policy = make_policy(f'{bundle_by} to {changed_to} {object_type.__name__}', bundle_by=bundle_by)
            review = open_review(policy, bundle_keys(policy)[0])
            if object_type is Site:
                review.items.first().delete()
            policy.bundle_by = changed_to
            policy.object_type = ContentType.objects.get_for_model(object_type)
            policy.save()
            review = Review.objects.get(pk=review.pk)
            objects = new_objects(review)
            return None if objects is None else objects.count()

        for bundle_by, changed_to, object_type, expected in (
            # Only the object taken out of the review is offered.
            ('', 'owner', Site, 1),
            ('owner', '', Site, 1),
            ('object', '', Site, 1),
            # A review of sites is never offered devices.
            ('', '', Device, None),
            ('owner', '', Device, None),
        ):
            with self.subTest(bundle_by=bundle_by, changed_to=changed_to, object_type=object_type.__name__):
                self.assertEqual(offered(bundle_by, changed_to, object_type), expected)

    def test_object_type_change_does_not_mark_objects_deleted(self):
        review = open_review(self.policy, f'owner:{self.network.pk}')
        self.policy.object_type = ContentType.objects.get_for_model(Device)
        self.policy.save()
        check_scope()
        self.assertFalse(review.items.exclude(scope_state=ScopeChoices.IN_SCOPE).exists())


class DecideTests(TestCase):
    def setUp(self):
        self.site = make_site()
        self.other = make_site('Site B')
        self.user = make_user()
        self.policy = make_policy(bundle_by='', checklist=['Address correct'])
        self.review = open_review(self.policy, '')

    def item(self, site):
        # Django clears pk on delete, so the ID is kept apart.
        return self.review.items.get(object_id=getattr(site, 'kept_pk', site.pk))

    def test_decide_change_and_complete(self):
        decide(self.item(self.site), self.user, DecisionChoices.APPROVE, checks=['pass'])
        # A failed checklist item rules out Approve; other decisions need a comment.
        with self.assertRaises(ValidationError):
            decide(self.item(self.other), self.user, DecisionChoices.APPROVE, checks=['fail'])
        with self.assertRaises(ValidationError):
            decide(self.item(self.other), self.user, DecisionChoices.REMOVE, checks=['fail'])
        with self.assertRaises(ValidationError):
            complete_review(self.review, self.user)

        decide(self.item(self.other), self.user, DecisionChoices.ISSUE, 'Old address', checks=['fail'])
        item = decide(self.item(self.other), self.user, DecisionChoices.REMOVE, 'Site closed', checks=['fail'])
        self.assertEqual((item.change_count, item.follow_up), (1, FollowUpChoices.OPEN))
        self.assertTrue(self.review.events.filter(action=EventActionChoices.CHANGED).exists())

        complete_review(self.review, self.user, 'All done')
        self.review.refresh_from_db()
        # An open follow-up keeps the review from being completed.
        self.assertEqual((self.review.status, self.review.completed_at), (RoundStatusChoices.FOLLOW_UP, None))
        self.assertEqual(self.review.submitted_by, 'reviewer')
        self.assertTrue(self.review.completed_on_time)
        # Submitted reviews count as reviewed; decisions are then final.
        self.assertEqual(annotate(self.policy).get(pk=self.site.pk).review_status, ReviewStatusChoices.OK)
        with self.assertRaises(ValidationError):
            decide(self.item(self.site), self.user, DecisionChoices.APPROVE, checks=['pass'])

    def test_last_follow_up_completes_the_review(self):
        for site in (self.site, self.other):
            decide(self.item(site), self.user, DecisionChoices.ISSUE, 'Old address', checks=['fail'])
        complete_review(self.review, self.user)
        # Reviewed on time, while the follow-ups took 50 days.
        submitted = timezone.now() - timedelta(days=50)
        Review.objects.filter(pk=self.review.pk).update(submitted_at=submitted, due_date=submitted.date())
        # Late follow-ups are reported once each; the review itself is not overdue.
        self.assertEqual((follow_up_notices(), follow_up_notices(), review_notices()), (2, 0, 0))

        close_follow_up(self.item(self.site), 'Fixed', user=self.user)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, RoundStatusChoices.FOLLOW_UP)
        close_follow_up(self.item(self.other), 'Fixed', user=make_user('fixer'))
        self.review.refresh_from_db()
        self.assertEqual((self.review.status, self.review.completed_by), (RoundStatusChoices.COMPLETED, 'fixer'))
        self.assertTrue(self.review.completed_on_time)
        # The next review counts from the day the objects were reviewed.
        self.assertEqual(due_date_for(self.policy, ''), timezone.localdate(submitted) + self.policy.interval)

    def test_reopen_a_canceled_review(self):
        decide(self.item(self.site), self.user, DecisionChoices.APPROVE, checks=['pass'])
        with self.assertRaises(ValidationError):
            reopen_review(self.review, self.user, 'Not canceled')
        cancel_review(self.review, self.user, 'Wrong policy')

        # Not while the next review of the same objects is open.
        newer = open_review(self.policy, '')
        with self.assertRaises(ValidationError):
            reopen_review(self.review, self.user, 'Needed after all')
        newer.delete()

        review = reopen_review(self.review, self.user, 'Needed after all')
        self.assertTrue(review.is_open)
        self.assertEqual((review.closing_comment, review.completed_by), ('', ''))
        self.assertEqual(review.due_date, self.review.due_date)
        self.assertEqual(review.counts()['approve'], 1)
        self.assertEqual(review.events.last().detail, 'Needed after all')

        self.review.refresh_from_db()
        # Follow-ups decided before the cancellation still count when it is submitted.
        decide(self.item(self.other), self.user, DecisionChoices.ISSUE, 'Old address', checks=['fail'])
        cancel_review(review, self.user, 'Wrong policy again')
        review = complete_review(reopen_review(review, self.user, 'Needed'), self.user)
        self.assertEqual((review.status, review.completed_at), (RoundStatusChoices.FOLLOW_UP, None))

    def test_two_reviewers_at_once(self):
        item = self.item(self.site)
        seen = item.version
        decide(item, make_user('other'), DecisionChoices.APPROVE, checks=['pass'])
        with self.assertRaises(ValidationError):
            decide(item, self.user, DecisionChoices.APPROVE, checks=['pass'], seen=seen)

    def test_deleted_before_decision_and_follow_up(self):
        decide(self.item(self.site), self.user, DecisionChoices.REMOVE, 'Closing', checks=['pass'])
        self.site.kept_pk, self.other.kept_pk = self.site.pk, self.other.pk
        self.other.delete()
        check_scope()
        self.assertEqual(self.item(self.other).scope_state, ScopeChoices.DELETED)
        # Deleted objects need no decision.
        complete_review(self.review, self.user)
        self.assertEqual(close_done_follow_ups(), 0)
        self.site.delete()
        self.assertEqual(close_done_follow_ups(), 1)
        self.assertEqual(self.item(self.site).follow_up, FollowUpChoices.DONE)


class ReviewerTests(TestCase):
    def test_who_may_decide(self):
        owner = Owner.objects.create(name='Network team')
        make_site(owner=owner)
        review = open_review(make_policy(bundle_by='owner'), f'owner:{owner.pk}')
        member, outsider = make_user('member'), make_user('outsider')
        owner.users.add(member)
        self.assertTrue(can_decide(member, review))
        self.assertFalse(can_decide(outsider, review))
        self.assertFalse(can_decide(make_user('viewer', actions=('view',)), review))
        # A review that names nobody is open to anyone with the permission.
        make_site('Site B')
        open_review_all = open_review(make_policy('All sites', bundle_by=''), '')
        self.assertTrue(can_decide(outsider, open_review_all))


class NoticeTests(TestCase):
    def test_reminders_and_overdue(self):
        group = Group.objects.create(name='Reviewers')
        escalation = Group.objects.create(name='Security')
        user, boss = make_user(), make_user('boss')
        user.groups.add(group)
        boss.groups.add(escalation)
        make_site()
        policy = make_policy(bundle_by='', reviewer_group=group, escalation_group=escalation, reminder_days=[7, 1])
        today = timezone.localdate()
        review = open_review(policy, '', due_date=today + timedelta(days=7))
        self.assertEqual(review_notices(today), 1)
        self.assertEqual(review_notices(today), 0)
        self.assertEqual(review_notices(today + timedelta(days=3)), 0)
        self.assertEqual(review_notices(today + timedelta(days=8)), 1)
        overdue = Notification.objects.filter(event_type='netbox_reviews.review_overdue')
        self.assertEqual(set(overdue.values_list('user__username', flat=True)), {'reviewer', 'boss'})
        self.assertEqual(overdue.first().object_id, review.pk)
