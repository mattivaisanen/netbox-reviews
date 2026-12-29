"""
Deciding on objects and closing reviews. Views, the REST API and the
daily job all go through these functions, so the rules are the same
everywhere:

- decide(): one object's checklist answers and decision. A decision can be
  changed until the decisions are submitted; every change is an audit event.
- complete_review(): submit the decisions. The review is completed at once,
  or when its last follow-up is closed.
- add_proof(), remove_proof(): documents and screenshots of an open review.
- cancel_review(): close a review without a result.
- reopen_review(): continue a canceled review.
- record_review(): "Mark Reviewed" under a one-object-per-review policy,
  a review opened, decided and submitted in one step.
- close_follow_up(): what a Remove or Issue found decision left to do. The
  last one completes the review.

Who may decide, cancel and reopen is checked here too (status.can_decide and
status.can_manage).
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from utilities.serialization import serialize_object

from .access import check_saved
from .choices import (
    CheckResultChoices,
    DecisionChoices,
    EventActionChoices,
    FollowUpChoices,
    RoundStatusChoices,
    ScopeChoices,
)
from .models import DirectoryGroup, Review, ReviewEvent, ReviewItem
from .proof import saved_files, store
from .redact import without_secrets
from .settings import get_setting
from .status import can_decide, can_manage, is_self_review

logger = logging.getLogger('netbox_reviews.recording')

#: Journal entry kind for each decision.
JOURNAL_KIND = {
    DecisionChoices.APPROVE: 'success',
    DecisionChoices.CORRECTED: 'info',
    DecisionChoices.ISSUE: 'warning',
    DecisionChoices.REMOVE: 'danger',
}


def _object_data(obj):
    """The object's data as kept with a decision, secrets left out."""
    try:
        data = obj.serialize_object() if hasattr(obj, 'serialize_object') else serialize_object(obj)
        return without_secrets(data)
    except Exception:
        logger.exception('Could not save the data of %r with its review', obj)
        return None


def _journal(item, obj, user):
    """A journal entry on the object, if it keeps a journal."""
    if not get_setting('journal') or not hasattr(obj, 'journal_entries'):
        return
    from extras.models import JournalEntry

    text = _('Reviewed in "{review}": {decision}.').format(
        review=item.review.name, decision=item.get_decision_display(),
    )
    if item.checks:
        labels = dict(CheckResultChoices)
        text += '\n\n' + '\n'.join(f"- {labels[check['result']]}: {check['check']}" for check in item.checks)
    if item.comment:
        text += '\n\n' + item.comment
    JournalEntry.objects.create(
        assigned_object=obj, created_by=user, kind=JOURNAL_KIND.get(item.decision, 'info'), comments=text,
    )


def _checks(checklist, answers):
    """Pair the checklist items with the reviewer's answers, given in the same order."""
    answers = list(answers or ())
    valid = {value for value, _label in CheckResultChoices}
    if len(answers) != len(checklist) or not set(answers) <= valid:
        raise ValidationError({'checks': _('Answer all checklist items: {choices}.').format(
            choices=', '.join(sorted(valid)),
        )})
    return [{'check': point, 'result': answer} for point, answer in zip(checklist, answers)]


def _name(user):
    return user.get_username() if user and user.is_authenticated else 'system'


def _event(review, action, user=None, item=None, detail='', actor=None):
    return ReviewEvent.objects.create(
        review=review, item=item, action=action, actor_name=actor or _name(user), detail=detail[:2000],
    )


