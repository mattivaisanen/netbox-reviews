from datetime import timedelta

from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import View

from netbox.object_actions import AddObject, BulkDelete, BulkEdit, BulkExport, DeleteObject, EditObject
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from . import filtersets, forms, reports, tables
from .choices import ReviewStatusChoices
from .filters import covered_objects
from .models import Review, ReviewPolicy, RiskException
from .recording import record_review
from .status import can_review

PAGE_SIZE = 50


def _safe_return_url(request, default):
    url = request.POST.get('return_url') or request.GET.get('return_url')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}):
        return url
    return default


def _require(request, *perms):
    if not request.user.has_perms(perms):
        raise PermissionDenied


#
# Review policies
#

@register_model_view(ReviewPolicy, 'list', path='', detail=False)
class ReviewPolicyListView(generic.ObjectListView):
    queryset = ReviewPolicy.objects.select_related('object_type', 'reviewer_group')
    filterset = filtersets.ReviewPolicyFilterSet
    filterset_form = forms.ReviewPolicyFilterForm
    table = tables.ReviewPolicyTable
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)


@register_model_view(ReviewPolicy)
class ReviewPolicyView(generic.ObjectView):
    queryset = ReviewPolicy.objects.select_related('object_type', 'reviewer_group')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        rows = reports.policy_objects(instance, request.user)
        return {
            'counts': reports.status_counts(rows) if rows is not None else None,
            'object_model': instance.object_type.model_class(),
        }


@register_model_view(ReviewPolicy, 'add', detail=False)
@register_model_view(ReviewPolicy, 'edit')
class ReviewPolicyEditView(generic.ObjectEditView):
    queryset = ReviewPolicy.objects.all()
    form = forms.ReviewPolicyForm


@register_model_view(ReviewPolicy, 'delete')
class ReviewPolicyDeleteView(generic.ObjectDeleteView):
    queryset = ReviewPolicy.objects.all()


@register_model_view(ReviewPolicy, 'bulk_edit', path='edit', detail=False)
class ReviewPolicyBulkEditView(generic.BulkEditView):
    queryset = ReviewPolicy.objects.all()
    filterset = filtersets.ReviewPolicyFilterSet
    table = tables.ReviewPolicyTable
    form = forms.ReviewPolicyBulkEditForm


@register_model_view(ReviewPolicy, 'bulk_delete', path='delete', detail=False)
class ReviewPolicyBulkDeleteView(generic.BulkDeleteView):
    queryset = ReviewPolicy.objects.all()
    filterset = filtersets.ReviewPolicyFilterSet
    table = tables.ReviewPolicyTable


#
# Reviews (the review history)
#

@register_model_view(Review, 'list', path='', detail=False)
class ReviewListView(generic.ObjectListView):
    queryset = Review.objects.select_related('policy', 'object_type', 'reviewed_by')
    filterset = filtersets.ReviewFilterSet
    filterset_form = forms.ReviewFilterForm
    table = tables.ReviewTable
    # Reviews are recorded from the objects, never added or imported here.
    actions = (BulkExport,)


@register_model_view(Review)
class ReviewView(generic.ObjectView):
    queryset = Review.objects.select_related('policy', 'object_type', 'reviewed_by')
    actions = (DeleteObject,)


