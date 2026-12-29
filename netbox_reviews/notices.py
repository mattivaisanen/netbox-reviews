"""
Notices: NetBox notifications (the bell, if the `notifications` setting is
on) and NetBox events, so Event Rules can send email or call webhooks.

Reviews are told about once per review, not once per object, so a review
of 400 group members sends one message. Under one-object-per-review
policies Event Rules still hear about each object, while a reviewer with
several objects due gets one bell notification that opens the policy.

Every notice goes out once (SentNotice). It is marked as sent after it was
sent: one that fails is logged, the others still go out, and the next daily
run tries it again.
"""
import logging
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from core.models import ObjectType
from extras.events import EventContext, flush_events
from extras.models import Notification

from .choices import FollowUpChoices, RoundStatusChoices
from .event_types import (
    FOLLOW_UP_OPEN,
    POLICY_PROBLEM,
    REVIEW_COMPLETED,
    REVIEW_DUE,
    REVIEW_OPENED,
    REVIEW_OVERDUE,
    SOURCE_SYNC_FAILED,
)
from .filters import policy_problem
from .models import Review, ReviewItem, ReviewPolicy, SentNotice
from .models.reviews import BUNDLE_OBJECT
from .settings import get_setting
from .status import annotate, review_reviewers, reviewers

logger = logging.getLogger('netbox_reviews.notices')

APP = 'netbox_reviews'


def _key(*parts):
    return ':'.join(str(part) for part in parts)[:200]


def _send_once(key, *notice):
    """notify(*notice), unless it was sent before under this key. True if it was sent now."""
    if SentNotice.objects.filter(key=key).exists():
        return False
    try:
        notify(*notice)
    except Exception:
        logger.exception('Notice %s was not sent; the next daily run tries again', key)
        return False
    SentNotice.objects.get_or_create(key=key)
    return True


def _group_users(group_id):
    from users.models import User

    if not group_id:
        return User.objects.none()
    return User.objects.filter(groups=group_id, is_active=True)


def _bell(obj, event_type, users):
    """Bell notifications for `users`, if the setting is on."""
    if not get_setting('notifications'):
        return
    content_type = ContentType.objects.get_for_model(obj)
    with transaction.atomic():
        for user in {user.pk: user for user in users}.values():
            # NetBox keeps one notification per object and user: the newest notice replaces it.
            Notification.objects.filter(object_type=content_type, object_id=obj.pk, user=user).delete()
            Notification.objects.create(user=user, object_type=content_type, object_id=obj.pk, event_type=event_type)


def _event(obj, event_type, data):
    """Runs NetBox's Event Rules for `obj`."""
    with transaction.atomic():
        flush_events([EventContext(
            object_type=ObjectType.objects.get_for_model(obj), object_id=obj.pk, object=obj,
            event_type=event_type, snapshots=None, user=None, data=data,
        )])


def notify(obj, event_type, users, data):
    """Bell notifications for `users` and NetBox Event Rules for `obj`."""
    _bell(obj, event_type, users)
    _event(obj, event_type, data)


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
    _send_once(_key(REVIEW_OPENED, review.pk), review, REVIEW_OPENED, review_reviewers(review), _review_data(review))


def review_completed(review):
    """The policy's escalation group hears about every completed review."""
    _send_once(
        _key(REVIEW_COMPLETED, review.pk), review, REVIEW_COMPLETED, _group_users(review.policy.escalation_group_id),
        _review_data(review, completed_by=review.completed_by, on_time=review.completed_on_time),
    )


def review_notices(today=None):
    """Reminders on the policy's reminder days, and an overdue notice, for
    open reviews with objects left to decide or proof left to add. Returns how many were sent."""
    today = today or timezone.localdate()
    sent = 0
    reviews = Review.objects.filter(status=RoundStatusChoices.OPEN).select_related('policy', 'owner')
    for review in reviews:
        if not review.pending_items().exists() and not review.lacks_proof:
            continue
        days_left = (review.due_date - today).days
        if days_left < 0:
            users = [*review_reviewers(review), *_group_users(review.policy.escalation_group_id)]
            sent += _send_once(
                _key(REVIEW_OVERDUE, 'review', review.pk), review, REVIEW_OVERDUE, users,
                _review_data(review, overdue=True),
            )
        elif days_left in (review.policy.reminder_days or ()):
            sent += _send_once(
                _key(REVIEW_DUE, 'review', review.pk, days_left), review, REVIEW_DUE, review_reviewers(review),
                _review_data(review, overdue=False, days_left=days_left),
            )
    return sent


