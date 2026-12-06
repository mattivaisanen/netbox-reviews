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
    'review_status',
)

#: 2: findings and exceptions were removed (register_finding,
#: active_exception_for, exception_add_url, EXCEPTION_*).
API_VERSION = 2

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

    @property
    def overdue(self):
        return self.status == STATUS_OVERDUE


def review_status(obj):
    """[ReviewStatus] for every enabled review policy that covers `obj`
    (empty if none does)."""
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
        )
        for state in states_for(obj)
    ]

