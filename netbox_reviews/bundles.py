"""
Bundling objects into reviews, and opening reviews.

A policy's `bundle_by` decides which objects are reviewed together:

- '' (BUNDLE_ALL): every object the policy covers, in one review;
- 'object' (BUNDLE_OBJECT): one object per review, recorded at once with
  "Mark Reviewed" (the plugin's behaviour before reviews had rounds);
- a foreign key name, e.g. 'site', 'owner' or 'group': one review per
  value of that field. Objects with the field empty share one review.

Each bundle has a key, unique within its policy, that names it in
Review.bundle_key: '' for BUNDLE_ALL, otherwise '<field>:<pk>' or
'<field>:none'.
"""
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from .access import check_saved
from .choices import EventActionChoices, RoundStatusChoices
from .filters import covered_objects, policy_problem
from .models import DirectoryGroup, DirectoryMembership, Review, ReviewEvent, ReviewItem
from .models.reviews import BUNDLE_ALL, BUNDLE_OBJECT
from .redact import is_secret

#: Fields shown to reviewers when a policy names no columns, if the model has them.
DEFAULT_COLUMNS = ('status', 'role', 'site', 'cluster', 'tenant', 'platform', 'owner')

#: Foreign keys never offered for bundling (bookkeeping, not ownership).
SKIPPED_FIELDS = {'object_type', 'content_type', 'assigned_object_type', 'termination_type', 'parent'}


def bundle_fields(model):
    """[(field name, label)]: the foreign keys objects of `model` can be bundled by."""
    fields = []
    for field in model._meta.concrete_fields:
        if not isinstance(field, models.ForeignKey) or field.name in SKIPPED_FIELDS:
            continue
        if field.related_model is ContentType or issubclass(field.related_model, ContentType):
            continue
        fields.append((field.name, str(field.verbose_name).capitalize()))
    return sorted(fields, key=lambda pair: pair[1])


def bundle_choices(model):
    """Choices for the policy form's "One review per" field."""
    return [
        (BUNDLE_OBJECT, _('Object (each object separately)')),
        (BUNDLE_ALL, _('Policy (all objects together)')),
        *bundle_fields(model),
    ]


def default_bundle_by(model):
    """New policies bundle by owner where the model has one, else review everything together."""
    return 'owner' if 'owner' in dict(bundle_fields(model)) else BUNDLE_ALL


#
# Bundle keys
#

def key_for(policy, obj):
    """The bundle key of one object under `policy`."""
    if policy.bundle_by == BUNDLE_ALL:
        return ''
    if policy.bundle_by == BUNDLE_OBJECT:
        return f'object:{obj.pk}'
    value = getattr(obj, f'{policy.bundle_by}_id', None)
    return f'{policy.bundle_by}:{value if value is not None else "none"}'


def bundle_keys(policy, objects=None):
    """The keys of every bundle the policy's objects fall into today (only those in `objects`, if given)."""
    covered = covered_objects(policy)
    if covered is None:
        return []
    if objects is not None:
        covered = covered.filter(pk__in=objects.values('pk'))
    if policy.bundle_by == BUNDLE_ALL:
        return [''] if covered.exists() else []
    if policy.bundle_by == BUNDLE_OBJECT:
        return [f'object:{pk}' for pk in covered.values_list('pk', flat=True)]
    values = covered.order_by().values_list(policy.bundle_by, flat=True).distinct()
    return [f'{policy.bundle_by}:{value if value is not None else "none"}' for value in values]


def objects_in_bundle(policy, key):
    """
    The objects the policy covers in one bundle (a queryset, or None if the
    type is gone). The key alone names the bundle: an open review keeps its
    key when the policy's bundle_by changes.
    """
    covered = covered_objects(policy)
    if covered is None or not key:
        return covered
    field, _sep, value = key.partition(':')
    if field == BUNDLE_OBJECT:
        return covered.filter(pk=value)
    if value == 'none':
        return covered.filter(**{f'{field}__isnull': True})
    return covered.filter(**{field: value})


def bundle_object(policy, key):
    """(the object a bundle is named after or None, its display text)."""
    if not key:
        return None, ''
    field, _sep, value = key.partition(':')
    model = policy.object_type.model_class()
    if field == BUNDLE_OBJECT:
        related = model
    else:
        try:
            related = model._meta.get_field(field).related_model
        except Exception:
            return None, key
        if value == 'none':
            label = model._meta.get_field(field).verbose_name
            return None, _('(no {field})').format(field=label)
    obj = related.objects.filter(pk=value).first()
    return obj, str(obj)[:200] if obj is not None else key


