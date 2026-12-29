"""
Copies AD Group Review's data (the netbox_group_review plugin) into this
plugin. Run with the import_group_review command, which can show what it
would copy (--dry-run) and run again safely: rows already copied are
skipped.

The old tables are read with plain SQL, so this works whether
netbox_group_review is still installed or already out of PLUGINS (with
its tables not yet dropped). Nothing in the old tables is changed.

What becomes what:

- one Source, "Active Directory";
- AD groups become directory groups; each group under review is put under
  a policy "AD group access review" for its review interval (one policy
  per distinct interval), filtered by group_policy_id, one review per group;
- AD accounts and group memberships are copied with their history;
- reviews (campaigns) become reviews, their items review objects, with
  the member data as the objects' facts; "removed in AD" becomes a closed
  follow-up; who did what becomes audit events marked Imported;
- tags, journal entries, bookmarks and subscriptions on the old objects
  are moved to the new ones; object permissions on the old types are
  extended to the new types.
"""
import json
from dataclasses import dataclass, field

from django.db import connection
from django.utils import timezone

OLD = 'netbox_group_review'
SOURCE_NAME = 'Active Directory'

#: Old object type -> new object type, for permissions, tags, journal and the like.
TYPE_MAP = {
    'adgroup': 'directorygroup',
    'adaccount': 'directoryaccount',
    'groupmembership': 'directorymembership',
    'reviewcampaign': 'review',
    'reviewitem': 'reviewitem',
}

ACCOUNT_TYPES = {'user': 'User', 'computer': 'Computer', 'group': 'Group', 'other': 'Other'}


@dataclass
class ImportResult:
    counts: dict = field(default_factory=dict)

    def add(self, name, count=1):
        self.counts[name] = self.counts.get(name, 0) + count

    def __str__(self):
        if not self.counts:
            return 'There is no data to copy.'
        return ', '.join(f'{count} {name}' for name, count in self.counts.items())


def old_tables_exist():
    return f'{OLD}_adgroup' in connection.introspection.table_names()


def _rows(table, order='id'):
    """Every row of an old table as dicts."""
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT * FROM {OLD}_{table} ORDER BY {order}')
        names = [column.name for column in cursor.description]
        rows = [dict(zip(names, row)) for row in cursor.fetchall()]
    for row in rows:
        # Plain SQL gives JSON columns as text. Stored as it is, NetBox could not validate the object.
        if isinstance(row.get('custom_field_data'), str):
            row['custom_field_data'] = json.loads(row['custom_field_data'])
    return rows


def _next_id(model):
    """Take the next ID of a model's table, for an object that must know its ID before it is saved."""
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT nextval(pg_get_serial_sequence(%s, %s))', [model._meta.db_table, model._meta.pk.column],
        )
        return cursor.fetchone()[0]


def _old_settings():
    from django.conf import settings

    return settings.PLUGINS_CONFIG.get(OLD) or {}


def _text(value):
    return timezone.localtime(value).strftime('%Y-%m-%d') if value else ''


def _facts(item):
    """The member data an old review item kept, as review object facts."""
    enabled = item['enabled']
    return [
        ['Account', item['sam_account_name'] or item['distinguished_name']],
        ['Display name', item['display_name']],
        ['Type', ACCOUNT_TYPES.get(item['account_type'], item['account_type'])],
        ['Enabled', '' if enabled is None else ('Yes' if enabled else 'No')],
        ['Last logon', _text(item['last_logon'])],
        ['Member since', _text(item['member_since'])],
    ]


