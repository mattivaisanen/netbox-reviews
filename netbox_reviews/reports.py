"""
The data behind the reports. Views only render what is built here.

- Review Status: where each object stands under each policy (what is due).
- Review report: one review as audit evidence (what was reviewed, when,
  by whom, and what came of it), as a printable page, CSV or Excel.
- Audit Summary: every review in a period, with an audit pack (ZIP).

Users only ever see objects they may view (NetBox object permissions).
"""
import csv
import hashlib
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

from django.db.models import Count, Q
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from .choices import (
    DecisionChoices,
    EventActionChoices,
    FollowUpChoices,
    ReviewStatusChoices,
    RoundStatusChoices,
    ScopeChoices,
)
from .filters import policy_problem
from .models import Review, ReviewPolicy
from .settings import get_setting
from .status import annotate, reviewable_q

XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def visible(user, model):
    """The objects of `model` that `user` may view."""
    queryset = model.objects.all()
    return queryset.restrict(user, 'view') if hasattr(queryset, 'restrict') else queryset


#
# Review Status
#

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
    for row in rows.order_by().values('review_status').annotate(n=Count('pk', distinct=True)):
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
    """(summary, rows): per-policy counts, and every matching row. A policy that cannot find its
    objects is in the summary with its 'problem', so it never just looks finished."""
    summary = []
    parts = []
    for policy in policies:
        rows = policy_objects(policy, user, mine=mine)
        counts = status_counts(rows) if rows is not None else dict.fromkeys(ReviewStatusChoices.values(), 0)
        total = sum(counts.values())
        on_time = counts[ReviewStatusChoices.OK] + counts[ReviewStatusChoices.DUE_SOON]
        summary.append({
            'policy': policy,
            'problem': policy_problem(policy),
            'counts': counts,
            'total': total,
            'on_time_percent': round(100 * on_time / total) if total else None,
        })
        if rows is not None:
            parts.append((policy, rows.filter(review_status__in=statuses) if statuses else rows))
    return summary, ChainedRows(parts)


#
# Values in reports
#

def excel_available():
    """Excel downloads need openpyxl, an optional dependency."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return False
    return True


#: A cell starting with one of these is run as a formula by Excel and LibreOffice.
FORMULA_START = ('=', '+', '-', '@', '\t', '\r')


def csv_safe(value):
    """A CSV cell that opens as text, never as a formula: a leading ' before a risky first character."""
    if value is None:
        return ''
    return f"'{value}" if isinstance(value, str) and value.startswith(FORMULA_START) else value


def _csv_text(header, rows):
    buffer = io.StringIO()
    # A byte order mark so Excel opens UTF-8 text correctly.
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow([csv_safe(str(cell)) for cell in header])
    writer.writerows([csv_safe(value) for value in row] for row in rows)
    return buffer.getvalue()


def _local(value):
    """Datetimes in NetBox's time zone without tz info (Excel has none)."""
    if isinstance(value, datetime):
        # Already-converted (naive) values are kept as they are.
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.replace(tzinfo=None, microsecond=0)
    return value


def as_text(value):
    """A report value as text, for the printable page and the checksum."""
    if value is None:
        return ''
    if isinstance(value, datetime):
        return _local(value).strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def filename(*parts, extension):
    return '-'.join(slugify(str(part)) for part in parts if part) + f'.{extension}'


#
# One review
#

def report_id(review):
    """A short ID printed on every page, so a printed copy can be found again."""
    return f'RV-{review.pk:06d}'


def reviewers_text(review):
    names = [str(person) for person in (review.reviewer, review.reviewer_group, review.owner) if person]
    if review.policy.reviewer_group and review.policy.reviewer_group != review.reviewer_group:
        names.append(str(review.policy.reviewer_group))
    return ', '.join(names) or _('All users with permission to review')


