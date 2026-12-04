"""
The daily job: tells people about reviews that turn due soon or overdue,
and about exceptions that expire soon. Runs in NetBox's background worker.

Each notice goes out once (SentNotice), as a NetBox notification (the bell,
if the `notifications` setting is on) and as a NetBox event, so Event
Rules can send e-mail or call webhooks. Who is told:

- reviews: the policy's reviewer group and the object's owner;
- exceptions: whoever accepted the exception (a risk owner is a contact,
  which has no NetBox account; Event Rules can reach them).
"""
import logging
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import ObjectType
from extras.events import EventContext, flush_events
from extras.models import Notification
from netbox.jobs import JobRunner, system_job
from netbox.plugins.utils import get_plugin_config

from .event_types import EXCEPTION_EXPIRING, REVIEW_DUE, REVIEW_OVERDUE
from .models import ReviewPolicy, RiskException, SentNotice, active_exceptions_q
from .status import annotate, reviewers

logger = logging.getLogger('netbox_reviews.jobs')

APP = 'netbox_reviews'

# Sent notices older than this are forgotten (their due dates are long past).
KEEP_SENT = timedelta(days=400)


def _once(key):
    """True the first time a key is seen, False after."""
    try:
        with transaction.atomic():
            SentNotice.objects.create(key=key[:200])
        return True
    except IntegrityError:
        return False


def _notify(obj, event_type, users, data):
    """Bell notifications for `users` and NetBox Event Rules for `obj`."""
    content_type = ContentType.objects.get_for_model(obj)
    if get_plugin_config(APP, 'notifications'):
        for user in users:
            Notification.objects.filter(object_type=content_type, object_id=obj.pk, user=user,
                                        event_type=event_type).delete()
            Notification.objects.create(user=user, object_type=content_type, object_id=obj.pk, event_type=event_type)
    try:
        flush_events([EventContext(
            object_type=ObjectType.objects.get_for_model(obj), object_id=obj.pk, object=obj,
            event_type=event_type, snapshots=None, user=None, data=data,
        )])
    except Exception:
        logger.exception('Event rules for %s on %r failed', event_type, obj)


def review_notices(today=None):
    """Notices for objects that turned due soon or overdue. Returns how many."""
    today = today or timezone.localdate()
    sent = 0
    for policy in ReviewPolicy.objects.filter(enabled=True).select_related('object_type', 'reviewer_group'):
        rows = annotate(policy, today=today)
        if rows is None:
            continue
        # Due within the "due soon" window, or already overdue (reviewed or not).
        rows = rows.filter(review_due__lte=today + timedelta(days=policy.due_soon_days))
        for obj in rows:
            overdue = obj.review_due < today
            event_type = REVIEW_OVERDUE if overdue else REVIEW_DUE
            content_type = ContentType.objects.get_for_model(obj)
            if not _once(f'{event_type}:{policy.pk}:{content_type.pk}:{obj.pk}:{obj.review_due}'):
                continue
            _notify(obj, event_type, reviewers(policy, obj), {
                'policy': policy.name, 'control_reference': policy.control_reference,
                'due': obj.review_due.isoformat(), 'overdue': overdue,
            })
            sent += 1
    return sent


def exception_notices(today=None):
    """Notices for exceptions expiring soon. Returns how many."""
    today = today or timezone.localdate()
    days = int(get_plugin_config(APP, 'exception_warning_days'))
    expiring = RiskException.objects.filter(
        active_exceptions_q(today), expires__lte=today + timedelta(days=days),
    ).select_related('accepted_by', 'risk_owner')
    sent = 0
    for exception in expiring:
        if not _once(f'{EXCEPTION_EXPIRING}:{exception.pk}:{exception.expires}'):
            continue
        users = [exception.accepted_by] if exception.accepted_by and exception.accepted_by.is_active else []
        _notify(exception, EXCEPTION_EXPIRING, users, {
            'expires': exception.expires.isoformat(), 'finding': exception.finding,
            'risk_owner': str(exception.risk_owner) if exception.risk_owner else '',
        })
        sent += 1
    return sent


@system_job(interval=24 * 60)
class ReviewNoticesJob(JobRunner):
    class Meta:
        name = 'Review notices'

    def run(self, *args, **kwargs):
        SentNotice.objects.filter(sent_at__lt=timezone.now() - KEEP_SENT).delete()
        reviews = review_notices()
        exceptions = exception_notices()
        self.logger.info(f'Sent {reviews} review notices and {exceptions} exception notices.')
