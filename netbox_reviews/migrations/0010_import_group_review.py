"""
Does nothing. AD Group Review's data is copied by the import_group_review
command, when the admin is ready to leave that plugin: the copy also moves
tags and journal entries, which the old plugin would lose.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0009_sources'),
        ('users', '0016_default_ordering_indexes'),
        ('extras', '0144_customfield_status'),
    ]

    operations = []
