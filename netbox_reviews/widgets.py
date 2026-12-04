"""
The "Reviews" dashboard widget: how many objects are overdue, due soon or
never reviewed, and how many exceptions expire soon.
"""
from datetime import timedelta

from django import forms
from django.template.loader import render_to_string
# Not gettext_lazy: DashboardWidget.__str__ returns the title as is.
from django.utils.translation import gettext as _
from django.utils import timezone

from extras.dashboard.utils import register_widget
from extras.dashboard.widgets import DashboardWidget, WidgetConfigForm

from . import reports
from .choices import ReviewStatusChoices
from .models import ReviewPolicy, RiskException, active_exceptions_q


@register_widget
class ReviewsWidget(DashboardWidget):
    default_title = _('Reviews')
    description = _('Overdue and upcoming reviews, and exceptions about to expire.')
    template_name = 'netbox_reviews/inc/widget.html'
    width = 4
    height = 3
    default_config = {'only_mine': False}

    class ConfigForm(WidgetConfigForm):
        only_mine = forms.BooleanField(
            required=False, label=_('Only mine'), help_text=_('Only objects you may review.'),
        )

    def render(self, request):
        user = request.user
        if not user.has_perm('netbox_reviews.view_reviewpolicy'):
            return render_to_string(self.template_name, {'denied': True})
        mine = bool((self.config or {}).get('only_mine'))
        policies = ReviewPolicy.objects.restrict(user, 'view').filter(enabled=True).select_related('object_type')
        summary, _rows = reports.status_report(user, policies, mine=mine)
        totals = dict.fromkeys(ReviewStatusChoices.values(), 0)
        for entry in summary:
            for key, count in entry['counts'].items():
                totals[key] += count
        expiring = None
        if user.has_perm('netbox_reviews.view_riskexception'):
            today = timezone.localdate()
            expiring = RiskException.objects.restrict(user, 'view').filter(
                active_exceptions_q(today), expires__lte=today + timedelta(days=30),
            ).count()
        return render_to_string(self.template_name, {
            'totals': [(key, label, ReviewStatusChoices.colors.get(key), totals[key])
                       for key, label in ReviewStatusChoices if key != ReviewStatusChoices.OK],
            'expiring': expiring,
            'mine': mine,
        }, request=request)
