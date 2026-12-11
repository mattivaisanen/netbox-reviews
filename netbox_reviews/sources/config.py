"""
Connection settings of sources. They stay in configuration.py, never in
the database, so passwords are not stored or shown in NetBox:

    PLUGINS_CONFIG = {
        'netbox_reviews': {
            'sources': {
                '<source name>': {'server_uri': 'ldaps://dc1.example.com', ...},
            },
        },
    }

The key is the source's name on the Sources page. Until the settings are
moved there, AD Group Review's PLUGINS_CONFIG['netbox_group_review'] is
read for the AD source copied from it.
"""
from django.conf import settings as django_settings

from netbox.plugins.utils import get_plugin_config

#: The AD source made when AD Group Review's data is copied over.
LEGACY_SOURCE_NAME = 'Active Directory'

AD_DEFAULTS = {
    # One URI or a list (tried in order, for failover between domain
    # controllers). ldap:// or ldaps://.
    'server_uri': '',
    'bind_dn': '',
    'bind_password': '',
    'start_tls': False,
    # CA certificate file used to verify the server. Empty: system store.
    'ca_cert_file': '',
    # False turns off the check of the server certificate (trust and host
    # name). The traffic is still encrypted, but anyone who can impersonate
    # a domain controller can read the bind password.
    'tls_verify': True,
    'timeout': 10,
    # Where groups are searched for: one DN or a list, usually the domain root.
    'base_dn': '',
    # Only objects matching this filter can be added as groups.
    'group_filter': '(objectClass=group)',
    # Where member accounts are searched for (one DN or a list). Empty: base_dn.
    'user_base_dn': '',
    # Most groups shown for one search on the "Add groups" page.
    'search_limit': 50,
}

DEFAULTS = {'ad': AD_DEFAULTS}


def _legacy():
    return django_settings.PLUGINS_CONFIG.get('netbox_group_review') or {}


def source_settings(source):
    """(settings dict with defaults filled in, True if read from AD Group Review's settings)."""
    defaults = DEFAULTS.get(source.kind, {})
    configured = get_plugin_config('netbox_reviews', 'sources') or {}
    if source.name in configured:
        return {**defaults, **configured[source.name]}, False
    if source.kind == 'ad' and source.name == LEGACY_SOURCE_NAME and _legacy():
        return {**defaults, **_legacy()}, True
    return dict(defaults), False


def configured_names():
    """Names under PLUGINS_CONFIG['netbox_reviews']['sources']."""
    return sorted((get_plugin_config('netbox_reviews', 'sources') or {}).keys())