#
# What reviewers see of each object
#

def _display(obj, name):
    """A field's value as text, choice labels included."""
    display = getattr(obj, f'get_{name}_display', None)
    value = display() if callable(display) else getattr(obj, name, None)
    return '' if value is None else str(value)


def columns_for(policy, model):
    """The field names shown for each object: the policy's, or a default for the type."""
    names = {field.name for field in model._meta.concrete_fields if not is_secret(field.name)}
    if policy.columns:
        return [name for name in policy.columns if name in names]
    return [name for name in DEFAULT_COLUMNS if name in names]


def facts_for(policy, obj):
    """[[label, value]] of an object as it reads now. A model can give its own with review_facts()."""
    if hasattr(obj, 'review_facts') and not policy.columns:
        return [[str(label), '' if value is None else str(value)] for label, value in obj.review_facts()]
    model = type(obj)
    return [
        [str(model._meta.get_field(name).verbose_name).capitalize(), _display(obj, name)]
        for name in columns_for(policy, model)
    ]


#
# Opening reviews
#

def bundle_reviewers(policy, bundle):
    """Who reviews a bundle: (user, group, NetBox owner). The bundle's own
    reviewer settings (e.g. on a directory group) and owner come first."""
    from users.models import Owner

    reviewer = getattr(bundle, 'reviewer', None)
    group = getattr(bundle, 'reviewer_group', None) or policy.reviewer_group
    if isinstance(bundle, Owner):
        owner = bundle
    else:
        owner = getattr(bundle, 'owner', None)
    return reviewer, group, owner


def review_name(policy, bundle_repr, day):
    """The name a review gets when it opens on `day`."""
    return f'{policy.name}: {bundle_repr} {day:%Y-%m}' if bundle_repr else f'{policy.name} {day:%Y-%m}'


def reviews_each_group(policy):
    """True if each directory group gets its own review, so it can have its own first review."""
    return policy.bundle_by == 'group' and policy.object_type.model_class() is DirectoryMembership


def _first_review_at(policy, key):
    """When the first review of a directory group's bundle opens, if that was set for the group."""
    if not reviews_each_group(policy) or not key.startswith('group:'):
        return None
    value = key.partition(':')[2]
    if value == 'none':
        return None
    return DirectoryGroup.objects.filter(pk=value).values_list('first_review_at', flat=True).first()


def due_date_for(policy, key, today=None):
    """When the next review of a bundle is due: the last submitted review
    plus the interval. Without one, the time set for the directory group plus
    the time to review, or else the policy's first review date."""
    last = Review.objects.filter(
        policy=policy, bundle_key=key, status__in=RoundStatusChoices.SUBMITTED,
    ).order_by('-submitted_at').first()
    return next_due(policy, last.submitted_at if last else None, None if last else _first_review_at(policy, key))


def next_due(policy, submitted_at, first_review_at=None):
    """The due date after a review submitted at `submitted_at`, or of the first review if that is None."""
    if submitted_at is not None:
        return timezone.localdate(submitted_at) + policy.interval
    if first_review_at:
        return timezone.localdate(first_review_at) + timedelta(days=policy.review_days)
    return policy.first_review_due


