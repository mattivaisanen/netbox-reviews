"""
Renames ReviewItem.snapshot to object_data: the old name hid NetBox's own
snapshot() method, so decisions could not be saved. Then removes secrets
(passwords, keys) from the copies made so far. They cannot be restored by
migrating back.
"""
from django.db import migrations

from netbox_reviews.redact import without_secrets


def remove_secrets(apps, schema_editor):
    ReviewItem = apps.get_model('netbox_reviews', 'ReviewItem')
    changed = []
    for item in ReviewItem.objects.exclude(object_data=None).only('object_data').iterator(chunk_size=500):
        cleaned = without_secrets(item.object_data)
        if cleaned != item.object_data:
            item.object_data = cleaned
            changed.append(item)
        if len(changed) >= 500:
            ReviewItem.objects.bulk_update(changed, ['object_data'])
            changed = []
    ReviewItem.objects.bulk_update(changed, ['object_data'])


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0010_import_group_review'),
    ]

    operations = [
        migrations.RenameField('reviewitem', 'snapshot', 'object_data'),
        migrations.RunPython(remove_secrets, migrations.RunPython.noop),
    ]
