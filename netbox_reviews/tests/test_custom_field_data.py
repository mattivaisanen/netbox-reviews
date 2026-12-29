"""Custom field data copied from AD Group Review is stored as a JSON object, not as text."""
from importlib import import_module

from django.db import connection
from django.test import TestCase

from ..importer import _rows
from ..models import DirectoryGroup, Source


class CustomFieldDataTests(TestCase):

    def test_copied_as_an_object(self):
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE netbox_group_review_adgroup (id int, custom_field_data jsonb)')
            cursor.execute("""INSERT INTO netbox_group_review_adgroup VALUES (1, '{"room": "A1"}')""")
        self.assertEqual(_rows('adgroup'), [{'id': 1, 'custom_field_data': {'room': 'A1'}}])

    def test_migration_repairs_text(self):
        source = Source.objects.create(name='Directory', kind='ad')
        for number, data in enumerate(('{"room": "A1"}', '{}', {'room': 'B2'})):
            DirectoryGroup.objects.create(
                source=source, external_id=str(number), name=f'Group {number}', custom_field_data=data,
            )
        migration = import_module('netbox_reviews.migrations.0015_custom_field_data')
        with connection.cursor() as cursor:
            for table in migration.TABLES:
                cursor.execute(migration.REPAIR.format(table=table))
        groups = DirectoryGroup.objects.order_by('external_id')
        self.assertEqual([group.custom_field_data for group in groups], [{'room': 'A1'}, {}, {'room': 'B2'}])
        groups[1].full_clean()
