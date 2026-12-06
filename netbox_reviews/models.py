"""
The plugin's tables. Everything else (due dates, review status, findings,
exception status) is computed when it is needed, so nothing can drift.

Foreign keys to NetBox's own tables use db_constraint=False: if the plugin
is removed but its tables are left in the database, NetBox can still
delete users, groups and contacts without tripping over them.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from netbox.models import ChangeLoggedModel, NetBoxModel
from netbox.plugins.utils import get_plugin_config

from .choices import CheckResultChoices, ExceptionStatusChoices, ResultChoices
from .filters import filter_error

APP = 'netbox_reviews'


class ReviewPolicy(NetBoxModel):
    """Which objects must be reviewed, how often and by whom."""
    name = models.CharField(verbose_name=_('name'), max_length=100, unique=True)
    description = models.CharField(verbose_name=_('description'), max_length=200, blank=True)
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('object type'), on_delete=models.PROTECT,
        db_constraint=False, related_name='+',
    )
    filter = models.CharField(
        verbose_name=_('filter'), max_length=1000, blank=True,
        help_text=_('A NetBox list filter, as in the address bar of an object list, e.g. '
                    '<code>status=active&amp;role=firewall</code>. Empty: every object of the type.'),
    )
    interval_days = models.PositiveIntegerField(
        verbose_name=_('interval (days)'), help_text=_('Days between reviews of each object.'),
    )
    due_soon_days = models.PositiveIntegerField(
        verbose_name=_('due soon (days)'), default=14,
        help_text=_('A review shows as "Due soon" this many days before it is due.'),
    )
    first_review_due = models.DateField(
        verbose_name=_('first review due'),
        help_text=_('When objects never reviewed under this policy are due.'),
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
        help_text=_("Members may review. The object's owner may always review. "
                    'No group and no owner: anyone allowed to add reviews.'),
    )
    checklist = models.TextField(
        verbose_name=_('instructions'), blank=True,
        help_text=_('How to review. Shown when recording a review. Markdown.'),
    )
    # Plain text, one entry per check point. A review keeps its own copy of
    # the text (Review.checks), so editing them never changes old reviews.
    check_points = models.JSONField(
        verbose_name=_('check points'), default=list, blank=True,
        help_text=_('Points the reviewer must answer one by one when recording a review.'),
    )
    control_reference = models.CharField(
        verbose_name=_('control reference'), max_length=200, blank=True,
        help_text=_('The control or requirement this policy implements, as your auditor names it. Shown in reports.'),
    )
    enabled = models.BooleanField(
        verbose_name=_('enabled'), default=True,
        help_text=_('A disabled policy makes nothing due. Its reviews are kept.'),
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
        if self.object_type_id:
            model = self.object_type.model_class()
            if model is None:
                raise ValidationError({'object_type': _('This object type is not installed.')})
            if self.filter.strip() and (error := filter_error(model, self.filter)):
                raise ValidationError({'filter': error})
        # The REST API accepts any JSON here, so check the shape.
        if not isinstance(self.check_points, list) or not all(
            isinstance(point, str) and point.strip() for point in self.check_points
        ):
            raise ValidationError({'check_points': _('Give a list of non-empty texts.')})

    @property
    def interval(self):
        return timedelta(days=self.interval_days)


class Review(ChangeLoggedModel):
    """
    One review of one object under one policy. Append-only: the plugin
    offers no way to edit a review, and only superusers may delete one.
    Not a NetBoxModel, so netbox-change-approval does not hold it back.
    """
    policy = models.ForeignKey(
        to=ReviewPolicy, verbose_name=_('policy'), on_delete=models.PROTECT, related_name='reviews',
    )
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('object type'), on_delete=models.CASCADE,
        db_constraint=False, related_name='+',
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_('object ID'))
    object = GenericForeignKey('object_type', 'object_id')
    # The object's name when reviewed, so the record still reads well after
    # the object is deleted.
    object_repr = models.CharField(verbose_name=_('object'), max_length=200)
    result = models.CharField(verbose_name=_('result'), max_length=20, choices=ResultChoices)
    comment = models.TextField(verbose_name=_('comment'), blank=True)
    reviewed_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('reviewed by'), on_delete=models.SET_NULL, null=True,
        blank=True, db_constraint=False, related_name='+',
    )
    # Kept as text too, so the record keeps the name if the user is deleted.
    reviewer_name = models.CharField(verbose_name=_('reviewer'), max_length=150, blank=True)
    reviewed_at = models.DateTimeField(verbose_name=_('reviewed at'), default=timezone.now)
    snapshot = models.JSONField(
        verbose_name=_('object data'), null=True, blank=True,
        help_text=_("The object's data at the time of the review."),
    )
    # The policy's check points as they read at review time, each with its
    # answer: [{"check": "<text>", "result": "pass" | "fail" | "na"}].
    checks = models.JSONField(verbose_name=_('check points'), default=list, blank=True)

    class Meta:
        ordering = ('-reviewed_at', '-pk')
        verbose_name = _('review')
        verbose_name_plural = _('reviews')
        indexes = (
            models.Index(fields=('policy', 'object_type', 'object_id', '-reviewed_at')),
        )

    def __str__(self):
        return f'{self.object_repr} ({self.reviewed_at:%Y-%m-%d})'

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:review', args=[self.pk])

    def get_result_color(self):
        return ResultChoices.colors.get(self.result)

    def get_checks_display(self):
        """(check point, answer, answer colour) for each check point."""
        labels = dict(CheckResultChoices)
        return [
            (check['check'], labels.get(check['result'], check['result']),
             CheckResultChoices.colors.get(check['result']))
            for check in self.checks
        ]

    @property
    def failed_checks(self):
        return [check['check'] for check in self.checks if check['result'] == CheckResultChoices.FAIL]

    def clean(self):
        super().clean()
        if self.result != ResultChoices.CONFIRMED and not self.comment.strip():
            raise ValidationError({'comment': _('Say what was corrected or found.')})
        # A failed check point means the object was not fine as it was.
        if self.result == ResultChoices.CONFIRMED and self.failed_checks:
            raise ValidationError({'result': _('A check point failed: choose Corrected or Issues found.')})


def active_exceptions_q(today=None):
    """Exceptions that are neither closed nor expired."""
    today = today or timezone.localdate()
    return Q(closed_at__isnull=True, expires__gte=today)


class RiskException(NetBoxModel):
    """
    A documented, time-limited acceptance of one finding on one object.
    Shown as "Exception" in NetBox (the class name avoids Python's own).
    Renewing means adding a new one, so each acceptance keeps its history.
    """
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', verbose_name=_('object type'), on_delete=models.CASCADE,
        db_constraint=False, related_name='+',
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_('object ID'))
    object = GenericForeignKey('object_type', 'object_id')
    object_repr = models.CharField(verbose_name=_('object'), max_length=200, editable=False)
    finding = models.CharField(
        verbose_name=_('finding'), max_length=100, blank=True,
        help_text=_('The finding this exception accepts. Empty: every finding on the object.'),
    )
    reason = models.TextField(verbose_name=_('reason'), help_text=_('Why the risk is accepted.'))
    measures = models.TextField(
        verbose_name=_('compensating measures'), blank=True,
        help_text=_('What reduces the risk in the meantime. Markdown.'),
    )
    risk_owner = models.ForeignKey(
        to='tenancy.Contact', verbose_name=_('risk owner'), on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+',
    )
    accepted_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('accepted by'), on_delete=models.SET_NULL, null=True,
        blank=True, db_constraint=False, related_name='+', editable=False,
    )
    accepted_at = models.DateTimeField(verbose_name=_('accepted at'), default=timezone.now, editable=False)
    expires = models.DateField(verbose_name=_('expires'))
    closed_at = models.DateTimeField(verbose_name=_('closed at'), null=True, blank=True, editable=False)
    closing_note = models.TextField(verbose_name=_('closing note'), blank=True, editable=False)

    class Meta:
        ordering = ('expires', 'pk')
        verbose_name = _('exception')
        verbose_name_plural = _('exceptions')
        indexes = (
            models.Index(fields=('object_type', 'object_id')),
        )

    def __str__(self):
        label = self.finding or _('all findings')
        return f'{self.object_repr}: {label}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:riskexception', args=[self.pk])

    @property
    def status(self):
        if self.closed_at:
            return ExceptionStatusChoices.CLOSED
        if self.expires and self.expires < timezone.localdate():
            return ExceptionStatusChoices.EXPIRED
        return ExceptionStatusChoices.ACTIVE

    def get_status_display(self):
        return dict(ExceptionStatusChoices)[self.status]

    def get_status_color(self):
        return ExceptionStatusChoices.colors.get(self.status)

    def _target(self):
        model = self.object_type.model_class()
        return model.objects.filter(pk=self.object_id).first() if model else None

    def save(self, *args, **kwargs):
        # The object's name, kept so the record reads well after it is deleted.
        if not self.object_repr and (obj := self._target()) is not None:
            self.object_repr = str(obj)[:200]
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.object_type_id and self.object_id and self._target() is None:
            raise ValidationError({'object_id': _('No such object.')})
        # The expiry rules apply when it is set, not to old exceptions saved
        # again for another reason.
        old = RiskException.objects.filter(pk=self.pk).values_list('expires', flat=True).first() if self.pk else None
        if self.expires and self.expires != old:
            today = timezone.localdate()
            limit = today + timedelta(days=int(get_plugin_config(APP, 'max_exception_days')))
            if self.expires < today:
                raise ValidationError({'expires': _('The expiry date is in the past.')})
            if self.expires > limit:
                raise ValidationError({'expires': _('An exception may run until {date} at most.').format(date=limit)})


class SentNotice(models.Model):
    """A notice already sent, so the daily job sends each one once."""
    key = models.CharField(max_length=200, unique=True)
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _('sent notice')