def follow_up_notices(today=None):
    """Follow-ups still open `follow_up_days` after the decisions were submitted:
    told to whoever decided, and to the escalation group. Once per object."""
    from users.models import User

    today = today or timezone.localdate()
    sent = 0
    items = ReviewItem.objects.filter(
        follow_up=FollowUpChoices.OPEN, review__status=RoundStatusChoices.FOLLOW_UP,
    ).select_related('review', 'review__policy', 'decided_by')
    for item in items:
        policy = item.review.policy
        if timezone.localdate(item.review.submitted_at) + timedelta(days=policy.follow_up_days) > today:
            continue
        users = list(_group_users(policy.escalation_group_id))
        if item.decided_by_id:
            users += list(User.objects.filter(pk=item.decided_by_id, is_active=True))
        sent += _send_once(_key(FOLLOW_UP_OPEN, item.pk), item.review, FOLLOW_UP_OPEN, users, _review_data(
            item.review, object=item.object_repr, decision=item.decision, comment=item.comment,
        ))
    return sent


#
# Per object, under one-object-per-review policies
#

def object_notices(today=None):
    """Notices for objects that turned due soon or overdue. Returns for how many objects."""
    today = today or timezone.localdate()
    sent = 0
    policies = ReviewPolicy.objects.filter(enabled=True, bundle_by=BUNDLE_OBJECT).select_related(
        'object_type', 'reviewer_group',
    )
    for policy in policies:
        rows = annotate(policy, today=today)
        if rows is None:
            continue
        # Overdue comes last: it replaces an older bell notification on the same policy.
        for event_type, due in (
            (REVIEW_DUE, {'review_due__gte': today, 'review_due__lte': today + timedelta(days=policy.due_soon_days)}),
            (REVIEW_OVERDUE, {'review_due__lt': today}),
        ):
            try:
                sent += _notify_objects(policy, event_type, rows.filter(**due))
            except Exception:
                logger.exception('Notices of %s were not sent; the next daily run tries again', policy)
    return sent


def _notify_objects(policy, event_type, rows):
    """Send one kind of notice for the objects in `rows` not yet told about. Returns how many."""
    type_id = policy.object_type_id
    # Keys sent earlier, read once instead of asked for object by object.
    sent_before = set(SentNotice.objects.filter(
        key__startswith=_key(event_type, policy.pk, type_id) + ':',
    ).values_list('key', flat=True))
    new = {}
    for obj in rows:
        key = _key(event_type, policy.pk, type_id, obj.pk, obj.review_due)
        if key not in sent_before:
            new[key] = obj

    objects_by_user, people = {}, {}
    for obj in new.values():
        # Reviewers depend on the owner only, so each owner is looked up once.
        owner_id = getattr(obj, 'owner_id', None)
        if owner_id not in people:
            people[owner_id] = list(reviewers(policy, obj))
        for user in people[owner_id]:
            objects_by_user.setdefault(user, []).append(obj)
    for user, objects in objects_by_user.items():
        # One object: the notification opens it. Several: it opens the policy.
        _bell(objects[0] if len(objects) == 1 else policy, event_type, [user])

    done = []
    for key, obj in new.items():
        try:
            _event(obj, event_type, {
                'policy': policy.name, 'control_reference': policy.control_reference,
                'due': obj.review_due.isoformat(), 'overdue': event_type == REVIEW_OVERDUE,
            })
            done.append(SentNotice(key=key))
        except Exception:
            logger.exception('Event rules for %s on %r failed; the next daily run tries again', event_type, obj)
    SentNotice.objects.bulk_create(done, ignore_conflicts=True)
    return len(done)


#
# Policies
#

def policy_notices(today=None):
    """A policy whose filter stopped working reviews nothing: its reviewer and escalation groups
    hear about it every day until it is fixed, or superusers if it names no group."""
    from users.models import User

    today = today or timezone.localdate()
    sent = 0
    for policy in ReviewPolicy.objects.filter(enabled=True).select_related('object_type'):
        if not (problem := policy_problem(policy)):
            continue
        users = [*_group_users(policy.reviewer_group_id), *_group_users(policy.escalation_group_id)]
        sent += _send_once(
            _key(POLICY_PROBLEM, policy.pk, today), policy, POLICY_PROBLEM,
            users or User.objects.filter(is_superuser=True, is_active=True),
            {'policy': policy.name, 'filter': policy.filter, 'problem': str(problem)},
        )
    return sent


#
# Sources
#

def source_sync_failed(source, error):
    """Superusers hear when a source cannot be read (once a day per source)."""
    from users.models import User

    _send_once(
        _key(SOURCE_SYNC_FAILED, source.pk, timezone.localdate()), source, SOURCE_SYNC_FAILED,
        User.objects.filter(is_superuser=True, is_active=True), {'source': source.name, 'error': str(error)[:1000]},
    )
