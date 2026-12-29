"""Copying AD Group Review's data."""
from django.apps import apps
from django.db.models.signals import pre_save
from django.test import TestCase

from ..importer import Importer
from ..models import ReviewPolicy


class ImporterPolicyTests(TestCase):
    def test_policy_is_saved_once_with_its_filter(self):
        """A second save would be a change of its own, which can be held for approval."""
        saved = []

        def record(instance, **kwargs):
            saved.append(instance.filter)

        pre_save.connect(record, sender=ReviewPolicy)
        self.addCleanup(pre_save.disconnect, record, sender=ReviewPolicy)

        policy = Importer(apps)._policy(365)
        policy.refresh_from_db()
        self.assertEqual(policy.filter, f'group_policy_id={policy.pk}&current=true')
        self.assertEqual(saved, [policy.filter])

        # The next policy, made the usual way, gets an ID of its own.
        other = ReviewPolicy.objects.create(
            name='Other', object_type=policy.object_type, interval_days=30, first_review_due=policy.first_review_due,
        )
        self.assertNotEqual(other.pk, policy.pk)
