import django_tables2 as tables
from django.utils.translation import gettext_lazy as _
from django_tables2.utils import Accessor

from netbox.tables import NetBoxTable, columns

from .models import DirectoryAccount, DirectoryGroup, DirectoryMembership, Review, ReviewItem, ReviewPolicy, Source

# Links to the reviewed object while it exists, else shows the name it had.
OBJECT_LINK = """
{% if record.object %}<a href="{{ record.object.get_absolute_url }}">{{ record.object }}</a>
{% else %}{{ record.object_repr }}{% endif %}
"""

# "12 of 40", with a thin progress bar.
PROGRESS = """
{% if record.item_count %}
<div class="d-flex align-items-center gap-2">
  <div class="progress flex-grow-1" style="height: 6px; min-width: 4rem;" role="progressbar"
       aria-valuenow="{{ record.done_count }}" aria-valuemin="0" aria-valuemax="{{ record.item_count }}">
    <div class="progress-bar" style="width: {% widthratio record.done_count record.item_count 100 %}%"></div>
  </div>
  <span class="text-nowrap small">{{ record.done_count }} / {{ record.item_count }}</span>
</div>
{% endif %}
"""

DUE = """
{% load helpers i18n %}{{ value|isodate }}
{% if record.is_overdue %} <span class="badge text-bg-red">{% trans "Overdue" %}</span>{% endif %}
"""


class ReviewPolicyTable(NetBoxTable):
    name = tables.Column(linkify=True)
    object_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    bundle_by = tables.Column(verbose_name=_('One review per'), accessor=Accessor('get_bundle_by_display'),
                              orderable=False)
    reviewer_group = tables.Column(linkify=True)
    escalation_group = tables.Column(linkify=True)
    enabled = columns.BooleanColumn()
    allow_bulk_approve = columns.BooleanColumn(verbose_name=_('Decide several at once'))
    require_proof = columns.BooleanColumn(verbose_name=_('Require proof'))
    # Counted as review_count: "reviews" on the model is the relation itself. The column keeps its
    # name, so saved table settings still show it.
    reviews = columns.LinkedCountColumn(
        accessor=Accessor('review_count'), viewname='plugins:netbox_reviews:review_list',
        url_params={'policy_id': 'pk'}, verbose_name=_('Reviews'),
    )
    tags = columns.TagColumn(url_name='plugins:netbox_reviews:reviewpolicy_list')

    class Meta(NetBoxTable.Meta):
        model = ReviewPolicy
        empty_text = _(
            'No review policies found. '
            'A review policy says which objects are checked, how often and by whom.'
        )
        fields = (
            'pk', 'id', 'name', 'description', 'object_type', 'filter', 'bundle_by', 'interval_days', 'review_days',
            'due_soon_days', 'first_review_due', 'reviewer_group', 'escalation_group', 'allow_bulk_approve',
            'require_proof', 'control_reference', 'enabled', 'reviews', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'pk', 'name', 'object_type', 'bundle_by', 'interval_days', 'reviewer_group', 'control_reference',
            'enabled', 'reviews',
        )


class ReviewTable(NetBoxTable):
    """Reviews (rounds). The queryset is annotated with item_count and done_count."""
    name = tables.Column(linkify=True)
    policy = tables.Column(linkify=True)
    bundle_repr = tables.Column(verbose_name=_('Grouped by'))
    status = columns.ChoiceFieldColumn()
    progress = columns.TemplateColumn(template_code=PROGRESS, verbose_name=_('Progress'), orderable=False)
    due_date = columns.TemplateColumn(template_code=DUE, verbose_name=_('Due'))
    reviewer = tables.Column(linkify=True)
    reviewer_group = tables.Column(linkify=True)
    owner = tables.Column(linkify=True)
    submitted_at = columns.DateTimeColumn(verbose_name=_('Decisions submitted'))
    submitted_by = tables.Column()
    completed_at = columns.DateTimeColumn(verbose_name=_('Completed'))
    completed_by = tables.Column()
    control_reference = tables.Column(accessor=Accessor('policy__control_reference'), verbose_name=_('Control'))
    # Reviews are edited from their own page; only superusers delete.
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = Review
        fields = (
            'pk', 'id', 'name', 'policy', 'control_reference', 'bundle_repr', 'status', 'progress', 'due_date',
            'reviewer', 'reviewer_group', 'owner', 'opened_by', 'created', 'submitted_at', 'submitted_by',
            'completed_at', 'completed_by',
        )
        default_columns = ('name', 'policy', 'bundle_repr', 'status', 'progress', 'due_date', 'completed_at')


