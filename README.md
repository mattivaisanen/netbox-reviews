# netbox-reviews

A NetBox plugin that keeps NetBox data trustworthy and gives auditors the
evidence they ask for.

Data in NetBox goes stale unless someone checks it now and then. This
plugin makes that check a scheduled, recorded task:

- **Reviews:** you decide which objects must be reviewed, how often and by
  whom ("every active firewall, every 90 days, by the network team").
  NetBox shows what is due and overdue, and reviewers confirm an object
  with one click, or many objects at once from a list.
- **Exceptions:** when something is knowingly left as it is, record it as
  an accepted risk with a reason, compensating measures, a risk owner and
  an expiry date. Expired exceptions come back as open findings.
- **Audit reports:** review status, review history, open findings and the
  exception register, as filterable pages, CSV exports and a printable
  audit summary for a chosen period.

It works with any NetBox object type, including other plugins' models.

## How it works

- A **review policy** picks objects by type and a NetBox list filter, the
  same filter you see in the address bar of an object list
  (`status=active&role=firewall`). Objects added later are covered
  automatically.
- Each object's page shows a **Reviews** panel: last review, next due
  date, status, changes since the last review, and a **Mark reviewed**
  button. Lists of covered objects get a **Mark Reviewed** button for the
  ticked rows.
- Members of the policy's **reviewer group** and the object's **owner**
  (NetBox's Owners) may review. Without either, anyone with the
  permission to add reviews may.
- Every review is kept as an unchangeable record with a copy of the
  object's data, and is also written to the object's **journal**.
- **Findings** come from checks. The plugin has one itself ("Review
  overdue"); other plugins can add theirs. A finding is open until an
  active exception covers it.
- A daily background job tells reviewers about reviews that are due soon
  or overdue, and tells whoever accepted an exception before it expires,
  through NetBox notifications and Event Rules (for e-mail or webhooks).

## What stays the same

The plugin never changes NetBox's own tables or other objects' data. All
due dates, statuses and findings are computed from its own three tables.

## Requirements

- NetBox 4.7 or later (tested with 4.7.0 and 4.7.5). NetBox refuses to
  load the plugin on older versions.
- No other plugins or Python packages.
- NetBox's background worker (`rqworker`) running, for the daily notices.

## Installation

Install into NetBox's Python environment:

```bash
pip install git+https://github.com/mattivaisanen/netbox-reviews.git
```

Enable it in `configuration.py`:

```python
PLUGINS = ['netbox_reviews']
```

Apply the database changes and restart NetBox and its worker:

```bash
cd /opt/netbox/netbox && python manage.py migrate netbox_reviews
sudo systemctl restart netbox netbox-rq
```

Then add a policy under **Reviews → Review Policies**, and give users the
`netbox_reviews` permissions they need under **Admin → Permissions**:

| To... | Permission |
|---|---|
| See the panel, status and reports | view on review policies, reviews and exceptions |
| Record reviews | add on reviews |
| Accept, close or edit exceptions | add / change on exceptions |
| Manage policies | add / change / delete on review policies |

## Upgrading

```bash
pip install --upgrade --force-reinstall --no-deps git+https://github.com/mattivaisanen/netbox-reviews.git
cd /opt/netbox/netbox && python manage.py migrate
```

Then restart NetBox and its worker. The [changelog](CHANGELOG.md) lists
what each version needs.

## Uninstalling

1. While the plugin is still installed, remove what would break NetBox
   pages once it is gone (notifications, bookmarks and the like about its
   objects, and its dashboard widget), then optionally its tables:

   ```bash
   cd /opt/netbox/netbox
   python manage.py prepare_reviews_uninstall
   python manage.py migrate netbox_reviews zero
   ```

2. Remove `netbox_reviews` from `PLUGINS` (and `PLUGINS_CONFIG`), restart
   NetBox and its worker, then `pip uninstall netbox-reviews`.

Journal entries written by reviews stay on the reviewed objects.

## Documentation

- [Using the plugin](docs/usage.md)
- [Configuration](docs/configuration.md)
- [Integrating other plugins](docs/integrating.md)
- [Developer notes](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE).
