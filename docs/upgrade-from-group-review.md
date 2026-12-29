# Moving from AD Group Review

`netbox-group-review` is now part of this plugin. Its groups, accounts,
memberships and reviews are copied over with one command; nothing has to
be entered again.

## Steps

1. Install this plugin with AD support, next to the old one:

   ```bash
   source /opt/netbox/venv/bin/activate
   pip install "netbox-reviews[ad,excel] @ git+https://github.com/mattivaisanen/netbox-reviews.git@v0.2.0"
   ```

2. Add it to `PLUGINS`, keeping the old one for now. Then migrate, see
   what would be copied, copy it and restart:

   ```python
   PLUGINS = ['netbox_group_review', 'netbox_reviews']
   ```

   ```bash
   cd /opt/netbox/netbox
   python manage.py migrate
   python manage.py import_group_review --dry-run
   python manage.py import_group_review
   sudo systemctl restart netbox netbox-rq
   ```

   Tags, journal entries, bookmarks and subscriptions move to the new
   objects, so the old plugin no longer shows them. Copy when you are
   ready to switch. The command can be run again later; rows already
   copied are skipped.

3. Check the copy under **Reviews → Setup → Sources → Active Directory**
   and **Reviews → Reviews**.

4. Move the connection settings from
   `PLUGINS_CONFIG['netbox_group_review']` to
   `PLUGINS_CONFIG['netbox_reviews']['sources']['Active Directory']`. The
   settings inside are the same, and the last key must be the exact name of
   the source. Restart NetBox and its worker. Until the settings are moved,
   the old ones are read and the source page shows a warning. That works
   only while the source is named *Active Directory*. Check that the
   warning is gone before you go on.

5. Remove the old plugin:

   ```bash
   python manage.py prepare_group_review_uninstall
   python manage.py migrate netbox_group_review zero
   ```

   Remove `netbox_group_review` from `PLUGINS` and `PLUGINS_CONFIG`,
   restart NetBox and its worker, then `pip uninstall netbox-group-review`.

## What becomes what

| AD Group Review | netbox-reviews |
|---|---|
| Settings | Source *Active Directory* |
| AD group | Directory group, on the same source |
| Review interval of a group | Policy *AD group access review (N days)*, one per interval, one review per group |
| AD account, group membership | Directory account, directory membership, with their dates |
| Review campaign | Review, with its due date, reviewer and completion |
| Review item: Approve / Remove | Review object: *Approve* / *Remove*; a removal seen in AD closes the follow-up, and a review with other removals gets the status *Follow-ups open* |
| Who did what | Audit trail steps marked *Imported* |
| Tags, journal entries, bookmarks, subscriptions | Moved to the new objects |
| Object permissions on the old types | Extended to the new types |

The old plugin's own tables are only read. If something looks wrong, it
still works until step 5.
