"""
Review policies, reviews and their objects.

- A ReviewPolicy says what is reviewed (object type and NetBox filter), how
  often, by whom, with which checklist, and how objects are bundled into
  reviews (`bundle_by`).
- A Review is one round: a fixed set of objects, opened, decided object by
  object, submitted, and completed once its follow-ups are closed. Its
  objects are ReviewItems.
- ReviewProof is a document or screenshot added to a review as proof.
- ReviewEvent is the review's audit trail: who did what, when.

Nothing that can be computed is stored: due dates and statuses of objects
are worked out in status.py. Reviews, their objects and events are not
NetBoxModels, so approval plugins do not hold them back. Names are copied
as text beside user links, so a record keeps its names after the user is
deleted. Foreign keys to NetBox's own tables use db_constraint=False, so
leftover tables never block deleting a user or group.
"""
from datetime import timedelta
from pathlib import PurePath
from uuid import uuid4

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from netbox.models import ChangeLoggedModel, NetBoxModel
from netbox.models.features import NotificationsMixin

from ..choices import (
    CheckResultChoices,
    DecisionChoices,
    EventActionChoices,
    FollowUpChoices,
    RoundStatusChoices,
    ScopeChoices,
)
from ..filters import filter_error

#: bundle_by values that are not a field name.
BUNDLE_ALL = ''
BUNDLE_OBJECT = 'object'

#: Days before the due date on which reviewers are reminded, by default.
DEFAULT_REMINDER_DAYS = [14, 7, 3, 2, 1]


def default_reminder_days():
    return list(DEFAULT_REMINDER_DAYS)


def _is_text_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


