# Configuration

Settings live under `PLUGINS_CONFIG['netbox_reviews']` in NetBox's
`configuration.py`. All are optional; restart NetBox and its worker after
changing them.

```python
PLUGINS_CONFIG = {
    'netbox_reviews': {
        'max_exception_days': 180,
    },
}
```

| Key | Type | Default | Description |
|---|---|---|---|
| `max_exception_days` | integer | `365` | The latest expiry date an exception may have, in days from the day it is set. |
| `exception_warning_days` | integer | `30` | How many days before expiry the person who accepted an exception is told. |
| `notifications` | boolean | `True` | NetBox notifications (the bell) for reviews due soon or overdue and for expiring exceptions. `False` sends none; Event Rules still run. |
| `journal` | boolean | `True` | Write each review as a journal entry on the reviewed object. |

Everything else is set per review policy in NetBox: object type, filter,
interval, "due soon" days, first due date, reviewer group, check points,
instructions and control reference.

## Event Rules

The plugin adds three event types for **Operations → Event Rules**:

| Event type | When |
|---|---|
| Review due soon | An object enters its policy's "due soon" window. |
| Review overdue | An object passes its due date. |
| Exception expiring | An active exception is within `exception_warning_days` of expiry. |

Each is sent once per object, policy and due date (or exception and expiry
date). The event's object is the reviewed object (or the exception), and
its data holds the policy name, control reference and due date (or the
expiry date, finding and risk owner).
