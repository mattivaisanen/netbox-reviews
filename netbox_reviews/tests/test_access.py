"""What users with limited permissions see and may do, on pages and in the REST API."""
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse

from users.models import Group, ObjectPermission
from wireless.models import WirelessLAN

from .. import public
from ..bundles import open_review
from ..models import Review, ReviewItem, ReviewPolicy
from ..recording import record_review
from .utils import make_policy, make_site, make_user

API = '/api/plugins/reviews/'


class ObjectDataTests(TestCase):
    """The object's data kept with a decision."""

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.network = WirelessLAN.objects.create(ssid='guest', auth_psk='not-for-reviewers')
        policy = make_policy()
        policy.object_type = ContentType.objects.get_for_model(WirelessLAN)
        policy.columns = ['ssid', 'auth_psk']
        policy.save()
        self.item = record_review(policy, self.network, self.user, 'approve')

    def seen(self):
        page = self.client.get(self.item.get_absolute_url())
        self.assertNotContains(page, 'not-for-reviewers')
        data = self.client.get(f'{API}review-objects/{self.item.pk}/').json()
        rows = self.client.get(f'{API}review-objects/').json()['results']
        self.assertEqual(data['snapshot'], rows[0]['snapshot'])
        self.assertEqual(page.context['show_data'], data['snapshot'] is not None)
        return data['snapshot']

    def test_needs_view_on_the_object_and_has_no_secrets(self):
        self.assertIsNone(self.seen())
        permission = ObjectPermission.objects.create(name='wlan', actions=['view'], constraints={'ssid': 'guest'})
        permission.object_types.add(ContentType.objects.get_for_model(WirelessLAN).pk)
        permission.users.add(self.user)
        self.assertEqual(self.seen()['ssid'], 'guest')
        self.assertNotIn('auth_psk', self.seen())
        # Deleted: a limited permission can no longer be checked, so the data is hidden.
        self.network.delete()
        self.assertIsNone(self.seen())
        permission.constraints = None
        permission.save()
        self.assertEqual(self.seen()['ssid'], 'guest')


class LimitedPermissionTests(TestCase):
    """A user whose permissions cover policy A only."""

    def setUp(self):
        self.site = make_site()
        self.a, self.b = make_policy('Policy A'), make_policy('Policy B')
        self.user = make_user(actions=('view', 'change'))
        permission = self.user.object_permissions.get()
        permission.object_types.remove(ContentType.objects.get_for_model(ReviewPolicy).pk)
        permission.object_types.remove(ContentType.objects.get_for_model(self.site).pk)
        permission.constraints = {'policy__name': 'Policy A'}
        permission.save()
        for name, model, constraints in (
            ('policy', ReviewPolicy, {'name': 'Policy A'}), ('site', type(self.site), None),
        ):
            other = ObjectPermission.objects.create(name=name, actions=['view'], constraints=constraints)
            other.object_types.add(ContentType.objects.get_for_model(model).pk)
            other.users.add(self.user)
        self.client.force_login(self.user)

    def mark(self, policy, path='review-objects/'):
        return self.client.post(
            API + path, {'policy': policy.pk, 'object_id': self.site.pk}, content_type='application/json',
        ).status_code

    def test_only_the_permitted_policy(self):
        self.assertEqual(self.mark(self.b), 400)
        self.assertEqual(self.mark(self.a), 201)
        # The 0.1.0 address still works.
        self.assertEqual(self.mark(self.a, 'reviews/'), 201)
        self.assertEqual(set(ReviewItem.objects.values_list('policy', flat=True)), {self.a.pk})
        self.assertEqual([state.policy_name for state in public.review_status(self.site, self.user)], ['Policy A'])
        self.assertEqual(len(public.review_status(self.site)), 2)
        self.assertNotContains(self.client.get(self.site.get_absolute_url()), 'Policy B')

    def test_decide_complete_and_cancel_need_change_not_add(self):
        for policy, status in ((self.a, 200), (self.b, 404)):
            ReviewPolicy.objects.filter(pk=policy.pk).update(bundle_by='')
            policy.refresh_from_db()
            review = open_review(policy, '')
            item = review.items.get()
            for path, data in (
                (f'review-objects/{item.pk}/decide/', {'decision': 'approve'}),
                (f'reviews/{review.pk}/complete/', {}),
            ):
                response = self.client.post(API + path, data, content_type='application/json')
                self.assertEqual(response.status_code, status, path)
            response = self.client.post(
                f'{API}reviews/{open_review(policy, "").pk if status == 200 else review.pk}/cancel/',
                {'reason': 'Mistake'}, content_type='application/json',
            )
            self.assertEqual(response.status_code, status)
        self.assertEqual(Review.objects.get(policy=self.b).status, 'open')


