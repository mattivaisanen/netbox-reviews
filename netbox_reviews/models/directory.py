"""
Sources and what the plugin reads from them.

- A Source is an outside system the plugin reads on a schedule and never
  writes, e.g. one Active Directory domain. Its connection settings stay in
  configuration.py (see sources/config.py); the table holds what the admin
  sees and the sync's state.
- DirectoryGroup, DirectoryAccount and DirectoryMembership mirror the
  source. They are written by the sync and never by hand, apart from a
  group's review settings (policy, reviewer, reviewer group, first review).

Review policies pick memberships like any other object type: "one review
per group", filtered by group_policy_id, gives one review per group with
its members as the objects.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from netbox.models import NetBoxModel
from netbox.models.features import JobsMixin

from ..choices import AccountTypeChoices, MemberSinceSourceChoices, SourceKindChoices


class Source(JobsMixin, NetBoxModel):
    """An outside system read on a schedule, e.g. one Active Directory domain."""
    name = models.CharField(
        verbose_name=_('name'), max_length=100, unique=True,
        help_text=_("This must be the same as the name of the source in "
                    "PLUGINS_CONFIG['netbox_reviews']['sources']."),
    )
    kind = models.CharField(verbose_name=_('type'), max_length=30, choices=SourceKindChoices,
                            default=SourceKindChoices.AD)
    description = models.CharField(verbose_name=_('description'), max_length=200, blank=True)
    enabled = models.BooleanField(
        verbose_name=_('enabled'), default=True,
        help_text=_('If the source is disabled, it is not synced. Its groups and reviews are kept.'),
    )
    sync_interval = models.PositiveIntegerField(
        verbose_name=_('sync interval (minutes)'), default=1440,
        help_text=_('The number of minutes between automatic syncs. Enter 0 to sync only manually.'),
    )
    last_sync = models.DateTimeField(verbose_name=_('last sync'), null=True, blank=True)
    last_error = models.TextField(verbose_name=_('last error'), blank=True)
    comments = models.TextField(verbose_name=_('comments'), blank=True)

    class Meta:
        ordering = ('name',)
        verbose_name = _('source')
        verbose_name_plural = _('sources')
        # A custom permission action: "sync" on sources allows Sync Now.
        permissions = (('sync', 'Sync the source now'),)

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:source', args=[self.pk])

    @property
    def sync_due(self):
        """True when the source should be synced now by the background job."""
        if not self.enabled or not self.sync_interval:
            return False
        if self.last_sync is None:
            return True
        return (timezone.now() - self.last_sync).total_seconds() >= self.sync_interval * 60


class DirectoryGroup(NetBoxModel):
    """A group in a source, as last read."""
    source = models.ForeignKey(
        to=Source, verbose_name=_('source'), on_delete=models.PROTECT, related_name='groups',
    )
    # The source's own ID: objectGUID for AD, which never changes, even when
    # the group is renamed or moved.
    external_id = models.CharField(verbose_name=_('external ID'), max_length=100)
    name = models.CharField(verbose_name=_('name'), max_length=256)
    distinguished_name = models.CharField(verbose_name=_('distinguished name'), max_length=1024, blank=True)
    description = models.CharField(verbose_name=_('description'), max_length=1024, blank=True)
    when_created = models.DateTimeField(verbose_name=_('created in source'), null=True, blank=True)
    # False once the group is no longer found by the sync.
    in_directory = models.BooleanField(verbose_name=_('in source'), default=True)
    last_synced = models.DateTimeField(verbose_name=_('last synced'), null=True, blank=True)
    members_synced = models.DateTimeField(
        verbose_name=_('members synced'), null=True, blank=True,
        help_text=_('The time when the members of this group were last read. Members are read only for '
                    'groups with a review policy.'),
    )
    # Review settings, the only fields edited in NetBox.
    policy = models.ForeignKey(
        to='netbox_reviews.ReviewPolicy', verbose_name=_('review policy'), on_delete=models.SET_NULL, null=True,
        blank=True, related_name='directory_groups',
        help_text=_('The policy for reviewing the members of the group. Leave blank if the group is not '
                    'reviewed. Its members are then not read.'),
    )
    reviewer = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('reviewer'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
        help_text=_('The person who reviews this group. This is usually the owner of the group.'),
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
        help_text=_('Members of this NetBox group can also review.'),
    )
    # Cleared once a review of the group is submitted: from then on the policy's interval counts.
    first_review_at = models.DateTimeField(
        verbose_name=_('first review opens'), null=True, blank=True,
        help_text=_('The time when the first review of the group opens. Leave blank to use the schedule of '
                    'the policy.'),
    )
    comments = models.TextField(verbose_name=_('comments'), blank=True)

    class Meta:
        ordering = ('name',)
        verbose_name = _('directory group')
        verbose_name_plural = _('directory groups')
        constraints = (
            models.UniqueConstraint(fields=('source', 'external_id'), name='netbox_reviews_group_external_id'),
        )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:directorygroup', args=[self.pk])

    @property
    def under_review(self):
        return self.policy_id is not None


class DirectoryAccount(NetBoxModel):
    """An account (user, computer or group) that is a member of a reviewed group."""
    source = models.ForeignKey(
        to=Source, verbose_name=_('source'), on_delete=models.PROTECT, related_name='accounts',
    )
    # Empty for members the sync could not read (e.g. from another domain):
    # those are kept by their DN only.
    external_id = models.CharField(verbose_name=_('external ID'), max_length=100, blank=True)
    distinguished_name = models.CharField(verbose_name=_('distinguished name'), max_length=1024, db_index=True)
    account_type = models.CharField(
        verbose_name=_('type'), max_length=20, choices=AccountTypeChoices, default=AccountTypeChoices.USER,
    )
    sam_account_name = models.CharField(verbose_name=_('account name'), max_length=256, blank=True)
    display_name = models.CharField(verbose_name=_('display name'), max_length=256, blank=True)
    user_principal_name = models.CharField(verbose_name=_('UPN'), max_length=256, blank=True)
    email = models.CharField(verbose_name=_('email'), max_length=256, blank=True)
    description = models.CharField(verbose_name=_('description'), max_length=1024, blank=True)
    enabled = models.BooleanField(verbose_name=_('enabled'), null=True, blank=True)
    when_created = models.DateTimeField(verbose_name=_('created in source'), null=True, blank=True)
    # AD's lastLogonTimestamp: replicated to every DC, but may lag up to 14 days.
    last_logon = models.DateTimeField(verbose_name=_('last logon'), null=True, blank=True)
    password_last_set = models.DateTimeField(verbose_name=_('password last set'), null=True, blank=True)
    account_expires = models.DateTimeField(verbose_name=_('account expires'), null=True, blank=True)
    last_synced = models.DateTimeField(verbose_name=_('last synced'), null=True, blank=True)

    class Meta:
        ordering = ('sam_account_name', 'distinguished_name')
        verbose_name = _('directory account')
        verbose_name_plural = _('directory accounts')
        constraints = (
            models.UniqueConstraint(
                fields=('source', 'external_id'), condition=~Q(external_id=''),
                name='netbox_reviews_account_external_id',
            ),
        )

    def __str__(self):
        return self.sam_account_name or self.distinguished_name

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:directoryaccount', args=[self.pk])

    def get_account_type_color(self):
        return AccountTypeChoices.colors.get(self.account_type)

    def review_account_name(self):
        return self.sam_account_name


def _yes_no(value):
    return '' if value is None else (_('Yes') if value else _('No'))


def _when(value):
    return timezone.localtime(value).strftime('%Y-%m-%d') if value else ''


class DirectoryMembership(NetBoxModel):
    """
    One account in one group. When the account leaves the group the row is
    kept with removed_at set, so the history stays. If it joins again a new
    row is made.
    """
    group = models.ForeignKey(
        to=DirectoryGroup, verbose_name=_('group'), on_delete=models.CASCADE, related_name='memberships',
    )
    account = models.ForeignKey(
        to=DirectoryAccount, verbose_name=_('account'), on_delete=models.CASCADE, related_name='memberships',
    )
    member_since = models.DateTimeField(verbose_name=_('member since'))
    member_since_source = models.CharField(
        verbose_name=_('member since source'), max_length=20, choices=MemberSinceSourceChoices,
    )
    first_seen = models.DateTimeField(verbose_name=_('first seen'))
    last_seen = models.DateTimeField(verbose_name=_('last seen'))
    removed_at = models.DateTimeField(
        verbose_name=_('removed'), null=True, blank=True,
        help_text=_('The time when a sync first found that the account is no longer in the group.'),
    )

    class Meta:
        ordering = ('group', 'account')
        verbose_name = _('group membership')
        verbose_name_plural = _('group memberships')
        constraints = (
            # At most one current membership per account and group.
            models.UniqueConstraint(
                fields=('group', 'account'), condition=Q(removed_at__isnull=True),
                name='netbox_reviews_one_current_membership',
            ),
        )

    def __str__(self):
        return f'{self.account} in {self.group}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_reviews:directorymembership', args=[self.pk])

    @property
    def is_current(self):
        return self.removed_at is None

    def get_member_since_source_color(self):
        return MemberSinceSourceChoices.colors.get(self.member_since_source)

    #
    # Hooks the review code calls (see filters.covered_objects, bundles.facts_for, status.is_self_review, jobs)
    #

    @classmethod
    def exclude_former(cls, queryset):
        """Only the memberships that still exist in the source."""
        return queryset.filter(removed_at__isnull=True)

    def review_facts(self):
        """What reviewers see of a membership, copied when the review opens."""
        account = self.account
        return (
            (_('Account'), account.sam_account_name or account.distinguished_name),
            (_('Display name'), account.display_name),
            (_('Type'), account.get_account_type_display()),
            (_('Enabled'), _yes_no(account.enabled)),
            (_('Last logon'), _when(account.last_logon)),
            (_('Member since'), _when(self.member_since)),
        )

    def review_account_name(self):
        return self.account.sam_account_name

    def review_removed(self):
        """Set once a sync found the member gone: closes a Remove follow-up."""
        if self.removed_at is None:
            return ''
        # In the group again under a newer row: not removed after all.
        if DirectoryMembership.objects.filter(
            group=self.group_id, account=self.account_id, removed_at__isnull=True,
        ).exists():
            return ''
        return _('Removed from the group. Confirmed by the sync {date}.').format(date=_when(self.removed_at))
