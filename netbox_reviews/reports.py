"""
The data behind the audit reports. Views only render what is built here.

Users only ever see objects they may view (NetBox object permissions).
"""
import csv
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count
from django.http import HttpResponse
from django.utils import timezone

from . import findings
from .choices import ExceptionStatusChoices, ResultChoices, ReviewStatusChoices
from .models import Review, ReviewPolicy, RiskException, active_exceptions_q
from .status import annotate, reviewable_q


def visible(user, model):
    """The objects of `model` that `user` may view."""
    queryset = model.objects.all()
    return queryset.restrict(user, 'view') if hasattr(queryset, 'restrict') else queryset


def policy_objects(policy, user, statuses=None, mine=False):
    """The objects `policy` covers that `user` may view, annotated (see
    status.annotate), most urgent first."""
    model = policy.object_type.model_class()
    if model is None:
        return None
    rows = annotate(policy, visible(user, model))
    if rows is None:
        return None
    if mine:
        rows = rows.filter(reviewable_q(user, policy, model))
    if statuses:
        rows = rows.filter(review_status__in=statuses)
    return rows.order_by('review_due', 'pk')


def status_counts(rows):
    """{status: count} of an annotated queryset, every status present."""
    counts = dict.fromkeys(ReviewStatusChoices.values(), 0)
    for row in rows.order_by().values('review_status').annotate(n=Count('pk')):
        counts[row['review_status']] = row['n']
    return counts


@dataclass
class StatusRow:
    policy: ReviewPolicy
    object: object

    @property
    def status(self):
        return self.object.review_status

    def get_status_display(self):
        return dict(ReviewStatusChoices)[self.status]

    def get_status_color(self):
        return ReviewStatusChoices.colors.get(self.status)


class ChainedRows:
    """Rows from several policies' querysets as one sequence, so Django's
    Paginator can page through them without loading them all."""

    def __init__(self, parts):
        # [(policy, queryset)]
        self.parts = [(policy, rows, rows.count()) for policy, rows in parts]

    def __len__(self):
        return sum(count for _policy, _rows, count in self.parts)

    def count(self):
        return len(self)

    def __getitem__(self, index):
        if not isinstance(index, slice):
            return self[index:index + 1][0]
        start, stop = index.start or 0, index.stop if index.stop is not None else len(self)
        result = []
        offset = 0
        for policy, rows, count in self.parts:
            lo, hi = max(start - offset, 0), min(stop - offset, count)
            if lo < hi:
                result.extend(StatusRow(policy, obj) for obj in rows[lo:hi])
            offset += count
            if offset >= stop:
                break
        return result


def status_report(user, policies, statuses=None, mine=False):
    """(summary, rows): per-policy counts, and every matching row."""
    summary = []
    parts = []
    for policy in policies:
        rows = policy_objects(policy, user, mine=mine)
        if rows is None:
            continue
        counts = status_counts(rows)
        total = sum(counts.values())
        on_time = counts[ReviewStatusChoices.OK] + counts[ReviewStatusChoices.DUE_SOON]
        summary.append({
            'policy': policy,
            'counts': counts,
            'total': total,
            'on_time_percent': round(100 * on_time / total) if total else None,
        })
        parts.append((policy, rows.filter(review_status__in=statuses) if statuses else rows))
    return summary, ChainedRows(parts)


def finding_rows(user, keys=None):
    """[Finding] open in every check (or only `keys`)."""
    rows = []
    for check in findings.all_checks():
        if keys and check.key not in keys:
            continue
        rows.extend(findings.open_findings(check, user))
    return rows


def audit_summary(user, after, before):
    """Everything on the audit summary page, for reviews and exceptions
    between `after` and `before` (dates, inclusive)."""
    policies = ReviewPolicy.objects.restrict(user, 'view').filter(enabled=True).select_related('object_type')
    summary, _rows = status_report(user, policies)
    reviews = Review.objects.restrict(user, 'view').filter(
        reviewed_at__date__gte=after, reviewed_at__date__lte=before,
    )
    by_policy = dict(reviews.order_by().values_list('policy').annotate(n=Count('pk')))
    for entry in summary:
        entry['reviews_in_period'] = by_policy.get(entry['policy'].pk, 0)
    results = dict.fromkeys(ResultChoices.values(), 0)
    results.update(dict(reviews.order_by().values_list('result').annotate(n=Count('pk'))))

    today = timezone.localdate()
    exceptions = RiskException.objects.restrict(user, 'view')
    active = exceptions.filter(active_exceptions_q(today))
    exception_counts = {
        ExceptionStatusChoices.ACTIVE: active.count(),
        ExceptionStatusChoices.EXPIRED: exceptions.filter(closed_at__isnull=True, expires__lt=today).count(),
        'accepted_in_period': exceptions.filter(accepted_at__date__gte=after, accepted_at__date__lte=before).count(),
        'closed_in_period': exceptions.filter(closed_at__date__gte=after, closed_at__date__lte=before).count(),
        'expiring_30': active.filter(expires__lte=today + timedelta(days=30)).count(),
        'blanket': active.filter(finding='').count(),
    }
    check_counts = [
        {'check': check, 'open': len(findings.open_findings(check, user))} for check in findings.all_checks()
    ]
    return {
        'policies': summary,
        'reviews_total': reviews.count(),
        'results': [(ResultChoices.colors.get(key), label, results.get(key, 0)) for key, label in ResultChoices],
        'exceptions': exception_counts,
        'checks': check_counts,
    }


def csv_response(filename, header, rows):
    """A CSV download."""
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(header)
    writer.writerows(rows)
    return response
