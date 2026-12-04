from django.test import TestCase

from .. import public
from ..choices import ExceptionStatusChoices, ResultChoices, ReviewStatusChoices
from ..recording import record_review
from .utils import make_policy, make_site, make_user


class PublicTests(TestCase):
    def test_constants_match_choices(self):
        self.assertEqual(
            {public.STATUS_OK, public.STATUS_DUE_SOON, public.STATUS_OVERDUE, public.STATUS_NEVER},
            set(ReviewStatusChoices.values()),
        )
        self.assertEqual(
            {public.EXCEPTION_ACTIVE, public.EXCEPTION_EXPIRED, public.EXCEPTION_CLOSED},
            set(ExceptionStatusChoices.values()),
        )

    def test_review_status(self):
        site = make_site()
        self.assertEqual(public.review_status(site), [])
        policy = make_policy()
        [state] = public.review_status(site)
        self.assertEqual(state.status, public.STATUS_NEVER)
        record_review(policy, site, make_user(), ResultChoices.CONFIRMED)
        [state] = public.review_status(site)
        self.assertEqual((state.policy_name, state.status, state.reviewed_by), ('Site review', 'ok', 'reviewer'))
        self.assertFalse(state.overdue)

    def test_exception_add_url_fills_the_form(self):
        from django.contrib.auth import get_user_model

        site = make_site()
        url = public.exception_add_url(site, 'ot.no_owner', return_url='/back/')
        self.client.force_login(get_user_model().objects.create_user('admin', is_superuser=True))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('finding=ot.no_owner', url)
