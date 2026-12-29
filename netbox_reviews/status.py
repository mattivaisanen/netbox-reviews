"""
Review status, computed in the database from the review objects table,
and who may review what.

For each object a policy covers:

- last review: when the decisions of the newest review that decided the
  object under that policy were submitted. Open follow-ups do not matter:
  the object was reviewed;
- due date: last review + the policy's interval. If the object was never
  reviewed under it: the time set for the first review of its directory
  group plus the time to review, or else the policy's "first review due";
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
    Case,
    CharField,
    DateField,
    DateTimeField,
    ExpressionWrapper,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce, TruncDate
from django.utils import timezone

from .access import allowed
from .bundles import reviews_each_group
from .choices import DecisionChoices, ReviewStatusChoices, RoundStatusChoices
from .filters import covered_objects
from .models import Review, ReviewItem, ReviewPolicy


def _decided(policy):
    """Decided objects of submitted reviews under `policy`: what counts as reviewed."""
    return ReviewItem.objects.filter(
        policy=policy, object_type_id=policy.object_type_id, review__status__in=RoundStatusChoices.SUBMITTED,
    ).exclude(decision=DecisionChoices.PENDING)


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
    last = _decided(policy).filter(object_id=OuterRef('pk')).order_by('-review__submitted_at')
    tz = timezone.get_current_timezone()
    first_due = Value(policy.first_review_due, output_field=DateField())
    if reviews_each_group(policy):
        first_due = Coalesce(
            Cast(
                ExpressionWrapper(
                    TruncDate('group__first_review_at', tzinfo=tz) + Value(timedelta(days=policy.review_days)),
                    output_field=DateTimeField(),
                ),
                DateField(),
            ),
            first_due,
        )
    due = Coalesce(
        Cast(
            ExpressionWrapper(
                TruncDate('review_last', tzinfo=tz) + Value(policy.interval), output_field=DateTimeField(),
            ),
            DateField(),
        ),
        first_due,
    )
    soon = today + timedelta(days=policy.due_soon_days)
    return covered.annotate(
        review_last=Subquery(last.values('review__submitted_at')[:1]),
        review_by=Subquery(last.values('decided_by_name')[:1]),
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
    #: The object's newest decision in a submitted review (a ReviewItem), or None.
    last_review: ReviewItem | None
    due: date
    status: str
    #: The open review the object is in, if any (a ReviewItem of it).
    open_item: ReviewItem | None = None

    @property
    def last_reviewed(self) -> datetime | None:
        return self.last_review.review.submitted_at if self.last_review else None

    @property
    def reviewed_by(self):
        return self.last_review.decided_by if self.last_review else None

    def get_status_display(self):
        return dict(ReviewStatusChoices)[self.status]

    def get_status_color(self):
        return ReviewStatusChoices.colors.get(self.status)


def policies_for_type(model):
    """Enabled policies on this model's type."""
    from django.contrib.contenttypes.models import ContentType

    return ReviewPolicy.objects.filter(enabled=True, object_type=ContentType.objects.get_for_model(model))


def states_for(obj, user=None):
    """[ReviewState] for every enabled policy that covers `obj`. With `user`, only the policies
    and open reviews that user may view."""
    states = []
    policies = policies_for_type(type(obj)).select_related('object_type', 'reviewer_group')
    open_items = ReviewItem.objects.filter(review__status=RoundStatusChoices.OPEN)
    if user is not None:
        policies = policies.restrict(user, 'view')
        open_items = open_items.restrict(user, 'view')
    for policy in policies:
        rows = annotate(policy, type(obj).objects.filter(pk=obj.pk))
        row = rows.values('review_due', 'review_status').first() if rows is not None else None
        if row is None:
            continue
        last_review = _decided(policy).filter(object_id=obj.pk).select_related(
            'review', 'decided_by',
        ).order_by('-review__submitted_at').first()
        open_item = open_items.filter(
            policy=policy, object_type_id=policy.object_type_id, object_id=obj.pk,
        ).select_related('review').first()
        states.append(ReviewState(policy, last_review, row['review_due'], row['review_status'], open_item))
    return states


#
# Who may review
#

#: The permission to decide on objects (and to mark them reviewed).
DECIDE_PERM = 'netbox_reviews.change_reviewitem'


def _owner_field(model):
    return any(field.name == 'owner' for field in model._meta.concrete_fields)


def _owners_of(user):
    from users.models import Owner

    return Owner.objects.filter(Q(users=user) | Q(user_groups__in=user.groups.all())).values('pk')


