from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse

from dcim.models import Site
from users.models import User

from .. import reports
from ..conditions import split
from ..filters import covered_objects
from ..models import ReviewItem
from .utils import make_policy, make_site, make_user


class PageTests(TestCase):
    """Every page renders for a superuser, and reviews can be recorded."""

    def setUp(self):
        self.user = User.objects.create_user(username='admin', password='pw', is_superuser=True)
        self.client.force_login(self.user)
        self.site = make_site()
        self.policy = make_policy(instructions='- Address correct')
        self.site_type = ContentType.objects.get_for_model(Site)

    def test_pages(self):
        for url in (
            reverse('plugins:netbox_reviews:reviewpolicy_list'),
            self.policy.get_absolute_url(),
            reverse('plugins:netbox_reviews:reviewpolicy_add'),
            reverse('plugins:netbox_reviews:review_list'),
            reverse('plugins:netbox_reviews:status_report'),
            reverse('plugins:netbox_reviews:my_reviews'),
            reverse('plugins:netbox_reviews:audit_summary'),
            reverse('plugins:netbox_reviews:status_report') + '?export=csv',
            self.site.get_absolute_url(),
            reverse('dcim:site_list'),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_object_page_shows_panel(self):
        response = self.client.get(self.site.get_absolute_url())
        self.assertContains(response, 'Mark Reviewed')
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
            'decision': 'approve', 'comment': '',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReviewItem.objects.filter(policy=self.policy).count(), 2)

    def test_bulk_review_answers_checklist_per_object(self):
        """With a checklist, every ticked object has its own answers and decision."""
        other = make_site('Site B')
        policy = make_policy(name='Checked', checklist=['Address correct'])
        url = reverse('plugins:netbox_reviews:record_review')
        a, b = (f'policy_{policy.pk}_{site.pk}' for site in (self.site, other))
        data = {
            'object_type': self.site_type.pk, 'pk': [self.site.pk, other.pk], 'policy': policy.pk,
            f'{a}-decision': 'approve', f'{a}-check_0': 'pass', f'{b}-decision': 'issue', f'{b}-check_0': 'fail',
        }
        # The second object still needs a comment, so neither is saved.
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertFalse(ReviewItem.objects.filter(policy=policy).exists())
        self.client.post(url, {**data, f'{b}-comment': 'Wrong street'})
        saved = {item.object_id: item for item in ReviewItem.objects.filter(policy=policy)}
        self.assertEqual(saved[self.site.pk].decision, 'approve')
        self.assertEqual(saved[other.pk].decision, 'issue')
        self.assertEqual(saved[other.pk].checks[0]['result'], 'fail')

    def test_my_reviews_marks_ticked_rows(self):
        page = self.client.get(reverse('plugins:netbox_reviews:my_reviews'))
        self.assertContains(page, f'name="pk" value="{self.site.pk}"')
        # Nothing ticked: back with a message instead of an empty form.
        url = reverse('plugins:netbox_reviews:record_review')
        response = self.client.get(url, {'object_type': self.site_type.pk, 'policy': self.policy.pk})
        self.assertRedirects(response, reverse('plugins:netbox_reviews:my_reviews'))

    def test_new_policy_form_suggests_grouping(self):
        """Picking an object type suggests owner; a grouping the user picked is kept."""
        url = reverse('plugins:netbox_reviews:reviewpolicy_add')
        self.assertTrue(self.client.get(url).context['form'].fields['bundle_by'].widget.attrs['disabled'])
        for query, expected in (({}, 'owner'), ({'bundle_by': 'object'}, 'object')):
            with self.subTest(query=query):
                form = self.client.get(url, {'object_type': self.site_type.pk, **query}).context['form']
                self.assertEqual(form['bundle_by'].value(), expected)

    def test_folded_settings_open_when_changed(self):
        url = reverse('plugins:netbox_reviews:reviewpolicy_add')
        self.assertFalse(any(opened for _fieldset, _folded, opened in self.client.get(url).context['form'].sections))
        form = self.client.get(url, {'control_reference': 'A.5'}).context['form']
        self.assertEqual([opened for _fieldset, folded, opened in form.sections if folded], [True, False])

    def test_policy_checklist_rows(self):
        """The policy form saves the checklist rows in their listed order,
        drops empty ones, and with every row removed clears the checklist."""
        url = reverse('plugins:netbox_reviews:reviewpolicy_edit', args=[self.policy.pk])
        data = {
            'name': self.policy.name, 'object_type': self.site_type.pk, 'bundle_by': 'object', 'interval_days': 90,
            'review_days': 30, 'due_soon_days': 14, 'follow_up_days': 30, 'reminder_days': '14, 7',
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

    def test_policy_objects_as_rows(self):
        """The Objects rows and the filter text say the same, and saving never drops or rewrites a filter."""
        north, south = make_site('North', status='active'), make_site('South', status='planned')
        policy = make_policy(name='Rows', filter='status=active&q=nor')
        url = reverse('plugins:netbox_reviews:reviewpolicy_edit', args=[policy.pk])
        data = {
            'name': policy.name, 'object_type': self.site_type.pk, 'bundle_by': 'object', 'interval_days': 90,
            'review_days': 30, 'due_soon_days': 14, 'follow_up_days': 30, 'reminder_days': '14, 7',
            'first_review_due': policy.first_review_due.isoformat(), 'enabled': 'on', 'filter_type': self.site_type.pk,
        }
        widget = self.client.get(url).context['form']['filter']
        self.assertInHTML('<option value="active" selected>Active</option>', str(widget))
        self.assertIn('name="filter" value="q=nor"', str(widget))
        # The same rows in another order: the saved text stays as it was typed.
        rows = {'filter_mode': 'include', 'filter_field': 'status', 'filter__include__status': 'active'}
        self.assertEqual(self.client.post(url, {**data, **rows, 'filter': 'q=nor'}).status_code, 302)
        policy.refresh_from_db()
        self.assertEqual(policy.filter, 'status=active&q=nor')

        rows = {
            'filter_mode': ['include', 'exclude'], 'filter_field': ['id', 'status'],
            'filter__include__id': [north.pk, south.pk], 'filter__exclude__status': 'planned', 'filter': '',
        }
        result = self.client.get(
            reverse('plugins:netbox_reviews:reviewpolicy_filter_result'), {**data, **rows},
        )
        self.assertEqual([site.pk for site in result.context['objects']], [north.pk])
        self.assertEqual(self.client.post(url, {**data, **rows}).status_code, 302)
        policy.refresh_from_db()
        self.assertEqual([site.pk for site in covered_objects(policy)], [north.pk])

        # A row without a value would cover more than was meant, so it is not saved.
        del rows['filter__exclude__status']
        response = self.client.post(url, {**data, **rows})
        self.assertIn('filter', response.context['form'].errors)
        # Values a user may not view stay in the filter as text.
        rest = split(Site, f'id={north.pk}', make_user('limited', models=(), actions=()))[1]
        self.assertEqual(rest, f'id={north.pk}')
        # The parts of the form are only for users who may edit policies.
        self.client.force_login(make_user('viewer', actions=('view',)))
        for name in ('filter_row', 'filter_result'):
            part = reverse(f'plugins:netbox_reviews:reviewpolicy_{name}')
            self.assertEqual(self.client.get(part, {'object_type': self.site_type.pk}).status_code, 403)

    def test_record_review_with_checklist(self):
        self.policy.checklist = ['Address correct']
        self.policy.save()
        url = reverse('plugins:netbox_reviews:record_review')
        data = {
            'object_type': self.site_type.pk, 'pk': [self.site.pk], 'policy': self.policy.pk,
            'decision': 'approve', 'comment': '',
        }
        self.assertContains(self.client.get(url, data), 'Address correct')
        # Unanswered checklist items keep the form open.
        self.assertEqual(self.client.post(url, data).status_code, 200)
        response = self.client.post(url, {**data, f'check_{self.policy.pk}_0': 'pass'})
        self.assertEqual(response.status_code, 302)
        review = ReviewItem.objects.get(policy=self.policy)
        self.assertEqual(review.checks, [{'check': 'Address correct', 'result': 'pass'}])
        self.assertContains(self.client.get(review.get_absolute_url()), 'Address correct')

    def test_api_records_review(self):
        from users.constants import TOKEN_PREFIX
        from users.models import Token

        token = Token.objects.create(user=self.user)
        response = self.client.post(
            '/api/plugins/reviews/review-objects/', {'policy': self.policy.pk, 'object_id': self.site.pk},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN_PREFIX}{token.key}.{token.token}',
        )
        self.assertEqual(response.status_code, 201, response.content)
        response = self.client.get(
            f'/api/plugins/reviews/status/?object_type=dcim.site&object_id={self.site.pk}',
        )
        self.assertEqual(response.json()[0]['status'], 'ok')


