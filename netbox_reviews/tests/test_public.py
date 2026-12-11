from django.test import TestCase

from .. import public
from ..choices import DecisionChoices, ReviewStatusChoices
from ..recording import record_review
from .utils import make_policy, make_site, make_user


class PublicTests(TestCase):
    def test_constants_match_choices(self):
        self.assertEqual(
            {public.STATUS_OK, public.STATUS_DUE_SOON, public.STATUS_OVERDUE, public.STATUS_NEVER},
            set(ReviewStatusChoices.values()),
        )

    def test_review_status(self):
        site = make_site()
        self.assertEqual(public.review_status(site), [])
        policy = make_policy()
        [state] = public.review_status(site)
        self.assertEqual(state.status, public.STATUS_NEVER)
        record_review(policy, site, make_user(), DecisionChoices.APPROVE)
        [state] = public.review_status(site)
        self.assertEqual((state.policy_name, state.status, state.reviewed_by), ('Site review', 'ok', 'reviewer'))
        self.assertFalse(state.overdue)


    def test_findings_and_exceptions_are_gone(self):
        # Removed in API version 2; plugins that check API_VERSION skip them.
        self.assertGreaterEqual(public.API_VERSION, 2)
        for name in ('register_finding', 'active_exception_for', 'exception_add_url'):
            self.assertFalse(hasattr(public, name), name)
