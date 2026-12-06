# Using the plugin

## Review policies

**Reviews → Review Policies → Add.**

| Field | Meaning |
|---|---|
| Object type | What is reviewed: sites, devices, prefixes, contacts, another plugin's model. |
| Filter | Which of them, as a NetBox list filter: open the object list, filter it, and copy the part of the address after `?` (`status=active&tenant=ops`). Empty: all. Unknown filter names are refused. |
| Interval | Days between reviews of each object. |
| Due soon | How many days before the due date the status turns *Due soon*. |
| First review due | Due date for objects never reviewed under this policy. |
| Reviewer group | Members may review. The object's owner always may. |
| Checklist | Items the reviewer answers one by one with *Pass*, *Fail* or *Not applicable* when recording a review. **Add** a row per item; the arrows change the order, the bin removes an item. |
| Instructions | How to review; shown when recording a review. Markdown. |
| Control reference | The requirement this policy implements, as your auditor names it. |

An object can be under several policies; each is tracked on its own.
Disabling a policy stops it making anything due and keeps its history. A
policy with reviews cannot be deleted.

## Statuses

| Status | Meaning |
|---|---|
| OK | Reviewed, next review more than "due soon" days away. |
| Due soon | Next review within "due soon" days. |
| Overdue | Due date passed. |
| Never reviewed | No review yet, first due date not passed. |

## Recording reviews

- On an object's page, **Mark reviewed** in the Reviews panel.
- On a list, tick rows and press **Mark Reviewed**. Objects the policy
  doesn't cover, or that you may not review, are skipped and counted.
- Pick a result: *Confirmed* (data is correct), *Corrected* (you fixed
  it), *Issues found* (something is wrong and still open). The last two
  need a comment.
- If the policy has a checklist, answer every item. A failed item rules
  out *Confirmed*. The review keeps the items as they read at the time
  with their answers, and the journal entry lists them.
- Through the REST API, `POST /api/plugins/reviews/reviews/` takes the
  answers as `checks`, a list of `pass`, `fail` or `na` in the policy's
  order.

Reviews cannot be edited. Only superusers can delete one.

## Exceptions

An exception accepts one finding on one object until its expiry date.
Add one from the Findings page (**Accept risk**), from an object's Reviews
panel, or under **Reviews → Exceptions**. To renew, add a new one; to end
early, press **Close** and say why. *All findings on the object* is
possible but shows separately in reports, because it hides every future
finding too.

## Reports

| Page | Shows |
|---|---|
| My Reviews | What you may review and is not OK. |
| Review Status | Per policy: objects, % on time, overdue and never reviewed; every object with its status. CSV export. |
| Review History | Every review, filterable by policy, result, reviewer and date. Export from the list. |
| Findings | Open findings from all checks. CSV export. |
| Exceptions | The exception register, filterable by status, expiry and owner. |
| Audit Summary | One printable page for a period: policies, reviews, exceptions and open findings. |
