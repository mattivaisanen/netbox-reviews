from django.test import TestCase

from extras.models import Notification
from users.models import Group

from ..notices import object_notices as review_notices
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

