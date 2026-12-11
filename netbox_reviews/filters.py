"""
Policy filters: a NetBox list filter (the query string of an object list,
e.g. "status=active&role=firewall") run through the model's own FilterSet,
so a policy covers exactly the objects that list shows.
"""
from django.http import QueryDict
from django.utils.translation import gettext as _

from netbox.registry import registry


def filterset_for(model):
    """The FilterSet NetBox (or a plugin) registered for the model, or None."""
    return registry['filtersets'].get(model._meta.label_lower)


def parse(text):
    return QueryDict((text or '').strip().lstrip('?'), mutable=True)


def filter_error(model, text):
    """Why `text` is not a usable filter of `model`, or None."""
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return _('Objects of this type cannot be filtered.')
    query = parse(text)
    # A misspelled name would be ignored and match every object.
    unknown = [key for key in query if key not in filterset_class.base_filters]
    if unknown:
        return _('Unknown filter: {names}.').format(names=', '.join(unknown))
    filterset = filterset_class(query, model.objects.all())
    if not filterset.is_valid():
        return '; '.join(f'{name}: {" ".join(errors)}' for name, errors in filterset.errors.items())
    return None


def covered_objects(policy):
    """The objects a policy covers (a queryset). Empty if its object type is
    gone or the filter no longer works."""
    model = policy.object_type.model_class()
    if model is None:
        return None
    queryset = model.objects.all()
    if not policy.filter.strip():
        return queryset
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return queryset.none()
    filterset = filterset_class(parse(policy.filter), queryset)
    return filterset.qs if filterset.is_valid() else queryset.none()


#: This plugin's own object types that policies may cover: what is read from sources.
OWN_REVIEWABLE = ('directorygroup', 'directoryaccount', 'directorymembership')


def reviewable_types():
    """Object types policies can apply to: NetBox objects (those that can
    be bookmarked), and of this plugin's own only the source data."""
    from django.contrib.contenttypes.models import ContentType
    from django.db.models import Q

    from core.models import ObjectType

    types = ObjectType.objects.with_feature('bookmarks').exclude(
        Q(app_label='netbox_reviews') & ~Q(model__in=OWN_REVIEWABLE),
    ).values('pk')
    return ContentType.objects.filter(pk__in=types).order_by('app_label', 'model')
