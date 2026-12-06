# Changelog

## Unreleased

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