def decide(item, user, decision, comment='', checks=(), seen=None):
    """
    Record the decision on one object of an open review. `checks` holds one
    answer (CheckResultChoices) per checklist item of the review, in order.
    `seen` is the item's version when the reviewer loaded the page: if
    someone else decided in the meantime, the save is refused.
    """
    review = item.review
    if not review.is_open:
        raise ValidationError(_('This review is closed.'))
    if not can_decide(user, review, item):
        raise PermissionDenied(_('You are not a reviewer of this review.'))
    if decision not in DecisionChoices.DECIDED:
        raise ValidationError({'decision': _('Select a decision.')})
    obj = item.object
    if review.policy.block_self_review and obj is not None and is_self_review(user, obj):
        raise ValidationError(_('You cannot review your own access ({name}).').format(name=item.object_repr))

    with transaction.atomic():
        item = ReviewItem.objects.select_for_update().get(pk=item.pk)
        if seen is not None and seen != item.version and item.decided_by_id != user.pk:
            raise ValidationError(_('{name} already decided this object. The saved decision is shown.').format(
                name=item.decided_by_name or _('another user'),
            ))
        changed = item.decision != DecisionChoices.PENDING
        previous = item.get_decision_display()
        item.snapshot()
        item.decision = decision
        item.comment = (comment or '').strip()
        item.checks = _checks(review.checklist, checks)
        item.decided_by = user
        item.decided_by_name = _name(user)
        item.decided_at = timezone.now()
        if obj is not None:
            item.object_data = _object_data(obj)
        item.follow_up = FollowUpChoices.OPEN if decision in DecisionChoices.FOLLOW_UP else FollowUpChoices.NONE
        if changed:
            item.change_count += 1
        item.full_clean()
        item.save()
        check_saved(user, 'change', item)
        detail = f'{item.object_repr}: {item.get_decision_display()}'
        if changed:
            detail = f'{item.object_repr}: {previous} → {item.get_decision_display()}'
        if item.comment:
            detail += f' ({item.comment})'
        _event(review, EventActionChoices.CHANGED if changed else EventActionChoices.DECIDED, user, item, detail)
        if obj is not None:
            _journal(item, obj, user)
    return item


def _submit(review, name, when, detail=''):
    """
    Make the decisions of `review` final and save it. The review is completed
    now if no follow-up is open. Otherwise it waits for close_follow_up().
    """
    review.submitted_at = when
    review.submitted_by = name
    if review.items.filter(follow_up=FollowUpChoices.OPEN).exists():
        review.status = RoundStatusChoices.FOLLOW_UP
        action = EventActionChoices.SUBMITTED
    else:
        review.status = RoundStatusChoices.COMPLETED
        review.completed_at = when
        review.completed_by = name
        action = EventActionChoices.COMPLETED
    review.save()
    _event(review, action, detail=detail, actor=name)


def _complete_if_done(review, name):
    """Complete a review that waited for its follow-ups, if none is open anymore. True if it did."""
    if review.status != RoundStatusChoices.FOLLOW_UP or review.items.filter(follow_up=FollowUpChoices.OPEN).exists():
        return False
    review.snapshot()
    review.status = RoundStatusChoices.COMPLETED
    review.completed_at = timezone.now()
    review.completed_by = name
    review.save()
    _event(review, EventActionChoices.COMPLETED, detail=_('All follow-ups are closed.'), actor=name)
    return True


def _lock_open(review):
    """Lock the review until the transaction ends. An error if it is no longer open."""
    if not Review.objects.select_for_update().get(pk=review.pk).is_open:
        raise ValidationError(_('This review is already closed.'))


def _store_proof(review, uploads, name, files):
    """Save the files as proof of the review, with a line in the audit trail for each."""
    added = [store(review, upload, name, files) for upload in uploads]
    for proof in added:
        _event(review, EventActionChoices.PROOF_ADDED, detail=proof.name, actor=name)
    return added


def _check_proof(review):
    """An error if the review requires proof and has none."""
    if review.lacks_proof:
        raise ValidationError({'proof': _('This review requires proof. Add a document or screenshot.')})


def _check_can_change_proof(review, user):
    if not review.is_open:
        raise ValidationError(_('This review is closed.'))
    if not can_decide(user, review):
        raise PermissionDenied(_('You are not a reviewer of this review.'))


