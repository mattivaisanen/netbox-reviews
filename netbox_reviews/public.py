"""
Public interface for other plugins and scripts (see docs/integrating.md).

Everything here is stable: it keeps its name and meaning across patch and
minor releases, and a change is announced in CHANGELOG.md. API_VERSION goes
up only when something here changes in a way that breaks callers. All
other modules of this plugin are internal and may change in any release.

Import only from this module, and guard the import, so your plugin still
works without netbox-reviews installed:

    try:
        from netbox_reviews import public as reviews
    except ImportError:
        reviews = None

This module can be imported before Django's apps are loaded; functions
that need the database import what they need when called.
"""
from dataclasses import dataclass
from datetime import date, datetime

__all__ = (
    'API_VERSION',
    'ReviewStatus',
    'STATUS_DUE_SOON',
    'STATUS_NEVER',
    'STATUS_OK',
    'STATUS_OVERDUE',
    'open_review_for',
    'review_status',
)

#: 2: findings and exceptions were removed (register_finding,
#: active_exception_for, exception_add_url, EXCEPTION_*).
#: 3: reviews have rounds. ReviewStatus.open_review_id and
#: open_review_for() were added; nothing was removed.
API_VERSION = 3

#: ReviewStatus.status values. Equal to choices.ReviewStatusChoices
#: (checked by tests/test_public.py).
STATUS_OK = 'ok'
STATUS_DUE_SOON = 'due_soon'
STATUS_OVERDUE = 'overdue'
STATUS_NEVER = 'never'


@dataclass(frozen=True)
class ReviewStatus:
    """Where one object stands under one review policy."""
    policy_id: int
    policy_name: str
    #: When it was last reviewed under this policy, or None.
    last_reviewed: datetime | None
    #: Username of the last reviewer, or ''.
    reviewed_by: str
    #: When the next review is due.
    due: date
    #: One of the STATUS_* values.
    status: str
    #: The open review the object is in under this policy, or None.
    open_review_id: int | None = None

    @property
    def overdue(self):
        return self.status == STATUS_OVERDUE


def review_status(obj, user=None):
    """[ReviewStatus] for every enabled review policy that covers `obj`
    (empty if none does). Give `user` when showing the result to someone:
    policies and open reviews they may not view are then left out."""
    from .status import states_for

    if obj is None or obj.pk is None:
        return []
    return [
        ReviewStatus(
            policy_id=state.policy.pk,
            policy_name=state.policy.name,
            last_reviewed=state.last_reviewed,
            reviewed_by=state.reviewed_by.username if state.reviewed_by else '',
            due=state.due,
            status=state.status,
            open_review_id=state.open_item.review_id if state.open_item else None,
        )
        for state in states_for(obj, user)
    ]


def open_review_for(obj, user=None):
    """(review name, URL) of each open review `obj` is in, under any policy.
    With `user`, only those the user may view."""
    from django.contrib.contenttypes.models import ContentType

    from .choices import RoundStatusChoices
    from .models import ReviewItem

    if obj is None or obj.pk is None:
        return []
    items = ReviewItem.objects.filter(
        object_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
        review__status=RoundStatusChoices.OPEN,
    ).select_related('review')
    if user is not None:
        items = items.restrict(user, 'view')
    return [(item.review.name, item.get_absolute_url()) for item in items]