def review_summary(review):
    """(label, value): what was reviewed."""
    policy = review.policy
    return (
        (_('Report ID'), report_id(review)),
        (_('Review'), review.name),
        (_('Policy'), policy.name),
        (_('Control reference'), policy.control_reference),
        (_('Object type'), policy.object_type.name if policy.object_type_id else ''),
        (_('Filter'), policy.filter or _('All objects of the type')),
        (_('Grouped by'), review.bundle_repr),
        (_('Objects'), review.items.count()),
        (_('Data as of'), review.data_as_of),
        (_('Reviewers'), reviewers_text(review)),
        (_('Status'), review.get_status_display()),
    )


def review_timeline(review):
    """(step, date, by): when it happened and who did it."""
    steps = [(_('Opened'), review.created, review.opened_by), (_('Due'), review.due_date, '')]
    steps += [
        (_('Reopened'), event.time, event.actor_name)
        for event in review.events.filter(action=EventActionChoices.REOPENED)
    ]
    if review.status in RoundStatusChoices.SUBMITTED:
        late = review.days_late
        timing = _('on time') if not late else _('{days} days late').format(days=late)
        if review.completed_at == review.submitted_at:
            steps.append((f"{_('Completed')} ({timing})", review.completed_at, review.completed_by))
        else:
            # Follow-ups were left: the reviewers were done before the review was.
            steps.append((f"{_('Decisions submitted')} ({timing})", review.submitted_at, review.submitted_by))
            if review.completed_at:
                steps.append((_('Completed'), review.completed_at, review.completed_by))
    elif review.status == RoundStatusChoices.CANCELLED:
        steps.append((_('Canceled'), review.last_updated, review.completed_by))
    return steps


def review_outcome(review):
    """(label, count): what came of it."""
    counts = review.counts()
    rows = [(label, counts[value]) for value, label in DecisionChoices if value != DecisionChoices.PENDING]
    rows.append((_('Deleted or removed before the decision'), counts['deleted']))
    rows.append((_('Pending'), counts['pending']))
    rows.append((_('Follow-ups open'), counts['follow_up_open']))
    return rows


PROOF_HEADER = (_lazy('File'), _lazy('Size (bytes)'), _lazy('Added by'), _lazy('Added'), 'SHA-256')


def proof_rows(review):
    """One row per file added as proof."""
    return [
        (proof.name, proof.size, proof.added_by, _local(proof.added_at), proof.sha256) for proof in review.proof.all()
    ]


def _follow_up_text(item):
    if item.follow_up == FollowUpChoices.OPEN:
        return _('Open')
    if item.follow_up == FollowUpChoices.DONE:
        return f'{as_text(item.follow_up_at)} {item.follow_up_by}: {item.follow_up_note}'
    return ''


def fact_labels(review):
    """The labels of the facts copied for each object (the same for all objects of a review)."""
    first = review.items.exclude(facts=[]).first()
    return [label for label, _value in (first.facts if first else ())]


def item_header(review):
    return (
        _('Object'), _('Object type'), _('ID'), *fact_labels(review), _('Scope'), _('Checklist'), _('Decision'),
        _('Comment'), _('Decided by'), _('Decided at'), _('Changes'), _('Follow-up'),
    )


def item_rows(review):
    """One row per object, in the same columns in every format."""
    labels = fact_labels(review)
    items = review.items.select_related('object_type').order_by('object_repr', 'pk')
    for item in items:
        facts = dict(item.facts or ())
        yield (
            item.object_repr, item.object_type.name, item.object_id, *[facts.get(label, '') for label in labels],
            item.get_scope_state_display() if item.scope_state != ScopeChoices.IN_SCOPE else '',
            item.checks_summary(), item.get_decision_display(), item.comment, item.decided_by_name,
            _local(item.decided_at), item.change_count or '', _follow_up_text(item),
        )


def checklist_rows(review):
    """(header, rows): one column per checklist item, for Excel's Checklist sheet."""
    header = (_('Object'), *review.checklist)
    labels = {'pass': _('Pass'), 'fail': _('Fail'), 'na': _('Not applicable')}
    rows = []
    for item in review.items.order_by('object_repr', 'pk'):
        answers = {check['check']: labels.get(check['result'], check['result']) for check in item.checks}
        rows.append((item.object_repr, *[answers.get(check, '') for check in review.checklist]))
    return header, rows


