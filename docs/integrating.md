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
| `API_VERSION` | `2`. |
| `review_status(obj)` | A list of `ReviewStatus` (`policy_id`, `policy_name`, `last_reviewed`, `reviewed_by`, `due`, `status`, `overdue`), one per enabled policy that covers `obj`. |
| `STATUS_OK`, `STATUS_DUE_SOON`, `STATUS_OVERDUE`, `STATUS_NEVER` | Values of `ReviewStatus.status`. |

Version 2 removed findings and exceptions (`register_finding`,
`active_exception_for`, `exception_add_url`, `EXCEPTION_*`). Check
`API_VERSION` before calling anything.

## Example

```python
if reviews is not None and reviews.API_VERSION == 2:
    overdue = any(state.overdue for state in reviews.review_status(device))
```