class ReviewItemTable(NetBoxTable):
    """Every decision ever made (the Review Objects list)."""
    object = columns.TemplateColumn(template_code=OBJECT_LINK, verbose_name=_('Object'), order_by='object_repr')
    object_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    review = tables.Column(linkify=True)
    policy = tables.Column(linkify=True)
    control_reference = tables.Column(accessor=Accessor('policy__control_reference'), verbose_name=_('Control'))
    decision = columns.ChoiceFieldColumn()
    checklist = tables.Column(accessor=Accessor('checks_summary'), verbose_name=_('Checklist'), orderable=False)
    comment = tables.Column()
    decided_by_name = tables.Column(verbose_name=_('Decided by'))
    decided_at = columns.DateTimeColumn(linkify=True, verbose_name=_('Decided at'))
    follow_up = columns.ChoiceFieldColumn()
    scope_state = columns.ChoiceFieldColumn(verbose_name=_('Scope'))
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = ReviewItem
        fields = (
            'pk', 'id', 'object', 'object_type', 'review', 'policy', 'control_reference', 'decision', 'checklist',
            'comment', 'decided_by_name', 'decided_at', 'change_count', 'follow_up', 'follow_up_note',
            'scope_state',
        )
        default_columns = ('decided_at', 'object', 'review', 'decision', 'decided_by_name', 'comment', 'follow_up')


#
# Sources
#

class SourceTable(NetBoxTable):
    name = tables.Column(linkify=True)
    kind = columns.ChoiceFieldColumn()
    enabled = columns.BooleanColumn()
    last_sync = columns.DateTimeColumn()
    group_count = columns.LinkedCountColumn(
        viewname='plugins:netbox_reviews:directorygroup_list', url_params={'source_id': 'pk'},
        verbose_name=_('Groups'),
    )
    tags = columns.TagColumn(url_name='plugins:netbox_reviews:source_list')

    class Meta(NetBoxTable.Meta):
        model = Source
        fields = ('pk', 'id', 'name', 'kind', 'description', 'enabled', 'sync_interval', 'last_sync', 'last_error',
                  'group_count', 'tags')
        default_columns = ('pk', 'name', 'kind', 'enabled', 'sync_interval', 'last_sync', 'group_count')


class DirectoryGroupTable(NetBoxTable):
    name = tables.Column(linkify=True)
    source = tables.Column(linkify=True)
    policy = tables.Column(linkify=True, verbose_name=_('Review policy'))
    reviewer = tables.Column(linkify=True)
    reviewer_group = tables.Column(linkify=True)
    in_directory = columns.BooleanColumn(verbose_name=_('In source'))
    members = tables.Column(verbose_name=_('Members'), orderable=False)
    members_synced = columns.DateTimeColumn()
    first_review_at = columns.DateTimeColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_reviews:directorygroup_list')

    class Meta(NetBoxTable.Meta):
        model = DirectoryGroup
        fields = ('pk', 'id', 'name', 'source', 'description', 'distinguished_name', 'policy', 'reviewer',
                  'reviewer_group', 'first_review_at', 'in_directory', 'members', 'members_synced',
                  'last_synced', 'tags')
        default_columns = ('pk', 'name', 'source', 'policy', 'reviewer', 'members', 'in_directory', 'members_synced')


class DirectoryAccountTable(NetBoxTable):
    sam_account_name = tables.Column(linkify=True, verbose_name=_('Account'))
    source = tables.Column(linkify=True)
    account_type = columns.ChoiceFieldColumn(verbose_name=_('Type'))
    enabled = columns.BooleanColumn()
    last_logon = columns.DateTimeColumn()
    when_created = columns.DateTimeColumn()
    # Written by the sync only, so there are no pages to edit or delete.
    actions = columns.ActionsColumn(actions=('changelog',))

    class Meta(NetBoxTable.Meta):
        model = DirectoryAccount
        fields = ('pk', 'id', 'sam_account_name', 'source', 'display_name', 'account_type', 'enabled',
                  'user_principal_name', 'email', 'when_created', 'last_logon', 'password_last_set',
                  'account_expires', 'distinguished_name', 'last_synced')
        default_columns = ('sam_account_name', 'display_name', 'account_type', 'enabled', 'last_logon', 'source')


class DirectoryMembershipTable(NetBoxTable):
    id = tables.Column(linkify=True, verbose_name=_('ID'))
    group = tables.Column(linkify=True)
    account = tables.Column(linkify=True)
    display_name = tables.Column(accessor=Accessor('account__display_name'), verbose_name=_('Display name'))
    account_type = columns.ChoiceFieldColumn(accessor=Accessor('account__account_type'), verbose_name=_('Type'))
    enabled = columns.BooleanColumn(accessor=Accessor('account__enabled'), verbose_name=_('Enabled'))
    member_since = columns.DateTimeColumn()
    member_since_source = columns.ChoiceFieldColumn(verbose_name=_('From'))
    removed_at = columns.DateTimeColumn(verbose_name=_('Removed'))
    # Written by the sync only, so there are no pages to edit or delete.
    actions = columns.ActionsColumn(actions=('changelog',))

    class Meta(NetBoxTable.Meta):
        model = DirectoryMembership
        fields = ('pk', 'id', 'group', 'account', 'display_name', 'account_type', 'enabled', 'member_since',
                  'member_since_source', 'first_seen', 'last_seen', 'removed_at')
        default_columns = ('id', 'group', 'account', 'display_name', 'enabled', 'member_since', 'removed_at')
