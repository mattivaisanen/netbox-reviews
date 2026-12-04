import django_tables2 as tables
from django.utils.translation import gettext_lazy as _
from django_tables2.utils import Accessor

from netbox.tables import NetBoxTable, columns

from . import findings
from .models import Review, ReviewPolicy, RiskException

# Links to the reviewed object while it exists, else shows the name it had.
OBJECT_LINK = """
{% if record.object %}<a href="{{ record.object.get_absolute_url }}">{{ record.object }}</a>
{% else %}{{ record.object_repr }}{% endif %}
"""


class ReviewPolicyTable(NetBoxTable):
    name = tables.Column(linkify=True)
    object_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    reviewer_group = tables.Column(linkify=True)
    enabled = columns.BooleanColumn()
    reviews = columns.LinkedCountColumn(
        viewname='plugins:netbox_reviews:review_list', url_params={'policy_id': 'pk'}, verbose_name=_('Reviews'),
    )
    tags = columns.TagColumn(url_name='plugins:netbox_reviews:reviewpolicy_list')

    class Meta(NetBoxTable.Meta):
        model = ReviewPolicy
        fields = (
            'pk', 'id', 'name', 'description', 'object_type', 'filter', 'interval_days', 'due_soon_days',
            'first_review_due', 'reviewer_group', 'control_reference', 'enabled', 'reviews', 'tags', 'created',
            'last_updated',
        )
        default_columns = (
            'pk', 'name', 'object_type', 'filter', 'interval_days', 'reviewer_group', 'control_reference', 'enabled',
            'reviews',
        )


class ReviewTable(NetBoxTable):
    reviewed_at = columns.DateTimeColumn(linkify=True, verbose_name=_('Reviewed at'))
    object = columns.TemplateColumn(template_code=OBJECT_LINK, verbose_name=_('Object'), order_by='object_repr')
    object_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    policy = tables.Column(linkify=True)
    control_reference = tables.Column(accessor=Accessor('policy__control_reference'), verbose_name=_('Control'))
    result = columns.ChoiceFieldColumn()
    reviewer_name = tables.Column(verbose_name=_('Reviewed by'))
    comment = tables.Column()
    # Reviews are never edited; superusers may delete one from its page.
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = Review
        fields = (
            'pk', 'id', 'reviewed_at', 'object', 'object_type', 'policy', 'control_reference', 'result',
            'reviewer_name', 'comment',
        )
        default_columns = ('reviewed_at', 'object', 'object_type', 'policy', 'result', 'reviewer_name', 'comment')


class RiskExceptionTable(NetBoxTable):
    id = tables.Column(linkify=True, verbose_name=_('ID'))
    object = columns.TemplateColumn(template_code=OBJECT_LINK, verbose_name=_('Object'), order_by='object_repr')
    object_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    finding = tables.Column(verbose_name=_('Finding'), default=_('All findings'))
    status = columns.ChoiceFieldColumn(accessor=Accessor('get_status_display'), orderable=False)
    reason = tables.Column(linkify=True)
    risk_owner = tables.Column(linkify=True)
    accepted_by = tables.Column()
    accepted_at = columns.DateTimeColumn()
    expires = columns.DateColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_reviews:riskexception_list')

    def render_finding(self, value):
        # The check's label when it is registered, else its key.
        check = findings.get_check(value)
        return check.label if check else value

    class Meta(NetBoxTable.Meta):
        model = RiskException
        fields = (
            'pk', 'id', 'object', 'object_type', 'finding', 'status', 'reason', 'measures', 'risk_owner',
            'accepted_by', 'accepted_at', 'expires', 'closed_at', 'closing_note', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'pk', 'id', 'object', 'finding', 'status', 'reason', 'risk_owner', 'accepted_by', 'expires',
        )
