from django.utils.translation import gettext_lazy as _

from netbox.plugins import PluginMenu, PluginMenuButton, PluginMenuItem

# Its own tab in the navigation bar, like "Organization" or "IPAM".
menu = PluginMenu(
    label=_('Reviews'),
    icon_class='mdi mdi-clipboard-check-outline',
    groups=(
        (_('Reviews'), (
            PluginMenuItem(
                link='plugins:netbox_reviews:my_reviews',
                link_text=_('My Reviews'),
                permissions=['netbox_reviews.view_reviewpolicy'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:status_report',
                link_text=_('Review Status'),
                permissions=['netbox_reviews.view_reviewpolicy'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:review_list',
                link_text=_('Review History'),
                permissions=['netbox_reviews.view_review'],
            ),
        )),
        (_('Risk'), (
            PluginMenuItem(
                link='plugins:netbox_reviews:findings_report',
                link_text=_('Findings'),
                permissions=['netbox_reviews.view_riskexception'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:riskexception_list',
                link_text=_('Exceptions'),
                permissions=['netbox_reviews.view_riskexception'],
                buttons=(
                    PluginMenuButton(
                        link='plugins:netbox_reviews:riskexception_add',
                        title=_('Add'),
                        icon_class='mdi mdi-plus-thick',
                        permissions=['netbox_reviews.add_riskexception'],
                    ),
                ),
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:audit_summary',
                link_text=_('Audit Summary'),
                permissions=['netbox_reviews.view_reviewpolicy', 'netbox_reviews.view_review',
                             'netbox_reviews.view_riskexception'],
            ),
        )),
        (_('Setup'), (
            PluginMenuItem(
                link='plugins:netbox_reviews:reviewpolicy_list',
                link_text=_('Review Policies'),
                permissions=['netbox_reviews.view_reviewpolicy'],
                buttons=(
                    PluginMenuButton(
                        link='plugins:netbox_reviews:reviewpolicy_add',
                        title=_('Add'),
                        icon_class='mdi mdi-plus-thick',
                        permissions=['netbox_reviews.add_reviewpolicy'],
                    ),
                ),
            ),
        )),
    ),
)
