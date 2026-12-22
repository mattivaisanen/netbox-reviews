from unittest import mock

from django.test import TestCase

from extras.models import Notification
from users.models import Group

from ..bundles import open_review
from ..jobs import check_scope
from ..models import ReviewPolicy, SentNotice
from ..notices import object_notices as review_notices
from ..notices import policy_notices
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


    def test_several_objects_give_one_notification(self):
        for name in ('Site A', 'Site B', 'Site C'):
            make_site(name)
        user = make_user()
        group = Group.objects.create(name='Reviewers')
        user.groups.add(group)
        policy = make_policy(first_due_in_days=-1, reviewer_group=group)
        self.assertEqual(review_notices(), 3)
        self.assertEqual(Notification.objects.get(user=user).object, policy)

    def test_failed_notice_is_sent_later_and_does_not_stop_the_rest(self):
        make_site('Site A')
        make_site('Site B')
        make_policy(first_due_in_days=-1)
        with self.assertLogs('netbox_reviews.notices', 'ERROR'), \
                mock.patch('netbox_reviews.notices.flush_events', side_effect=[RuntimeError, None]):
            self.assertEqual(review_notices(), 1)
        self.assertEqual(SentNotice.objects.count(), 1)
        self.assertEqual(review_notices(), 1)

    def test_broken_filter_is_reported(self):
        """A filter that stopped working is told about, and never marks objects out of scope."""
        site = make_site()
        group = Group.objects.create(name='Reviewers')
        user = make_user()
        user.groups.add(group)
        policy = make_policy(bundle_by='', filter=f'id={site.pk}', reviewer_group=group)
        open_review(policy, '')
        self.assertEqual(policy_notices(), 0)
        ReviewPolicy.objects.update(filter='region=gone')
        self.assertEqual(policy_notices(), 1)
        self.assertEqual(policy_notices(), 0)
        self.assertEqual(Notification.objects.get(user=user).object, policy)
        self.assertEqual(check_scope(), 0)