def add_proof(review, user, uploads):
    """Add uploaded files to an open review. Returns the ReviewProof rows."""
    _check_can_change_proof(review, user)
    with saved_files() as files, transaction.atomic():
        _lock_open(review)
        return _store_proof(review, uploads, _name(user), files)


def remove_proof(proof, user):
    """Remove a file from an open review. The audit trail keeps its name."""
    _check_can_change_proof(proof.review, user)
    with transaction.atomic():
        _lock_open(proof.review)
        proof.delete()
        _event(proof.review, EventActionChoices.PROOF_REMOVED, user, detail=proof.name)


def complete_review(review, user, comment='', proof=()):
    """
    Submit a review once every object has a decision. Decisions are then
    final. The status becomes Completed, or Follow-ups open while there are any.
    `proof` holds uploaded files to add first.
    """
    if not review.is_open:
        raise ValidationError(_('This review is already closed.'))
    if not can_decide(user, review):
        raise PermissionDenied(_('You are not a reviewer of this review.'))
    pending = review.pending_items().count()
    if pending:
        raise ValidationError(_('Objects that still need a decision: {count}.').format(count=pending))
    with saved_files() as files, transaction.atomic():
        # Follow-ups are closed under the same lock, so the last one is never missed.
        _lock_open(review)
        _store_proof(review, proof, _name(user), files)
        _check_proof(review)
        review.snapshot()
        review.closing_comment = (comment or '').strip()
        counts = review.counts()
        _submit(review, _name(user), timezone.now(), detail=', '.join(
            f'{label}: {counts[value]}' for value, label in DecisionChoices if counts[value]
        ))
        if isinstance(review.bundle, DirectoryGroup):
            DirectoryGroup.objects.filter(pk=review.bundle.pk).update(first_review_at=None)
    if review.status == RoundStatusChoices.COMPLETED:
        from .notices import review_completed
        review_completed(review)
    return review


def cancel_review(review, user, reason):
    """Cancel an open review (e.g. opened by mistake). It is kept, marked Canceled."""
    if not review.is_open:
        raise ValidationError(_('This review is already closed.'))
    if not can_manage(user, review):
        raise PermissionDenied(_('You do not have permission to cancel this review.'))
    if not (reason or '').strip():
        raise ValidationError({'reason': _('Enter the reason for canceling the review.')})
    review.snapshot()
    review.status = RoundStatusChoices.CANCELLED
    review.closing_comment = reason.strip()
    review.completed_by = _name(user)
    review.save()
    _event(review, EventActionChoices.CANCELLED, user, detail=reason.strip())
    return review


def reopen_problem(review):
    """Why a review cannot be reopened, or None."""
    if review.status != RoundStatusChoices.CANCELLED:
        return _('Only a canceled review can be reopened.')
    # The next review may have opened since. Two would ask for the same decisions twice.
    if Review.objects.filter(
        policy=review.policy_id, bundle_key=review.bundle_key, status=RoundStatusChoices.OPEN,
    ).exists():
        return _('This review cannot be reopened because a newer review of the same objects is open.')
    return None


def reopen_review(review, user, reason):
    """
    Open a canceled review again. Its decisions, reviewers and due date stay
    as they were, and the audit trail keeps the reason for the cancellation.
    """
    if not can_manage(user, review):
        raise PermissionDenied(_('You do not have permission to reopen this review.'))
    if not (reason or '').strip():
        raise ValidationError({'reason': _('Enter the reason for reopening the review.')})
    try:
        with transaction.atomic():
            # Locked, so that two users cannot reopen it at once.
            review = Review.objects.select_for_update().get(pk=review.pk)
            if problem := reopen_problem(review):
                raise ValidationError(problem)
            review.snapshot()
            review.status = RoundStatusChoices.OPEN
            review.closing_comment = ''
            review.completed_by = ''
            # Only set on canceled reviews that were imported.
            review.completed_at = None
            review.save()
            check_saved(user, 'change', review)
            _event(review, EventActionChoices.REOPENED, user, detail=reason.strip())
    except IntegrityError:
        # The schedule opened the next review after the check above.
        raise ValidationError(_('These objects already have an open review.'))
    return review


