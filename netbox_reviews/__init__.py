"""
NetBox plugin for scheduled reviews of NetBox data, with review history
and audit reports. See README.md and docs/.
"""
from netbox.plugins import PluginConfig

from . import event_types


class NetBoxReviewsConfig(PluginConfig):
    name = 'netbox_reviews'
    verbose_name = 'Reviews'
    description = 'Scheduled reviews of NetBox data, with review history and audit reports.'
    version = '0.1.0'
    author = 'Matti'
    base_url = 'reviews'
    # The oldest NetBox release the tests run on.
    min_version = '4.7.0'

    # Set in configuration.py (PLUGINS_CONFIG['netbox_reviews']).
    # See docs/configuration.md.
    default_settings = {
        # NetBox notifications (the bell) for reviews turning due or
        # overdue. Event Rules run either way.
        'notifications': True,
        # Also write each review as a journal entry on the reviewed object.
        'journal': True,
    }

    template_extensions = 'template_content.template_extensions'
    menu = 'navigation.menu'

    def ready(self):
        super().ready()

        from . import jobs, widgets  # noqa: F401 (registers the job and widget)


# Before ready(): see event_types.py.
event_types.register()

config = NetBoxReviewsConfig
