"""
Sources: outside systems the plugin reads on a schedule and never writes.

Each kind of source is a connector class registered in CONNECTORS. A
connector reads groups and their members; everything else (the sync into
the directory tables, the Add Groups page, Sync Now, follow-up checks)
is shared, so a new kind of source needs only a connector:

    class MyConnector(Connector):
        kind = 'mykind'

        def problems(self): ...                   # what keeps it from working
        def find_groups(self, text): ...          # -> ([GroupEntry], more)
        def fetch_group(self, external_id): ...   # -> GroupEntry or None
        def fetch_members(self, group): ...       # -> GroupMembers

A connector is used as a context manager, so it can hold one connection
for a whole sync.
"""
import uuid

from django.core.exceptions import ImproperlyConfigured

from .config import missing_settings, source_settings


class Connector:
    """The interface every kind of source implements."""
    kind = ''

    def __init__(self, source):
        self.source = source
        self.settings, self.legacy_settings = source_settings(source)

    def problems(self):
        """What keeps the source from being read, as messages for the admin. Empty when all is set."""
        return []

    def warnings(self):
        """Things that work but should be fixed, e.g. an unverified certificate."""
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def find_groups(self, text):
        raise NotImplementedError

    def fetch_group(self, external_id):
        raise NotImplementedError

    def fetch_members(self, group):
        raise NotImplementedError


class ADConnector(Connector):
    """Active Directory over LDAP (see ad.py)."""
    kind = 'ad'

    def problems(self):
        from .ad import config_problems

        # Without any settings, say where they belong instead of naming each one.
        if missing := missing_settings(self.source):
            return [missing]
        return config_problems(self.settings)

    def warnings(self):
        from .ad import tls_unverified, unencrypted

        warnings = []
        if unencrypted(self.settings):
            warnings.append('The connection is not encrypted, so the password is sent as plain text. Use '
                            'ldaps:// or enable start_tls.')
        if tls_unverified(self.settings):
            warnings.append('tls_verify is disabled, so the certificate of the domain controller is not '
                            'checked.')
        if self.legacy_settings:
            warnings.append(
                "The connection settings are read from PLUGINS_CONFIG['netbox_group_review']. Move them to "
                f"PLUGINS_CONFIG['netbox_reviews']['sources']['{self.source.name}']."
            )
        return warnings

    def __enter__(self):
        from .ad import Directory

        # Directory checks the settings too, but does not know the source they belong to.
        if problems := self.problems():
            raise ImproperlyConfigured(' '.join(problems))
        self.directory = Directory(self.settings).__enter__()
        return self

    def __exit__(self, *exc):
        return self.directory.__exit__(*exc)

    def find_groups(self, text):
        return self.directory.find_groups(text)

    def fetch_group(self, external_id):
        try:
            guid = uuid.UUID(str(external_id))
        except ValueError:
            return None
        return self.directory.group_by_guid(guid)

    def fetch_members(self, group):
        return self.directory.group_members(group.distinguished_name)


CONNECTORS = {connector.kind: connector for connector in (ADConnector,)}


def connector_for(source):
    """The connector for a source, or a Connector that reports the kind as unknown."""
    connector_class = CONNECTORS.get(source.kind)
    if connector_class is None:
        connector = Connector(source)
        connector.problems = lambda: [f'Unknown source type: {source.kind}.']
        return connector
    return connector_class(source)
