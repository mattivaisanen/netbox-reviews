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
| `API_VERSION` | `1`. |
| `register_finding(key, label, model, find, description='')` | Adds a check. `find()` takes no arguments and returns the offending objects: a queryset, or an iterable of objects or `(object, detail text)` pairs. `model` is the class or `'app_label.model'` of what it finds, or `None` for several types. Call it from your plugin's `ready()`; it does not touch the database. |
| `active_exception_for(obj, finding_key=None)` | The active exception on `obj`, or `None`. With a key: one for that key or one covering all findings. |
| `review_status(obj)` | A list of `ReviewStatus` (`policy_id`, `policy_name`, `last_reviewed`, `reviewed_by`, `due`, `status`, `overdue`), one per enabled policy that covers `obj`. |
| `exception_add_url(obj, finding_key='', return_url='')` | The "Add exception" form, filled in for the object and finding. |
| `STATUS_OK`, `STATUS_DUE_SOON`, `STATUS_OVERDUE`, `STATUS_NEVER` | Values of `ReviewStatus.status`. |
| `EXCEPTION_ACTIVE`, `EXCEPTION_EXPIRED`, `EXCEPTION_CLOSED` | Exception statuses. |

## Finding keys

Exceptions refer to a check by its key, so a key must never change once
released. Prefix keys with your plugin's name (`myplugin.unpatched`).

## Example

```python
class MyPluginConfig(PluginConfig):
    def ready(self):
        super().ready()
        if reviews is not None:
            from .models import Server

            reviews.register_finding(
                'myplugin.no_backup', 'Server without backup', Server,
                lambda: Server.objects.filter(backup_policy__isnull=True),
                description='A server has no backup policy.',
            )
```

The check's findings then appear on the Findings page and in the audit
summary, and each can be accepted as an exception.