class ManageReviewTests(TestCase):
    """Editing and canceling need more than the change permission: being a reviewer or managing the policy."""

    def setUp(self):
        self.reviewers = Group.objects.create(name='Reviewers')
        make_site()
        self.review = open_review(make_policy(bundle_by='', reviewer_group=self.reviewers), '')
        self.url = self.review.get_absolute_url()

    @staticmethod
    def make_user_without_policies(username):
        """May view, add and change reviews and review objects, but not policies."""
        user = make_user(username)
        user.object_permissions.get().object_types.remove(ContentType.objects.get_for_model(ReviewPolicy).pk)
        return user

    def statuses(self, user):
        """Edit page, cancel page, cancel form and cancel in the REST API; the review stays open."""
        self.client.force_login(user)
        api = f'{API}reviews/{self.review.pk}/cancel/'
        result = [
            self.client.get(f'{self.url}edit/').status_code,
            self.client.get(f'{self.url}cancel/').status_code,
            self.client.post(f'{self.url}cancel/', {'reason': 'Mistake'}).status_code,
        ]
        Review.objects.filter(pk=self.review.pk, status='cancelled').update(status='open')
        result.append(self.client.post(api, {'reason': 'Mistake'}, content_type='application/json').status_code)
        Review.objects.filter(pk=self.review.pk, status='cancelled').update(status='open')
        return result

    def test_outsider_may_not(self):
        outsider = self.make_user_without_policies('outsider')
        self.assertEqual(self.statuses(outsider), [403, 403, 403, 403])
        self.assertNotContains(self.client.get(self.url), f'{self.url}cancel/')

    def test_reopening_follows_the_same_rule(self):
        reviewer = self.make_user_without_policies('member')
        reviewer.groups.add(self.reviewers)
        page, api = f'{self.url}reopen/', f'{API}reviews/{self.review.pk}/reopen/'
        data = {'reason': 'Canceled by mistake'}
        for user, expected in ((self.make_user_without_policies('outsider'), [403, 403, 403]),
                               (reviewer, [200, 302, 200])):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                Review.objects.filter(pk=self.review.pk).update(status='cancelled')
                button = f'href="{page}"' in self.client.get(self.url).content.decode()
                self.assertEqual(button, user == reviewer)
                result = [self.client.get(page).status_code, self.client.post(page, data).status_code]
                Review.objects.filter(pk=self.review.pk).update(status='cancelled')
                result.append(self.client.post(api, data, content_type='application/json').status_code)
                self.assertEqual(result, expected)

    def test_reviewer_and_policy_manager_may(self):
        reviewer = self.make_user_without_policies('member')
        reviewer.groups.add(self.reviewers)
        manager = make_user('manager', models=('netbox_reviews.review',))
        for user in (reviewer, manager):
            with self.subTest(user=user.username):
                self.assertEqual(self.statuses(user), [200, 200, 302, 200])
                self.assertContains(self.client.get(self.url), f'{self.url}cancel/')


class PolicyTests(TestCase):

    def setUp(self):
        self.client.force_login(make_user(models=('netbox_reviews.reviewitem', 'netbox_reviews.review')))
        self.policy = make_policy()

    def test_review_count_and_text_checklist(self):
        record_review(self.policy, make_site(), None, 'approve')
        table = self.client.get(reverse('plugins:netbox_reviews:reviewpolicy_list')).context['table']
        self.assertEqual(table.rows[0].record.review_count, 1)
        url = f'{API}policies/{self.policy.pk}/'
        self.assertEqual(self.client.get(url).json()['review_count'], 1)
        # A text is what 0.1.0 called the checklist.
        response = self.client.patch(url, {'checklist': 'Check the address'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()['checklist'], response.json()['instructions']), ([], 'Check the address'))

    def test_broken_filter_is_shown(self):
        ReviewPolicy.objects.update(filter='region=gone')
        for name in ('status_report', 'audit_summary'):
            self.assertContains(self.client.get(reverse(f'plugins:netbox_reviews:{name}')), 'no longer valid')
        self.assertContains(self.client.get(self.policy.get_absolute_url()), 'no longer valid')

    def test_moved_pages(self):
        for old, new in (
            ('history/?policy_id=1', reverse('plugins:netbox_reviews:review_list') + '?policy_id=1'),
            ('history/7/', reverse('plugins:netbox_reviews:reviewitem', args=[7])),
            ('record/?object_type=1&pk=2', reverse('plugins:netbox_reviews:record_review') + '?object_type=1&pk=2'),
        ):
            response = self.client.get(f'/plugins/reviews/{old}')
            self.assertRedirects(response, new, fetch_redirect_response=False)

    def test_bad_input_on_mark_reviewed(self):
        url = reverse('plugins:netbox_reviews:record_review')
        site_type = ContentType.objects.get_for_model(make_site()).pk
        user_type = ContentType.objects.get(app_label='users', model='user').pk
        for query in ('', '?object_type=abc', f'?object_type={site_type}&pk=abc', f'?object_type={user_type}&pk=1'):
            self.assertEqual(self.client.get(url + query).status_code, 404, query)
