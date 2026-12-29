from datetime import timedelta

from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import View

from utilities.views import ConditionalLoginRequiredMixin

from .. import forms, reports, tables
from ..choices import ReviewStatusChoices, RoundStatusChoices
from ..models import Review, ReviewPolicy
from ..models.reviews import BUNDLE_OBJECT
from ..status import reviews_for
from .reviews import with_progress
from .utils import PAGE_SIZE, require


class MyReviewsView(ConditionalLoginRequiredMixin, View):
    """
    What the user has to review: open reviews where they may decide and
    reviews that wait for follow-ups, with progress, then single objects due under one-object-per-review policies.
    """

    def get(self, request):
        require(request, 'netbox_reviews.view_reviewpolicy')
        reviews = with_progress(reviews_for(
            request.user, Review.objects.restrict(request.user, 'view').filter(
                status__in=(RoundStatusChoices.OPEN, RoundStatusChoices.FOLLOW_UP),
            ),
        ).select_related('policy', 'reviewer', 'reviewer_group', 'owner')).order_by(
            # Reviews that still need decisions first ("open" sorts after "follow_up").
            '-status', 'due_date', 'pk',
        )
        table = tables.ReviewTable(reviews, exclude=('completed_at', 'completed_by'))
        table.configure(request)

        policies = ReviewPolicy.objects.restrict(request.user, 'view').filter(
            enabled=True, bundle_by=BUNDLE_OBJECT,
        ).select_related('object_type', 'reviewer_group')
        statuses = [ReviewStatusChoices.OVERDUE, ReviewStatusChoices.DUE_SOON, ReviewStatusChoices.NEVER]
        _summary, rows = reports.status_report(request.user, policies, statuses=statuses, mine=True)
        page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
        return render(request, 'netbox_reviews/my_reviews.html', {
            'table': table, 'review_count': reviews.count(), 'page': page,
        })


class StatusReportView(ConditionalLoginRequiredMixin, View):
    """Review Status: per policy, which objects are OK, due soon, overdue or never reviewed."""

    def get(self, request):
        require(request, 'netbox_reviews.view_reviewpolicy')
        form = forms.StatusFilterForm(request.user, request.GET)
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
            'title': _('Review Status'),
        })


class AuditSummaryView(ConditionalLoginRequiredMixin, View):
    """Every review in a period, for an auditor: a printable page, Excel, CSV or an audit pack (ZIP)."""

    def get(self, request):
        require(request, 'netbox_reviews.view_reviewpolicy', 'netbox_reviews.view_review')
        form = forms.AuditPeriodForm(request.user, request.GET)
        form.is_valid()
        data = getattr(form, 'cleaned_data', {})
        today = timezone.localdate()
        before = data.get('before') or today
        after = data.get('after') or before - timedelta(days=365)
        control, source = data.get('control') or '', data.get('source')
        period = f'{after:%Y%m%d}-{before:%Y%m%d}'

        export = request.GET.get('export')
        if export == 'pack':
            return reports.file_response(
                f'audit-pack-{period}.zip', reports.audit_pack(request.user, after, before, control, source),
                'application/zip',
            )
        if export in ('csv', 'xlsx'):
            reviews = reports.audit_reviews(request.user, after, before, control, source)
            if export == 'xlsx' and reports.excel_available():
                return reports.file_response(f'audit-summary-{period}.xlsx', reports.workbook_bytes(
                    [(_('From'), after), (_('Until'), before)],
                    [(_('Reviews'), reports.AUDIT_HEADER, list(reports.audit_rows(reviews)))],
                ), reports.XLSX_TYPE)
            return reports.csv_response(f'audit-summary-{period}.csv', reports.AUDIT_HEADER,
                                        reports.audit_rows(reviews))
        return render(request, 'netbox_reviews/audit_summary.html', {
            'form': form, 'after': after, 'before': before, 'today': today, 'excel': reports.excel_available(),
            **reports.audit_summary(request.user, after, before, control, source),
        })