def close_follow_up(item, note, user=None, actor=None):
    """
    Close an open follow-up: by hand (user and note) or by the daily job
    (actor and note). Closing the last one completes a submitted review.
    """
    if item.follow_up != FollowUpChoices.OPEN:
        raise ValidationError(_('This object has no open follow-up.'))
    if not (note or '').strip():
        raise ValidationError({'note': _('Describe the action that was taken.')})
    with transaction.atomic():
        # Two follow-ups closed at the same time wait for each other here, so one of them is the last.
        item.review = review = Review.objects.select_for_update().get(pk=item.review_id)
        item.snapshot()
        item.follow_up = FollowUpChoices.DONE
        item.follow_up_note = note.strip()[:500]
        item.follow_up_at = timezone.now()
        item.follow_up_by = actor or _name(user)
        item.save()
        _event(review, EventActionChoices.FOLLOW_UP_CLOSED, user, item, f'{item.object_repr}: {item.follow_up_note}',
               actor=actor)
        completed = _complete_if_done(review, item.follow_up_by)
    # Objects marked reviewed one at a time send no notice when completed.
    if completed and not review.bundle_key.startswith('object:'):
        from .notices import review_completed
        review_completed(review)
    return item


def mark_scope(item, state):
    """Flag an object of an open review as no longer in scope, or deleted before its decision."""
    if item.scope_state == state:
        return
    item.snapshot()
    item.scope_state = state
    item.scope_changed_at = timezone.now()
    item.save()
    label = dict(ScopeChoices)[state]
    _event(item.review, EventActionChoices.SCOPE, item=item, actor='system', detail=f'{item.object_repr}: {label}')


def record_review(policy, obj, user, decision, comment='', checks=(), proof=()):
    """
    "Mark Reviewed" under a one-object-per-review policy: open a review of
    `obj`, decide and submit it, all at once. Who may review is checked
    by the caller (status.can_review). `proof` holds uploaded files, or the
    proof of another object marked reviewed at the same time.
    """
    from .bundles import facts_for, key_for

    with saved_files() as files, transaction.atomic():
        review = Review.objects.create(
            policy=policy,
            name=f'{policy.name}: {obj}'[:200],
            bundle_key=key_for(policy, obj),
            bundle_type=ContentType.objects.get_for_model(obj),
            bundle_id=obj.pk,
            bundle_repr=str(obj)[:200],
            due_date=timezone.localdate(),
            opened_by=_name(user),
            checklist=list(policy.checklist),
            instructions=policy.instructions,
            require_proof=policy.require_proof,
            reviewer_group=policy.reviewer_group,
        )
        item = ReviewItem.objects.create(
            review=review, policy=policy, object_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
            object_repr=str(obj)[:200], facts=facts_for(policy, obj),
        )
        _event(review, EventActionChoices.OPENED, user, detail=_('The object was marked as reviewed.'))
        # The reviewer was checked by the caller against the policy and the object.
        item.snapshot()
        review.snapshot()
        item.decision = decision
        item.comment = (comment or '').strip()
        item.checks = _checks(review.checklist, checks)
        item.decided_by = user if user and user.is_authenticated else None
        item.decided_by_name = _name(user)
        item.decided_at = timezone.now()
        item.object_data = _object_data(obj)
        item.follow_up = FollowUpChoices.OPEN if decision in DecisionChoices.FOLLOW_UP else FollowUpChoices.NONE
        item.full_clean()
        item.save()
        if item.decided_by is not None:
            check_saved(user, 'change', item)
        _event(review, EventActionChoices.DECIDED, user, item, f'{item.object_repr}: {item.get_decision_display()}')
        _store_proof(review, proof, item.decided_by_name, files)
        _check_proof(review)
        _submit(review, item.decided_by_name, item.decided_at)
        _journal(item, obj, item.decided_by)
    return item
