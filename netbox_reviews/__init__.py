"""
NetBox plugin for scheduled reviews of NetBox data, documented exceptions
(accepted risks) and audit reports. See README.md and docs/.
"""
from netbox.plugins import PluginConfig

from . import event_types


class NetBoxReviewsConfig(PluginConfig):
    name = 'netbox_reviews'
    verbose_name = 'Reviews'
    description = 'Scheduled reviews of NetBox data, documented exceptions for accepted risks, and audit reports.'
    version = '0.1.0'
    author = 'Matti'
    base_url = 'reviews'
    # The oldest NetBox release the tests run on.
    min_version = '4.7.0'

    # Set in configuration.py (PLUGINS_CONFIG['netbox_reviews']).
    # See docs/configuration.md.
    default_settings = {
        # An exception may not run longer than this many days.
        'max_exception_days': 365,
        # Tell people this many days before their exception expires.
        'exception_warning_days': 30,
        # NetBox notifications (the bell) for reviews turning due or overdue
        # and for expiring exceptions. Event Rules run either way.
        'notifications': True,
        # Also write each review as a journal entry on the reviewed object.
        'journal': True,
    }

    template_extensions = 'template_content.template_extensions'
    menu = 'navigation.menu'

    def ready(self):
        super().ready()

        from . import findings, jobs, widgets  # noqa: F401 (registers the check, job and widget)


# Before ready(): see event_types.py.
event_types.register()

config = NetBoxReviewsConfig