class ReviewPolicy(NetBoxModel):
    """Which objects must be reviewed, how often, by whom, and how they are bundled into reviews."""
    name = models.CharField(verbose_name=_('name'), max_length=100, unique=True)
    description = models.CharField(verbose_name=_('description'), max_length=200, blank=True)
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('object type'), on_delete=models.PROTECT,
        db_constraint=False, related_name='+',
    )
    filter = models.CharField(
        verbose_name=_('filter'), max_length=1000, blank=True,
        help_text=_('The filter of an object list in NetBox, as shown in its address, for example '
                    '<code>status=active&amp;role=firewall</code>. Leave blank to review all objects of the '
                    'type.'),
    )
    bundle_by = models.CharField(
        verbose_name=_('one review per'), max_length=100, blank=True, default=BUNDLE_OBJECT,
        help_text=_('How objects are grouped into reviews: all objects in one review, one review for each '
                    'value of a field (for example, owner or site), or one review for each object.'),
    )
    interval_days = models.PositiveIntegerField(
        verbose_name=_('interval (days)'), help_text=_('The number of days between reviews.'),
    )
    review_days = models.PositiveIntegerField(
        verbose_name=_('time to review (days)'), default=30,
        help_text=_('The number of days that reviewers have to complete a review after it opens.'),
    )
    due_soon_days = models.PositiveIntegerField(
        verbose_name=_('due soon (days)'), default=14,
        help_text=_('The status of an object changes to "Due soon" this number of days before the due date.'),
    )
    reminder_days = models.JSONField(
        verbose_name=_('reminders (days before due)'), default=default_reminder_days, blank=True,
        help_text=_('The reviewers receive a reminder on each of these days before the due date, for example '
                    '14, 7, 3, 2, 1.'),
    )
    first_review_due = models.DateField(
        verbose_name=_('first review due'),
        help_text=_('The due date for objects that have never been reviewed with this policy.'),
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
        help_text=_('Members of this group can review. The owner of the object or of the review can always '
                    'review. If there is no group and no owner, all users with permission to review can do '
                    'it.'),
    )
    escalation_group = models.ForeignKey(
        to='users.Group', verbose_name=_('escalation group'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
        help_text=_('This group is notified about overdue reviews, completed reviews and follow-ups that are '
                    'still open.'),
    )
    allow_bulk_approve = models.BooleanField(
        verbose_name=_('allow approving several objects at once'), default=False,
        help_text=_('Reviewers can approve all selected objects at the same time, if no checklist item failed.'),
    )
    block_self_review = models.BooleanField(
        verbose_name=_('do not allow users to review their own access'), default=False,
        help_text=_('A user cannot decide on an account if the account name is the same as their NetBox '
                    'username.'),
    )
    follow_up_days = models.PositiveIntegerField(
        verbose_name=_('follow-up reminder (days)'), default=30,
        help_text=_('The number of days after the decisions are submitted. If a follow-up is still open then, '
                    'it is reported.'),
    )
    retired_statuses = models.JSONField(
        verbose_name=_('retired statuses'), default=list, blank=True,
        help_text=_('When an object has one of these statuses, its follow-up for the decision Remove is '
                    'closed. For example, decommissioning, offline.'),
    )
    columns = models.JSONField(
        verbose_name=_('columns'), default=list, blank=True,
        help_text=_('The object fields that are shown to reviewers and in reports, for example status, site, '
                    'owner. Leave blank to use the default fields of the object type.'),
    )
    instructions = models.TextField(
        verbose_name=_('instructions'), blank=True,
        help_text=_('Instructions for the reviewers. They are shown during the review. Markdown is supported.'),
    )
    # The checklist items as plain texts, in order. A review keeps its own
    # copy (Review.checklist), so editing the list never changes old reviews.
    checklist = models.JSONField(
        verbose_name=_('checklist'), default=list, blank=True,
        help_text=_('The reviewer must answer these items for each object.'),
    )
    require_proof = models.BooleanField(
        verbose_name=_('require proof'), default=False,
        help_text=_('A review cannot be completed until a document or screenshot is added as proof.'),
    )
    control_reference = models.CharField(
        verbose_name=_('control reference'), max_length=200, blank=True,
        help_text=_('The control or requirement that this policy covers, as named by your auditor. It is '
                    'shown in reports.'),
    )
    enabled = models.BooleanField(
        verbose_name=_('enabled'), default=True,
        help_text=_('If the policy is disabled, no objects become due and no reviews open. Existing reviews '
                    'are kept.'),
    )

    class Meta:
        ordering = ('name',)
        verbose_name = _('review policy')
        verbose_name_plural = _('review policies')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:reviewpolicy', args=[self.pk])

    def clean(self):
        super().clean()
        model = None
        if self.object_type_id:
            model = self.object_type.model_class()
            if model is None:
                raise ValidationError({'object_type': _('This object type is not installed.')})
            if self.filter.strip() and (error := filter_error(model, self.filter)):
                raise ValidationError({'filter': error})
        if model is not None and self.bundle_by not in (BUNDLE_ALL, BUNDLE_OBJECT):
            from ..bundles import bundle_fields
            if self.bundle_by not in dict(bundle_fields(model)):
                raise ValidationError({'bundle_by': _('Objects of this type cannot be grouped by this field.')})
        # The REST API accepts any JSON in these, so check their shape.
        if not isinstance(self.checklist, list) or not all(
            isinstance(item, str) and item.strip() for item in self.checklist
        ):
            raise ValidationError({'checklist': _('Enter a list of texts that are not empty.')})
        if not isinstance(self.reminder_days, list) or not all(
            isinstance(day, int) and day >= 0 for day in self.reminder_days
        ):
            raise ValidationError({'reminder_days': _('Enter a list of whole numbers of days.')})
        for name in ('columns', 'retired_statuses'):
            value = getattr(self, name)
            if value and not _is_text_list(value):
                raise ValidationError({name: _('Enter a list of names.')})

    @property
    def interval(self):
        return timedelta(days=self.interval_days)

    @property
    def per_object(self):
        """True for today's one-object-at-a-time reviews (no bundling)."""
        return self.bundle_by == BUNDLE_OBJECT

    def get_bundle_by_display(self):
        if self.bundle_by == BUNDLE_OBJECT:
            return _('Object')
        if self.bundle_by == BUNDLE_ALL:
            return _('Policy (all objects together)')
        model = self.object_type.model_class()
        if model is not None:
            from ..bundles import bundle_fields
            return dict(bundle_fields(model)).get(self.bundle_by, self.bundle_by)
        return self.bundle_by


class Review(NotificationsMixin, ChangeLoggedModel):
    """
    One round of reviewing: the objects a policy covered when it opened (in
    one bundle), each decided on its own. Submitted decisions cannot change;
    only superusers may delete one.
    """
    policy = models.ForeignKey(
        to=ReviewPolicy, verbose_name=_('policy'), on_delete=models.PROTECT, related_name='reviews',
    )
    name = models.CharField(verbose_name=_('name'), max_length=200)
    # The bundle: '' when the policy reviews everything together, otherwise
    # "<content type id>:<object id>" of the value objects were bundled by
    # (or "<field>:none" for objects with the field empty).
    bundle_key = models.CharField(verbose_name=_('group key'), max_length=100, blank=True)
    bundle_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('grouping type'), on_delete=models.SET_NULL, null=True,
        blank=True, db_constraint=False, related_name='+',
    )
    bundle_id = models.PositiveBigIntegerField(verbose_name=_('group object ID'), null=True, blank=True)
    bundle = GenericForeignKey('bundle_type', 'bundle_id')
    bundle_repr = models.CharField(verbose_name=_('grouped by'), max_length=200, blank=True)
    status = models.CharField(
        verbose_name=_('status'), max_length=20, choices=RoundStatusChoices, default=RoundStatusChoices.OPEN,
    )
    due_date = models.DateField(verbose_name=_('due date'))
    # When the objects' data shown to reviewers was read.
    data_as_of = models.DateTimeField(verbose_name=_('data as of'), default=timezone.now)
    opened_by = models.CharField(verbose_name=_('opened by'), max_length=150, blank=True)
    # When the reviewers finished deciding. Due dates and "on time" count from
    # here, because a follow-up can take long after the objects were reviewed.
    submitted_at = models.DateTimeField(verbose_name=_('decisions submitted'), null=True, blank=True)
    submitted_by = models.CharField(verbose_name=_('decisions submitted by'), max_length=150, blank=True)
    # Same as submitted, or when the last follow-up was closed.
    completed_at = models.DateTimeField(verbose_name=_('completed'), null=True, blank=True)
    completed_by = models.CharField(verbose_name=_('completed by'), max_length=150, blank=True)
    closing_comment = models.TextField(verbose_name=_('closing comment'), blank=True)
    # Copies made when the review opened, so later policy edits never
    # change what was reviewed.
    checklist = models.JSONField(verbose_name=_('checklist'), default=list, blank=True)
    instructions = models.TextField(verbose_name=_('instructions'), blank=True)
    require_proof = models.BooleanField(
        verbose_name=_('require proof'), default=False,
        help_text=_('The review cannot be completed until a document or screenshot is added as proof.'),
    )
    reviewer = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('reviewer'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
    )
    owner = models.ForeignKey(
        to='users.Owner', verbose_name=_('owner'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
        help_text=_('The NetBox owner of the objects in this review. The users and groups of the owner can '
                    'review.'),
    )
    # Where the review came from when it was copied from another plugin,
    # e.g. "netbox_group_review.reviewcampaign:42".
    imported_from = models.CharField(verbose_name=_('imported from'), max_length=100, blank=True)

    class Meta:
        ordering = ('-created', '-pk')
        verbose_name = _('review')
        verbose_name_plural = _('reviews')
        constraints = (
            # At most one open review per policy and bundle.
            models.UniqueConstraint(
                fields=('policy', 'bundle_key'), condition=Q(status='open'), name='netbox_reviews_one_open_review',
            ),
        )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:review', args=[self.pk])

    def get_status_color(self):
        return RoundStatusChoices.colors.get(self.status)

    @property
    def is_open(self):
        return self.status == RoundStatusChoices.OPEN

    @property
    def is_overdue(self):
        return self.is_open and self.due_date < timezone.localdate()

    @property
    def completed_on_time(self):
        """True or False once the decisions are submitted, None while open or cancelled."""
        if self.submitted_at is None:
            return None
        return timezone.localdate(self.submitted_at) <= self.due_date

    @property
    def days_late(self):
        if self.submitted_at is None:
            return None
        return max((timezone.localdate(self.submitted_at) - self.due_date).days, 0)

    def counts(self):
        """Objects per decision, plus 'total', 'done' and 'follow_up_open'."""
        result = dict.fromkeys(DecisionChoices.values(), 0)
        for row in self.items.values('decision').annotate(n=models.Count('pk')):
            result[row['decision']] = row['n']
        result['total'] = sum(result.values())
        # Objects deleted or removed before a decision need none.
        result['deleted'] = self.items.filter(
            decision=DecisionChoices.PENDING, scope_state__in=ScopeChoices.GONE,
        ).count()
        result['pending'] -= result['deleted']
        result['done'] = result['total'] - result['pending']
        result['follow_up_open'] = self.items.filter(follow_up=FollowUpChoices.OPEN).count()
        result['percent'] = round(100 * result['done'] / result['total']) if result['total'] else 100
        return result

    def pending_items(self):
        """Objects still waiting for a decision, in review order."""
        return self.items.filter(decision=DecisionChoices.PENDING).exclude(scope_state__in=ScopeChoices.GONE)

    @property
    def lacks_proof(self):
        """True if proof is required and none was added yet."""
        return self.require_proof and not self.proof.exists()

    def get_checks(self):
        return list(self.checklist or ())


class ReviewItem(ChangeLoggedModel):
    """
    One object in one review: a copy of what the reviewer saw, the checklist
    answers and the decision. The plugin offers no way to edit a decision
    once the decisions of its review are submitted.
    """
    review = models.ForeignKey(
        to=Review, verbose_name=_('review'), on_delete=models.CASCADE, related_name='items',
    )
    # Kept beside review.policy so status queries need no join.
    policy = models.ForeignKey(
        to=ReviewPolicy, verbose_name=_('policy'), on_delete=models.PROTECT, related_name='items',
    )
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('object type'), on_delete=models.CASCADE,
        db_constraint=False, related_name='+',
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_('object ID'))
    object = GenericForeignKey('object_type', 'object_id')
    # The object's name when the review opened, so the record still reads
    # well after the object is deleted.
    object_repr = models.CharField(verbose_name=_('object'), max_length=200)
    # The policy's columns as they read when the review opened:
    # [[label, value], ...].
    facts = models.JSONField(verbose_name=_('facts'), default=list, blank=True)
    scope_state = models.CharField(
        verbose_name=_('scope'), max_length=20, choices=ScopeChoices, default=ScopeChoices.IN_SCOPE,
    )
    scope_changed_at = models.DateTimeField(verbose_name=_('scope changed'), null=True, blank=True)
    decision = models.CharField(
        verbose_name=_('decision'), max_length=20, choices=DecisionChoices, default=DecisionChoices.PENDING,
    )
    comment = models.TextField(verbose_name=_('comment'), blank=True)
    decided_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('decided by'), on_delete=models.SET_NULL, null=True,
        blank=True, db_constraint=False, related_name='+',
    )
    # Kept as text too, so the record keeps the name if the user is deleted.
    decided_by_name = models.CharField(verbose_name=_('decided by'), max_length=150, blank=True)
    decided_at = models.DateTimeField(verbose_name=_('decided at'), null=True, blank=True)
    # How often the decision was changed before the decisions were submitted.
    change_count = models.PositiveIntegerField(verbose_name=_('changes'), default=0)
    # Not named snapshot: that is a NetBox method on every change-logged model.
    object_data = models.JSONField(
        verbose_name=_('object data'), null=True, blank=True,
        help_text=_("The object's data when it was decided."),
    )
    # The checklist with its answers: [{"check": "<text>", "result": "pass" | "fail" | "na"}].
    checks = models.JSONField(verbose_name=_('checklist'), default=list, blank=True)
    follow_up = models.CharField(
        verbose_name=_('follow-up'), max_length=20, choices=FollowUpChoices, default=FollowUpChoices.NONE,
    )
    follow_up_note = models.CharField(verbose_name=_('follow-up note'), max_length=500, blank=True)
    follow_up_at = models.DateTimeField(verbose_name=_('follow-up closed'), null=True, blank=True)
    follow_up_by = models.CharField(verbose_name=_('follow-up closed by'), max_length=150, blank=True)

    class Meta:
        ordering = ('review', 'object_repr', 'pk')
        verbose_name = _('review object')
        verbose_name_plural = _('review objects')
        indexes = (
            models.Index(fields=('policy', 'object_type', 'object_id', '-decided_at')),
        )

    def __str__(self):
        return self.object_repr

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:reviewitem', args=[self.pk])

    def serialize_object(self, exclude=None):
        # The object's data stays out of NetBox's change log, which has its own readers.
        return super().serialize_object(exclude=[*(exclude or ()), 'object_data'])

    def get_decision_color(self):
        return DecisionChoices.colors.get(self.decision)

    @property
    def is_gone(self):
        """Deleted or removed before the decision, so none is needed."""
        return self.scope_state in ScopeChoices.GONE

    def get_scope_state_color(self):
        return ScopeChoices.colors.get(self.scope_state)

    def get_follow_up_color(self):
        return FollowUpChoices.colors.get(self.follow_up)

    @property
    def is_pending(self):
        return self.decision == DecisionChoices.PENDING and not self.is_gone

    @property
    def version(self):
        """Changes whenever the decision is saved; forms send it back to catch two reviewers at once."""
        stamp = self.decided_at.timestamp() if self.decided_at else 0
        return f'{self.change_count}-{stamp}'

    def get_checks_display(self):
        """(item, answer, answer colour) for each checklist item."""
        labels = dict(CheckResultChoices)
        return [
            (check['check'], labels.get(check['result'], check['result']),
             CheckResultChoices.colors.get(check['result']))
            for check in self.checks
        ]

    @property
    def failed_checks(self):
        return [check['check'] for check in self.checks if check['result'] == CheckResultChoices.FAIL]

    def checks_summary(self):
        """'5 of 5 pass', or the failed items by name."""
        if not self.checks:
            return ''
        if self.failed_checks:
            return '; '.join(f'{name}: {_("Fail")}' for name in self.failed_checks)
        passed = sum(1 for check in self.checks if check['result'] == CheckResultChoices.PASS)
        na = len(self.checks) - passed
        text = _('{passed} of {total} passed').format(passed=passed, total=len(self.checks))
        if na:
            text += ', ' + _('not applicable: {count}').format(count=na)
        return text

    def clean(self):
        super().clean()
        if self.decision == DecisionChoices.PENDING:
            return
        if self.decision != DecisionChoices.APPROVE and not self.comment.strip():
            raise ValidationError({'comment': _('Describe what was corrected, what the issue is, or why the '
                                                'object should be removed.')})
        # A failed checklist item means the object was not fine as it was.
        if self.decision == DecisionChoices.APPROVE and self.failed_checks:
            raise ValidationError({'decision': _('You cannot select Approve because a checklist item failed.')})


