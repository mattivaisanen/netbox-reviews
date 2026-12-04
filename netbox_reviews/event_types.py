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

#: A review turns "due soon" (sent once per object, policy and due date).
REVIEW_DUE = 'netbox_reviews.review_due'
#: A review is overdue (sent once per object, policy and due date).
REVIEW_OVERDUE = 'netbox_reviews.review_overdue'
#: An exception expires soon (sent once per exception and expiry date).
EXCEPTION_EXPIRING = 'netbox_reviews.exception_expiring'

EVENT_TYPES = (
    (REVIEW_DUE, _('Review due soon'), 'info'),
    (REVIEW_OVERDUE, _('Review overdue'), 'warning'),
    (EXCEPTION_EXPIRING, _('Exception expiring'), 'warning'),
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
