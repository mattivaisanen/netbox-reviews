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

from ..settings import get_setting, is_valid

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
    # Most groups shown for one search on the "Add Groups" page.
    'search_limit': 50,
}

DEFAULTS = {'ad': AD_DEFAULTS}

INVALID_SOURCES = (
    "PLUGINS_CONFIG['netbox_reviews']['sources'] is ignored, because it is not a dictionary with one "
    'dictionary of settings per source. See docs/configuration.md.'
)


def _legacy():
    """AD Group Review's settings, or {} without a server: while installed, it fills in blank defaults."""
    legacy = django_settings.PLUGINS_CONFIG.get('netbox_group_review') or {}
    return legacy if legacy.get('server_uri') else {}


def source_settings(source):
    """(settings dict with defaults filled in, True if read from AD Group Review's settings)."""
    defaults = DEFAULTS.get(source.kind, {})
    configured = get_setting('sources')
    if source.name in configured:
        return {**defaults, **configured[source.name]}, False
    if source.kind == 'ad' and source.name == LEGACY_SOURCE_NAME and _legacy():
        return {**defaults, **_legacy()}, True
    return dict(defaults), False


def unused_settings():
    """Keys under `sources` that match no source, for example after a source was renamed."""
    # Imported here: models/directory.py is loaded after this package.
    from ..models import Source

    names = set(Source.objects.values_list('name', flat=True))
    return sorted(str(name) for name in get_setting('sources') if name not in names)


def settings_problems():
    """Problems with `sources` as a whole, for the Sources page. They exist also when there is no source yet."""
    if not is_valid('sources'):
        return [INVALID_SOURCES]
    return [
        f"The connection settings for '{name}' in configuration.py are not used, because no source has that name. "
        f'Add a source named {name}, or change the key to the exact name of an existing source and restart '
        'NetBox and its worker.'
        for name in unused_settings()
    ]


def missing_settings(source):
    """Why no connection settings were found for the source and where to add them. '' if some were found."""
    if not is_valid('sources'):
        return INVALID_SOURCES
    configured = get_setting('sources')
    if source.name in configured or source_settings(source)[1]:
        return ''
    text = (f"There are no connection settings for this source. Add them to configuration.py under "
            f"PLUGINS_CONFIG['netbox_reviews']['sources'][{source.name!r}], then restart NetBox and its worker.")
    # Most often a key that differs from the source's name. Keys of other
    # sources are left out: the user may not be allowed to see those sources.
    if unused := unused_settings():
        text += f" Settings that match no source: {', '.join(unused)}. The key must be the exact name of the source."
    elif source.kind == 'ad' and _legacy():
        text += (" The settings under PLUGINS_CONFIG['netbox_group_review'] are only used for a source named "
                 f'{LEGACY_SOURCE_NAME}.')
    return text
