"""
Copy AD Group Review's data (netbox_group_review) into this plugin, when
you are ready to leave that plugin: tags, journal entries, bookmarks and
subscriptions move with it. --dry-run shows what would be copied. Rows
already copied are skipped, so it is safe to run again.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from netbox_reviews.importer import import_group_review, old_tables_exist


class Command(BaseCommand):
    help = "Copy AD Group Review's groups, accounts, memberships and reviews into netbox-reviews."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only show what would be copied.')

    def handle(self, *args, dry_run=False, **options):
        if not old_tables_exist():
            raise CommandError("AD Group Review's tables were not found: nothing to copy.")
        with transaction.atomic():
            result = import_group_review(dry_run=dry_run)
        prefix = 'Would copy' if dry_run else 'Copied'
        self.stdout.write(self.style.SUCCESS(f'{prefix}: {result}'))
