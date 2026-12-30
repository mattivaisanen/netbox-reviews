# netbox-reviews

This plugin makes sure someone regularly checks that what is in NetBox is
still right, and keeps proof that they did. It can also check who belongs
to which Active Directory group. It is for teams that must keep their
records correct, or show an auditor who reviewed what and when.

You choose what is checked, how often and by whom. When it is time, NetBox
tells the reviewers, who go through the list and decide about each item.

![Objects of an open review, with a decision for each](docs/images/review-objects.png)

## What it does

- **Policies** say which objects are reviewed, how often, by whom and with
  which checklist. New objects that match are included by themselves.
- **Reviews** open on schedule, grouped for example by owner or site.
- **Decisions** are *Approve*, *Corrected*, *Issue found* or *Remove*. The
  last two stay open until someone has dealt with them.
- **Proof**: a policy can require a document or screenshot before a review is
  completed.
- **Access reviews** read groups and members from Active Directory. The
  plugin never changes the directory.
- **Notices** in NetBox when a review opens, is due soon or is late, also
  for email and webhooks through Event Rules.
- **Reports** for auditors: printable, CSV, Excel, or everything from a
  period in one ZIP.
- **REST API** and a dashboard widget with open and planned reviews.

Each decision is also written to the object's journal. The plugin never
changes the objects under review.

## Requirements

- NetBox 4.7 or later (tested on 4.7.0 and 4.7.7). On an older NetBox the
  plugin is skipped with a warning and NetBox starts without it.
- NetBox's background worker (`rqworker`).
- Optional: `python-ldap` for Active Directory, `openpyxl` for Excel.

## Installation

```bash
source /opt/netbox/venv/bin/activate
pip install "netbox-reviews[ad,excel] @ git+https://github.com/mattivaisanen/netbox-reviews.git@v0.2.0"
```

Leave out `ad` or `excel` if not needed. `python-ldap` needs the OpenLDAP
development packages to build (`libldap2-dev libsasl2-dev` on Debian and
Ubuntu); if NetBox already uses LDAP login, it is installed.

Enable the plugin in `configuration.py`, apply the database changes and
restart NetBox and its worker:

```python
PLUGINS = ['netbox_reviews']
```

```bash
cd /opt/netbox/netbox && python manage.py migrate
sudo systemctl restart netbox netbox-rq
```

Then add a policy under **Reviews → Setup → Policies** and give users the
permissions they need under **Admin → Permissions**:

| To... | Permission |
|---|---|
| See reviews and reports | view on review policies, reviews and review objects |
| Decide in and complete reviews (as one of the reviewers) | change on review objects |
| Open reviews by hand | add on reviews |
| Edit, cancel or reopen reviews | change on reviews, and either be one of the reviewers or have change on the review policy |
| Manage policies and sources | add / change / delete on review policies and sources |

## Upgrading

Read the [changelog](CHANGELOG.md), then install the new version by its
tag and run `migrate`, as above.

Restart NetBox and its worker. Users of **netbox-group-review** follow
[Moving from AD Group Review](docs/upgrade-from-group-review.md): their
groups, members and reviews are copied over with one command.

## Uninstalling

While the plugin is still installed, remove the rows in NetBox's own
tables that point at it, then optionally its tables:

```bash
cd /opt/netbox/netbox
python manage.py prepare_reviews_uninstall
python manage.py migrate netbox_reviews zero
```

Remove `netbox_reviews` from `PLUGINS` and `PLUGINS_CONFIG`, restart
NetBox and its worker, then `pip uninstall netbox-reviews`. Journal
entries stay on the reviewed objects. Files added as proof stay in the folder
`netbox-reviews` of NetBox's media storage; delete it if they are not needed.

## Documentation

- [Using the plugin](docs/usage.md)
- [Configuration](docs/configuration.md)
- [Moving from AD Group Review](docs/upgrade-from-group-review.md)
- [Integrating other plugins](docs/integrating.md)
- [Developer notes](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE).