def checksum(rows):
    """SHA-256 of the object rows as text: a printed copy can be matched to the data later."""
    digest = hashlib.sha256()
    for row in rows:
        digest.update('\t'.join(as_text(value) for value in row).encode())
        digest.update(b'\n')
    return digest.hexdigest()


def review_report_context(review, user):
    """Everything on the printable review report."""
    rows = list(item_rows(review))
    return {
        'object': review,
        'report_id': report_id(review),
        'summary': [(label, as_text(value)) for label, value in review_summary(review)],
        'timeline': [(step, as_text(when), by) for step, when, by in review_timeline(review)],
        'outcome': review_outcome(review),
        'header': item_header(review),
        'rows': [[as_text(value) for value in row] for row in rows],
        'decision_column': len(item_header(review)) - 6,
        'proof_header': PROOF_HEADER,
        'proof': [[as_text(value) for value in row] for row in proof_rows(review)],
        'events': review.events.all(),
        'checksum': checksum(rows),
        'generated': timezone.now(),
        'generated_by': user.get_username() if user else '',
        'signature_lines': get_setting('signature_lines'),
    }


def review_report_html(review, user):
    return render_to_string('netbox_reviews/review_report.html', review_report_context(review, user))


def review_csv(review):
    """The object rows as CSV text."""
    return _csv_text(item_header(review), item_rows(review))


def review_xlsx(review):
    """The review as an Excel workbook: Summary, Objects, Checklist, Proof and Audit trail sheets."""
    summary = [*review_summary(review), ('', '')]
    summary += [(step, when if not by else f'{as_text(when)} ({by})') for step, when, by in review_timeline(review)]
    summary += [('', ''), *review_outcome(review)]
    if review.closing_comment:
        summary.append((_('Closing comment'), review.closing_comment))
    rows = list(item_rows(review))
    summary.append((_('Checksum (SHA-256)'), checksum(rows)))
    check_header, check_rows = checklist_rows(review)
    sheets = [
        (_('Objects'), item_header(review), rows),
        (_('Audit trail'), (_('Time'), _('By'), _('Action'), _('Detail')), [
            (_local(event.time), event.actor_name, event.get_action_display(), event.detail)
            for event in review.events.all()
        ]),
    ]
    if proof := proof_rows(review):
        sheets.insert(1, (_('Proof'), PROOF_HEADER, proof))
    if review.checklist:
        sheets.insert(1, (_('Checklist'), check_header, check_rows))
    return workbook_bytes(summary, sheets)


#
# Audit Summary
#

def audit_reviews(user, after, before, control='', source=None):
    """Reviews submitted in the period, or opened in it and still open, that `user` may view, with
    counts per decision."""
    reviews = Review.objects.restrict(user, 'view').filter(
        Q(submitted_at__date__gte=after, submitted_at__date__lte=before)
        | Q(created__date__gte=after, created__date__lte=before, status=RoundStatusChoices.OPEN)
    ).exclude(bundle_key__startswith='object:').select_related('policy')
    if control:
        reviews = reviews.filter(policy__control_reference__icontains=control)
    if source is not None:
        reviews = reviews.filter(policy__directory_groups__source=source).distinct()
    counts = {
        f'n_{value}': Count('items', filter=Q(items__decision=value)) for value in DecisionChoices.values()
    }
    return reviews.annotate(
        item_count=Count('items'), follow_ups=Count('items', filter=Q(items__follow_up=FollowUpChoices.OPEN)),
        **counts,
    ).order_by('policy__name', 'submitted_at', 'pk')


AUDIT_HEADER = (
    'Review', 'Policy', 'Control', 'Bundle', 'Objects', 'Opened', 'Due', 'Submitted', 'Submitted by',
    'Completed', 'Completed by', 'On time', 'Approve', 'Corrected', 'Issue found', 'Remove',
    'Follow-ups open', 'Report ID',
)


