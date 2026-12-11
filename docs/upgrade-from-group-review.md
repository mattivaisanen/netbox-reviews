# Moving from AD Group Review

`netbox-group-review` is now part of this plugin. Its groups, accounts,
memberships and reviews are copied over automatically; nothing has to be
entered again.

## Steps

1. Install this plugin with AD support, next to the old one:

   ```bash
   source /opt/netbox/venv/bin/activate
   pip install "netbox-reviews[ad,excel] @ git+https://github.com/mattivaisanen/netbox-reviews.git"
   ```

2. Add it to `PLUGINS`, keeping the old one for now, then migrate and
   restart:

   ```python
   PLUGINS = ['netbox_group_review', 'netbox_reviews']
   ```

   ```bash
   cd /opt/netbox/netbox && python manage.py migrate
   sudo systemctl restart netbox netbox-rq
   ```

   `migrate` copies the data. To see first what it would copy, migrate
   in two steps:

   ```bash
   python manage.py migrate netbox_reviews 0009
   python manage.py import_group_review --dry-run
   python manage.py migrate
   ```

   `import_group_review` can also be run later to copy anything added to
   the old plugin since; rows already copied are skipped.

3. Check the copy under **Reviews → Setup → Sources → Active Directory**
   and **Reviews → Reviews**.

4. Move the connection settings from
   `PLUGINS_CONFIG['netbox_group_review']` to
   `PLUGINS_CONFIG['netbox_reviews']['sources']['Active Directory']`. The
   keys are the same. Until then the old settings are read, and the
   source page shows a warning.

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
| Review item: Approve / Remove | Review object: *Approve* / *Remove*; a removal seen in AD closes the follow-up |
| Who did what | Audit trail steps marked *Imported* |
| Tags, journal entries, bookmarks, subscriptions | Moved to the new objects |
| Object permissions on the old types | Extended to the new types |

The old tables are only read. If something looks wrong, the old plugin
still works until step 5.
