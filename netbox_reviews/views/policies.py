from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import View

from netbox.object_actions import AddObject, BulkDelete, BulkEdit, BulkExport, DeleteObject, EditObject
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from .. import conditions, filtersets, forms, reports, tables
from ..bundles import bundle_keys, bundle_object, due_date_for, objects_in_bundle, open_review
from ..choices import DecisionChoices, RoundStatusChoices
from ..filters import covered_objects, filter_error, policy_problem, reviewable_types
from ..models import ReviewPolicy
from ..notices import review_opened
from .utils import error_text, require


def with_review_count(queryset):
    """Annotate policies with review_count, for the table's Reviews column."""
    return queryset.annotate(review_count=Count('reviews', distinct=True))


def filter_lines(model, text, user):
    """The template context of inc/filter_lines.html: a filter in words."""
    if model is None:
        return {'filter_rows': [], 'filter_rest': text}
    rows, rest = conditions.describe(model, text, user)
    return {'filter_rows': rows, 'filter_rest': rest}


@register_model_view(ReviewPolicy, 'list', path='', detail=False)
class ReviewPolicyListView(generic.ObjectListView):
    queryset = with_review_count(
        ReviewPolicy.objects.select_related('object_type', 'reviewer_group', 'escalation_group'),
    )
    filterset = filtersets.ReviewPolicyFilterSet
    filterset_form = forms.ReviewPolicyFilterForm
    table = tables.ReviewPolicyTable
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)


@register_model_view(ReviewPolicy)
class ReviewPolicyView(generic.ObjectView):
    queryset = ReviewPolicy.objects.select_related('object_type', 'reviewer_group', 'escalation_group')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        rows = reports.policy_objects(instance, request.user)
        open_reviews = instance.reviews.restrict(request.user, 'view').filter(status=RoundStatusChoices.OPEN).annotate(
            item_count=Count('items'),
            done_count=Count('items', filter=~Q(items__decision=DecisionChoices.PENDING)),
        )
        open_table = tables.ReviewTable(open_reviews, exclude=('policy',))
        open_table.configure(request)
        return {
            'counts': reports.status_counts(rows) if rows is not None else None,
            'problem': policy_problem(instance),
            **filter_lines(instance.object_type.model_class(), instance.filter, request.user),
            'object_model': instance.object_type.model_class(),
            'open_table': open_table,
            'open_count': open_reviews.count(),
            'can_open': not instance.per_object and request.user.has_perm('netbox_reviews.add_review'),
        }


@register_model_view(ReviewPolicy, 'add', detail=False)
@register_model_view(ReviewPolicy, 'edit')
class ReviewPolicyEditView(generic.ObjectEditView):
    queryset = ReviewPolicy.objects.all()
    form = forms.ReviewPolicyForm
    template_name = 'netbox_reviews/folded_edit.html'
    htmx_template_name = 'netbox_reviews/inc/folded_form.html'

    def alter_object(self, obj, request, url_args, url_kwargs):
        # The form shows only the objects that this user may view.
        obj._editor = request.user
        return obj


class FilterPartView(ConditionalLoginRequiredMixin, View):
    """Base of the parts of the policy form's Objects field that are loaded on their own (HTMX)."""

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not (
            user.has_perm('netbox_reviews.add_reviewpolicy') or user.has_perm('netbox_reviews.change_reviewpolicy')
        ):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def object_type(self):
        """The object type in the address, or a 404."""
        value = self.request.GET.get('object_type', '')
        object_type = get_object_or_404(reviewable_types(), pk=value if value.isdecimal() else 0)
        if object_type.model_class() is None:
            raise Http404
        return object_type


@register_model_view(ReviewPolicy, 'filter_row', path='filter-row', detail=False)
class FilterRowView(FilterPartView):
    """A new row, or a row drawn again after its mode or field changed. The values stay when only the mode changes."""

    def get(self, request):
        model = self.object_type().model_class()
        mode = conditions.EXCLUDE if request.GET.get('filter_mode') == conditions.EXCLUDE else conditions.INCLUDE
        available = conditions.conditions_for(model)
        condition = available.get(request.GET.get('filter_field'))
        values = []
        if condition is not None:
            for sent in (conditions.INCLUDE, conditions.EXCLUDE):
                values += request.GET.getlist(conditions.value_name(sent, condition.name))
        row = forms.filter_row(model, available, mode, condition, values, request.user)
        return render(request, 'netbox_reviews/widgets/object_filter_row.html', {'row': row})