def audit_rows(reviews):
    for review in reviews:
        on_time = review.completed_on_time
        yield (
            review.name, review.policy.name, review.policy.control_reference, review.bundle_repr, review.item_count,
            _local(review.created), review.due_date, _local(review.submitted_at), review.submitted_by,
            _local(review.completed_at), review.completed_by,
            '' if on_time is None else (_('Yes') if on_time else _('No')),
            review.n_approve, review.n_corrected, review.n_issue, review.n_remove, review.follow_ups,
            report_id(review),
        )


def audit_summary(user, after, before, control='', source=None):
    """Everything on the audit summary page."""
    policies = ReviewPolicy.objects.restrict(user, 'view').filter(enabled=True).select_related('object_type')
    if control:
        policies = policies.filter(control_reference__icontains=control)
    summary, _rows = status_report(user, policies)
    reviews = list(audit_reviews(user, after, before, control, source))
    one_object = Review.objects.restrict(user, 'view').filter(
        bundle_key__startswith='object:', submitted_at__date__gte=after, submitted_at__date__lte=before,
    )
    completed = [review for review in reviews if review.status == RoundStatusChoices.COMPLETED]
    return {
        'policies': summary,
        'reviews': reviews,
        'totals': {
            'reviews': len(reviews),
            'completed': len(completed),
            'waiting': sum(1 for review in reviews if review.status == RoundStatusChoices.FOLLOW_UP),
            'on_time': sum(1 for review in completed if review.completed_on_time),
            'objects': sum(review.item_count for review in reviews),
            'follow_ups': sum(review.follow_ups for review in reviews),
            'one_object': one_object.count(),
        },
    }


def audit_pack(user, after, before, control='', source=None):
    """A ZIP: the summary (CSV, Excel if available) and every review's report (printable HTML, CSV, Excel)."""
    reviews = list(audit_reviews(user, after, before, control, source))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as pack:
        pack.writestr('audit-summary.csv', _csv_text(
            AUDIT_HEADER, ([as_text(value) for value in row] for row in audit_rows(reviews)),
        ))
        if excel_available():
            pack.writestr('audit-summary.xlsx', workbook_bytes(
                [(_('From'), after), (_('Until'), before), (_('Reviews'), len(reviews))],
                [(_('Reviews'), AUDIT_HEADER, list(audit_rows(reviews)))],
            ))
        for review in reviews:
            base = f'reviews/{report_id(review)}-{slugify(review.name)[:60]}'
            pack.writestr(f'{base}.html', review_report_html(review, user))
            pack.writestr(f'{base}.csv', review_csv(review))
            if excel_available():
                pack.writestr(f'{base}.xlsx', review_xlsx(review))
    return buffer.getvalue()


#
# File formats
#

def csv_response(name, header, rows):
    """A CSV download."""
    return file_response(name, _csv_text(header, rows), 'text/csv; charset=utf-8')


def file_response(name, content, content_type):
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    return response


def workbook_bytes(summary, sheets):
    """An Excel workbook: a Summary sheet of (label, value), then (title, header, rows) sheets."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = str(_('Summary'))
    for label, value in summary:
        sheet.append((str(label), '' if value is None else _local(value) if isinstance(value, datetime) else value))
        sheet.cell(row=sheet.max_row, column=1).font = Font(bold=True)
    sheet.column_dimensions['A'].width = 26
    sheet.column_dimensions['B'].width = 70

    for title, header, rows in sheets:
        sheet = workbook.create_sheet(str(title)[:31])
        sheet.append([str(cell) for cell in header])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in rows:
            sheet.append(['' if value is None else value for value in row])
        for index, heading in enumerate(header, start=1):
            letter = get_column_letter(index)
            sheet.column_dimensions[letter].width = max(12, min(len(str(heading)) + 2, 50))
            for cell in sheet[letter][1:]:
                if isinstance(cell.value, datetime):
                    cell.number_format = 'yyyy-mm-dd hh:mm'
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions

    # openpyxl reads text starting with = as a formula.
    for sheet in workbook:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == 'f':
                    cell.data_type = 's'

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
