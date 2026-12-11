# Changelog

## 0.2.0 (unreleased)

Reviews now cover a set of objects at once, and AD Group Review
(`netbox-group-review`) is part of this plugin.

New:

- Reviews as a round over a bundle of objects: one review per owner by
  default, or per any relation, per policy or per object. Reviews open on
  schedule (or by hand), with a fixed list of objects.
- Guided reviewing: **Continue** and **Submit and next** through the
  objects, a checklist per object, and bulk approve for objects with no
  failed check (when the policy allows it).
- Decisions *Approve*, *Corrected*, *Issue found* and *Remove*; the last
  two open a follow-up, closed by hand or automatically.
- Review tabs: Objects, Audit trail and Report. A printable report with a
  summary, timeline, outcome, audit trail, signature lines and a SHA-256
  checksum; CSV and Excel downloads.
- Audit summary: Excel export and an audit pack (ZIP with every report).
- Sources: Active Directory groups and their members, synced on a
  schedule; group membership access reviews.
- Policy settings: reminder days, escalation group, follow-up days,
  retired statuses, block self-review, bulk approve.
- Event types Review opened, Review completed, Follow-up open and Source
  sync failed.
- `import_group_review` command; the same copy runs during `migrate`.
- Optional extras `ad` (python-ldap) and `excel` (openpyxl).

Changed:

- Existing reviews become completed one-object reviews, and existing
  policies keep reviewing one object at a time. Results *Confirmed* and
  *Issues found* are now *Approve* and *Issue found*.
- Permission to decide is now `change` on review objects; existing
  permissions are carried over.
- REST API: `reviews` are now review rounds; single decisions are under
  `review-objects`, which still accepts the old fields on `POST`.
- `netbox_reviews.public` API version 3: `open_review_id` and
  `open_review_for()`.

Upgrading: run `migrate`. Users of AD Group Review follow
[docs/upgrade-from-group-review.md](docs/upgrade-from-group-review.md).

### Earlier changes in 0.2.0

New:

- Checklist on review policies: items the reviewer answers one by one
  with Pass, Fail or Not applicable when recording a review. Items are
  added, moved and removed as rows on the policy form. Each review keeps
  the answers, and a failed item rules out the result Confirmed.

Changed:

- A policy's "Checklist" text is now called "Instructions". In the REST
  API it is `instructions`; `checklist` is now the list of checklist items.
- Shorter labels, headings and empty-table text on the Review status and
  Audit summary pages. "Only what I may review" is now
  "I can review".

Removed:

- Findings and exceptions (accepted risks), with the Findings and
  Exceptions pages, their REST API, the "Exception expiring" notice and
  the `max_exception_days` and `exception_warning_days` settings. The
  plugin now only does reviews. Upgrading deletes existing exceptions.
- `netbox_reviews.public` API version 2: `register_finding`,
  `active_exception_for`, `exception_add_url` and the `EXCEPTION_*`
  values are gone.

Fixed:

- The policy edit form shows the instructions field.
- The filters on the Review status and Audit summary pages line up in one
  row, and empty tables say what was not found.

## 0.1.0 (2026-12-04)

New:

- Review policies: which objects must be reviewed (object type and NetBox
  list filter), how often, by whom, with a checklist and a control
  reference.
- Reviews panel on object pages, **Mark reviewed** for one object or for
  the ticked rows of a list, and a journal entry for every review.
- Review status, My Reviews and Review History pages, and a Reviews
  dashboard widget.
- Exceptions: accepted risks with reason, compensating measures, risk
  owner and expiry (365 days at most by default), closable early.
- Findings page, with the built-in "Review overdue" check and checks added
  by other plugins.
- Audit summary page for a chosen period, and CSV export of the reports.
- Daily notices for reviews due soon or overdue and for expiring
  exceptions, as NetBox notifications and Event Rule events.
- REST API for policies, reviews (recording too) and exceptions, plus
  review status and findings.
