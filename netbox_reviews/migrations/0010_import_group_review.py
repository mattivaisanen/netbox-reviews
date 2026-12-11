"""
Copies AD Group Review's data into this plugin when its tables exist (see
importer.py). Does nothing otherwise. The reverse does nothing either:
AD Group Review's own tables are never changed.
"""
from django.db import migrations


def forward(apps, schema_editor):
    from netbox_reviews.importer import import_group_review

    import_group_review(apps)


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0009_sources'),
        ('users', '0016_default_ordering_indexes'),
        ('extras', '0144_customfield_status'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
