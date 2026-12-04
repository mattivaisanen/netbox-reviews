from datetime import timedelta

import django_filters
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from netbox.filtersets import ChangeLoggedModelFilterSet, NetBoxModelFilterSet
from tenancy.models import Contact
from users.models import Group, User

from .choices import ExceptionStatusChoices, ResultChoices
from .models import Review, ReviewPolicy, RiskException, active_exceptions_q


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


class RiskExceptionFilterSet(NetBoxModelFilterSet):
    object_type_id = django_filters.ModelMultipleChoiceFilter(queryset=ContentType.objects.all())
    risk_owner_id = django_filters.ModelMultipleChoiceFilter(queryset=Contact.objects.all())
    accepted_by_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    status = django_filters.MultipleChoiceFilter(choices=ExceptionStatusChoices, method='filter_status')
    expires_within = django_filters.NumberFilter(
        method='filter_expires_within', label=_('Active and expiring within (days)'),
    )
    blanket = django_filters.BooleanFilter(method='filter_blanket', label=_('Covers all findings'))

    class Meta:
        model = RiskException
        fields = ('id', 'object_id', 'finding', 'expires')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(object_repr__icontains=value) | Q(finding__icontains=value) | Q(reason__icontains=value)
        )

    def filter_status(self, queryset, name, value):
        today = timezone.localdate()
        q = Q(pk__in=[])
        if ExceptionStatusChoices.ACTIVE in value:
            q |= active_exceptions_q(today)
        if ExceptionStatusChoices.EXPIRED in value:
            q |= Q(closed_at__isnull=True, expires__lt=today)
        if ExceptionStatusChoices.CLOSED in value:
            q |= Q(closed_at__isnull=False)
        return queryset.filter(q)

    def filter_expires_within(self, queryset, name, value):
        if value is None:
            return queryset
        today = timezone.localdate()
        return queryset.filter(active_exceptions_q(today), expires__lte=today + timedelta(days=int(value)))

    def filter_blanket(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.filter(finding='') if value else queryset.exclude(finding='')