@register_model_view(Review, 'delete')
class ReviewDeleteView(generic.ObjectDeleteView):
    """Reviews are evidence: only superusers may delete one."""
    queryset = Review.objects.all()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class RecordReviewView(ConditionalLoginRequiredMixin, View):
    """
    Record a review of one object or of many at once (same policy, result
    and comment). Opened from an object's Reviews panel, or from an object
    list with the ticked rows: ?object_type=<id>&pk=<id>&pk=<id>[&policy=<id>].
    """
    template_name = 'netbox_reviews/record_review.html'

    def _model(self, request):
        source = request.POST if request.method == 'POST' else request.GET
        content_type = get_object_or_404(ContentType, pk=source.get('object_type') or 0)
        model = content_type.model_class()
        if model is None:
            raise Http404
        return content_type, model

    def _context(self, request, content_type, model, form):
        pks = form['pk'].value() or []
        objects = reports.visible(request.user, model).filter(pk__in=pks)
        policy = form['policy'].value()
        policy = ReviewPolicy.objects.filter(pk=policy).first() if policy else None
        return {
            'form': form,
            'content_type': content_type,
            'objects': objects[:200],
            'object_count': objects.count(),
            'policy': policy,
            'return_url': _safe_return_url(request, objects[0].get_absolute_url() if objects else '/'),
        }

    def get(self, request):
        _require(request, 'netbox_reviews.add_review')
        content_type, model = self._model(request)
        initial = {'pk': request.GET.getlist('pk'), 'policy': request.GET.get('policy')}
        form = forms.BulkReviewForm(model, initial=initial)
        if not initial['policy'] and form.fields['policy'].queryset.count() == 1:
            form.initial['policy'] = form.fields['policy'].queryset.first().pk
        return render(request, self.template_name, self._context(request, content_type, model, form))

    def post(self, request):
        _require(request, 'netbox_reviews.add_review')
        content_type, model = self._model(request)
        form = forms.BulkReviewForm(model, request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self._context(request, content_type, model, form))

        policy = form.cleaned_data['policy']
        chosen = [obj.pk for obj in form.cleaned_data['pk']]
        objects = reports.visible(request.user, model).filter(pk__in=chosen)
        covered = covered_objects(policy)
        covered_pks = set(covered.filter(pk__in=chosen).values_list('pk', flat=True)) if covered is not None else set()
        done, skipped = 0, 0
        for obj in objects:
            if obj.pk not in covered_pks or not can_review(request.user, policy, obj):
                skipped += 1
                continue
            record_review(policy, obj, request.user, form.cleaned_data['result'], form.cleaned_data['comment'])
            done += 1
        skipped += len(chosen) - objects.count()

        if done:
            messages.success(request, ngettext(
                'Recorded {count} review.', 'Recorded {count} reviews.', done).format(count=done))
        if skipped:
            messages.warning(request, ngettext(
                'Skipped {count} object: not covered by this policy, or you may not review it.',
                'Skipped {count} objects: not covered by this policy, or you may not review them.',
                skipped,
            ).format(count=skipped))
        return redirect(_safe_return_url(request, policy.get_absolute_url()))


#
# Exceptions
#

@register_model_view(RiskException, 'list', path='', detail=False)
class RiskExceptionListView(generic.ObjectListView):
    queryset = RiskException.objects.select_related('object_type', 'risk_owner', 'accepted_by')
    filterset = filtersets.RiskExceptionFilterSet
    filterset_form = forms.RiskExceptionFilterForm
    table = tables.RiskExceptionTable
    actions = (AddObject, BulkExport, BulkDelete)


@register_model_view(RiskException)
class RiskExceptionView(generic.ObjectView):
    queryset = RiskException.objects.select_related('object_type', 'risk_owner', 'accepted_by')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        from .findings import get_check

        return {'check': get_check(instance.finding) if instance.finding else None}


@register_model_view(RiskException, 'add', detail=False)
@register_model_view(RiskException, 'edit')
class RiskExceptionEditView(generic.ObjectEditView):
    queryset = RiskException.objects.all()
    form = forms.RiskExceptionForm

    def alter_object(self, obj, request, url_args, url_kwargs):
        # Who accepted the risk is recorded, never typed.
        if not obj.pk:
            obj.accepted_by = request.user
            obj.accepted_at = timezone.now()
        return obj


@register_model_view(RiskException, 'delete')
class RiskExceptionDeleteView(generic.ObjectDeleteView):
    queryset = RiskException.objects.all()


@register_model_view(RiskException, 'bulk_delete', path='delete', detail=False)
class RiskExceptionBulkDeleteView(generic.BulkDeleteView):
    queryset = RiskException.objects.all()
    filterset = filtersets.RiskExceptionFilterSet
    table = tables.RiskExceptionTable


