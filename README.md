# netbox-reviews

A NetBox plugin for recurring reviews: someone checks a set of objects on
a schedule, decides about each one, and the plugin keeps the record an
auditor asks for.

Two kinds of review share the same screens, notices and reports:

- **Data reviews.** NetBox data goes stale unless someone checks it. A
  policy says which objects are reviewed, how often and by whom; a review
  opens on schedule with those objects, and the reviewer approves,
  corrects or flags each one.
- **Access reviews.** Group memberships pile up as people change roles or
  leave. The plugin reads groups and their members from a directory
  (Active Directory today) and reviews each group's members on a
  schedule. A member marked for removal stays open until a later sync
  sees the membership gone. The directory is only read, never changed.

Standards such as ISO/IEC 27001 expect both: reviews at planned intervals,
and a record of who reviewed what, when, and with what outcome.

## How it works

1. A **review policy** picks objects by type and a NetBox list filter
   (`status=active&role=firewall`), and sets the interval, the reviewer
   group, a checklist and the control reference. Objects added later are
   covered automatically.
2. The policy groups its objects into **reviews**: one per owner by
   default, or per site, tenant, directory group or any other relation,
   or all in one.
3. When a review is due, it opens and the reviewers are notified. They
   go through the objects one by one: answer the checklist, pick
   *Approve*, *Corrected*, *Issue found* or *Remove*, and **Submit and
   next**. Objects with nothing wrong can be approved together.
4. When every object is decided, a reviewer completes the review. The
   report shows what was reviewed, when, by whom and with what outcome,
   and can be printed or downloaded as CSV or Excel with a checksum.
5. *Issue found* and *Remove* open a follow-up that is closed by hand,
   or automatically once the object is gone or the membership removed.

Every decision is also written to the object's journal. The plugin never
changes the objects under review.

## Requirements

- NetBox 4.7 or later, with its background worker (`rqworker`) running.
- Optional: `python-ldap` for Active Directory sources, `openpyxl` for
  Excel downloads.

## Installation

```bash
source /opt/netbox/venv/bin/activate
pip install "netbox-reviews[ad,excel] @ git+https://github.com/mattivaisanen/netbox-reviews.git"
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
| Open reviews by hand / edit or cancel them | add / change on reviews |
| Manage policies and sources | add / change / delete on review policies and sources |

## Upgrading

```bash
pip install --upgrade --force-reinstall --no-deps git+https://github.com/mattivaisanen/netbox-reviews.git
cd /opt/netbox/netbox && python manage.py migrate
```

Restart NetBox and its worker. The [changelog](CHANGELOG.md) lists what
each version needs. Users of **netbox-group-review** follow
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
entries stay on the reviewed objects.

## Documentation

- [Using the plugin](docs/usage.md)
- [Configuration](docs/configuration.md)
- [Moving from AD Group Review](docs/upgrade-from-group-review.md)
- [Integrating other plugins](docs/integrating.md)
- [Developer notes](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE).
