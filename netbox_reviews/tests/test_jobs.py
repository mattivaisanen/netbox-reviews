from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone

from dcim.models import Site
from extras.models import Notification
from users.models import Group

from ..jobs import exception_notices, review_notices
from ..models import RiskException
from .utils import make_policy, make_site, make_user


class NoticeTests(TestCase):
    def test_overdue_review_notified_once(self):
        site = make_site()
        user = make_user()
        group = Group.objects.create(name='Reviewers')
        user.groups.add(group)
        make_policy(first_due_in_days=-1, reviewer_group=group)
        self.assertEqual(review_notices(), 1)
        self.assertEqual(review_notices(), 0)
        notification = Notification.objects.get(user=user)
        self.assertEqual((notification.object_id, notification.event_type), (site.pk, 'netbox_reviews.review_overdue'))

    def test_not_due_yet_no_notice(self):
        make_site()
        make_policy(first_due_in_days=60)
        self.assertEqual(review_notices(), 0)

    def test_expiring_exception(self):
        site = make_site()
        user = make_user()
        RiskException.objects.create(
            object_type=ContentType.objects.get_for_model(Site), object_id=site.pk, reason='Test',
            expires=timezone.localdate() + timedelta(days=10), accepted_by=user,
        )
        self.assertEqual(exception_notices(), 1)
        self.assertEqual(exception_notices(), 0)
        self.assertTrue(Notification.objects.filter(user=user, event_type='netbox_reviews.exception_expiring').exists())
