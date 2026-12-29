"""
The daily job, run in NetBox's background worker:

1. opens the reviews the policies' schedules call for;
2. checks the objects of open reviews: deleted, or no longer covered;
3. closes Remove follow-ups that are done: the object was deleted, its
   status became one the policy lists as retired, or (for a directory
   membership) a sync found the member gone. A sync also does 2 and 3
   itself for its own source, so nobody waits for the daily job;
4. sends the notices (see notices.py).

Source syncs run on each source's own interval (see sources/jobs.py).
"""
import logging
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from django.utils.translation import gettext as _

from netbox.jobs import JobRunner, system_job

from . import notices
from .bundles import open_due_reviews
from .choices import DecisionChoices, FollowUpChoices, RoundStatusChoices, ScopeChoices
from .filters import covered_objects, policy_problem
from .models import ReviewItem, ReviewPolicy, SentNotice
from .recording import close_follow_up, mark_scope

logger = logging.getLogger('netbox_reviews.jobs')

# Sent notices older than this are forgotten (their due dates are long past).
KEEP_SENT = timedelta(days=400)


def _about(items, objects):
    """The review objects in `items` that are about one of `objects` (a queryset; None: all of them)."""
    if objects is None:
        return items
    return items.filter(
        object_type=ContentType.objects.get_for_model(objects.model), object_id__in=objects.values('pk'),
    )


def _removed(obj):
    """Why the object is gone, if its model can say so (a membership a sync found removed), or ''."""
    return obj.review_removed() or '' if hasattr(obj, 'review_removed') else ''


def check_scope(objects=None):
    """
    Flag objects of open reviews that were deleted or left the policy's
    filter. They stay in the review; those deleted, or removed
    from their source, before the decision need none.
    `objects` (a queryset) limits this to those objects. Returns how many.
    """
    flagged = 0
    for policy in ReviewPolicy.objects.filter(reviews__status=RoundStatusChoices.OPEN).distinct():
        # Items of another type were added before the policy's object type was changed.
        items = _about(ReviewItem.objects.filter(
            review__policy=policy, review__status=RoundStatusChoices.OPEN, object_type=policy.object_type,
        ), objects)
        covered = covered_objects(policy)
        model = policy.object_type.model_class()
        # A broken filter says nothing about what is in scope.
        if model is None or covered is None or policy_problem(policy):
            continue
        object_ids = set(items.values_list('object_id', flat=True))
        existing = set(model.objects.filter(pk__in=object_ids).values_list('pk', flat=True))
        in_scope = set(covered.filter(pk__in=object_ids).values_list('pk', flat=True))
        for item in items.exclude(scope_state__in=ScopeChoices.GONE).select_related('review'):
            if item.object_id not in existing:
                state = ScopeChoices.DELETED if item.decision == DecisionChoices.PENDING else ScopeChoices.OUT_OF_SCOPE
            elif item.object_id not in in_scope:
                state = ScopeChoices.OUT_OF_SCOPE
                # The source says it is gone, so there is nothing left to decide.
                if item.decision == DecisionChoices.PENDING and _removed(item.object):
                    state = ScopeChoices.REMOVED
            else:
                continue
            if item.scope_state != state:
                mark_scope(item, state)
                flagged += 1
    return flagged


def _follow_up_done(item):
    """Why a Remove follow-up is done, or '' if it is not."""
    obj = item.object
    if obj is None:
        return _('The object was deleted.')
    status = getattr(obj, 'status', None)
    if status and status in (item.review.policy.retired_statuses or ()):
        return _('The status changed to {status}.').format(status=status)
    return _removed(obj)


def close_done_follow_ups(objects=None):
    """
    Close Remove follow-ups whose removal has happened. Returns how many.
    `objects` (a queryset) limits this to follow-ups about those objects.
    """
    closed = 0
    items = _about(ReviewItem.objects.filter(
        follow_up=FollowUpChoices.OPEN, decision=DecisionChoices.REMOVE,
    ), objects).select_related('review', 'review__policy')
    for item in items:
        if note := _follow_up_done(item):
            close_follow_up(item, note, actor='system')
            closed += 1
    return closed


def run_daily(today=None):
    """Everything the daily job does. Returns a summary for the job log."""
    today = today or timezone.localdate()
    SentNotice.objects.filter(sent_at__lt=timezone.now() - KEEP_SENT).delete()
    opened = open_due_reviews(today=today)
    for review in opened:
        notices.review_opened(review)
    flagged = check_scope()
    closed = close_done_follow_ups()
    sent = (
        notices.policy_notices(today) + notices.review_notices(today)
        + notices.object_notices(today) + notices.follow_up_notices(today)
    )
    return (
        f'Reviews opened: {len(opened)}. Objects no longer in scope: {flagged}. Follow-ups closed: {closed}. '
        f'Notifications sent: {sent}.'
    )


@system_job(interval=24 * 60)
class ReviewNoticesJob(JobRunner):
    class Meta:
        name = 'Review notifications'

    def run(self, *args, **kwargs):
        self.logger.info(run_daily())
