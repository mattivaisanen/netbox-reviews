from django.db import migrations


class Migration(migrations.Migration):
    """
    Renames two review policy fields, keeping their data: the markdown
    "checklist" becomes "instructions", and the list of check points becomes
    "checklist". The first rename frees the name for the second.
    """

    dependencies = [
        ('netbox_reviews', '0002_check_points'),
    ]

    operations = [
        migrations.RenameField(model_name='reviewpolicy', old_name='checklist', new_name='instructions'),
        migrations.RenameField(model_name='reviewpolicy', old_name='check_points', new_name='checklist'),
    ]
