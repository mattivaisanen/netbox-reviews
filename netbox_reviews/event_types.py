"""
The plugin's NetBox event types, for Event Rule triggers and bell
notifications.

NetBox builds the Event Rule form's trigger list while its own apps start,
before any plugin's ready(). So these are registered when the plugin
package is imported (from __init__.py), and this module must not import
Django models.
"""
from django.utils.translation import gettext_lazy as _

from netbox.events import EventType
from netbox.registry import registry

#: A review opened (sent once per review).
REVIEW_OPENED = 'netbox_reviews.review_opened'
#: A review is due soon: on each reminder day of an open review, and once
#: per object, policy and due date under one-object-per-review policies.
REVIEW_DUE = 'netbox_reviews.review_due'
#: A review is overdue (once per review, or per object and due date).
REVIEW_OVERDUE = 'netbox_reviews.review_overdue'
#: A review was completed.
REVIEW_COMPLETED = 'netbox_reviews.review_completed'
#: A Remove or Issue found decision is still open long after its review.
FOLLOW_UP_OPEN = 'netbox_reviews.follow_up_open'
#: Reading a source (e.g. Active Directory) failed.
SOURCE_SYNC_FAILED = 'netbox_reviews.source_sync_failed'
#: A policy reviews nothing because its filter stopped working.
POLICY_PROBLEM = 'netbox_reviews.policy_problem'

EVENT_TYPES = (
    (REVIEW_OPENED, _('Review opened'), 'info'),
    (REVIEW_DUE, _('Review due soon'), 'info'),
    (REVIEW_OVERDUE, _('Review overdue'), 'warning'),
    (REVIEW_COMPLETED, _('Review completed'), 'success'),
    (FOLLOW_UP_OPEN, _('Review follow-up still open'), 'warning'),
    (SOURCE_SYNC_FAILED, _('Source sync failed'), 'danger'),
    (POLICY_PROBLEM, _('Review policy filter not valid'), 'danger'),
)


class TranslatedEventType(EventType):
    """An event type whose text is translated when read (NetBox uses `text`
    as a plain string)."""

    @property
    def text(self):
        return str(self._text)

    @text.setter
    def text(self, value):
        self._text = value

    def __str__(self):
        return self.text


def register():
    """Add the event types to NetBox's registry (once)."""
    for name, text, kind in EVENT_TYPES:
        if name not in registry['event_types']:
            TranslatedEventType(name, text, kind=kind).register()
