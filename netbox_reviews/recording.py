"""
Recording a review: the Review row, a snapshot of the object's data, and a
journal entry on the object (so the evidence stays in NetBox even if this
plugin is removed).
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from netbox.plugins.utils import get_plugin_config
from utilities.serialization import serialize_object

from .choices import CheckResultChoices, ResultChoices
from .models import Review

logger = logging.getLogger('netbox_reviews.recording')

#: Journal entry kind for each result.
JOURNAL_KIND = {
    ResultChoices.CONFIRMED: 'success',
    ResultChoices.CORRECTED: 'info',
    ResultChoices.ISSUES: 'warning',
}


def _snapshot(obj):
    try:
        if hasattr(obj, 'serialize_object'):
            return obj.serialize_object()
        return serialize_object(obj)
    except Exception:
        logger.exception('Could not save the data of %r with its review', obj)
        return None


def _journal(review, obj, user):
    """A journal entry on the object, if it keeps a journal."""
    if not get_plugin_config('netbox_reviews', 'journal') or not hasattr(obj, 'journal_entries'):
        return
    from extras.models import JournalEntry

    text = _('Reviewed under "{policy}": {result}.').format(
        policy=review.policy.name, result=review.get_result_display(),
    )
    if review.checks:
        labels = dict(CheckResultChoices)
        text += '\n\n' + '\n'.join(f"- {labels[check['result']]}: {check['check']}" for check in review.checks)
    if review.comment:
        text += '\n\n' + review.comment
    JournalEntry.objects.create(
        assigned_object=obj, created_by=user, kind=JOURNAL_KIND.get(review.result, 'info'), comments=text,
    )


def _checks(policy, answers):
    """Pair the policy's checklist items with the reviewer's answers, given
    in the same order."""
    answers = list(answers or ())
    valid = {value for value, _label in CheckResultChoices}
    if len(answers) != len(policy.checklist) or not set(answers) <= valid:
        raise ValidationError({'checks': _('Answer every checklist item of the policy: {choices}.').format(
            choices=', '.join(sorted(valid)),
        )})
    return [{'check': point, 'result': answer} for point, answer in zip(policy.checklist, answers)]


def record_review(policy, obj, user, result, comment='', checks=()):
    """Save a review of `obj` under `policy`. `checks` holds one answer
    (CheckResultChoices) per checklist item of the policy, in order. Who may
    review is checked by the caller (status.can_review)."""
    with transaction.atomic():
        review = Review(
            policy=policy,
            object_type=ContentType.objects.get_for_model(obj),
            object_id=obj.pk,
            object_repr=str(obj)[:200],
            result=result,
            comment=comment.strip(),
            reviewed_by=user if user and user.is_authenticated else None,
            reviewer_name=(user.get_username() if user and user.is_authenticated else ''),
            snapshot=_snapshot(obj),
            checks=_checks(policy, checks),
        )
        review.full_clean()
        review.save()
        _journal(review, obj, review.reviewed_by)
    return review
