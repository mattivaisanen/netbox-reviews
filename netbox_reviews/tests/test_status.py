from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook

from core.models import ObjectType
from users.models import Group, Owner

from ..choices import DecisionChoices, ReviewStatusChoices
from ..models import Review
from ..recording import record_review
from ..status import annotate, can_review, states_for
from .utils import make_policy, make_site, make_user


def status_of(policy, site):
    return annotate(policy).get(pk=site.pk).review_status


class StatusTests(TestCase):
    def setUp(self):
        self.site = make_site()
        self.user = make_user()

    def test_never_reviewed_then_overdue(self):
        policy = make_policy(first_due_in_days=30)
        self.assertEqual(status_of(policy, self.site), ReviewStatusChoices.NEVER)
        policy.first_review_due = timezone.localdate() - timedelta(days=1)
        policy.save()
        self.assertEqual(status_of(policy, self.site), ReviewStatusChoices.OVERDUE)

    def test_review_sets_next_due(self):
        policy = make_policy(interval_days=90)
        record_review(policy, self.site, self.user, DecisionChoices.APPROVE)
        row = annotate(policy).get(pk=self.site.pk)
        self.assertEqual(row.review_status, ReviewStatusChoices.OK)
        self.assertEqual(row.review_due, timezone.localdate() + timedelta(days=90))
        self.assertEqual(row.review_by, 'reviewer')

    def test_due_soon_and_overdue_after_old_review(self):
        policy = make_policy(interval_days=30)
        item = record_review(policy, self.site, self.user, DecisionChoices.APPROVE)
        Review.objects.filter(pk=item.review_id).update(submitted_at=timezone.now() - timedelta(days=20))
        self.assertEqual(status_of(policy, self.site), ReviewStatusChoices.DUE_SOON)
        Review.objects.filter(pk=item.review_id).update(submitted_at=timezone.now() - timedelta(days=40))
        self.assertEqual(status_of(policy, self.site), ReviewStatusChoices.OVERDUE)

    def test_filter_limits_objects(self):
        other = make_site('Site B', status='planned')
        policy = make_policy(filter='status=active')
        pks = set(annotate(policy).values_list('pk', flat=True))
        self.assertIn(self.site.pk, pks)
        self.assertNotIn(other.pk, pks)
        self.assertEqual([state.policy for state in states_for(other)], [])

    def test_object_matching_twice_is_counted_once(self):
        from ipam.models import ASN, RIR

        from ..reports import status_counts

        rir = RIR.objects.create(name='RIR', slug='rir')
        asns = [ASN.objects.create(asn=64500 + n, rir=rir) for n in range(3)]
        self.site.asns.set(asns)
        policy = make_policy(filter='&'.join(f'asn_id={asn.pk}' for asn in asns))
        self.assertEqual(status_counts(annotate(policy))[ReviewStatusChoices.NEVER], 1)

    def test_custom_field_filter(self):
        from extras.models import CustomField

        field = CustomField.objects.create(name='floor', type='text')
        field.object_types.set([ObjectType.objects.get_for_model(self.site)])
        make_site('Site B')
        self.site.custom_field_data = {'floor': '2'}
        self.site.save()
        self.assertEqual(list(annotate(make_policy(filter='cf_floor=2'))), [self.site])

    def test_formulas_are_exported_as_text(self):
        from ..reports import csv_safe, workbook_bytes

        self.assertEqual(csv_safe('=1+1'), "'=1+1")
        self.assertEqual(csv_safe(5), 5)
        book = load_workbook(BytesIO(workbook_bytes([], [('Rows', ('Name',), [('=1+1',)])])))
        self.assertEqual((book['Rows']['A2'].value, book['Rows']['A2'].data_type), ('=1+1', 's'))

    def test_wrong_setting_warns_and_falls_back(self):
        from ..settings import check_settings, get_setting

        self.assertEqual(check_settings(None), [])
        with override_settings(PLUGINS_CONFIG={'netbox_reviews': {
            **settings.PLUGINS_CONFIG['netbox_reviews'], 'stale_logon_days': 'ninety',
        }}):
            self.assertEqual(len(check_settings(None)), 1)
            self.assertEqual(get_setting('stale_logon_days'), 90)

    def test_bad_filter_is_refused(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            make_policy(filter='no_such_filter=1')

    def test_review_writes_journal_entry(self):
        policy = make_policy()
        record_review(policy, self.site, self.user, DecisionChoices.ISSUE, 'Wrong address')
        entry = self.site.journal_entries.get()
        self.assertEqual(entry.kind, 'warning')
        self.assertIn('Wrong address', entry.comments)

    def test_comment_required_unless_confirmed(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            record_review(make_policy(), self.site, self.user, DecisionChoices.CORRECTED, '')

    def test_checklist_is_answered_and_kept(self):
        from django.core.exceptions import ValidationError

        policy = make_policy(checklist=['Address correct', 'Contact current'])
        # Every checklist item needs an answer, and a failed one rules out Approve.
        with self.assertRaises(ValidationError):
            record_review(policy, self.site, self.user, DecisionChoices.APPROVE, checks=['pass'])
        with self.assertRaises(ValidationError):
            record_review(policy, self.site, self.user, DecisionChoices.APPROVE, checks=['pass', 'fail'])
        review = record_review(policy, self.site, self.user, DecisionChoices.ISSUE, 'Old contact', ['pass', 'fail'])
        # Editing the policy later leaves the review's copy alone.
        policy.checklist = ['Something else']
        policy.save()
        review.refresh_from_db()
        self.assertEqual(review.failed_checks, ['Contact current'])
        self.assertIn('Contact current', self.site.journal_entries.get().comments)


class WhoReviewsTests(TestCase):
    def setUp(self):
        self.site = make_site()
        self.user = make_user()

    def test_anyone_with_permission_without_group_or_owner(self):
        self.assertTrue(can_review(self.user, make_policy(), self.site))

    def test_reviewer_group(self):
        group = Group.objects.create(name='Reviewers')
        policy = make_policy(reviewer_group=group)
        self.assertFalse(can_review(self.user, policy, self.site))
        self.user.groups.add(group)
        self.assertTrue(can_review(self.user, policy, self.site))

    def test_object_owner_may_review(self):
        group = Group.objects.create(name='Reviewers')
        policy = make_policy(reviewer_group=group)
        owner = Owner.objects.create(name='Network team')
        self.site.owner = owner
        self.site.save()
        self.assertFalse(can_review(self.user, policy, self.site))
        owner.users.add(self.user)
        self.assertTrue(can_review(self.user, policy, self.site))

    def test_needs_permission(self):
        user = make_user('viewer', actions=('view',))
        self.assertFalse(can_review(user, make_policy(), self.site))
