"""
Notices: NetBox notifications (the bell, if the `notifications` setting is
on) and NetBox events, so Event Rules can send e-mail or call webhooks.

Reviews are told about once per review, not once per object, so a review
of 400 group members sends one message. Under one-object-per-review
policies each object is still told about on its own, as before. Every
notice goes out once (SentNotice).
"""
import logging
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import ObjectType
from extras.events import EventContext, flush_events
from extras.models import Notification
from netbox.plugins.utils import get_plugin_config

from .choices import FollowUpChoices, RoundStatusChoices
from .event_types import (
    FOLLOW_UP_OPEN, REVIEW_COMPLETED, REVIEW_DUE, REVIEW_OPENED, REVIEW_OVERDUE, SOURCE_SYNC_FAILED,
)
from .models import Review, ReviewItem, ReviewPolicy, SentNotice
from .models.reviews import BUNDLE_OBJECT
from .status import annotate, review_reviewers, reviewers

logger = logging.getLogger('netbox_reviews.notices')

APP = 'netbox_reviews'


def _once(key):
    """True the first time a key is seen, False after."""
    try:
        with transaction.atomic():
            SentNotice.objects.create(key=key[:200])
        return True
    except IntegrityError:
        return False


def _group_users(group_id):
    from users.models import User

    if not group_id:
        return User.objects.none()
    return User.objects.filter(groups=group_id, is_active=True)


def notify(obj, event_type, users, data):
    """Bell notifications for `users` and NetBox Event Rules for `obj`."""
    content_type = ContentType.objects.get_for_model(obj)
    if get_plugin_config(APP, 'notifications'):
        for user in {user.pk: user for user in users}.values():
            # NetBox keeps one notification per object and user: the newest notice replaces it.
            Notification.objects.filter(object_type=content_type, object_id=obj.pk, user=user).delete()
            Notification.objects.create(user=user, object_type=content_type, object_id=obj.pk, event_type=event_type)
    try:
        flush_events([EventContext(
            object_type=ObjectType.objects.get_for_model(obj), object_id=obj.pk, object=obj,
            event_type=event_type, snapshots=None, user=None, data=data,
        )])
    except Exception:
        logger.exception('Event rules for %s on %r failed', event_type, obj)


def _review_data(review, **extra):
    counts = review.counts()
    return {
        'review': review.name, 'policy': review.policy.name, 'control_reference': review.policy.control_reference,
        'bundle': review.bundle_repr, 'due': review.due_date.isoformat(), 'objects': counts['total'],
        'pending': counts['pending'], **extra,
    }


#
# Per review
#

def review_opened(review):
    if _once(f'{REVIEW_OPENED}:{review.pk}'):
        notify(review, REVIEW_OPENED, review_reviewers(review), _review_data(review))


def review_completed(review):
    """The policy's escalation group hears about every completed review."""
    if _once(f'{REVIEW_COMPLETED}:{review.pk}'):
        notify(review, REVIEW_COMPLETED, _group_users(review.policy.escalation_group_id), _review_data(
            review, completed_by=review.completed_by, on_time=review.completed_on_time,
        ))


def review_notices(today=None):
    """Reminders on the policy's reminder days, and an overdue notice, for
    open reviews with objects left to decide. Returns how many were sent."""
    today = today or timezone.localdate()
    sent = 0
    reviews = Review.objects.filter(status=RoundStatusChoices.OPEN).select_related('policy', 'owner')
    for review in reviews:
        if not review.pending_items().exists():
            continue
        days_left = (review.due_date - today).days
        if days_left < 0:
            if _once(f'{REVIEW_OVERDUE}:review:{review.pk}'):
                users = list(review_reviewers(review)) + list(_group_users(review.policy.escalation_group_id))
                notify(review, REVIEW_OVERDUE, users, _review_data(review, overdue=True))
                sent += 1
        elif days_left in (review.policy.reminder_days or ()):
            if _once(f'{REVIEW_DUE}:review:{review.pk}:{days_left}'):
                notify(review, REVIEW_DUE, review_reviewers(review), _review_data(
                    review, overdue=False, days_left=days_left,
                ))
                sent += 1
    return sent


def follow_up_notices(today=None):
    """Follow-ups still open `follow_up_days` after their review completed:
    told to whoever decided, and to the escalation group. Once per object."""
    from users.models import User

    today = today or timezone.localdate()
    sent = 0
    items = ReviewItem.objects.filter(
        follow_up=FollowUpChoices.OPEN, review__status=RoundStatusChoices.COMPLETED,
    ).select_related('review', 'review__policy', 'decided_by')
    for item in items:
        policy = item.review.policy
        if timezone.localdate(item.review.completed_at) + timedelta(days=policy.follow_up_days) > today:
            continue
        if not _once(f'{FOLLOW_UP_OPEN}:{item.pk}'):
            continue
        users = list(_group_users(policy.escalation_group_id))
        if item.decided_by_id:
            users += list(User.objects.filter(pk=item.decided_by_id, is_active=True))
        notify(item.review, FOLLOW_UP_OPEN, users, _review_data(
            item.review, object=item.object_repr, decision=item.decision, comment=item.comment,
        ))
        sent += 1
    return sent


#
# Per object, under one-object-per-review policies
#

def object_notices(today=None):
    """Notices for objects that turned due soon or overdue. Returns how many."""
    today = today or timezone.localdate()
    sent = 0
    policies = ReviewPolicy.objects.filter(enabled=True, bundle_by=BUNDLE_OBJECT).select_related(
        'object_type', 'reviewer_group',
    )
    for policy in policies:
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
            notify(obj, event_type, reviewers(policy, obj), {
                'policy': policy.name, 'control_reference': policy.control_reference,
                'due': obj.review_due.isoformat(), 'overdue': overdue,
            })
            sent += 1
    return sent


#
# Sources
#

def source_sync_failed(source, error):
    """Superusers hear when a source cannot be read (once a day per source)."""
    from users.models import User

    if _once(f'{SOURCE_SYNC_FAILED}:{source.pk}:{timezone.localdate()}'):
        notify(source, SOURCE_SYNC_FAILED, User.objects.filter(Q(is_superuser=True), is_active=True), {
            'source': source.name, 'error': str(error)[:1000],
        })
