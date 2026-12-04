from io import StringIO

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.test import TestCase

from dcim.models import Site
from extras.models import Dashboard, Notification

from ..widgets import ReviewsWidget
from .utils import make_site, make_user


class PrepareUninstallTests(TestCase):
    def test_removes_notices_and_widget(self):
        user = make_user()
        site = make_site()
        Notification.objects.create(
            user=user, object_type=ContentType.objects.get_for_model(Site), object_id=site.pk,
            event_type='netbox_reviews.review_overdue',
        )
        dashboard = Dashboard.objects.create(user=user, layout=[], config={})
        dashboard.add_widget(ReviewsWidget(), x=0, y=0)
        dashboard.save()

        call_command('prepare_reviews_uninstall', interactive=False, stdout=StringIO())
        self.assertFalse(Notification.objects.exists())
        dashboard.refresh_from_db()
        self.assertEqual(dashboard.config, {})
        # The reviewed object is untouched.
        self.assertTrue(Site.objects.filter(pk=site.pk).exists())
