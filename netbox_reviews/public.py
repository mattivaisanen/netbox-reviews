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
    'EXCEPTION_ACTIVE',
    'EXCEPTION_CLOSED',
    'EXCEPTION_EXPIRED',
    'ReviewStatus',
    'STATUS_DUE_SOON',
    'STATUS_NEVER',
    'STATUS_OK',
    'STATUS_OVERDUE',
    'active_exception_for',
    'exception_add_url',
    'register_finding',
    'review_status',
)

API_VERSION = 1

#: ReviewStatus.status values. Equal to choices.ReviewStatusChoices
#: (checked by tests/test_public.py).
STATUS_OK = 'ok'
STATUS_DUE_SOON = 'due_soon'
STATUS_OVERDUE = 'overdue'
STATUS_NEVER = 'never'

#: Exception statuses, equal to choices.ExceptionStatusChoices.
EXCEPTION_ACTIVE = 'active'
EXCEPTION_EXPIRED = 'expired'
EXCEPTION_CLOSED = 'closed'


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


def register_finding(key, label, model, find, description=''):
    """
    Register a check, so its findings show in the Findings report and can
    be accepted as exceptions. Call it from your plugin's ready(); it does
    not touch the database.

    key: a stable text key, e.g. 'myplugin.flow_without_conduit'. Exceptions
        refer to it, so never rename it.
    label: what people see, e.g. 'Data flow without a conduit'.
    model: the model (class or 'app_label.model') of the objects it finds,
        or None for several types.
    find: a function without arguments returning the offending objects: a
        queryset, or an iterable of objects or of (object, detail text)
        pairs. Called when a report or object page needs it.
    description: one sentence on what the check means (optional).
    """
    from .findings import register

    register(key, label, model, find, description)


def active_exception_for(obj, finding_key=None):
    """
    The active exception (neither expired nor closed) on `obj`, or None.
    With `finding_key`, only one that covers that finding: one for that key
    or a blanket one (no key). The one expiring last wins.
    """
    from django.contrib.contenttypes.models import ContentType

    from .models import RiskException, active_exceptions_q

    if obj is None or obj.pk is None:
        return None
    exceptions = RiskException.objects.filter(
        active_exceptions_q(), object_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
    )
    if finding_key:
        exceptions = exceptions.filter(finding__in=(finding_key, ''))
    return exceptions.order_by('-expires', '-pk').first()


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


def exception_add_url(obj, finding_key='', return_url=''):
    """
    The address of the "Add exception" form, filled in for `obj` and
    `finding_key` (empty: all findings on the object). After saving, the
    user goes to `return_url` if given. Use it for an "Accept risk" link.
    """
    from urllib.parse import urlencode

    from django.contrib.contenttypes.models import ContentType
    from django.urls import reverse

    query = {
        'object_type': ContentType.objects.get_for_model(obj).pk,
        'object_id': obj.pk,
        'finding': finding_key or '',
    }
    if return_url:
        query['return_url'] = return_url
    return f"{reverse('plugins:netbox_reviews:riskexception_add')}?{urlencode(query)}"
