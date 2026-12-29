"""
Copies groups, members and membership dates from a source into NetBox.
Read-only towards the source.

- Groups are added one by one, found by name ("Add Groups"). A directory
  can hold thousands of groups; only the added ones are kept and synced.
- Each sync re-reads the added groups by their external ID (renames,
  moves) and the members of those under a review policy.
- A membership that disappears is kept with removed_at set. This is how a
  removal decided in a review is confirmed (the follow-up closes).

Rows are saved only when their data changed. Sync writes are system
writes: they run outside the user's request (see system_writes()), so they
are not entered in NetBox's change log under the user who started the
sync, and plugins that act on user changes (such as approval workflows)
leave them alone.
"""
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rq.timeouts import JobTimeoutException

from netbox.context import current_request

from ..choices import MemberSinceSourceChoices
from ..models import DirectoryAccount, DirectoryGroup, DirectoryMembership
from . import connector_for

logger = logging.getLogger('netbox_reviews.sources.sync')

ACCOUNT_FIELDS = (
    'distinguished_name', 'account_type', 'sam_account_name', 'display_name', 'user_principal_name',
    'email', 'description', 'enabled', 'when_created', 'last_logon', 'password_last_set', 'account_expires',
)


@dataclass
class SyncResult:
    groups_added: int = 0
    groups_updated: int = 0
    groups_missing: int = 0
    members_added: int = 0
    members_removed: int = 0
    groups_total: int = 0
    member_lists_read: int = 0
    # Members of open reviews marked as removed or no longer in scope.
    out_of_scope: int = 0
    follow_ups_closed: int = 0
    # Why the members of a group were not read, one text per group. Not an error.
    not_read: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    def __str__(self):
        text = (
            f'Groups added: {self.groups_added}, updated: {self.groups_updated}, no longer in the source: '
            f'{self.groups_missing}. Member lists read: {self.member_lists_read} of {self.groups_total} groups. '
            f'Memberships added: {self.members_added}, removed: {self.members_removed}. '
            f'Objects no longer in scope: {self.out_of_scope}. Follow-ups closed: {self.follow_ups_closed}'
        )
        if self.errors:
            text += f'. Errors: {len(self.errors)}'
        return text


@contextmanager
def system_writes():
    """Run the enclosed writes as the system, not as the current web request's user."""
    token = current_request.set(None)
    try:
        yield
    finally:
        current_request.reset(token)


def _apply(obj, values):
    """Set the values on obj. True if any of them changed."""
    changed = False
    for name, value in values.items():
        if getattr(obj, name) != value:
            setattr(obj, name, value)
            changed = True
    return changed


def _group_values(entry):
    return {
        'name': entry.name[:256],
        'distinguished_name': entry.distinguished_name[:1024],
        'description': entry.description[:1024],
        'when_created': entry.when_created,
        'in_directory': True,
    }


def refresh_groups(connector, groups, result):
    """Re-read the given groups by external ID: picks up renames and moves,
    and flags groups deleted from the source."""
    now = timezone.now()
    for group in groups:
        entry = connector.fetch_group(group.external_id)
        if entry is None:
            if group.in_directory:
                group.in_directory = False
                group.save()
                result.groups_missing += 1
            continue
        if _apply(group, _group_values(entry)):
            group.save()
            result.groups_updated += 1
        DirectoryGroup.objects.filter(pk=group.pk).update(last_synced=now)


def add_groups(source, entries, **settings):
    """
    Add groups found on the "Add Groups" page and read the members of those
    under a policy. `settings` are review settings for new groups (policy,
    reviewer, reviewer group). Returns (groups, SyncResult).
    """
    result = SyncResult()
    now = timezone.now()
    groups = []
    with connector_for(source) as connector, system_writes():
        for entry in entries:
            external_id = str(entry.object_guid)
            group = DirectoryGroup.objects.filter(source=source, external_id=external_id).first()
            if group is None:
                group = DirectoryGroup(source=source, external_id=external_id, **settings)
                result.groups_added += 1
            _apply(group, _group_values(entry))
            group.last_synced = now
            group.save()
            groups.append(group)
        for group in groups:
            if group.under_review:
                try:
                    sync_group_members(group, connector, result)
                except JobTimeoutException:
                    raise
                except Exception as error:
                    logger.exception('Syncing members of %s failed', group)
                    result.errors.append(f'{group}: {error}')
    return groups, result