@register_model_view(RiskException, 'close')
class RiskExceptionCloseView(ConditionalLoginRequiredMixin, View):
    """End an exception before it expires, with a note on why."""

    def _get(self, request, pk):
        _require(request, 'netbox_reviews.change_riskexception')
        return get_object_or_404(RiskException.objects.restrict(request.user, 'change'), pk=pk)

    def get(self, request, pk):
        exception = self._get(request, pk)
        return render(request, 'netbox_reviews/riskexception_close.html', {
            'object': exception, 'form': forms.RiskExceptionCloseForm(),
        })

    def post(self, request, pk):
        exception = self._get(request, pk)
        form = forms.RiskExceptionCloseForm(request.POST)
        if exception.closed_at:
            messages.info(request, _('This exception is already closed.'))
        elif form.is_valid():
            exception.snapshot()
            exception.closed_at = timezone.now()
            exception.closing_note = form.cleaned_data['closing_note']
            exception.save()
            messages.success(request, _('Exception closed.'))
        else:
            return render(request, 'netbox_reviews/riskexception_close.html', {'object': exception, 'form': form})
        return redirect(exception.get_absolute_url())


#
# Reports
#

class StatusReportView(ConditionalLoginRequiredMixin, View):
    """Review status: per policy, which objects are OK, due soon, overdue or
    never reviewed. As "My reviews" (mine_view) it starts with what the user
    may review and is not OK yet."""
    mine_view = False

    def get(self, request):
        _require(request, 'netbox_reviews.view_reviewpolicy')
        query = request.GET
        if self.mine_view and not any(key in query for key in ('policy_id', 'status', 'mine')):
            query = query.copy()
            query['mine'] = 'on'
            query.setlist('status', [
                ReviewStatusChoices.OVERDUE, ReviewStatusChoices.DUE_SOON, ReviewStatusChoices.NEVER,
            ])
        form = forms.StatusFilterForm(query)
        form.is_valid()
        data = getattr(form, 'cleaned_data', {})
        policies = ReviewPolicy.objects.restrict(request.user, 'view').filter(enabled=True).select_related(
            'object_type', 'reviewer_group',
        )
        if data.get('policy_id'):
            policies = policies.filter(pk__in=[policy.pk for policy in data['policy_id']])
        summary, rows = reports.status_report(
            request.user, policies, statuses=data.get('status'), mine=data.get('mine', False),
        )

        if request.GET.get('export') == 'csv':
            return reports.csv_response('review-status.csv', [
                _('Policy'), _('Control'), _('Object type'), _('Object'), _('Last reviewed'), _('Reviewed by'),
                _('Due'), _('Status'),
            ], [
                [row.policy.name, row.policy.control_reference, row.policy.object_type.name, str(row.object),
                 row.object.review_last.isoformat() if row.object.review_last else '', row.object.review_by or '',
                 row.object.review_due.isoformat(), row.get_status_display()]
                for row in rows[0:len(rows)]
            ])

        page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
        return render(request, 'netbox_reviews/status_report.html', {
            'form': form, 'summary': summary, 'page': page, 'mine': data.get('mine', False),
            'title': _('My Reviews') if self.mine_view else _('Review Status'),
        })


class FindingsReportView(ConditionalLoginRequiredMixin, View):
    """Open findings from every registered check."""

    def get(self, request):
        _require(request, 'netbox_reviews.view_riskexception')
        from .findings import all_checks

        keys = request.GET.getlist('check')
        rows = reports.finding_rows(request.user, keys=keys)
        if request.GET.get('export') == 'csv':
            return reports.csv_response('findings.csv', [
                _('Finding'), _('Key'), _('Object type'), _('Object'), _('Detail'),
            ], [
                [row.check.label, row.check.key, row.content_type.name, str(row.object), row.detail] for row in rows
            ])
        page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
        return render(request, 'netbox_reviews/findings_report.html', {
            'page': page, 'checks': all_checks(), 'selected': keys,
            'can_accept': request.user.has_perm('netbox_reviews.add_riskexception'),
        })


class AuditSummaryView(ConditionalLoginRequiredMixin, View):
    """One printable page for an audit period."""

    def get(self, request):
        _require(request, 'netbox_reviews.view_reviewpolicy', 'netbox_reviews.view_review',
                 'netbox_reviews.view_riskexception')
        form = forms.AuditPeriodForm(request.GET)
        form.is_valid()
        today = timezone.localdate()
        before = form.cleaned_data.get('before') or today
        after = form.cleaned_data.get('after') or before - timedelta(days=365)
        return render(request, 'netbox_reviews/audit_summary.html', {
            'form': form, 'after': after, 'before': before, 'today': today,
            **reports.audit_summary(request.user, after, before),
        })
