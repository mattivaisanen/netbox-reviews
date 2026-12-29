"""Reviews that require proof: a document or screenshot before they can be completed."""
import tempfile
from pathlib import Path

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from dcim.models import Site

from ..bundles import open_review
from ..choices import DecisionChoices, RoundStatusChoices
from ..models import ReviewItem, ReviewProof
from ..recording import add_proof, complete_review, decide, remove_proof
from .utils import make_policy, make_site, make_user


def screenshot(name='screen.png', content=b'image'):
    return SimpleUploadedFile(name, content)


class ProofTests(TestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.user = make_user()
        self.client.force_login(self.user)
        self.site = make_site()

    def open_decided_review(self):
        review = open_review(make_policy(bundle_by='', require_proof=True), '')
        decide(review.items.get(), self.user, DecisionChoices.APPROVE)
        return review

    def stored(self):
        return [path for path in self.media.rglob('*') if path.is_file()]

    def test_review_needs_proof_to_complete(self):
        review = self.open_decided_review()
        with self.assertRaises(ValidationError):
            complete_review(review, self.user)
        url = reverse('plugins:netbox_reviews:review_complete', args=[review.pk])
        # No file, and one that could run scripts in the browser.
        for files in ({}, {'proof': screenshot('page.html')}):
            self.assertEqual(self.client.post(url, files).status_code, 200)
        review.refresh_from_db()
        self.assertTrue(review.is_open)
        self.assertEqual(self.stored(), [])

        self.client.post(url, {'proof': [screenshot(), screenshot('notes.pdf')]})
        review.refresh_from_db()
        self.assertEqual(review.status, RoundStatusChoices.COMPLETED)
        self.assertEqual(review.proof.count(), 2)
        # Proof of a completed review is final.
        with self.assertRaises(ValidationError):
            remove_proof(review.proof.first(), self.user)

    def test_removed_proof_does_not_count(self):
        review = self.open_decided_review()
        proof, = add_proof(review, self.user, [screenshot()])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('plugins:netbox_reviews:review_proof_remove', args=[review.pk, proof.pk]))
        self.assertEqual(self.stored(), [])
        with self.assertRaises(ValidationError):
            complete_review(review, self.user)

    def test_file_is_limited_to_users_who_may_view_the_review(self):
        review = self.open_decided_review()
        proof, = add_proof(review, self.user, [screenshot()])
        response = self.client.get(proof.get_absolute_url())
        self.assertEqual(b''.join(response.streaming_content), b'image')
        self.client.force_login(make_user('other', models=()))
        self.assertEqual(self.client.get(proof.get_absolute_url()).status_code, 404)

    def test_policy_requirement_cannot_be_waived_on_the_review(self):
        review = self.open_decided_review()
        self.client.post(reverse('plugins:netbox_reviews:review_edit', args=[review.pk]), {
            'name': 'New name', 'due_date': review.due_date,
        })
        review.refresh_from_db()
        self.assertEqual(review.name, 'New name')
        self.assertTrue(review.require_proof)

    def test_objects_marked_reviewed_together_share_the_file(self):
        policy = make_policy(require_proof=True)
        other = make_site('Site B')
        url = reverse('plugins:netbox_reviews:record_review')
        data = {
            'object_type': ContentType.objects.get_for_model(Site).pk, 'pk': [self.site.pk, other.pk],
            'policy': policy.pk, 'decision': 'approve',
        }
        self.client.post(url, data)
        self.assertFalse(ReviewItem.objects.exists())
        self.client.post(url, {**data, 'proof': screenshot()})
        self.assertEqual(ReviewProof.objects.count(), 2)
        self.assertEqual(len(self.stored()), 1)
        # The file stays as long as one review uses it.
        for left in (1, 0):
            with self.captureOnCommitCallbacks(execute=True):
                ReviewProof.objects.first().review.delete()
            self.assertEqual(len(self.stored()), left)

    def test_rest_api(self):
        review = self.open_decided_review()
        url = reverse('plugins-api:netbox_reviews-api:review-complete', args=[review.pk])
        self.assertContains(self.client.post(url), 'requires proof', status_code=400)
        response = self.client.post(url, {'proof': screenshot(), 'comment': 'Done'})
        self.assertEqual(response.json()['proof'][0]['name'], 'screen.png')
        self.assertEqual(response.json()['status']['value'], 'completed')