def _save_account(source, entry):
    """Create or update the DirectoryAccount for a source entry."""
    values = {name: getattr(entry, name) for name in ACCOUNT_FIELDS}
    # Cut text to the column sizes.
    for name, value in values.items():
        if isinstance(value, str):
            values[name] = value[:DirectoryAccount._meta.get_field(name).max_length]
    external_id = str(entry.object_guid) if entry.object_guid else ''
    accounts = DirectoryAccount.objects.filter(source=source)
    same_dn = accounts.filter(distinguished_name__iexact=entry.distinguished_name)
    if external_id:
        # An account first kept by its DN alone gets its ID once it can be read.
        account = accounts.filter(external_id=external_id).first() or same_dn.filter(external_id='').first()
        values['external_id'] = external_id
    else:
        # The member could not be read: it is the account last seen with this
        # DN, and what is known about it is kept.
        account = same_dn.order_by(F('last_synced').desc(nulls_last=True), '-pk').first()
        if account is not None:
            return account
    if account is None:
        account = DirectoryAccount(source=source, **values)
        account.save()
    elif _apply(account, values):
        account.save()
    return account


@transaction.atomic
def sync_group_members(group, connector, result):
    """Read the members of one group and update its memberships."""
    now = timezone.now()
    members = connector.fetch_members(group)

    current = {m.account_id: m for m in group.memberships.filter(removed_at__isnull=True)}
    seen_accounts = set()
    for entry in members.accounts:
        account = _save_account(group.source, entry)
        seen_accounts.add(account.pk)
        added = members.added.get(entry.distinguished_name.lower())
        membership = current.get(account.pk)
        if membership is None:
            # Without replication metadata, the first sync that sees it is the best date there is.
            since_source = MemberSinceSourceChoices.DIRECTORY if added else MemberSinceSourceChoices.FIRST_SEEN
            DirectoryMembership.objects.create(
                group=group, account=account, member_since=added or now, member_since_source=since_source,
                first_seen=now, last_seen=now,
            )
            result.members_added += 1
        elif added and (membership.member_since_source != MemberSinceSourceChoices.DIRECTORY
                        or membership.member_since != added):
            # Metadata became readable, or the member was removed and added back.
            membership.member_since = added
            membership.member_since_source = MemberSinceSourceChoices.DIRECTORY
            membership.save()

    DirectoryAccount.objects.filter(pk__in=seen_accounts).update(last_synced=now)
    DirectoryMembership.objects.filter(group=group, removed_at__isnull=True, account_id__in=seen_accounts).update(
        last_seen=now,
    )
    for account_id, membership in current.items():
        if account_id not in seen_accounts:
            membership.removed_at = now
            membership.save()
            result.members_removed += 1

    group.members_synced = now
    group.save(update_fields=['members_synced'])
    result.member_lists_read += 1
    return members


def sync_source(source, groups=None, refresh=True):
    """
    Refresh the groups added from a source (or only the given ones) and
    read the members of those under a policy. Returns a SyncResult. Errors
    in one group are logged and the others still sync. The source records
    when it was synced and the last error.
    """
    result = SyncResult()
    if groups is None:
        groups = DirectoryGroup.objects.filter(source=source)
    try:
        with connector_for(source) as connector, system_writes():
            if refresh:
                refresh_groups(connector, groups, result)
            for group in groups:
                group.refresh_from_db()
                result.groups_total += 1
                # Say so: without its members, a removal in this group cannot be found.
                if not group.in_directory:
                    result.not_read.append(f'{group}: members not read, because the group is not in the source.')
                    continue
                if not group.under_review:
                    result.not_read.append(f'{group}: members not read, because the group has no review policy.')
                    continue
                try:
                    sync_group_members(group, connector, result)
                except JobTimeoutException:
                    raise
                except Exception as error:
                    logger.exception('Syncing members of %s failed', group)
                    result.errors.append(f'{group}: {error}')
        _update_reviews(source, result)
    except JobTimeoutException:
        result.errors.append('The sync was stopped because it took longer than the sync_timeout setting allows.')
        _finish(source, result)
        raise
    except Exception as error:
        result.errors.append(str(error))
    _finish(source, result)
    return result


def _update_reviews(source, result):
    """Mark members that are gone in open reviews, and close their Remove follow-ups. Also covers
    members an earlier sync found gone."""
    from ..jobs import check_scope, close_done_follow_ups

    memberships = DirectoryMembership.objects.filter(group__source=source)
    try:
        with system_writes():
            result.out_of_scope = check_scope(memberships)
            result.follow_ups_closed = close_done_follow_ups(memberships)
    except JobTimeoutException:
        raise
    except Exception as error:
        logger.exception('Updating the reviews of %s failed', source)
        result.errors.append(f'The reviews could not be updated: {error}')


def _finish(source, result):
    """Record when the source was synced and what went wrong."""
    source.last_sync = timezone.now()
    source.last_error = '\n'.join(result.errors)[:4000]
    with system_writes():
        source.save(update_fields=['last_sync', 'last_error'])
    if result.errors:
        from ..notices import source_sync_failed
        source_sync_failed(source, source.last_error)