@register_model_view(ReviewPolicy, 'filter_result', path='filter-result', detail=False)
class FilterResultView(FilterPartView):
    """What the rows cover, before the policy is saved: the filter in words, a count and the first objects."""
    LIMIT = 30

    def get(self, request):
        object_type = self.object_type()
        model = object_type.model_class()
        widget = forms.ObjectFilterWidget()
        widget.model, widget.user = model, request.user
        text = widget.value_from_datadict(request.GET, None, 'filter').strip()
        context = {'model': model, 'incomplete': widget.incomplete, **filter_lines(model, text, request.user)}
        if text and (error := filter_error(model, text)):
            context['error'] = error
        else:
            covered = covered_objects(ReviewPolicy(object_type=object_type, filter=text))
            covered = covered.restrict(request.user, 'view')
            count = covered.count()
            context.update({'count': count, 'objects': covered[:self.LIMIT], 'more': max(count - self.LIMIT, 0)})
        return render(request, 'netbox_reviews/widgets/object_filter_result.html', context)


@register_model_view(ReviewPolicy, 'delete')
class ReviewPolicyDeleteView(generic.ObjectDeleteView):
    queryset = ReviewPolicy.objects.all()


@register_model_view(ReviewPolicy, 'bulk_edit', path='edit', detail=False)
class ReviewPolicyBulkEditView(generic.BulkEditView):
    queryset = with_review_count(ReviewPolicy.objects.all())
    filterset = filtersets.ReviewPolicyFilterSet
    table = tables.ReviewPolicyTable
    form = forms.ReviewPolicyBulkEditForm


@register_model_view(ReviewPolicy, 'bulk_delete', path='delete', detail=False)
class ReviewPolicyBulkDeleteView(generic.BulkDeleteView):
    queryset = with_review_count(ReviewPolicy.objects.all())
    filterset = filtersets.ReviewPolicyFilterSet
    table = tables.ReviewPolicyTable


def bundle_options(policy):
    """[(key, label)] of the policy's bundles that have no open review, with object counts."""
    open_keys = set(policy.reviews.filter(status=RoundStatusChoices.OPEN).values_list('bundle_key', flat=True))
    options = []
    for key in bundle_keys(policy):
        if key in open_keys:
            continue
        _obj, label = bundle_object(policy, key)
        count = objects_in_bundle(policy, key).count()
        options.append((key, f'{label or policy.name} ({count})'))
    return sorted(options, key=lambda option: option[1].lower())


@register_model_view(ReviewPolicy, 'open_review', path='open-review')
class OpenReviewView(ConditionalLoginRequiredMixin, View):
    """Open a review of one bundle by hand, without waiting for the schedule."""
    template_name = 'netbox_reviews/open_review.html'

    def _policy(self, request, pk):
        require(request, 'netbox_reviews.add_review')
        return get_object_or_404(ReviewPolicy.objects.restrict(request.user, 'view'), pk=pk)

    def get(self, request, pk):
        policy = self._policy(request, pk)
        bundles = bundle_options(policy)
        key = request.GET.get('bundle') or (bundles[0][0] if bundles else '')
        due = due_date_for(policy, key)
        today = timezone.localdate()
        initial = {'bundle': key, 'due_date': due if due >= today else today + timedelta(days=policy.review_days)}
        form = forms.OpenReviewForm(bundles, initial=initial)
        return render(request, self.template_name, {'object': policy, 'form': form, 'bundles': bundles})

    def post(self, request, pk):
        policy = self._policy(request, pk)
        bundles = bundle_options(policy)
        form = forms.OpenReviewForm(bundles, request.POST)
        if form.is_valid():
            try:
                review = open_review(
                    policy, form.cleaned_data['bundle'], user=request.user, due_date=form.cleaned_data['due_date'],
                    name=form.cleaned_data['name'] or None,
                )
            except ValidationError as error:
                messages.error(request, error_text(error))
            else:
                review_opened(review)
                messages.success(request, _('The review was opened.'))
                return redirect(review.get_absolute_url())
        return render(request, self.template_name, {'object': policy, 'form': form, 'bundles': bundles})
