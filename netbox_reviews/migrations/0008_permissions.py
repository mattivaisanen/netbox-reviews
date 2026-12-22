"""
Keeps existing permissions working: the old review content type is now
review objects (0005), so

- "add" on it (recording a review) also gets "change" (deciding);
- "view" on it also gets "view" on reviews (the rounds).

Only adds, never removes.
"""
from django.db import migrations


def forward(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    ObjectPermission = apps.get_model('users', 'ObjectPermission')

    item_type = ContentType.objects.filter(app_label='netbox_reviews', model='reviewitem').first()
    if item_type is None:
        return
    review_type, _created = ContentType.objects.get_or_create(app_label='netbox_reviews', model='review')
    for permission in ObjectPermission.objects.filter(object_types=item_type):
        actions = set(permission.actions)
        if 'add' in actions and 'change' not in actions:
            permission.actions = sorted(actions | {'change'})
            permission.save(update_fields=('actions',))
        if 'view' in actions:
            permission.object_types.add(review_type)


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0007_review_required'),
        ('users', '0016_default_ordering_indexes'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
