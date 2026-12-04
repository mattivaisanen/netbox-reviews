"""
Review status, computed in the database from the reviews table.

For each object a policy covers:

- last review: the newest Review of that object under that policy;
- due date: last review + the policy's interval, or the policy's "first
  review due" date if the object was never reviewed under it;
- status: Overdue once the due date has passed, Never reviewed if it has no
  review yet (and is not overdue), Due soon within the policy's "due soon"
  days, otherwise OK.

annotate() adds these as review_last, review_due and review_status to a
queryset of the covered objects, so lists can be filtered, counted and
paged by the database.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db.models import (
    Case, CharField, DateField, DateTimeField, ExpressionWrapper, OuterRef, Q, Subquery, Value, When,
)
from django.db.models.functions import Cast, Coalesce, TruncDate
from django.utils import timezone

from .choices import ReviewStatusChoices
from .filters import covered_objects
from .models import Review, ReviewPolicy


def annotate(policy, queryset=None, today=None):
    """The objects `policy` covers (narrowed to `queryset` if given), with
    review_last (datetime or None), review_by (reviewer name), review_due
    (date) and review_status."""
    today = today or timezone.localdate()
    covered = covered_objects(policy)
    if covered is None:
        return None
    if queryset is not None:
        covered = covered.filter(pk__in=queryset.values('pk'))
    last = Review.objects.filter(
        policy=policy, object_type_id=policy.object_type_id, object_id=OuterRef('pk'),
    ).order_by('-reviewed_at')
    tz = timezone.get_current_timezone()
    due = Coalesce(
        Cast(
            ExpressionWrapper(TruncDate('review_last', tzinfo=tz) + Value(policy.interval), output_field=DateTimeField()),
            DateField(),
        ),
        Value(policy.first_review_due, output_field=DateField()),
    )
    soon = today + timedelta(days=policy.due_soon_days)
    return covered.annotate(
        review_last=Subquery(last.values('reviewed_at')[:1]),
        review_by=Subquery(last.values('reviewer_name')[:1]),
    ).annotate(review_due=due).annotate(
        review_status=Case(
            When(review_due__lt=today, then=Value(ReviewStatusChoices.OVERDUE)),
            When(review_last__isnull=True, then=Value(ReviewStatusChoices.NEVER)),
            When(review_due__lte=soon, then=Value(ReviewStatusChoices.DUE_SOON)),
            default=Value(ReviewStatusChoices.OK),
            output_field=CharField(),
        )
    )


@dataclass
class ReviewState:
    """Where one object stands under one policy."""
    policy: ReviewPolicy
    last_review: Review | None
    due: date
    status: str

    @property
    def last_reviewed(self) -> datetime | None:
        return self.last_review.reviewed_at if self.last_review else None

    @property
    def reviewed_by(self):
        return self.last_review.reviewed_by if self.last_review else None

    def get_status_display(self):
        return dict(ReviewStatusChoices)[self.status]

    def get_status_color(self):
        return ReviewStatusChoices.colors.get(self.status)


def policies_for_type(model):
    """Enabled policies on this model's type."""
    from django.contrib.contenttypes.models import ContentType

    return ReviewPolicy.objects.filter(enabled=True, object_type=ContentType.objects.get_for_model(model))


def states_for(obj):
    """[ReviewState] for every enabled policy that covers `obj`."""
    states = []
    for policy in policies_for_type(type(obj)).select_related('object_type', 'reviewer_group'):
        rows = annotate(policy, type(obj).objects.filter(pk=obj.pk))
        row = rows.values('review_due', 'review_status').first() if rows is not None else None
        if row is None:
            continue
        last_review = Review.objects.filter(
            policy=policy, object_type_id=policy.object_type_id, object_id=obj.pk,
        ).select_related('reviewed_by').first()
        states.append(ReviewState(policy, last_review, row['review_due'], row['review_status']))
    return states


#
# Who may review
#

def _owner_field(model):
    return any(field.name == 'owner' for field in model._meta.concrete_fields)


def _owners_of(user):
    from users.models import Owner

    return Owner.objects.filter(Q(users=user) | Q(user_groups__in=user.groups.all())).values('pk')


def can_review(user, policy, obj):
    """
    May `user` record a review of `obj` under `policy`? They need the
    add-review permission, and must be in the policy's reviewer group or
    belong to the object's NetBox owner. With neither a group nor an owner
    set, the permission alone is enough.
    """
    if not user.is_authenticated or not user.has_perm('netbox_reviews.add_review'):
        return False
    if user.is_superuser:
        return True
    owner_id = getattr(obj, 'owner_id', None)
    if policy.reviewer_group_id is None and owner_id is None:
        return True
    if policy.reviewer_group_id and user.groups.filter(pk=policy.reviewer_group_id).exists():
        return True
    return bool(owner_id) and _owners_of(user).filter(pk=owner_id).exists()


def reviewable_q(user, policy, model):
    """A filter for the objects of `model` that `user` may review under
    `policy` (same rules as can_review, apart from the permission)."""
    if user.is_superuser:
        return Q()
    if policy.reviewer_group_id and user.groups.filter(pk=policy.reviewer_group_id).exists():
        return Q()
    if not _owner_field(model):
        return Q() if policy.reviewer_group_id is None else Q(pk__in=[])
    q = Q(owner__in=_owners_of(user))
    if policy.reviewer_group_id is None:
        q |= Q(owner__isnull=True)
    return q


def reviewers(policy, obj):
    """The users who may review `obj` under `policy` (for notices). Empty
    when nobody in particular is responsible."""
    from users.models import User

    q = Q(pk__in=[])
    if policy.reviewer_group_id:
        q |= Q(groups=policy.reviewer_group_id)
    owner = getattr(obj, 'owner', None)
    if owner is not None:
        q |= Q(pk__in=owner.users.values('pk')) | Q(groups__in=owner.user_groups.all())
    return User.objects.filter(q, is_active=True).distinct()