class ReviewFlowTests(TestCase):
    """A bundled review from start to report, and the source pages."""

    def setUp(self):
        from ..bundles import open_review

        self.user = User.objects.create_user(username='admin', password='pw', is_superuser=True)
        self.client.force_login(self.user)
        self.a = make_site('Site A')
        self.b = make_site('Site B')
        self.c = make_site('Site C')
        self.policy = make_policy(bundle_by='', checklist=['Address correct'], allow_bulk_approve=True)
        self.review = open_review(self.policy, '')

    def url(self, name, obj=None):
        return reverse(f'plugins:netbox_reviews:{name}', args=[(obj or self.review).pk])

    def test_submit_next_bulk_approve_complete_and_report(self):
        for name in ('review', 'review_objects', 'review_audit_trail', 'review_report_tab', 'review_edit',
                     'review_complete', 'review_cancel'):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(self.url(name)).status_code, 200)

        # "Continue" opens the first pending object; "Submit and Next" goes on to the next one.
        first = self.client.get(self.url('review_continue'))
        self.assertEqual(first.status_code, 302)
        item = self.review.items.get(object_id=self.a.pk)
        self.assertContains(self.client.get(item.get_absolute_url()), 'Address correct')
        response = self.client.post(item.get_absolute_url(), {
            'decision': 'issue', 'comment': 'Wrong street', 'check_0': 'fail', 'version': item.version,
        })
        self.assertTrue(response.url.startswith(self.url('review_continue')))

        # Ticked objects each need their own checklist answers: nothing is saved without them.
        rows = self.review.items.exclude(pk=item.pk)
        data = {'pk': [row.pk for row in rows]}
        self.assertContains(self.client.post(self.url('review_bulk_approve'), data), 'Address correct')
        data['_decide'] = ''
        data.update({f'item_{row.pk}-decision': 'approve' for row in rows})
        self.client.post(self.url('review_bulk_approve'), data)
        self.assertEqual(self.review.items.filter(decision='approve').count(), 0)
        data.update({f'item_{row.pk}-check_0': 'pass' for row in rows})
        self.client.post(self.url('review_bulk_approve'), data)
        self.assertEqual(self.review.items.filter(decision='approve').count(), 2)
        item.refresh_from_db()
        self.assertEqual(item.decision, 'issue')

        response = self.client.post(self.url('review_complete'), {'comment': 'Done'})
        self.assertEqual(response.status_code, 302)
        self.review.refresh_from_db()
        self.assertIsNotNone(self.review.submitted_at)
        # The review waits for the follow-up: listed under My Reviews, completed once it is closed.
        self.assertIsNone(self.review.completed_at)
        self.assertContains(self.client.get(reverse('plugins:netbox_reviews:my_reviews')), self.review.name)
        close = reverse('plugins:netbox_reviews:reviewitem_close_follow_up', args=[item.pk])
        self.client.post(close, {'note': 'Street corrected'})
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, 'completed')

        report = self.client.get(self.url('review_report'))
        self.assertContains(report, 'SHA-256')
        self.assertContains(report, 'Wrong street')
        csv = self.client.get(self.url('review_report') + '?format=csv')
        self.assertEqual(csv.status_code, 200)
        self.assertIn(b'Site B', csv.content)
        if reports.excel_available():
            xlsx = self.client.get(self.url('review_report') + '?format=xlsx')
            self.assertEqual(xlsx['Content-Type'], reports.XLSX_TYPE)
        pack = self.client.get(reverse('plugins:netbox_reviews:audit_summary') + '?export=pack')
        self.assertEqual(pack['Content-Type'], 'application/zip')

    def test_bulk_decision_with_one_comment(self):
        """Each selected object is saved as if it was decided on its own page."""
        url = self.url('review_bulk_decide')
        a, b, c = self.review.items.order_by('object_repr')
        data = {'pk': [a.pk, b.pk], 'decision': 'remove'}
        self.assertContains(self.client.post(url, data), 'Address correct')
        # The comment and every checklist answer are required, and nothing is saved until all are given.
        data.update({'_decide': '', f'item_{a.pk}-check_0': 'fail', f'item_{a.pk}-version': a.version,
                     f'item_{b.pk}-version': b.version})
        self.client.post(url, {**data, 'comment': 'Site closed'})
        self.client.post(url, {**data, f'item_{b.pk}-check_0': 'na', 'comment': ' '})
        self.assertFalse(self.review.items.exclude(decision='pending').exists())

        data.update({f'item_{b.pk}-check_0': 'na', 'comment': 'Site closed'})
        self.assertRedirects(self.client.post(url, data), self.url('review_objects'))
        for item, answer in ((a, 'fail'), (b, 'na')):
            item.refresh_from_db()
            self.assertEqual((item.decision, item.comment, item.follow_up), ('remove', 'Site closed', 'open'))
            self.assertEqual(item.checks[0]['result'], answer)
            self.assertEqual(item.events.get().detail, f'{item.object_repr}: Remove (Site closed)')
            self.assertEqual(item.object.journal_entries.count(), 1)
        c.refresh_from_db()
        self.assertEqual(c.decision, 'pending')

        # A decision that another reviewer saved in the meantime is not replaced.
        self.client.force_login(make_user('other'))
        self.client.post(url, {**data, 'decision': 'corrected', 'comment': 'Fixed'})
        a.refresh_from_db()
        self.assertEqual(a.decision, 'remove')

    def test_bulk_decision_needs_reviewer_and_policy_setting(self):
        url = self.url('review_bulk_decide')
        data = {'pk': [item.pk for item in self.review.items.all()], 'decision': 'issue'}
        self.assertEqual(self.client.post(url, {**data, 'decision': 'approve'}).status_code, 404)
        self.review.reviewer = self.user
        self.review.save()
        self.client.force_login(make_user('not-a-reviewer'))
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertNotContains(self.client.get(self.url('review_objects')), 'bulk-decide')
        self.client.force_login(self.user)
        self.policy.allow_bulk_approve = False
        self.policy.save()
        self.assertEqual(self.client.post(url, data).status_code, 403)

    def test_filter_bars(self):
        """The reports filter with the same two buttons, and Clear drops the filter."""
        for name in ('status_report', 'audit_summary'):
            with self.subTest(page=name):
                url = reverse(f'plugins:netbox_reviews:{name}')
                response = self.client.get(url, {'status': 'overdue', 'control': 'A.1'})
                self.assertContains(
                    response, '<button type="submit" class="btn btn-primary">Filter</button>', html=True)
                self.assertContains(
                    response, f'<a href="{url}" class="btn btn-outline-secondary">Clear</a>', html=True)

    def test_source_pages(self):
        from ..models import Source

        source = Source.objects.create(name='Directory', kind='ad')
        for url in (
            reverse('plugins:netbox_reviews:source_list'),
            source.get_absolute_url(),
            reverse('plugins:netbox_reviews:source_add'),
            reverse('plugins:netbox_reviews:directorygroup_list'),
            reverse('plugins:netbox_reviews:directoryaccount_list'),
            reverse('plugins:netbox_reviews:directorymembership_list'),
            reverse('plugins:netbox_reviews:reviewitem_list'),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
