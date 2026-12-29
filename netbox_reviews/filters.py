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


def _filtered(model, text, queryset):
    """(filtered queryset or None, why `text` is not a usable filter or None)."""
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return None, _('Objects of this type cannot be filtered.')
    query = parse(text)
    filterset = filterset_class(query, queryset)
    # A misspelled name would be ignored and match every object. The filterset
    # itself is asked, because it adds a filter for each custom field.
    unknown = [key for key in query if key not in filterset.filters]
    if unknown:
        return None, _('Unknown filter: {names}.').format(names=', '.join(unknown))
    if not filterset.is_valid():
        return None, '; '.join(f'{name}: {" ".join(errors)}' for name, errors in filterset.errors.items())
    return filterset.qs, None


def filter_error(model, text):
    """Why `text` is not a usable filter of `model`, or None."""
    return _filtered(model, text, model.objects.all())[1]


def policy_problem(policy):
    """Why a policy covers nothing although it should, or None. A filter that worked when it was
    saved can stop working, e.g. when the site it names gets a new slug."""
    model = policy.object_type.model_class()
    if model is None:
        return _('The object type of this policy is not installed.')
    if policy.filter.strip() and (error := filter_error(model, policy.filter)):
        return _('The filter is no longer valid, so no objects are reviewed. {error}').format(error=error)
    return None


def covered_objects(policy):
    """The objects a policy covers (a queryset), each once. None if its object
    type is gone, empty if the filter no longer works (see policy_problem)."""
    model = policy.object_type.model_class()
    if model is None:
        return None
    queryset = model.objects.all()
    # Former group members are kept as history. Only a filter that names "current" can cover them.
    if hasattr(model, 'exclude_former') and 'current' not in parse(policy.filter):
        queryset = model.exclude_former(queryset)
    if not policy.filter.strip():
        return queryset
    matching, error = _filtered(model, policy.filter, queryset)
    if error:
        return queryset.none()
    # Through the IDs: a filter over a related table can match one object several times.
    return queryset.filter(pk__in=matching.order_by().values('pk'))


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
