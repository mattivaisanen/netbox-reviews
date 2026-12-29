import django_filters
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from netbox.filtersets import ChangeLoggedModelFilterSet, NetBoxModelFilterSet
from users.models import Group, Owner, User
from utilities.filtersets import register_filterset

from .choices import (
    AccountTypeChoices,
    DecisionChoices,
    FollowUpChoices,
    RoundStatusChoices,
    ScopeChoices,
    SourceKindChoices,
)
from .models import DirectoryAccount, DirectoryGroup, DirectoryMembership, Review, ReviewItem, ReviewPolicy, Source


def _search(queryset, value, *fields):
    """Rows where any of the fields contains the text."""
    if not value.strip():
        return queryset
    q = Q()
    for name in fields:
        q |= Q(**{f'{name}__icontains': value.strip()})
    return queryset.filter(q)


@register_filterset
class ReviewPolicyFilterSet(NetBoxModelFilterSet):
    object_type_id = django_filters.ModelMultipleChoiceFilter(queryset=ContentType.objects.all())
    reviewer_group_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all())

    class Meta:
        model = ReviewPolicy
        fields = ('id', 'name', 'enabled', 'interval_days', 'control_reference', 'bundle_by', 'require_proof')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'name', 'description', 'control_reference')


@register_filterset
class ReviewFilterSet(ChangeLoggedModelFilterSet):
    q = django_filters.CharFilter(method='search', label=_('Search'))
    policy_id = django_filters.ModelMultipleChoiceFilter(queryset=ReviewPolicy.objects.all())
    status = django_filters.MultipleChoiceFilter(choices=RoundStatusChoices)
    reviewer_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    reviewer_group_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all())
    owner_id = django_filters.ModelMultipleChoiceFilter(queryset=Owner.objects.all())
    due_after = django_filters.DateFilter(field_name='due_date', lookup_expr='gte')
    due_before = django_filters.DateFilter(field_name='due_date', lookup_expr='lte')
    completed_after = django_filters.DateFilter(field_name='completed_at', lookup_expr='date__gte')
    completed_before = django_filters.DateFilter(field_name='completed_at', lookup_expr='date__lte')
    # Leave out the one-object reviews made by "Mark Reviewed".
    bundled = django_filters.BooleanFilter(method='filter_bundled', label=_('Grouped'))

    class Meta:
        model = Review
        fields = ('id', 'name', 'bundle_key', 'bundle_type', 'bundle_id')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'name', 'bundle_repr', 'submitted_by', 'completed_by', 'closing_comment')

    def filter_bundled(self, queryset, name, value):
        if value is None:
            return queryset
        one = Q(bundle_key__startswith='object:')
        return queryset.exclude(one) if value else queryset.filter(one)


@register_filterset
class ReviewItemFilterSet(ChangeLoggedModelFilterSet):
    q = django_filters.CharFilter(method='search', label=_('Search'))
    review_id = django_filters.ModelMultipleChoiceFilter(queryset=Review.objects.all())
    policy_id = django_filters.ModelMultipleChoiceFilter(queryset=ReviewPolicy.objects.all())
    object_type_id = django_filters.ModelMultipleChoiceFilter(queryset=ContentType.objects.all())
    decision = django_filters.MultipleChoiceFilter(choices=DecisionChoices)
    scope_state = django_filters.MultipleChoiceFilter(choices=ScopeChoices)
    follow_up = django_filters.MultipleChoiceFilter(choices=FollowUpChoices)
    decided_by_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    decided_after = django_filters.DateFilter(field_name='decided_at', lookup_expr='date__gte')
    decided_before = django_filters.DateFilter(field_name='decided_at', lookup_expr='date__lte')
    review_status = django_filters.MultipleChoiceFilter(field_name='review__status', choices=RoundStatusChoices)
    # Objects with a failed checklist item (the "needs attention" view).
    failed = django_filters.BooleanFilter(method='filter_failed', label=_('A checklist item failed'))

    class Meta:
        model = ReviewItem
        fields = ('id', 'object_id')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'object_repr', 'comment', 'decided_by_name')

    def filter_failed(self, queryset, name, value):
        if value is None:
            return queryset
        failed = Q(checks__contains=[{'result': 'fail'}])
        return queryset.filter(failed) if value else queryset.exclude(failed)


#
# Sources
#

@register_filterset
class SourceFilterSet(NetBoxModelFilterSet):
    kind = django_filters.MultipleChoiceFilter(choices=SourceKindChoices)

    class Meta:
        model = Source
        fields = ('id', 'name', 'enabled')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'name', 'description')


@register_filterset
class DirectoryGroupFilterSet(NetBoxModelFilterSet):
    source_id = django_filters.ModelMultipleChoiceFilter(queryset=Source.objects.all())
    policy_id = django_filters.ModelMultipleChoiceFilter(queryset=ReviewPolicy.objects.all())
    under_review = django_filters.BooleanFilter(field_name='policy', lookup_expr='isnull', exclude=True)
    reviewer_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    reviewer_group_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all())

    class Meta:
        model = DirectoryGroup
        fields = ('id', 'name', 'external_id', 'in_directory')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'name', 'description', 'distinguished_name')


@register_filterset
class DirectoryAccountFilterSet(NetBoxModelFilterSet):
    source_id = django_filters.ModelMultipleChoiceFilter(queryset=Source.objects.all())
    account_type = django_filters.MultipleChoiceFilter(choices=AccountTypeChoices)
    group_id = django_filters.ModelMultipleChoiceFilter(
        field_name='memberships__group', queryset=DirectoryGroup.objects.all(), distinct=True,
    )

    class Meta:
        model = DirectoryAccount
        fields = ('id', 'sam_account_name', 'enabled', 'external_id')

    def search(self, queryset, name, value):
        return _search(
            queryset, value, 'sam_account_name', 'display_name', 'user_principal_name', 'email', 'distinguished_name',
        )


@register_filterset
class DirectoryMembershipFilterSet(NetBoxModelFilterSet):
    source_id = django_filters.ModelMultipleChoiceFilter(field_name='group__source', queryset=Source.objects.all())
    group_id = django_filters.ModelMultipleChoiceFilter(queryset=DirectoryGroup.objects.all())
    # The filter review policies on memberships use: the members of every
    # group put under the policy, so adding a group never means editing it.
    group_policy_id = django_filters.ModelMultipleChoiceFilter(
        field_name='group__policy', queryset=ReviewPolicy.objects.all(), label=_('Group review policy'),
    )
    account_id = django_filters.ModelMultipleChoiceFilter(queryset=DirectoryAccount.objects.all())
    account_type = django_filters.MultipleChoiceFilter(field_name='account__account_type', choices=AccountTypeChoices)
    current = django_filters.BooleanFilter(field_name='removed_at', lookup_expr='isnull', label=_('Current'))

    class Meta:
        model = DirectoryMembership
        fields = ('id', 'member_since_source')

    def search(self, queryset, name, value):
        return _search(queryset, value, 'account__sam_account_name', 'account__display_name', 'group__name')