def proof_path(proof, filename):
    """Where a file is stored: under a random name, because the address of a media file is its only protection."""
    return f'netbox-reviews/{uuid4().hex}{PurePath(filename).suffix.lower()}'


class ReviewProof(models.Model):
    """A document or screenshot added to a review as proof. It can be removed until the decisions are submitted."""
    review = models.ForeignKey(
        to=Review, verbose_name=_('review'), on_delete=models.CASCADE, related_name='proof',
    )
    # Objects marked reviewed together share one file.
    file = models.FileField(verbose_name=_('file'), upload_to=proof_path)
    name = models.CharField(verbose_name=_('name'), max_length=255)
    size = models.PositiveBigIntegerField(verbose_name=_('size'))
    # Shown in reports, so that a file can be matched to the one that was uploaded.
    sha256 = models.CharField(verbose_name=_('SHA-256'), max_length=64)
    added_by = models.CharField(verbose_name=_('added by'), max_length=150, blank=True)
    added_at = models.DateTimeField(verbose_name=_('added'), default=timezone.now)

    class Meta:
        ordering = ('added_at', 'pk')
        verbose_name = _('proof')
        verbose_name_plural = _('proof')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:review_proof', args=[self.review_id, self.pk])


@receiver(post_delete, sender=ReviewProof)
def delete_proof_file(instance, **kwargs):
    """Delete the file with its last row, also when the whole review is deleted."""
    storage, name = instance.file.storage, instance.file.name

    def delete():
        if not ReviewProof.objects.filter(file=name).exists():
            storage.delete(name)

    transaction.on_commit(delete)


class ReviewEvent(models.Model):
    """One entry of a review's audit trail. Append-only."""
    review = models.ForeignKey(
        to=Review, verbose_name=_('review'), on_delete=models.CASCADE, related_name='events',
    )
    item = models.ForeignKey(
        to=ReviewItem, verbose_name=_('object'), on_delete=models.SET_NULL, null=True, blank=True,
        related_name='events',
    )
    time = models.DateTimeField(verbose_name=_('time'), default=timezone.now)
    actor_name = models.CharField(verbose_name=_('by'), max_length=150, blank=True)
    action = models.CharField(verbose_name=_('action'), max_length=30, choices=EventActionChoices)
    detail = models.TextField(verbose_name=_('detail'), blank=True)

    class Meta:
        ordering = ('time', 'pk')
        verbose_name = _('review event')
        verbose_name_plural = _('review events')

    def __str__(self):
        return f'{self.get_action_display()} {self.time:%Y-%m-%d %H:%M}'


class SentNotice(models.Model):
    """A notice already sent, so the daily job sends each one once."""
    key = models.CharField(max_length=200, unique=True)
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _('sent notification')
