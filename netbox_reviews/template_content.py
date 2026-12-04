"""
What the plugin adds to other NetBox pages:

- a "Reviews" panel on the page of any object a review policy covers, or
  that has exceptions: status under each policy, a "Mark reviewed" button,
  changes since the last review, and the object's exceptions;
- "Mark reviewed" above object lists that have a review policy, for the
  rows ticked in the table.

Each page asks the database once for the policies of its object type,
and nothing more if there are none.
"""
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.urls import reverse

from netbox.plugins import PluginTemplateExtension

from .models import RiskException
from .status import can_review, policies_for_type, states_for

APP = 'netbox_reviews'


def _changes_since(obj, since):
    """How often the object changed after `since` (NetBox's change log)."""
    from core.models import ObjectChange

    content_type = ContentType.objects.get_for_model(obj)
    changes = ObjectChange.objects.filter(changed_object_type=content_type, changed_object_id=obj.pk)
    if since is not None:
        changes = changes.filter(time__gt=since)
    return changes.count()


class ReviewsPanel(PluginTemplateExtension):
    # Registered for every model; right_page() checks the object's type.
    models = None

    def right_page(self):
        obj = self.context.get('object')
        request = self.context.get('request')
        if obj is None or request is None or not getattr(obj, 'pk', None) or obj._meta.app_label == APP:
            return ''
        user = request.user
        if not user.has_perm(f'{APP}.view_reviewpolicy'):
            return ''

        states = states_for(obj) if policies_for_type(type(obj)).exists() else []
        content_type = ContentType.objects.get_for_model(obj)
        exceptions = []
        if user.has_perm(f'{APP}.view_riskexception'):
            exceptions = list(
                RiskException.objects.restrict(user, 'view')
                .filter(object_type=content_type, object_id=obj.pk)
                .filter(Q(closed_at__isnull=True))
                .select_related('risk_owner')
            )
        if not states and not exceptions:
            return ''

        record_url = reverse(f'plugins:{APP}:record_review')
        for state in states:
            state.can_review = can_review(user, state.policy, obj)
            state.record_url = f'{record_url}?object_type={content_type.pk}&pk={obj.pk}&policy={state.policy.pk}'
            state.changes = _changes_since(obj, state.last_reviewed)
        return self.render('netbox_reviews/inc/reviews_panel.html', extra_context={
            'states': states,
            'exceptions': exceptions,
            'changelog_url': _changelog_url(obj),
            'add_exception_url': (
                f"{reverse(f'plugins:{APP}:riskexception_add')}?object_type={content_type.pk}&object_id={obj.pk}"
                if user.has_perm(f'{APP}.add_riskexception') else None
            ),
        })


def _changelog_url(obj):
    """The object's Changelog tab, or None if it has none."""
    from django.urls import NoReverseMatch

    from utilities.views import get_viewname

    try:
        return reverse(get_viewname(obj, 'changelog'), args=[obj.pk])
    except NoReverseMatch:
        return None


class MarkReviewedButton(PluginTemplateExtension):
    """"Mark reviewed" above lists of a type that has a review policy."""
    models = None

    def list_buttons(self):
        # NetBox passes the list's model as "object" (a class, or an empty
        # instance of it).
        model = self.context.get('object')
        if model is None or not hasattr(model, '_meta'):
            return ''
        if not isinstance(model, type):
            model = type(model)
        request = self.context.get('request')
        if request is None or model._meta.app_label == APP:
            return ''
        if not request.user.has_perm(f'{APP}.add_review') or not policies_for_type(model).exists():
            return ''
        content_type = ContentType.objects.get_for_model(model)
        return self.render('netbox_reviews/inc/mark_reviewed_button.html', extra_context={
            'record_url': f"{reverse(f'plugins:{APP}:record_review')}?object_type={content_type.pk}",
            'return_url': request.get_full_path(),
        })


template_extensions = (ReviewsPanel, MarkReviewedButton)
