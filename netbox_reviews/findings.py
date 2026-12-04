"""
Findings: "this object breaks this rule". Nothing about them is stored.

A check is registered in code with a key, a label and a function that
returns the offending objects. Other plugins register theirs through
public.register_finding() from their ready(). This plugin registers one
itself: "Review overdue".

A finding is open unless an active exception covers that object and
check, or that object with no check named (a blanket exception).
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from django.contrib.contenttypes.models import ContentType
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger('netbox_reviews.findings')

#: The key of this plugin's own check.
REVIEW_OVERDUE = 'reviews.overdue'


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    #: 'app_label.model' of the objects it finds, or '' for several types.
    model: str
    #: Returns the offending objects: a queryset, or an iterable of objects
    #: or of (object, detail text) pairs.
    find: Callable
    description: str = ''


@dataclass
class Finding:
    check: Check
    object: object
    detail: str = ''
    content_type: ContentType = field(default=None)


_registry = {}


def _model_label(model):
    if model is None:
        return ''
    if isinstance(model, str):
        return model.lower()
    return model._meta.label_lower


def register(key, label, model, find, description=''):
    """Add a check. `model` is the model (class or 'app_label.model') of the
    objects it finds, or None for several types. Registering the same key
    again replaces it. Touches no database, so it is safe in ready()."""
    if not key or len(key) > 100:
        raise ValueError('A finding key must be 1 to 100 characters.')
    _registry[key] = Check(
        key=key, label=label, model=_model_label(model), find=find, description=description,
    )


def all_checks():
    return sorted(_registry.values(), key=lambda check: str(check.label).lower())


def get_check(key):
    return _registry.get(key)


def _exempt(key):
    """{content type id: {object ids}} covered by an active exception for
    this check or by a blanket one."""
    from .models import RiskException, active_exceptions_q

    covered = defaultdict(set)
    rows = RiskException.objects.filter(active_exceptions_q(), finding__in=(key, '')).values_list(
        'object_type_id', 'object_id',
    )
    for content_type_id, object_id in rows:
        covered[content_type_id].add(object_id)
    return covered


def _items(check):
    """(object, detail) pairs from a check, which must never break a page."""
    try:
        result = check.find()
        if isinstance(result, QuerySet):
            return [(obj, '') for obj in result]
        return [item if isinstance(item, tuple) else (item, '') for item in result]
    except Exception:
        logger.exception('Finding check %s failed', check.key)
        return []


def open_findings(check, user=None):
    """[Finding] of `check` without an active exception, only objects
    `user` may view (all objects if no user is given)."""
    exempt = _exempt(check.key)
    by_type = defaultdict(list)
    for obj, detail in _items(check):
        content_type = ContentType.objects.get_for_model(obj)
        if obj.pk not in exempt.get(content_type.pk, ()):
            by_type[content_type].append(Finding(check, obj, detail, content_type))
    findings = []
    for content_type, items in by_type.items():
        if user is not None:
            model = content_type.model_class()
            manager = model.objects
            visible = manager.restrict(user, 'view') if hasattr(manager.all(), 'restrict') else manager.all()
            allowed = set(visible.filter(pk__in=[item.object.pk for item in items]).values_list('pk', flat=True))
            items = [item for item in items if item.object.pk in allowed]
        findings.extend(items)
    return findings


def findings_for(obj):
    """[Finding] open on one object, from every check."""
    content_type = ContentType.objects.get_for_model(obj)
    found = []
    for check in all_checks():
        exempt = _exempt(check.key)
        if obj.pk in exempt.get(content_type.pk, ()):
            continue
        for item, detail in _items(check):
            if item.pk == obj.pk and ContentType.objects.get_for_model(item) == content_type:
                found.append(Finding(check, item, detail, content_type))
    return found


def _overdue_reviews():
    """Objects overdue for review, with the policy as detail."""
    from .choices import ReviewStatusChoices
    from .models import ReviewPolicy
    from .status import annotate

    for policy in ReviewPolicy.objects.filter(enabled=True).select_related('object_type'):
        rows = annotate(policy)
        if rows is None:
            continue
        for obj in rows.filter(review_status=ReviewStatusChoices.OVERDUE):
            yield obj, policy.name


register(
    REVIEW_OVERDUE, _('Review overdue'), None, _overdue_reviews,
    description=_('An object was not reviewed in time under a review policy.'),
)
