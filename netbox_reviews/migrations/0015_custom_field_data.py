"""
Repairs the custom field data of groups, accounts and memberships copied
from AD Group Review. The copy stored it as text instead of a JSON object,
so NetBox could not validate those objects and any edit of them failed.
"""
from django.db import migrations

TABLES = ('directorygroup', 'directoryaccount', 'directorymembership')

# Reads the text as the JSON object it holds. Other rows are not touched.
REPAIR = """
UPDATE netbox_reviews_{table}
SET custom_field_data = (custom_field_data #>> '{{}}')::jsonb
WHERE jsonb_typeof(custom_field_data) = 'string'
"""


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0014_wait_for_follow_ups'),
    ]

    operations = [
        migrations.RunSQL(REPAIR.format(table=table), migrations.RunSQL.noop) for table in TABLES
    ]