class Importer:
    """One run of the copy. `apps` is Django's app registry."""

    def __init__(self, apps, dry_run=False):
        self.apps = apps
        self.dry_run = dry_run
        self.result = ImportResult()
        self.policies = {}  # {interval: policy}, made on first use
        self.model = {name: apps.get_model('netbox_reviews', name) for name in (
            'Source', 'DirectoryGroup', 'DirectoryAccount', 'DirectoryMembership', 'ReviewPolicy', 'Review',
            'ReviewItem', 'ReviewEvent',
        )}
        ContentType = apps.get_model('contenttypes', 'ContentType')
        self.types = {
            name: ContentType.objects.get_or_create(app_label='netbox_reviews', model=name)[0]
            for name in set(TYPE_MAP.values())
        }
        self.old_types = {
            content_type.model: content_type
            for content_type in ContentType.objects.filter(app_label=OLD)
        }

    def run(self):
        if not old_tables_exist():
            return self.result
        self.source = self._source()
        groups = self._groups()
        accounts = self._accounts()
        memberships = self._memberships(groups, accounts)
        self._reviews(groups, memberships)
        self._repoint(groups, accounts, memberships)
        self._permissions()
        return self.result

    #
    # Directory data
    #

    def _source(self):
        Source = self.model['Source']
        source = Source.objects.filter(name=SOURCE_NAME).first()
        if source is None:
            self.result.add('sources')
            source = Source(name=SOURCE_NAME, kind='ad', description='Copied from AD Group Review.',
                            sync_interval=int(_old_settings().get('sync_interval', 1440) or 0))
            if not self.dry_run:
                source.save()
        return source

    def _policy(self, interval):
        """The policy for groups reviewed every `interval` days (made on first use)."""
        if interval in self.policies:
            return self.policies[interval]
        ReviewPolicy = self.model['ReviewPolicy']
        name = f'AD group access review ({interval} days)'
        policy = ReviewPolicy.objects.filter(name=name).first()
        if policy is None:
            self.result.add('policies')
            policy = ReviewPolicy(
                name=name, object_type=self.types['directorymembership'], bundle_by='group',
                interval_days=interval, review_days=int(_old_settings().get('review_days', 30) or 30),
                # Groups never reviewed were due at once in AD Group Review.
                first_review_due=timezone.localdate(), allow_bulk_approve=True,
                block_self_review=_old_settings().get('block_self_review', True) is not False,
                description='Copied from AD Group Review.', checklist=[], reminder_days=[14, 7, 3, 2, 1],
            )
            if not self.dry_run:
                # The filter names the policy's own ID: the members of every group put under it.
                # The ID is taken first, so that the policy is never saved without its filter,
                # which would cover every membership.
                policy.pk = _next_id(ReviewPolicy)
                policy.filter = f'group_policy_id={policy.pk}&current=true'
                policy.save(force_insert=True)
        self.policies[interval] = policy
        return policy

    def _groups(self):
        """{old id: new group}."""
        DirectoryGroup = self.model['DirectoryGroup']
        result = {}
        for row in _rows('adgroup'):
            external_id = str(row['object_guid'])
            group = DirectoryGroup.objects.filter(source__name=SOURCE_NAME, external_id=external_id).first()
            if group is None:
                self.result.add('groups')
                policy = self._policy(row['review_interval_days']) if row['review_enabled'] else None
                group = DirectoryGroup(
                    source=self.source, external_id=external_id, name=row['name'],
                    distinguished_name=row['distinguished_name'], description=row['description'],
                    when_created=row['when_created'], in_directory=row['in_directory'],
                    last_synced=row['last_synced'], members_synced=row['members_synced'], policy=policy,
                    reviewer_id=row['reviewer_id'], reviewer_group_id=row['reviewer_group_id'],
                    comments=row['comments'], custom_field_data=row['custom_field_data'] or {},
                )
                if not self.dry_run:
                    group.save()
            group.old_interval = row['review_interval_days']
            result[row['id']] = group
        return result

    def _accounts(self):
        DirectoryAccount = self.model['DirectoryAccount']
        names = ('distinguished_name', 'account_type', 'sam_account_name', 'display_name', 'user_principal_name',
                 'email', 'description', 'enabled', 'when_created', 'last_logon', 'password_last_set',
                 'account_expires', 'last_synced')
        result = {}
        for row in _rows('adaccount'):
            external_id = str(row['object_guid']) if row['object_guid'] else ''
            existing = DirectoryAccount.objects.filter(source__name=SOURCE_NAME, external_id=external_id)
            if not external_id:
                existing = existing.filter(distinguished_name__iexact=row['distinguished_name'])
            account = existing.first()
            if account is None:
                self.result.add('accounts')
                account = DirectoryAccount(
                    source=self.source, external_id=external_id, custom_field_data=row['custom_field_data'] or {},
                    **{name: row[name] for name in names},
                )
                if not self.dry_run:
                    account.save()
            result[row['id']] = account
        return result

    def _memberships(self, groups, accounts):
        DirectoryMembership = self.model['DirectoryMembership']
        result = {}
        for row in _rows('groupmembership'):
            group, account = groups[row['group_id']], accounts[row['account_id']]
            membership = None
            if group.pk and account.pk:
                membership = DirectoryMembership.objects.filter(
                    group=group, account=account, first_seen=row['first_seen'],
                ).first()
            if membership is None:
                self.result.add('memberships')
                membership = DirectoryMembership(
                    group=group, account=account, member_since=row['member_since'],
                    member_since_source=row['member_since_source'], first_seen=row['first_seen'],
                    last_seen=row['last_seen'], removed_at=row['removed_at'],
                    custom_field_data=row['custom_field_data'] or {},
                )
                if not self.dry_run:
                    membership.save()
            result[row['id']] = membership
        return result

    #
    # Reviews
    #

    def _reviews(self, groups, memberships):
        Review = self.model['Review']
        items_by_campaign = {}
        for row in _rows('reviewitem', order='campaign_id, id'):
            items_by_campaign.setdefault(row['campaign_id'], []).append(row)

        for row in _rows('reviewcampaign'):
            imported_from = f'{OLD}.reviewcampaign:{row["id"]}'
            if Review.objects.filter(imported_from=imported_from).exists():
                continue
            self.result.add('reviews')
            group = groups[row['group_id']]
            policy = group.policy or self._policy(group.old_interval)
            review = Review(
                policy=policy, name=row['name'], bundle_key=f'group:{group.pk}',
                bundle_type=self.types['directorygroup'], bundle_id=group.pk, bundle_repr=group.name,
                status=row['status'], due_date=row['due_date'], data_as_of=row['data_as_of'] or row['created'],
                opened_by=row['started_by'], completed_at=row['completed_at'], completed_by=row['completed_by'],
                submitted_at=row['completed_at'] if row['status'] == 'completed' else None,
                submitted_by=row['completed_by'] if row['status'] == 'completed' else '',
                closing_comment=row['comments'], checklist=[], reviewer_id=row['reviewer_id'],
                reviewer_group_id=row['reviewer_group_id'], imported_from=imported_from,
            )
            items = items_by_campaign.get(row['id'], [])
            self.result.add('review objects', len(items))
            if self.dry_run:
                continue
            review.save()
            # Keep the original dates (auto_now_add would set today).
            Review.objects.filter(pk=review.pk).update(created=row['created'])
            self._event(review, row['created'], row['started_by'], 'Opened')
            for item_row in items:
                self._item(review, group, item_row, memberships)
            if row['completed_at']:
                self._event(review, row['completed_at'], row['completed_by'], 'Completed')
            # A removal not seen in the directory yet keeps the review from being completed.
            if review.status == 'completed' and review.items.filter(follow_up='open').exists():
                Review.objects.filter(pk=review.pk).update(status='follow_up', completed_at=None, completed_by='')

    def _item(self, review, group, row, memberships):
        ReviewItem = self.model['ReviewItem']
        membership = memberships.get(row['membership_id'])
        name = row['sam_account_name'] or row['distinguished_name']
        follow_up, follow_up_at, follow_up_note, follow_up_by = 'none', None, '', ''
        if row['decision'] == 'remove':
            removed = membership.removed_at if membership is not None else None
            if removed:
                follow_up, follow_up_at, follow_up_by = 'done', removed, 'system'
                follow_up_note = f'Removed from the group. Confirmed by the sync {_text(removed)}.'
            elif review.status == 'completed':
                follow_up = 'open'
        item = ReviewItem.objects.create(
            review=review, policy=review.policy, object_type=self.types['directorymembership'],
            # 0: the membership was deleted; the copied facts still tell who it was.
            object_id=membership.pk if membership is not None else 0,
            object_repr=f'{name} in {group.name}'[:200], facts=_facts(row), decision=row['decision'],
            comment=row['comment'], decided_by_id=row['decided_by_id'], decided_by_name=row['decided_by_name'],
            decided_at=row['decided_at'], follow_up=follow_up, follow_up_at=follow_up_at,
            follow_up_note=follow_up_note, follow_up_by=follow_up_by,
        )
        if row['decided_at']:
            label = {'approve': 'Approve', 'remove': 'Remove'}.get(row['decision'], row['decision'])
            detail = f'{item.object_repr}: {label}' + (f' ({row["comment"]})' if row['comment'] else '')
            self._event(review, row['decided_at'], row['decided_by_name'], detail, item)

    def _event(self, review, time, actor, detail, item=None):
        self.model['ReviewEvent'].objects.create(
            review=review, item=item, time=time or timezone.now(), actor_name=actor or '', action='imported',
            detail=detail,
        )

    #
    # NetBox rows that point at the old objects
    #

    def _repoint(self, groups, accounts, memberships):
        """Move tags, journal entries, bookmarks and subscriptions to the new objects. AD Group Review
        no longer shows them afterwards. A dry run only counts them."""
        tables = (
            ('extras_taggeditem', 'content_type_id', 'object_id', 'tag assignments'),
            ('extras_journalentry', 'assigned_object_type_id', 'assigned_object_id', 'journal entries'),
            ('extras_bookmark', 'object_type_id', 'object_id', 'bookmarks'),
            ('extras_subscription', 'object_type_id', 'object_id', 'subscriptions'),
        )
        for old_name, mapping in (('adgroup', groups), ('adaccount', accounts), ('groupmembership', memberships)):
            old_type = self.old_types.get(old_name)
            if old_type is None:
                continue
            new_type = self.types[TYPE_MAP[old_name]]
            with connection.cursor() as cursor:
                for table, type_column, id_column, label in tables:
                    if self.dry_run:
                        cursor.execute(
                            f'SELECT count(*) FROM {table} WHERE {type_column} = %s AND {id_column} = ANY(%s)',
                            [old_type.pk, list(mapping)],
                        )
                        if count := cursor.fetchone()[0]:
                            self.result.add(label, count)
                        continue
                    for old_id, new in mapping.items():
                        cursor.execute(
                            f'UPDATE {table} SET {type_column} = %s, {id_column} = %s '
                            f'WHERE {type_column} = %s AND {id_column} = %s',
                            [new_type.pk, new.pk, old_type.pk, old_id],
                        )
                        if cursor.rowcount:
                            self.result.add(label, cursor.rowcount)

    def _permissions(self):
        """Object permissions on old types also cover the matching new types."""
        ObjectPermission = self.apps.get_model('users', 'ObjectPermission')
        for old_name, new_name in TYPE_MAP.items():
            old_type = self.old_types.get(old_name)
            if old_type is None:
                continue
            for permission in ObjectPermission.objects.filter(object_types=old_type):
                if permission.object_types.filter(pk=self.types[new_name].pk).exists():
                    continue
                self.result.add('permissions extended')
                if self.dry_run:
                    continue
                permission.object_types.add(self.types[new_name])
                # "sync" on AD groups was Sync Now; it is now an action on sources.
                if old_name == 'adgroup' and 'sync' in permission.actions:
                    permission.object_types.add(self.types.setdefault(
                        'source',
                        self.apps.get_model('contenttypes', 'ContentType').objects.get_or_create(
                            app_label='netbox_reviews', model='source')[0],
                    ))


def import_group_review(apps=None, dry_run=False):
    """Copy AD Group Review's data. Returns an ImportResult."""
    if apps is None:
        from django.apps import apps
    return Importer(apps, dry_run=dry_run).run()

