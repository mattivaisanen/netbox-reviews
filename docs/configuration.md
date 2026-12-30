# Configuration

Settings live under `PLUGINS_CONFIG['netbox_reviews']` in NetBox's
`configuration.py`. All are optional; restart NetBox and its worker after
changing them.

| Key | Default | Description |
|---|---|---|
| `notifications` | `True` | NetBox notifications (the bell). `False` sends none; Event Rules still run. |
| `journal` | `True` | Write each decision as a journal entry on the object. |
| `stale_logon_days` | `90` | When reviewing a member, warn if the account has not logged on in this many days. |
| `sync_timeout` | `1800` | Seconds one sync of a source may take. Raise it for very large directories. |
| `signature_lines` | `['Reviewer, date', 'Approved by, date']` | Signature lines at the end of a printed review report. Empty list: none. |
| `max_proof_mb` | `10` | Maximum size in megabytes of a file added to a review as proof. The web server in front of NetBox can have a lower limit. |
| `sources` | `{}` | Connection settings per source, below. |

A wrong value is reported by `manage.py` commands such as `migrate`, and the
default is used instead. Everything else is set per policy in NetBox.

## Proof files

Files added to reviews as proof are stored in the folder `netbox-reviews` of
NetBox's media storage. Include the media storage in your backups: the
database holds only the file names and checksums.

## Sources

A source is added on the Sources page; its connection settings stay in
`configuration.py`, so passwords are never stored in the database or shown
in NetBox.

The key under `sources` must be the exact name of the source on the Sources
page, including capitals. Here the source is named *Active Directory*:

```python
PLUGINS_CONFIG = {
    'netbox_reviews': {
        'sources': {
            'Active Directory': {  # the name of the source in NetBox
                'server_uri': ['ldaps://dc1.corp.invalid', 'ldaps://dc2.corp.invalid'],
                'bind_dn': 'CN=svc-netbox,OU=Service,DC=corp,DC=invalid',
                'bind_password': '...',
                'base_dn': 'DC=corp,DC=invalid',
            },
        },
    },
}
```

Define `PLUGINS_CONFIG` only once: a second definition replaces the first.
Restart both NetBox and its worker, then use **Sync Now** on the source.

Each source reads one domain; add a source per domain.

### Active Directory

Needs `python-ldap` (`pip install "netbox-reviews[ad]"`). Any domain user
can read what the plugin needs.

| Key | Default | Description |
|---|---|---|
| `server_uri` | | One URI or a list, tried in order. `ldap://` or `ldaps://`. |
| `bind_dn`, `bind_password` | | The account used to read. |
| `start_tls` | `False` | Upgrade an `ldap://` connection to TLS. |
| `ca_cert_file` | | CA certificate to verify the server. Empty: system store. |
| `tls_verify` | `True` | `False` skips the certificate check. Avoid: the bind password can then be intercepted. |
| `timeout` | `10` | Seconds per connection attempt. |
| `base_dn` | | Where groups are searched for; one DN or a list. |
| `group_filter` | `(objectClass=group)` | Only matching objects can be added as groups. |
| `user_base_dn` | `base_dn` | Where member accounts are looked up. |
| `search_limit` | `50` | Most groups shown for one search on Add Groups. |

The source's page lists missing or unsafe settings, such as an unencrypted
connection. If it finds no settings at all, it shows the key it looked for.
The Sources page also lists settings that match no source, for example after
a source was renamed.

## Event Rules

Event types for **Operations → Event Rules**, for email, webhooks or
scripts:

| Event type | When | Object |
|---|---|---|
| Review opened | A review opens. | The review |
| Review due soon | A reminder day is reached. | The review (per-object policies: the object) |
| Review overdue | The due date passes. | Same |
| Review completed | A review is completed: its decisions are submitted and no follow-up is open. | The review |
| Follow-up open | A follow-up is still open the policy's follow-up days after the decisions were submitted. | The review |
| Source sync failed | A sync ends with errors. | The source |
| Review policy filter not valid | A policy's filter no longer works. Daily until fixed. | The policy |

Each is sent once per review (reminders once per reminder day). Under
per-object policies Event Rules run for each object, while a reviewer gets
one notification per policy.
