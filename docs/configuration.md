# Configuration

Settings live under `PLUGINS_CONFIG['netbox_reviews']` in NetBox's
`configuration.py`. All are optional; restart NetBox and its worker after
changing them.

```python
PLUGINS_CONFIG = {
    'netbox_reviews': {
        'notifications': False,
    },
}
```

| Key | Type | Default | Description |
|---|---|---|---|
| `notifications` | boolean | `True` | NetBox notifications (the bell) for reviews due soon or overdue. `False` sends none; Event Rules still run. |
| `journal` | boolean | `True` | Write each review as a journal entry on the reviewed object. |

Everything else is set per review policy in NetBox: object type, filter,
interval, "due soon" days, first due date, reviewer group, checklist,
instructions and control reference.

## Event Rules

The plugin adds two event types for **Operations → Event Rules**:

| Event type | When |
|---|---|
| Review due soon | An object enters its policy's "due soon" window. |
| Review overdue | An object passes its due date. |

Each is sent once per object, policy and due date. The event's object is
the reviewed object, and its data holds the policy name, control
reference and due date.
