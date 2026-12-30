"""
The reviews to expect: what the dashboard widget lists.

- Open reviews, with their due date. They are always listed.
- Policies that review each object separately have no review to open, so each
  is one row, dated by the first object due in the period.
- Reviews that wait for follow-ups, with the date their decisions were submitted.
- Planned reviews: those the schedule (bundles.open_due_reviews) opens in the
  period, with their opening date.

The rows are sorted by that date, earliest first.

Users only see reviews, policies and objects they may view.
"""
import re
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Max, Min
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from .bundles import bundle_keys, bundle_object, bundle_reviewers, next_due, review_name, reviews_each_group
from .choices import RoundStatusChoices
from .filters import policy_problem
from .models import DirectoryGroup, Review, ReviewPolicy
from .reports import policy_objects, visible
from .status import can_review_bundle, reviews_for

#: What a row is, and so what its date means.
OPEN, FOLLOW_UP, PLANNED = range(3)


@dataclass(frozen=True)
class Status:
    """How a row's status is drawn: an icon in a colored badge, explained when pointed at."""
    label: str
    meaning: str
    color: str
    icon: str


def _status(name):
    """The status called `name`. A function, so that the texts are in the user's language."""
    return {
        'overdue': Status(_('Overdue'), _('The due date has passed.'), 'red', 'alert'),
        'due_soon': Status(_('Due soon'), _('The due date is near.'), 'yellow', 'clock-alert-outline'),
        'open': Status(_('Open'), _('The review can be completed now.'), 'blue', 'clipboard-text-outline'),
        'follow_up': Status(
            _('Follow-ups open'), _('The decisions are submitted, but follow-ups are not closed yet.'), 'orange',
            'flag-outline',
        ),
        'planned': Status(_('Planned'), _('The review opens on this date.'), 'cyan', 'calendar-clock'),
    }[name]


@dataclass
class UpcomingReview:
    """One row of the widget."""
    name: str
    url: str
    date: date
    status: Status
    section: int = OPEN

    @property
    def title(self):
        """The name without the month that reviews get at the end of it: the row has a date already."""
        return re.sub(r' \d{4}-\d{2}$', '', self.name)

    @property
    def date_label(self):
        """What the date means."""
        return {OPEN: _('Due'), FOLLOW_UP: _('Submitted'), PLANNED: _('Opens')}[self.section]


def _due_status(due, policy, today):
    """The status of something open that is due on `due`."""
    if due < today:
        return _status('overdue')
    if due <= today + timedelta(days=policy.due_soon_days):
        return _status('due_soon')
    return _status('open')


def _started_reviews(user, policies, mine, today):
    """Open reviews, and submitted ones that wait for follow-ups."""
    reviews = Review.objects.restrict(user, 'view').filter(
        status__in=(RoundStatusChoices.OPEN, RoundStatusChoices.FOLLOW_UP),
    )
    if policies is not None:
        reviews = reviews.filter(policy__in=policies)
    if mine:
        reviews = reviews_for(user, reviews)
    rows = []
    for review in reviews.select_related('policy'):
        if review.is_open:
            section, day = OPEN, review.due_date
            status = _due_status(day, review.policy, today)
        else:
            # The due date no longer matters: the objects are reviewed.
            section, day = FOLLOW_UP, timezone.localdate(review.submitted_at)
            status = _status('follow_up')
        rows.append(UpcomingReview(review.name, review.get_absolute_url(), day, status, section=section))
    return rows


def _objects_due(user, policy, mine, today, until):
    """The row of a policy that reviews each object separately, or None if nothing is due."""
    rows = policy_objects(policy, user, mine=mine)
    if rows is None:
        return None
    first = rows.order_by().filter(review_due__lte=until).aggregate(first=Min('review_due'))['first']
    if first is None:
        return None
    url = reverse('plugins:netbox_reviews:status_report') + f'?policy_id={policy.pk}'
    return UpcomingReview(
        policy.name, f'{url}&mine=on' if mine else url, first, _due_status(first, policy, today),
    )


def _planned_reviews(user, policy, mine, today, until):
    """The reviews the schedule opens for `policy` until `until`."""
    model = policy.object_type.model_class()
    if model is None or policy_problem(policy):
        return []
    # One query each for all bundles, as a policy can have many.
    open_keys = set(policy.reviews.filter(status=RoundStatusChoices.OPEN).values_list('bundle_key', flat=True))
    submitted = dict(
        policy.reviews.filter(status__in=RoundStatusChoices.SUBMITTED).order_by().values('bundle_key')
        .annotate(last=Max('submitted_at')).values_list('bundle_key', 'last')
    )
    first_times = {}
    if reviews_each_group(policy):
        first_times = {
            f'group:{pk}': first
            for pk, first in DirectoryGroup.objects.filter(first_review_at__isnull=False)
            .values_list('pk', 'first_review_at')
        }

    planned = []
    for key in bundle_keys(policy, visible(user, model)):
        if key in open_keys:
            continue
        first = first_times.get(key)
        opens = next_due(policy, submitted.get(key), first) - timedelta(days=policy.review_days)
        # What should be open already opens at the next daily run, but never before the group's set time.
        opens = max(opens, today, timezone.localdate(first) if first else today)
        if opens > until:
            continue
        bundle, bundle_repr = bundle_object(policy, key)
        # The name shows what the review is about, so that must be visible too.
        if bundle is not None and not visible(user, type(bundle)).filter(pk=bundle.pk).exists():
            continue
        if mine and not can_review_bundle(user, policy, *bundle_reviewers(policy, bundle)):
            continue
        planned.append(UpcomingReview(
            review_name(policy, bundle_repr, opens), policy.get_absolute_url(), opens, _status('planned'),
            section=PLANNED,
        ))
    return planned


def upcoming_reviews(user, days, policy_ids=(), mine=False):
    """[UpcomingReview]: what is open, what waits for follow-ups and what opens in the next `days` days,
    earliest date first."""
    today = timezone.localdate()
    until = today + timedelta(days=days)
    policies = ReviewPolicy.objects.restrict(user, 'view').select_related('object_type', 'reviewer_group')
    if policy_ids:
        policies = policies.filter(pk__in=policy_ids)

    # Started reviews stay listed when their policy is disabled, or hidden from the user.
    rows = _started_reviews(user, policies if policy_ids else None, mine, today)
    for policy in policies.filter(enabled=True):
        if policy.per_object:
            row = _objects_due(user, policy, mine, today, until)
            if row is not None:
                rows.append(row)
        else:
            rows.extend(_planned_reviews(user, policy, mine, today, until))
    return sorted(rows, key=lambda row: (row.date, row.name))
