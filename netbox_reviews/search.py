"""Directory data in NetBox's global search."""
from netbox.search import SearchIndex

from .models import DirectoryAccount, DirectoryGroup, Source


class SourceIndex(SearchIndex):
    model = Source
    fields = (('name', 100), ('description', 500))
    display_attrs = ('kind', 'description')


class DirectoryGroupIndex(SearchIndex):
    model = DirectoryGroup
    fields = (('name', 100), ('description', 500), ('distinguished_name', 1000))
    display_attrs = ('source', 'policy', 'description')


class DirectoryAccountIndex(SearchIndex):
    model = DirectoryAccount
    fields = (
        ('sam_account_name', 100), ('display_name', 150), ('user_principal_name', 150), ('email', 200),
        ('distinguished_name', 1000),
    )
    display_attrs = ('source', 'display_name', 'account_type')


indexes = (SourceIndex, DirectoryGroupIndex, DirectoryAccountIndex)
