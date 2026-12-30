"""
NetBox plugin for scheduled reviews of NetBox data and of access read
from outside systems such as Active Directory, with audit reports. See
README.md and docs/.
"""
from netbox.plugins import PluginConfig

from . import event_types


class NetBoxReviewsConfig(PluginConfig):
    name = 'netbox_reviews'
    verbose_name = 'Reviews'
    description = 'Schedule reviews of NetBox objects and directory access, with reports for audits.'
    version = '0.2.0'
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
        # Also write each decision as a journal entry on the reviewed object.
        'journal': True,
        # Connection settings of sources, by source name. See
        # docs/configuration.md and sources/config.py.
        'sources': {},
        # Highlight accounts with no logon in this many days when reviewing.
        'stale_logon_days': 90,
        # Seconds one sync of a source may take in the background worker.
        'sync_timeout': 1800,
        # Signature lines at the end of the printable review report.
        'signature_lines': ['Reviewer, date', 'Approved by, date'],
        # The largest file, in megabytes, that can be added to a review as proof.
        'max_proof_mb': 10,
    }

    template_extensions = 'template_content.template_extensions'
    menu = 'navigation.menu'
    search_indexes = 'search.indexes'

    def ready(self):
        super().ready()

        # Registers the background jobs, the dashboard widget, the
        # settings check and the filtersets (policies filter this plugin's models through them,
        # also in the background worker, which loads no URLs).
        from . import filtersets, jobs, settings, widgets  # noqa: F401
        from .sources import jobs as source_jobs  # noqa: F401


# Before ready(): see event_types.py.
event_types.register()

config = NetBoxReviewsConfig
