"""
The "Upcoming Reviews" dashboard widget: open reviews, reviews that wait for
follow-ups and the reviews that open next, optionally of some policies or only your own.
"""
from django import forms
from django.template.loader import render_to_string

# Not gettext_lazy: DashboardWidget.__str__ returns the title as is.
from django.utils.translation import gettext as _

from extras.dashboard.utils import register_widget
from extras.dashboard.widgets import DashboardWidget, WidgetConfigForm
from netbox.context import current_request

from .models import ReviewPolicy
from .upcoming import upcoming_reviews


def _policy_choices():
    """The policies the user may view. NetBox does not give the form its user, so it is read from the request."""
    request = current_request.get()
    if request is None:
        return []
    policies = ReviewPolicy.objects.restrict(request.user, 'view').order_by('name')
    return [(str(pk), name) for pk, name in policies.values_list('pk', 'name')]


@register_widget
class ReviewsWidget(DashboardWidget):
    default_title = _('Upcoming Reviews')
    description = _('Open and upcoming reviews.')
    template_name = 'netbox_reviews/inc/widget.html'
    width = 4
    height = 4
    default_config = {'days': 30, 'limit': 10, 'policies': [], 'only_mine': False}

    class ConfigForm(WidgetConfigForm):
        days = forms.IntegerField(
            min_value=1, max_value=366, initial=30, label=_('Days ahead'),
            help_text=_('Planned reviews are shown this number of days before they open. Open reviews and '
                        'reviews with open follow-ups are always shown.'),
        )
        limit = forms.IntegerField(min_value=1, max_value=50, initial=10, label=_('Maximum number of reviews'))
        policies = forms.MultipleChoiceField(
            choices=_policy_choices, required=False, label=_('Review policies'),
            help_text=_('Leave blank to show all review policies.'),
        )
        only_mine = forms.BooleanField(
            required=False, label=_('Only mine'), help_text=_('Show only reviews where you are a reviewer.'),
        )

    def render(self, request):
        user = request.user
        can_view_reviews = user.has_perm('netbox_reviews.view_review')
        can_view_policies = user.has_perm('netbox_reviews.view_reviewpolicy')
        if not can_view_reviews and not can_view_policies:
            return render_to_string(self.template_name, {'denied': True})
        # Widgets saved by an older version have only some of the settings.
        config = {**self.default_config, **(self.config or {})}
        days, limit, mine = config['days'], config['limit'], config['only_mine']
        reviews = upcoming_reviews(user, days, policy_ids=config['policies'], mine=mine)
        return render_to_string(self.template_name, {
            'reviews': reviews[:limit],
            'more': max(len(reviews) - limit, 0),
            'days': days,
            # My Reviews needs the permission on policies, the list of reviews the one on reviews.
            'link_to_mine': can_view_policies and (mine or not can_view_reviews),
        }, request=request)
