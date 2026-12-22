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
                link='plugins:netbox_reviews:review_list',
                link_text=_('Reviews'),
                permissions=['netbox_reviews.view_review'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:status_report',
                link_text=_('Review Status'),
                permissions=['netbox_reviews.view_reviewpolicy'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:reviewitem_list',
                link_text=_('Review Objects'),
                permissions=['netbox_reviews.view_reviewitem'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:audit_summary',
                link_text=_('Audit Summary'),
                permissions=['netbox_reviews.view_reviewpolicy', 'netbox_reviews.view_review'],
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
            PluginMenuItem(
                link='plugins:netbox_reviews:source_list',
                link_text=_('Sources'),
                permissions=['netbox_reviews.view_source'],
            ),
        )),
        (_('Source Data'), (
            PluginMenuItem(
                link='plugins:netbox_reviews:directorygroup_list',
                link_text=_('Directory Groups'),
                permissions=['netbox_reviews.view_directorygroup'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:directoryaccount_list',
                link_text=_('Directory Accounts'),
                permissions=['netbox_reviews.view_directoryaccount'],
            ),
            PluginMenuItem(
                link='plugins:netbox_reviews:directorymembership_list',
                link_text=_('Group Memberships'),
                permissions=['netbox_reviews.view_directorymembership'],
            ),
        )),
    ),
)