def open_review(policy, key, user=None, due_date=None, name=None, today=None):
    """
    Open a review of one bundle: copy each object's facts, the policy's
    checklist, instructions and proof setting, and the reviewers. Raises ValidationError
    when the bundle is empty or already has an open review.
    """
    today = today or timezone.localdate()
    if problem := policy_problem(policy):
        raise ValidationError(problem)
    objects = objects_in_bundle(policy, key)
    if objects is None or not objects.exists():
        raise ValidationError(_('There are no objects to review.'))
    bundle, bundle_repr = bundle_object(policy, key)
    reviewer, group, owner = bundle_reviewers(policy, bundle)
    content_type = ContentType.objects.get_for_model(policy.object_type.model_class())
    actor = user.get_username() if user else 'system'
    try:
        with transaction.atomic():
            review = Review.objects.create(
                policy=policy,
                name=(name or review_name(policy, bundle_repr, today))[:200],
                bundle_key=key,
                bundle_type=ContentType.objects.get_for_model(bundle) if bundle is not None else None,
                bundle_id=bundle.pk if bundle is not None else None,
                bundle_repr=bundle_repr,
                due_date=due_date or today + timedelta(days=policy.review_days),
                # Data read from a source is as old as its last sync.
                data_as_of=getattr(bundle, 'members_synced', None) or timezone.now(),
                opened_by=actor,
                checklist=list(policy.checklist),
                instructions=policy.instructions,
                require_proof=policy.require_proof,
                reviewer=reviewer,
                reviewer_group=group,
                owner=owner,
            )
            if user is not None:
                check_saved(user, 'add', review)
            _add_items(review, objects, content_type)
            ReviewEvent.objects.create(
                review=review, actor_name=actor, action=EventActionChoices.OPENED,
                detail=_('Objects: {count}.').format(count=review.items.count()),
            )
    except IntegrityError:
        raise ValidationError(_('These objects already have an open review.'))
    return review


def _add_items(review, objects, content_type):
    ReviewItem.objects.bulk_create([
        ReviewItem(
            review=review, policy=review.policy, object_type=content_type, object_id=obj.pk,
            object_repr=str(obj)[:200], facts=facts_for(review.policy, obj),
        )
        for obj in objects
    ], batch_size=500)


def new_objects(review):
    """Objects now in the review's bundle that are not in the review (its list is fixed when it opens).
    None when the policy now covers another object type, or the type is gone."""
    if review.items.exclude(object_type=review.policy.object_type).exists():
        return None
    objects = objects_in_bundle(review.policy, review.bundle_key)
    if objects is None:
        return None
    return objects.exclude(pk__in=review.items.values('object_id'))


def add_new_objects(review, user):
    """Add the objects that joined the bundle after the review opened. Returns how many."""
    if not review.is_open:
        raise ValidationError(_('This review is closed.'))
    objects = new_objects(review)
    if objects is None:
        return 0
    objects = list(objects)
    if objects:
        content_type = ContentType.objects.get_for_model(review.policy.object_type.model_class())
        with transaction.atomic():
            _add_items(review, objects, content_type)
            ReviewEvent.objects.create(
                review=review, actor_name=user.get_username(), action=EventActionChoices.ADDED,
                detail=', '.join(str(obj) for obj in objects)[:2000],
            )
    return len(objects)


def open_due_reviews(today=None):
    """
    Open the reviews the schedule calls for, for every enabled bundled
    policy. A review opens `review_days` before it is due; a bundle with
    an open review gets no second one. Returns the reviews opened.
    """
    from .models import ReviewPolicy

    today = today or timezone.localdate()
    opened = []
    policies = ReviewPolicy.objects.filter(enabled=True).exclude(bundle_by=BUNDLE_OBJECT).select_related(
        'object_type', 'reviewer_group',
    )
    for policy in policies:
        open_keys = set(policy.reviews.filter(status=RoundStatusChoices.OPEN).values_list('bundle_key', flat=True))
        for key in bundle_keys(policy):
            if key in open_keys:
                continue
            first = _first_review_at(policy, key)
            if first and first > timezone.now():
                continue
            due = due_date_for(policy, key)
            if today < due - timedelta(days=policy.review_days):
                continue
            # A review opened late still gets its full time.
            if due < today:
                due = today + timedelta(days=policy.review_days)
            try:
                opened.append(open_review(policy, key, due_date=due, today=today))
            except ValidationError:
                continue
    return opened


def open_first_reviews(groups=None, user=None):
    """
    Open the first review of each directory group whose set time has come
    (of `groups` only, if given). A group whose members have not been read
    yet waits for the next run. Returns the reviews opened.
    """
    waiting = DirectoryGroup.objects.filter(
        first_review_at__lte=timezone.now(), policy__enabled=True,
    ).select_related('policy__object_type', 'policy__reviewer_group')
    if groups is not None:
        waiting = waiting.filter(pk__in=[group.pk for group in groups])
    opened = []
    for group in waiting:
        key = f'group:{group.pk}'
        # A review opened before, even a canceled one, was the first one.
        if not reviews_each_group(group.policy) or group.policy.reviews.filter(bundle_key=key).exists():
            continue
        try:
            opened.append(open_review(group.policy, key, user=user))
        except ValidationError:
            continue
    return opened
