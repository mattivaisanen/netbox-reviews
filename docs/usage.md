# Using the plugin

## Policies

**Reviews → Setup → Policies → Add.**

| Field | Meaning |
|---|---|
| Object type | What is reviewed: any NetBox or plugin model, or this plugin's directory memberships for access reviews. |
| Objects | Which objects of the type are reviewed. See [Selecting objects](#selecting-objects). Without rows: all. |
| One review per | How objects are grouped into reviews: *Owner* (the default where the type has one), another relation such as site or tenant, *Policy* (all objects in one review), or *Object* (each object reviewed on its own, as in 0.1). |
| Interval | The number of days between reviews. |
| Days to review | How many days before the due date a review opens. |
| First review due | Due date of the first reviews. |
| Reminders | Days before the due date when reviewers get a reminder (`14, 7, 3, 2, 1`). |
| Reviewer group | Who reviews when the bundle has no reviewer of its own. |
| Escalation group | Told when a review is overdue or completed. |
| Decide several at once | Allows deciding several objects of a review at once. With a checklist, each object still gets its own answers. |
| Block self-review | A reviewer cannot decide about their own account or object. |
| Follow-up days | Days to close a follow-up, counted from when the decisions are submitted, before it is reported as late. |
| Retired statuses | Object statuses that count as removed, closing a *Remove* follow-up. |
| Checklist | Items answered *Pass*, *Fail* or *Not applicable* for each object. |
| Require proof | A review cannot be completed until a document or screenshot is added. See [Proof](#proof). |
| Instructions, control reference | Shown to reviewers and printed on reports. |

### Selecting objects

Press **Add** and fill in a row: *Include* or *Exclude*, a field, and one or
more values. The fields are those of the **Filters** tab of the object list,
with custom fields, plus **Name contains** and the objects themselves under
**Specific objects**.

- Objects must match all *Include* rows. In one row, any of the values is
  enough.
- *Exclude* rows leave objects out.
- Values that contain others, such as regions and roles, include what is
  under them.
- Former group members are left out, unless a row names the field **Current**.

**Result** shows how many objects the rows select now, and the first 30. New
objects that match later are included automatically.

Conditions that the rows do not offer, such as "name starts with", go in
**Filter from an object list**: filter the object list in NetBox and copy
the part of the address after `?`. It applies together with the rows. Parts of
a saved filter that rows cannot show, for example because an object was
deleted, also stay there.

The REST API field `filter` is still the filter as text.

If a filter stops working, for example because the site it names was
deleted, the policy covers nothing. Its page, Review status and Audit summary
then say so, and the reviewer and escalation groups are told every day.

## Who reviews

In order: the bundle's own reviewer (for example a directory group's
reviewer), the policy's reviewer group, and the owner of the bundle or
object (NetBox Owners). Any one of them may decide and complete the
review. Superusers always may.

## Reviews

A review opens on schedule, or by hand with **Open Review** on the
policy. It holds a fixed list of objects taken when it opened; objects
added later are shown with an **Add them** button. Tabs:

| Tab | Shows |
|---|---|
| Review | Summary, progress, due date, reviewers. |
| Objects | Every object with its decision. Select rows to decide them together. |
| Audit trail | Every step: opened, decided, changed, submitted, completed, with who and when. |
| Report | The report as it will be printed. |

**Continue** opens the next undecided object. On the object page, answer
the checklist, pick a decision and press **Submit and Next**:

| Decision | Meaning |
|---|---|
| Approve | Correct as it is. Not allowed with a failed checklist item. |
| Corrected | Was wrong and has been fixed. Needs a comment. |
| Issue found | Wrong, still open. Opens a follow-up. Needs a comment. |
| Remove | Should not exist. Opens a follow-up. Needs a comment. |

If the policy allows it, several objects can be decided together on the
**Objects** tab. *Corrected*, *Issue found* and *Remove* ask for one comment,
which is saved on every selected object. If there is a checklist, it is
answered for each object on the same page. Each object gets its own
follow-up and its own line in the audit trail, as if it had been decided on
its own page.

A decision can be changed until the decisions are submitted; the change is
recorded. When every object is decided, **Complete** submits them. The
review is then completed, or *Follow-ups open* if something is left to do.
The object's data is kept with the decision, without passwords and keys.
It is shown to users who may view the object. The columns and the object's
name are shown to everyone who may view the review.

### Proof

If a policy has **Require proof**, each of its reviews needs at least one
document or screenshot before it can be completed. One file is enough for the
whole review. Add it on the **Complete** page, or earlier with **Add Proof**
on the review. For policies that review each object separately, **Mark
Reviewed** asks for the file.

- Accepted files: PDF, images (PNG, JPEG, GIF, WebP), Word, Excel, PowerPoint,
  OpenDocument, text, CSV and email files.
- A file can be removed until the decisions are submitted. Adding and removing
  are recorded in the audit trail.
- Everyone who may view the review can open its files. The report lists them
  with their SHA-256 checksums.
- The setting is copied when a review opens. To require proof for a review that
  is already open, select **Require proof** under **Edit**. It cannot be turned
  off there if the policy requires it.

**Cancel Review** closes a review without completing it, for example when it
was opened by mistake. **Reopen Review** continues a canceled review with
the decisions made so far and the same due date. Both ask for a reason. A
review cannot be reopened while a newer review of the same objects is open.

An object deleted during the review is reported as *Deleted before the decision*
and needs no decision.

## Follow-ups

*Issue found* and *Remove* stay open until closed with a note on the
object page. A *Remove* closes by itself once the object is deleted, its
status turns to a retired status, or a sync finds the membership removed.
Syncs close it right away. The other two are checked once a day.

A review with open follow-ups is not completed. Its status is *Follow-ups
open*, its decisions are final, and closing the last follow-up completes
it. Until then:

- The objects count as reviewed from the day the decisions were submitted.
  "On time" and the next due date use that day as well.
- Reminders about the review stop. The follow-up reminder is sent instead.
- The next review opens on schedule, even if a follow-up is still open.
- The report shows both dates: decisions submitted and completed.

## Access reviews

1. Add a source under **Reviews → Setup → Sources** and its connection
   settings in `configuration.py` (see [Configuration](configuration.md)).
2. On the source, **Add Groups**: search the directory by name, tick the
   groups, and pick the policy, the reviewer and when the first review
   opens: **Now** or **At a set time**. Later reviews follow the policy's
   interval. The time can be changed on the group until the review opens.
3. The source syncs on its interval (or **Sync Now**) and copies the
   members of every group under a policy.
4. Each group gets its own review. For each member the reviewer sees the
   account type, whether it is enabled, its age, last logon and how long
   it has been a member.
5. A member that a sync finds removed stays in the group's open review,
   marked *Removed before the decision*, and needs no decision. Later
   reviews do not include the member.

## Reports

| Page | Shows |
|---|---|
| My reviews | Open reviews you may decide, open follow-ups, and single objects that are due. Tick several of a policy's objects to mark them reviewed together. |
| Reviews | Every review, filterable by policy, status and due date. |
| Review Objects | Every decision across reviews, filterable. |
| Review status | Per policy: covered objects, on time, overdue. CSV export. |
| Audit summary | All reviews in a period: printable, CSV, Excel, or an audit pack (ZIP) with every review report. |

The **Upcoming Reviews** dashboard widget lists open reviews, reviews
with open follow-ups and the reviews that open in the next days. Reviews
that have started show their due date, and planned reviews the date they
open. The earliest date comes first. A policy that reviews each
object separately has one row with the first due date. In the
widget's settings, select the days ahead, the maximum number of reviews,
the policies, and whether to show only your own reviews.

A review's report has a summary table, the timeline of steps, the outcome
per decision, every object with its decision and checklist, the audit
trail and signature lines. Its footer carries a SHA-256 checksum of the
contents, so a printed copy can be matched to the download.
