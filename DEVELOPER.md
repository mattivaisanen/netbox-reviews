# Developer guide

How the plugin is put together, and why.

## Ground rules

- **NetBox 4.7+ only**, through documented plugin extension points:
  generic views, `register_model_view`, `PluginTemplateExtension`,
  `DashboardWidget`, `system_job`, `netbox.events.EventType`. No
  monkey-patching and no changes to NetBox's own tables.
- **No dependency on other plugins.** Others reach this one only through
  `public.py`; this plugin imports none of them.
- **Nothing stored that can be computed.** Due dates and statuses are
  worked out when asked for.
- **Safe to remove.** Foreign keys to NetBox tables use
  `db_constraint=False`, so leftover tables never block deleting a user
  or group. `prepare_reviews_uninstall` cleans up the rows in
  NetBox's tables that point at this plugin.
- **No database queries at startup.** `ready()` only imports the modules
  that register the job and widget.

## Module map

| Module | Responsibility |
|---|---|
| `models.py` | `ReviewPolicy` (NetBox model), `Review` (change-logged only, append-only), `SentNotice`. |
| `filters.py` | A policy's filter: the model's own NetBox FilterSet run on the stored query string (`covered_objects()`), validation (`filter_error()`), and which object types may be used. |
| `status.py` | `annotate()`: last review, due date and status for every covered object in one query. Who may review (`can_review()`, `reviewable_q()`, `reviewers()`). |
| `recording.py` | Saving a review: the row, the object's data, the journal entry. |
| `reports.py` | Data behind the Review Status and Audit Summary pages; CSV output. |
| `jobs.py` | The daily system job: notices, each sent once. |
| `event_types.py` | The plugin's NetBox event types, registered on import. |
| `public.py` | The stable interface for other plugins. |
| `template_content.py` | The Reviews panel on object pages and **Mark Reviewed** above lists. |
| `widgets.py` | The Reviews dashboard widget. |
| `views.py`, `forms.py`, `filtersets.py`, `tables.py`, `urls.py`, `navigation.py`, `api/` | Standard NetBox UI and REST API. |
| `management/commands/prepare_reviews_uninstall.py` | Removes rows that would break NetBox pages once the plugin is gone. |

## Review status in the database

`status.annotate(policy)` adds to the covered objects' queryset:

- `review_last` and `review_by`: subqueries on the newest `Review` of that
  object under that policy (indexed on policy, object type, object id,
  time);
- `review_due`: the date of `review_last` (in NetBox's time zone) plus
  the interval, or the policy's first due date;
- `review_status`: a `CASE` on those.

So lists can be filtered, counted and paged in the database. The Review
Status page chains the querysets of several policies (`ChainedRows`) and
pages through them with Django's paginator without loading every row.

## Who may review

`add_review` permission, plus one of: superuser, member of the policy's
reviewer group, member of the object's NetBox owner (its users or groups),
or the policy has no group and the object no owner. Models without an
`owner` field only use the group.

## Why there are no findings or exceptions

Version 0.1.0 also had findings (rules other plugins registered) and
exceptions (accepted risks). With no rules of its own, the plugin showed
findings it did not calculate, which only made sense with one other plugin
installed. Risks now belong to the plugin that finds them. Migration
`0004_remove_exceptions` drops the exceptions table and first removes
NetBox rows that point at it (notifications, subscriptions, bookmarks,
changelog entries), because NetBox pages fail on rows whose object type
no longer exists.

## NetBox internals used

| Internal | Why | Where |
|---|---|---|
| `netbox.registry['filtersets']` | Find a model's FilterSet for policy filters. | `filters.py` |
| `ObjectType.objects.with_feature('bookmarks')` | Which object types are offered (real NetBox objects). | `filters.py` |
| `utilities.serialization.serialize_object` / `serialize_object()` | The object's data saved with each review. | `recording.py` |
| `extras.events.EventContext`, `flush_events` | Fire Event Rules from the daily job. | `jobs.py` |
| `users.models.Owner` | Object owners may review. | `status.py` |
| List page's template context passes the model as `object` (class or empty instance). | **Mark Reviewed** above lists. | `template_content.py` |

## Tests

```bash
cd /opt/netbox/netbox && python manage.py test netbox_reviews
```

Every behavior change gets a test. Sites are used as the reviewed objects.
