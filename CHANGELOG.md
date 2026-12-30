# Changelog

## 0.2.0 (2026-12-22)

Reviews now cover a set of objects at once, and AD Group Review
(`netbox-group-review`) is part of this plugin.

New:

- Reviews as a round over a bundle of objects: one review per owner by
  default, or per any relation, per policy or per object. Reviews open on
  schedule (or by hand), with a fixed list of objects.
- Guided reviewing: **Continue** and **Submit and Next** through the
  objects, a checklist per object, and deciding several objects at once
  (when the policy allows it). With a checklist, every object is answered
  on its own row.
- Decisions *Approve*, *Corrected*, *Issue found* and *Remove*; the last
  two open a follow-up, closed by hand or automatically.
- Review tabs: Objects, Audit trail and Report. A printable report with a
  summary, timeline, outcome, audit trail, signature lines and a SHA-256
  checksum; CSV and Excel downloads.
- Audit summary: Excel export and an audit pack (ZIP with every report).
- Sources: Active Directory groups and their members, synced on a
  schedule; group membership access reviews.
- When adding directory groups, choose if their first review opens now or
  at a set time. Groups without a time follow the policy's schedule.
- Policy settings: reminder days, escalation group, follow-up days,
  retired statuses, block self-review, bulk approve.
- Event types Review opened, Review completed, Follow-up open, Source
  sync failed and Review policy filter broken.
- A policy whose filter stops working is marked on its page, Review
  status and Audit summary, and its groups are told every day.
- `import_group_review` command that copies AD Group Review's data. It has
  a dry run, and nothing is copied until you run it.
- REST API: `review_count` on policies, and `status/` in the API schema.
- Reviewers are warned about accounts that have not logged on for
  `stale_logon_days`.
- Policy filters accept custom fields (`cf_...`).
- **Require proof** on a policy or an open review: the review cannot be
  completed until a document or screenshot is added. The files are kept with
  the review and listed in its report. `max_proof_mb` sets the maximum size.
- Canceled reviews can be reopened, on the page or with the REST API action
  `reopen`.
- *Corrected*, *Issue found* and *Remove* can be saved for several selected
  objects of a review, with one comment, when the policy allows deciding
  several at once.
- The objects of a policy are selected with *Include* and *Exclude* rows
  instead of a typed filter, with a live count of the result. Existing
  filters are shown as rows and select the same objects as before.
- `sync_timeout` setting, and `manage.py` commands warn about wrong values
  in `configuration.py`.
- Optional extras `ad` (python-ldap) and `excel` (openpyxl).
- My Reviews: tick several single objects of a policy and mark them reviewed
  together. With a checklist, each object gets its own answers and decision.

Changed:

- A review with open follow-ups is no longer completed. Its status is
  *Follow-ups open* until the last follow-up is closed. Upgrading also
  changes completed reviews that still have open follow-ups. Due dates and
  "on time" count from the day the decisions were submitted.
- REST API: reviews have the status `follow_up`, `submitted_at` and
  `submitted_by`. `completed_at` is empty while follow-ups are open.
- My Reviews also lists reviews that wait for follow-ups.
- The dashboard widget lists open reviews, reviews with open follow-ups
  and planned reviews with their dates, instead of counting objects. An
  icon shows the status, and the earliest date comes first. Days ahead,
  maximum number of reviews and review policies can be set.
- Existing reviews become completed one-object reviews, and existing
  policies keep reviewing one object at a time. Results *Confirmed* and
  *Issues found* are now *Approve* and *Issue found*.
- Permission to decide is now `change` on review objects; existing
  permissions are carried over.
- REST API: `reviews` are now review rounds; single decisions are under
  `review-objects`, which still accepts the old fields on `POST`.
  `POST` to `reviews` still marks an object reviewed.
- REST API: a policy's `checklist` still accepts the text it was in 0.1.0
  and saves it as `instructions`.
- REST API: `decide`, `complete`, `cancel` and `sync` no longer need the
  add permission, only the one in the readme.
- Passwords, keys and other secrets are left out of the object data kept
  with a decision, and upgrading removes them from existing decisions.
  The data is shown only to users who may view the object, and is `null`
  in the REST API for others and in webhooks.
- Permissions limited to some policies or reviews are followed everywhere.
- A reviewer with several objects due gets one notification per policy.
- Buttons, colors and menu names follow NetBox and are the same on every
  page: **Filter** and **Clear** above the reports, gray export buttons, and
  yellow for *Pending*. The menu uses the same names as the pages.
- `history/` and `record/` addresses lead to the new pages.
- `netbox_reviews.public` API version 3: `open_review_id`,
  `open_review_for()` and an optional `user` argument.
- The policy form shows the needed settings first. The rest is behind two
  headings that open on click; a heading opens by itself when something in it
  is set.
- An empty list of review policies says what a policy is for.
- All texts are reviewed and use clear, standard English. *What was done* is
  now *Action taken* and *By hand only* is *Manual only*. Stored values,
  settings and API fields keep their names; column headings in exports and
  label texts in the API follow the new texts.

Fixed:

- Deleting a review failed.
- An object matching a filter in several ways was counted several times.
- The Reviews column of the policy list showed an internal name.
- Text starting with `=`, `+`, `-` or `@` was exported as a formula.
- A source without connection settings now shows where to add them and which
  settings match no source, instead of only "server_uri is not set". The
  Sources page shows this too, and the form warns before a source is renamed.
- `import_group_review` saved each new policy first without its filter and
  then again with it. The policy is now saved once, with its filter.
- `import_group_review` stored custom field data as text, so later changes to
  the copied groups, accounts and memberships failed with an error. Upgrading
  repairs data that is already copied.
- A wrong address on Mark Reviewed gave a server error.
- A *Remove* follow-up for a group member stayed open for up to a day after a
  sync found the member removed. The sync now closes it.
- Former group members were included in reviews when the policy had no
  `current=true` filter. They are now covered only if the filter names
  `current`.
- A member removed while a review is open needs no decision anymore. The sync
  marks the member as *Removed before the decision*. REST API: `scope_state`
  has the new value `removed`.
- The sync log shows how many member lists were read and names the groups
  whose members were not read, with the reason.
- A failing notice stopped the ones after it and was never sent.
- Editing and canceling a review now also check that the user is one of its
  reviewers or may change its policy.
- A new policy kept one review per object after picking an object type,
  instead of suggesting one per owner.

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
  "Reviews I can complete".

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
