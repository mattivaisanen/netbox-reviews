from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse

from dcim.models import Site
from users.models import User

from ..models import Review, RiskException
from .utils import make_policy, make_site


class PageTests(TestCase):
    """Every page renders for a superuser, and reviews can be recorded."""

    def setUp(self):
        self.user = User.objects.create_user(username='admin', password='pw', is_superuser=True)
        self.client.force_login(self.user)
        self.site = make_site()
        self.policy = make_policy(instructions='- Address correct')
        self.site_type = ContentType.objects.get_for_model(Site)

    def test_pages(self):
        exception = RiskException.objects.create(
            object_type=self.site_type, object_id=self.site.pk, reason='Test',
            expires=self.policy.first_review_due,
        )
        for url in (
            reverse('plugins:netbox_reviews:reviewpolicy_list'),
            self.policy.get_absolute_url(),
            reverse('plugins:netbox_reviews:reviewpolicy_add'),
            reverse('plugins:netbox_reviews:review_list'),
            reverse('plugins:netbox_reviews:riskexception_list'),
            exception.get_absolute_url(),
            reverse('plugins:netbox_reviews:riskexception_add'),
            reverse('plugins:netbox_reviews:riskexception_close', args=[exception.pk]),
            reverse('plugins:netbox_reviews:status_report'),
            reverse('plugins:netbox_reviews:my_reviews'),
            reverse('plugins:netbox_reviews:findings_report'),
            reverse('plugins:netbox_reviews:audit_summary'),
            reverse('plugins:netbox_reviews:status_report') + '?export=csv',
            self.site.get_absolute_url(),
            reverse('dcim:site_list'),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_object_page_shows_panel(self):
        response = self.client.get(self.site.get_absolute_url())
        self.assertContains(response, 'Mark reviewed')
        self.assertContains(response, self.policy.name)

    def test_list_has_mark_reviewed_button(self):
        self.assertContains(self.client.get(reverse('dcim:site_list')), 'nbrev-mark-reviewed')

    def test_record_reviews_in_bulk(self):
        other = make_site('Site B')
        url = reverse('plugins:netbox_reviews:record_review')
        response = self.client.get(url, {'object_type': self.site_type.pk, 'pk': [self.site.pk, other.pk]})
        self.assertContains(response, 'Address correct')
        response = self.client.post(url, {
            'object_type': self.site_type.pk, 'pk': [self.site.pk, other.pk], 'policy': self.policy.pk,
            'result': 'confirmed', 'comment': '',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Review.objects.filter(policy=self.policy).count(), 2)

    def test_policy_checklist_rows(self):
        """The policy form saves the checklist rows in their listed order,
        drops empty ones, and with every row removed clears the checklist."""
        url = reverse('plugins:netbox_reviews:reviewpolicy_edit', args=[self.policy.pk])
        data = {
            'name': self.policy.name, 'object_type': self.site_type.pk, 'interval_days': 90, 'due_soon_days': 14,
            'first_review_due': self.policy.first_review_due.isoformat(), 'enabled': 'on',
            'checklist': ['Second', ' ', 'First '],
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.checklist, ['Second', 'First'])
        self.assertContains(self.client.get(url), 'value="Second"')
        del data['checklist']
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.checklist, [])

    def test_record_review_with_checklist(self):
        self.policy.checklist = ['Address correct']
        self.policy.save()
        url = reverse('plugins:netbox_reviews:record_review')
        data = {
            'object_type': self.site_type.pk, 'pk': [self.site.pk], 'policy': self.policy.pk,
            'result': 'confirmed', 'comment': '',
        }
        self.assertContains(self.client.get(url, data), 'Address correct')
        # Unanswered checklist items keep the form open.
        self.assertEqual(self.client.post(url, data).status_code, 200)
        response = self.client.post(url, {**data, f'check_{self.policy.pk}_0': 'pass'})
        self.assertEqual(response.status_code, 302)
        review = Review.objects.get(policy=self.policy)
        self.assertEqual(review.checks, [{'check': 'Address correct', 'result': 'pass'}])
        self.assertContains(self.client.get(review.get_absolute_url()), 'Address correct')

    def test_close_exception(self):
        exception = RiskException.objects.create(
            object_type=self.site_type, object_id=self.site.pk, reason='Test', expires=self.policy.first_review_due,
        )
        self.client.post(reverse('plugins:netbox_reviews:riskexception_close', args=[exception.pk]),
                         {'closing_note': 'Fixed'})
        exception.refresh_from_db()
        self.assertEqual(exception.status, 'closed')

    def test_add_exception_records_who(self):
        response = self.client.post(reverse('plugins:netbox_reviews:riskexception_add'), {
            'object_type': self.site_type.pk, 'object_id': self.site.pk, 'finding': '',
            'reason': 'Accepted', 'expires': self.policy.first_review_due.isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(RiskException.objects.get().accepted_by, self.user)

    def test_api_records_review(self):
        from users.constants import TOKEN_PREFIX
        from users.models import Token

        token = Token.objects.create(user=self.user)
        response = self.client.post(
            '/api/plugins/reviews/reviews/', {'policy': self.policy.pk, 'object_id': self.site.pk},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN_PREFIX}{token.key}.{token.token}',
        )
        self.assertEqual(response.status_code, 201, response.content)
        response = self.client.get(
            f'/api/plugins/reviews/status/?object_type=dcim.site&object_id={self.site.pk}',
        )
        self.assertEqual(response.json()[0]['status'], 'ok')
