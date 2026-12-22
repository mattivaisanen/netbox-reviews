"""
Object permission checks shared by the pages and the REST API. A NetBox
permission can be limited to some objects (its constraints), so having the
permission is not enough: each object is checked.
"""
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext as _

from users.constants import CONSTRAINT_TOKEN_USER
from utilities.permissions import get_permission_for_model, permission_is_exempt, qs_filter_from_constraints


def allowed(user, action, obj):
    """May `user` do `action` (view, change...) to this very object?"""
    return type(obj).objects.restrict(user, action).filter(pk=obj.pk).exists()


def check_saved(user, action, obj):
    """Call inside the transaction that saved `obj`: undoes the save if its new state is outside
    the user's permission, as NetBox's own forms do."""
    if not allowed(user, action, obj):
        raise PermissionDenied(_('You do not have permission to do this.'))


def _may_view_all(user, model):
    """True if the user may view every object of `model`, with no constraints."""
    permission = get_permission_for_model(model, 'view')
    if user.is_superuser or permission_is_exempt(permission):
        return True
    if permission not in user.get_all_permissions():
        return False
    return not qs_filter_from_constraints(user._object_perm_cache[permission], {CONSTRAINT_TOKEN_USER: user})


def items_with_visible_data(user, items):
    """
    The IDs of those review objects whose saved object data `user` may see:
    they may view the object itself. Once the object is deleted there is
    nothing to check constraints against, so then only users who may view
    every object of its type see the data.
    """
    if user is None or not user.is_authenticated:
        return set()
    by_type = {}
    for item in items:
        by_type.setdefault(item.object_type_id, []).append(item)
    result = set()
    for group in by_type.values():
        model = group[0].object_type.model_class()
        # Without restrict() there is no telling who may view the object.
        if model is None or not hasattr(model.objects.all(), 'restrict'):
            if user.is_superuser:
                result.update(item.pk for item in group)
            continue
        ids = {item.object_id for item in group}
        visible = set(model.objects.restrict(user, 'view').filter(pk__in=ids).values_list('pk', flat=True))
        if _may_view_all(user, model):
            visible |= ids
        result.update(item.pk for item in group if item.object_id in visible)
    return result
