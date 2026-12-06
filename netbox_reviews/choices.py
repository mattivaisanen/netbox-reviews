from django.utils.translation import gettext_lazy as _

from utilities.choices import ChoiceSet


class ResultChoices(ChoiceSet):
    """What the reviewer found."""
    CONFIRMED = 'confirmed'
    CORRECTED = 'corrected'
    ISSUES = 'issues'

    CHOICES = (
        (CONFIRMED, _('Confirmed'), 'green'),
        (CORRECTED, _('Corrected'), 'blue'),
        (ISSUES, _('Issues found'), 'orange'),
    )


class CheckResultChoices(ChoiceSet):
    """The answer to one checklist item of a review."""
    PASS = 'pass'
    FAIL = 'fail'
    NOT_APPLICABLE = 'na'

    CHOICES = (
        (PASS, _('Pass'), 'green'),
        (FAIL, _('Fail'), 'red'),
        (NOT_APPLICABLE, _('Not applicable'), 'gray'),
    )


class ReviewStatusChoices(ChoiceSet):
    """Where an object stands under a policy. Computed, never stored."""
    OK = 'ok'
    DUE_SOON = 'due_soon'
    OVERDUE = 'overdue'
    NEVER = 'never'

    CHOICES = (
        (OK, _('OK'), 'green'),
        (DUE_SOON, _('Due soon'), 'yellow'),
        (OVERDUE, _('Overdue'), 'red'),
        (NEVER, _('Never reviewed'), 'orange'),
    )


class ExceptionStatusChoices(ChoiceSet):
    """Where an exception stands. Computed from its dates, never stored."""
    ACTIVE = 'active'
    EXPIRED = 'expired'
    CLOSED = 'closed'

    CHOICES = (
        (ACTIVE, _('Active'), 'green'),
        (EXPIRED, _('Expired'), 'red'),
        (CLOSED, _('Closed'), 'gray'),
    )
