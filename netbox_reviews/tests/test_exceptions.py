from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from dcim.models import Site

from .. import findings, public
from ..choices import ExceptionStatusChoices
from ..models import RiskException
from .utils import make_site

KEY = 'test.inactive_site'


def make_exception(site, finding=KEY, days=30, **fields):
    exception = RiskException(
        object_type=ContentType.objects.get_for_model(Site), object_id=site.pk, finding=finding,
        reason='Waiting for decommissioning', expires=timezone.localdate() + timedelta(days=days), **fields,
    )
    exception.full_clean()
    exception.save()
    return exception


class ExceptionTests(TestCase):
    def setUp(self):
        self.site = make_site()

    def test_status_from_dates(self):
        exception = make_exception(self.site)
        self.assertEqual(exception.status, ExceptionStatusChoices.ACTIVE)
        self.assertEqual(exception.object_repr, 'Site A')
        RiskException.objects.filter(pk=exception.pk).update(expires=timezone.localdate() - timedelta(days=1))
        exception.refresh_from_db()
        self.assertEqual(exception.status, ExceptionStatusChoices.EXPIRED)
        exception.closed_at = timezone.now()
        self.assertEqual(exception.status, ExceptionStatusChoices.CLOSED)

    def test_expiry_limit(self):
        with self.assertRaises(ValidationError):
            make_exception(self.site, days=366)
        with self.assertRaises(ValidationError):
            make_exception(self.site, days=-1)
        make_exception(self.site, days=365)

    @override_settings(PLUGINS_CONFIG={'netbox_reviews': {'max_exception_days': 30}})
    def test_expiry_limit_setting(self):
        with self.assertRaises(ValidationError):
            make_exception(self.site, days=31)

    def test_active_exception_for(self):
        self.assertIsNone(public.active_exception_for(self.site, KEY))
        exception = make_exception(self.site)
        self.assertEqual(public.active_exception_for(self.site, KEY), exception)
        self.assertIsNone(public.active_exception_for(self.site, 'test.other'))
        self.assertEqual(public.active_exception_for(self.site), exception)

    def test_blanket_exception_covers_every_finding(self):
        exception = make_exception(self.site, finding='')
        self.assertEqual(public.active_exception_for(self.site, 'test.other'), exception)


class FindingTests(TestCase):
    def setUp(self):
        self.site = make_site(status='planned')
        public.register_finding(KEY, 'Site not active', Site, lambda: Site.objects.exclude(status='active'))
        self.addCleanup(findings._registry.pop, KEY, None)

    def test_open_until_exception(self):
        check = findings.get_check(KEY)
        self.assertEqual([f.object for f in findings.open_findings(check)], [self.site])
        make_exception(self.site)
        self.assertEqual(findings.open_findings(check), [])

    def test_broken_check_finds_nothing(self):
        public.register_finding('test.broken', 'Broken', None, lambda: 1 / 0)
        self.addCleanup(findings._registry.pop, 'test.broken', None)
        self.assertEqual(findings.open_findings(findings.get_check('test.broken')), [])
