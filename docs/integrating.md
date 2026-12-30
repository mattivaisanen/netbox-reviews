# Integrating with other plugins

Other NetBox plugins and scripts work with this plugin through one module,
`netbox_reviews.public`. Its names are stable: they keep their name and
meaning across releases, and any change is announced in
[CHANGELOG.md](../CHANGELOG.md). `API_VERSION` goes up only when a change
would break callers. Every other module is internal.

Import it guarded, so your plugin also works without this one:

```python
try:
    from netbox_reviews import public as reviews
except ImportError:
    reviews = None
```

The module can be imported at the top of your own modules; it needs
Django's apps only when you call a function.

## What it offers

| Name | What it does |
|---|---|
| `API_VERSION` | `3`. |
| `review_status(obj, user=None)` | A list of `ReviewStatus` (`policy_id`, `policy_name`, `last_reviewed`, `reviewed_by`, `due`, `status`, `overdue`, `open_review_id`), one per enabled policy that covers `obj`. |
| `open_review_for(obj, user=None)` | `(review name, URL)` for each open review that holds `obj`. |
| `STATUS_OK`, `STATUS_DUE_SOON`, `STATUS_OVERDUE`, `STATUS_NEVER` | Values of `ReviewStatus.status`. |

Give `user` when showing the result to someone: policies and reviews they
may not view are left out.

Version 3 added `open_review_id` and `open_review_for()`; `last_reviewed`
is now when the decisions of the last review holding the object were
submitted, even if follow-ups are still open. Version 2
removed findings and exceptions. Check `API_VERSION` before calling
anything.

## Example

```python
if reviews is not None and reviews.API_VERSION >= 3:
    overdue = any(state.overdue for state in reviews.review_status(device))
```

## REST API

Under `/api/plugins/reviews/`: `policies`, `reviews` (actions `complete`,
`cancel` and `reopen`), `review-objects` (action `decide`; a `POST` records a
one-object review for per-object policies), `sources` (action `sync`),
`groups`, `accounts`, `memberships` and `status`.

When proof is required, send the files with `complete`, or with the `POST` to
`review-objects`, as `multipart/form-data` in the field `proof`:

```bash
curl -H "Authorization: Bearer $TOKEN" -F "proof=@evidence.pdf" \
  https://netbox.example.com/api/plugins/reviews/reviews/1/complete/
```
