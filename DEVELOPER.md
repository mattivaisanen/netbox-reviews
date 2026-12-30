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
  that register jobs, filtersets and the widget.
- **Optional libraries are imported lazily.** `python-ldap` only inside
  the AD connector, `openpyxl` only for Excel downloads.

## Data model

- `ReviewPolicy`: which objects (type + filter), how often, by whom, and
  how they are grouped (`bundle_by`).
- `Review`: one review of one bundle (`bundle_key`: `''` for all objects,
  `'<field>:<pk>'` per relation, `'object:<pk>'` per object). At most one
  open review per policy and bundle (constraint). `submitted_at` is when the
  decisions became final, and what every due date counts from. `completed_at`
  is set at the same time, or when the last follow-up closes (status
  `follow_up` in between).
- `ReviewItem`: one object in a review, with its decision, checklist
  answers, facts (data shown to the reviewer) and follow-up. Was `Review`
  before 0.2.0 (migration 0005 renames it; 0006 wraps old rows in
  completed one-object reviews).
- `ReviewProof`: a file added to a review as proof. Objects marked reviewed
  together share one stored file, which is deleted with its last row.
- `ReviewEvent`: the audit trail, append-only.
- `Source`, `DirectoryGroup`, `DirectoryAccount`, `DirectoryMembership`:
  data read from directories. A removed membership keeps its row with
  `removed_at` set. `DirectoryGroup.first_review_at` replaces the policy's
  first due date for that group until its first review is submitted. The
  15-minute source job opens these reviews.

## Module map

| Module | Responsibility |
|---|---|
| `models/` | The models above, plus `SentNotice`. |
| `bundles.py` | Grouping covered objects into bundles, opening reviews, the schedule. |
| `recording.py` | Every change to a review: decide, complete, cancel, reopen, follow-ups, one-object reviews. Writes events and journal entries. |
| `status.py` | Due dates and status per object in one query; who may decide. |
| `notices.py` | Notifications and Event Rule events, each sent once. |
| `jobs.py` | The daily system job: open due reviews, scope checks, follow-ups, notices. |
| `filters.py` | A policy's filter: the model's own FilterSet on the stored query string. |
| `conditions.py` | The same filter as rows for the policy form, and back to text. |
| `proof.py` | Which files are accepted as proof, and storing them. |
| `reports.py` | Report rows, checksum, CSV/Excel, audit pack. |
| `sources/` | Connector interface (`__init__.py`), AD connector (`ad.py`), settings (`config.py`), sync into the directory tables (`sync.py`), sync jobs. |
| `settings.py` | Reads and checks `PLUGINS_CONFIG`. |
| `access.py` | Permission checks on single objects, and who may see an object's saved data. |
| `redact.py` | Which fields count as secrets and are never copied into a review. |
| `importer.py` | Copy of AD Group Review's data (`import_group_review`). |
| `public.py` | The stable interface for other plugins. |
| `views/`, `forms.py`, `filtersets.py`, `tables.py`, `urls.py`, `navigation.py`, `api/` | Standard NetBox UI and REST API. |

## Adding a kind of source

Write a `Connector` subclass (see `sources/__init__.py`) with
`find_groups`, `fetch_group` and `fetch_members`, add it to `CONNECTORS`
and its kind to `SourceKindChoices`. Sync, pages and follow-ups are
shared.

## Facts and hooks on reviewed models

A reviewed model can define, all optional:

- `review_facts()`: label/value pairs shown to the reviewer and kept with
  the decision;
- `review_account_name()`: the account behind the object, for
  block-self-review;
- `review_removed()`: a note when the object counts as removed, which
  closes a *Remove* follow-up.

## The object's saved data

Each decision keeps the object's data in `ReviewItem.object_data`, without
fields named like secrets (`redact.py`). It must not be named `snapshot`,
a method NetBox calls on every change-logged object; only the REST API
field keeps that name. Users see it if they may view the object, or, once
it is deleted, every object of its type.

## When a directory read cannot be trusted

A member missing from a sync counts as removed, so a doubtful read raises
an error and changes nothing:

- a timeout or lost connection fails the group; only "no such object", "no
  access" and referrals to another domain keep a member by its DN;
- an account that can only be read by DN is matched to the known account
  with that DN;
- AD leaves out the member list both for an empty group and when it may
  not be read. If accounts still name the group in `memberOf`, it is an
  error. If those are hidden too, the two cannot be told apart.

## Filters as rows

A policy stores its filter as text only. The policy form splits it into
rows (`conditions.split`) and joins them again (`conditions.join`):

- the fields come from the filter form of the object type's list page, so
  plugins and custom fields need no extra code;
- a part that no row can say exactly, or that names an object the user may
  not view, stays text and is saved unchanged;
- `role=router` is shown as the row *Role*, which saves IDs. If the rows still
  say the same as the saved filter, the saved text is kept.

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

## Who may decide

`change_reviewitem` permission, plus one of: superuser, the review's
reviewer, a member of its reviewer group or owner (copied from the bundle
or policy when the review opens), or the owner of the object itself. A
review naming nobody is open to anyone with the permission.

Editing, canceling and reopening (`status.can_manage`) need `change_review`, plus
either the right to decide in the review or `change` on its policy.

## Proof files

NetBox's media view checks permissions only for its own folders. Any signed-in
user who knows the address of a plugin's file can open it. So the stored names
are random, and pages and the REST API link to `ProofFileView`, which checks
that the user may view the review. Files that could run scripts in the browser
are not accepted.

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
| `netbox.registry['views']` | Find the filter form of a model's list page for the policy form. Without it, only the name and specific objects are offered. | `conditions.py` |
| `ObjectType.objects.with_feature('bookmarks')` | Which object types are offered (real NetBox objects). | `filters.py` |
| `utilities.serialization.serialize_object` / `serialize_object()` | The object's data saved with each decision. | `recording.py` |
| `user._object_perm_cache`, `qs_filter_from_constraints` | Whether a view permission has constraints, for data of deleted objects. | `access.py` |
| `TokenPermissions` | Other permissions than "add" for API actions. | `api/views.py` |
| `utilities.filtersets.register_filterset` | Policy filters on this plugin's own models. | `filtersets.py` |
| `core.models.JobsMixin` | Sync jobs attached to a source. | `models/directory.py` |
| `extras.events.EventContext`, `flush_events` | Fire Event Rules from the daily job. | `notices.py` |
| `users.models.Owner` | Object owners may review. | `status.py` |
| List page's template context passes the model as `object` (class or empty instance). | **Mark Reviewed** above lists. | `template_content.py` |

## Tests

```bash
cd /opt/netbox/netbox && python manage.py test netbox_reviews
```

Sites are the reviewed objects; sources use a fake connector. The suite
is kept small to save CI minutes. Pull requests test the newest NetBox only:
run the workflow by hand before a release to test 4.7.0 too.
