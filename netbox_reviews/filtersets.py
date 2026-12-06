import django_filters
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from netbox.filtersets import ChangeLoggedModelFilterSet, NetBoxModelFilterSet
from users.models import Group, User

from .choices import ResultChoices
from .models import Review, ReviewPolicy


class ReviewPolicyFilterSet(NetBoxModelFilterSet):
    object_type_id = django_filters.ModelMultipleChoiceFilter(queryset=ContentType.objects.all())
    reviewer_group_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all())

    class Meta:
        model = ReviewPolicy
        fields = ('id', 'name', 'enabled', 'interval_days', 'control_reference')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(description__icontains=value) | Q(control_reference__icontains=value)
        )


class ReviewFilterSet(ChangeLoggedModelFilterSet):
    q = django_filters.CharFilter(method='search', label=_('Search'))
    policy_id = django_filters.ModelMultipleChoiceFilter(queryset=ReviewPolicy.objects.all())
    object_type_id = django_filters.ModelMultipleChoiceFilter(queryset=ContentType.objects.all())
    result = django_filters.MultipleChoiceFilter(choices=ResultChoices)
    reviewed_by_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    reviewed_after = django_filters.DateFilter(field_name='reviewed_at', lookup_expr='date__gte')
    reviewed_before = django_filters.DateFilter(field_name='reviewed_at', lookup_expr='date__lte')

    class Meta:
        model = Review
        fields = ('id', 'object_id')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(object_repr__icontains=value) | Q(comment__icontains=value) | Q(reviewer_name__icontains=value)
        )