def can_review(user, policy, obj):
    """
    May `user` mark `obj` reviewed under a one-object-per-review policy?
    They need the decide permission (change on review objects), and must be
    in the policy's reviewer group or belong to the object's NetBox owner.
    With neither a group nor an owner set, the permission alone is enough.
    """
    if not user.is_authenticated or not user.has_perm(DECIDE_PERM):
        return False
    if user.is_superuser:
        return True
    owner_id = getattr(obj, 'owner_id', None)
    if policy.reviewer_group_id is None and owner_id is None:
        return True
    if policy.reviewer_group_id and user.groups.filter(pk=policy.reviewer_group_id).exists():
        return True
    return bool(owner_id) and _owners_of(user).filter(pk=owner_id).exists()


def _review_q(user):
    """A filter for the reviews `user` is named a reviewer of (directly, by group or by owner)."""
    groups = user.groups.all()
    return (
        Q(reviewer=user) | Q(reviewer_group__in=groups) | Q(owner__in=_owners_of(user))
        | Q(policy__reviewer_group__in=groups)
    )


def _nobody_q():
    """Reviews that name no reviewer at all: anyone with the permission may decide."""
    return Q(reviewer__isnull=True, reviewer_group__isnull=True, owner__isnull=True,
             policy__reviewer_group__isnull=True)


def can_decide(user, review, item=None):
    """
    May `user` decide on objects of `review` (and complete it)? They need
    the decide permission (change on review objects) and must be one of the
    review's reviewers: its reviewer, a member of its reviewer group, of
    its NetBox owner or of the policy's reviewer group, or the owner of
    the object itself. A review that names nobody is open to anyone with
    the permission. Any one reviewer may complete the review.
    """
    if not user.is_authenticated or not user.has_perm(DECIDE_PERM):
        return False
    if user.is_superuser:
        return True
    if item is not None and not allowed(user, 'change', item):
        return False
    if Review.objects.filter(pk=review.pk).filter(_review_q(user) | _nobody_q()).exists():
        return True
    obj = item.object if item is not None else None
    owner_id = getattr(obj, 'owner_id', None)
    return bool(owner_id) and _owners_of(user).filter(pk=owner_id).exists()


def can_manage(user, review):
    """
    May `user` edit, cancel or reopen `review`? They need the change permission on
    it, and must be one of its reviewers (can_decide) or manage its policy
    (change on the policy). Editing follows the same rule as canceling
    because it can change who the reviewers are.
    """
    if not user.is_authenticated or not allowed(user, 'change', review):
        return False
    return can_decide(user, review) or allowed(user, 'change', review.policy)


def reviews_for(user, queryset=None):
    """The reviews (of `queryset`, default all) where `user` may decide."""
    queryset = Review.objects.all() if queryset is None else queryset
    if not user.has_perm(DECIDE_PERM):
        return queryset.none()
    if user.is_superuser:
        return queryset
    return queryset.filter(_review_q(user) | _nobody_q())


def can_review_bundle(user, policy, reviewer, reviewer_group, owner):
    """Will `user` be a reviewer of a review of `policy` that opens with these reviewers? Same rules
    as reviews_for."""
    if not user.has_perm(DECIDE_PERM):
        return False
    group_ids = {group.pk for group in (reviewer_group, policy.reviewer_group) if group is not None}
    if user.is_superuser or not (reviewer or group_ids or owner):
        return True
    return (
        reviewer == user
        or user.groups.filter(pk__in=group_ids).exists()
        or (owner is not None and _owners_of(user).filter(pk=owner.pk).exists())
    )


def _account_name(name):
    """'DOMAIN\\user' and 'user@domain' both give 'user', lowercase."""
    return (name or '').split('\\')[-1].split('@')[0].lower()


def is_self_review(user, obj):
    """True if `obj` is the user's own access. A model tells which account
    it is about with review_account_name() (directory memberships do)."""
    name = obj.review_account_name() if hasattr(obj, 'review_account_name') else ''
    return bool(name) and _account_name(name) == _account_name(user.get_username())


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


def review_reviewers(review):
    """The users named as reviewers of a review (for notices)."""
    from users.models import User

    q = Q(pk__in=[])
    if review.reviewer_id:
        q |= Q(pk=review.reviewer_id)
    for group_id in (review.reviewer_group_id, review.policy.reviewer_group_id):
        if group_id:
            q |= Q(groups=group_id)
    if review.owner is not None:
        q |= Q(pk__in=review.owner.users.values('pk')) | Q(groups__in=review.owner.user_groups.all())
    return User.objects.filter(q, is_active=True).distinct()
