from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from dcim.models import Site
from users.models import ObjectPermission, User

from ..models import ReviewPolicy


def make_site(name='Site A', **fields):
    return Site.objects.create(name=name, slug=name.lower().replace(' ', '-'), **fields)


def make_policy(name='Site review', filter='', interval_days=90, first_due_in_days=30, **fields):
    policy = ReviewPolicy(
        name=name, object_type=ContentType.objects.get_for_model(Site), filter=filter, interval_days=interval_days,
        first_review_due=timezone.localdate() + timedelta(days=first_due_in_days), **fields,
    )
    policy.full_clean()
    policy.save()
    return policy


def make_user(username='reviewer', actions=('view', 'add', 'change'),
              models=('netbox_reviews.review', 'netbox_reviews.reviewitem')):
    """A user with object permissions on the given models (and view on
    policies and sites)."""
    user = User.objects.create_user(username=username, password='pw')
    from core.models import ObjectType

    permission = ObjectPermission.objects.create(name=f'{username} perms', actions=list(actions))
    labels = set(models) | {'netbox_reviews.reviewpolicy', 'dcim.site'}
    for label in labels:
        app_label, model = label.split('.')
        permission.object_types.add(ObjectType.objects.get(app_label=app_label, model=model))
    permission.users.add(user)
    return user
