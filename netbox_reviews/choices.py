from django.utils.translation import gettext_lazy as _

from utilities.choices import ChoiceSet


class DecisionChoices(ChoiceSet):
    """What the reviewer decided about one object."""
    PENDING = 'pending'
    APPROVE = 'approve'
    CORRECTED = 'corrected'
    ISSUE = 'issue'
    REMOVE = 'remove'

    CHOICES = (
        (PENDING, _('Pending'), 'yellow'),
        (APPROVE, _('Approve'), 'green'),
        (CORRECTED, _('Corrected'), 'blue'),
        (ISSUE, _('Issue found'), 'orange'),
        (REMOVE, _('Remove'), 'red'),
    )

    #: The decisions a reviewer can pick (Pending is the starting state).
    DECIDED = (APPROVE, CORRECTED, ISSUE, REMOVE)
    #: Decisions that leave something to do afterwards.
    FOLLOW_UP = (ISSUE, REMOVE)
    #: Decisions that must say why.
    NEEDS_COMMENT = (CORRECTED, ISSUE, REMOVE)


class CheckResultChoices(ChoiceSet):
    """The answer to one checklist item."""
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


class RoundStatusChoices(ChoiceSet):
    """The state of a review (a round of objects reviewed together)."""
    OPEN = 'open'
    # Every object is decided, but follow-ups are still open.
    FOLLOW_UP = 'follow_up'
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'

    CHOICES = (
        (OPEN, _('Open'), 'blue'),
        (FOLLOW_UP, _('Follow-ups open'), 'orange'),
        (COMPLETED, _('Completed'), 'green'),
        (CANCELLED, _('Canceled'), 'gray'),
    )

    #: The decisions are submitted and final: the objects count as reviewed.
    SUBMITTED = (FOLLOW_UP, COMPLETED)


class ScopeChoices(ChoiceSet):
    """Whether an object in an open review is still what the policy covers."""
    IN_SCOPE = 'in_scope'
    OUT_OF_SCOPE = 'out_of_scope'
    DELETED = 'deleted'
    # Still in NetBox, but gone from its source, such as a former group member.
    REMOVED = 'removed'

    # Gone before anyone decided: listed in the review, but nothing is left to decide.
    GONE = (DELETED, REMOVED)

    CHOICES = (
        (IN_SCOPE, _('In scope'), 'green'),
        (OUT_OF_SCOPE, _('No longer in scope'), 'yellow'),
        (DELETED, _('Deleted before the decision'), 'gray'),
        (REMOVED, _('Removed before the decision'), 'gray'),
    )


class FollowUpChoices(ChoiceSet):
    """What a Remove or Issue found decision still needs."""
    NONE = 'none'
    OPEN = 'open'
    DONE = 'done'

    CHOICES = (
        (NONE, _('None'), 'gray'),
        (OPEN, _('Open'), 'orange'),
        (DONE, _('Closed'), 'green'),
    )


class EventActionChoices(ChoiceSet):
    """The entries of a review's audit trail."""
    OPENED = 'opened'
    ADDED = 'added'
    DECIDED = 'decided'
    CHANGED = 'changed'
    SCOPE = 'scope'
    SUBMITTED = 'submitted'
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'
    REOPENED = 'reopened'
    FOLLOW_UP_CLOSED = 'follow_up_closed'
    STATUS_CHANGED = 'status_changed'
    REVIEWERS = 'reviewers'
    PROOF_ADDED = 'proof_added'
    PROOF_REMOVED = 'proof_removed'
    IMPORTED = 'imported'

    CHOICES = (
        (OPENED, _('Opened')),
        (ADDED, _('Objects added')),
        (DECIDED, _('Decided')),
        (CHANGED, _('Decision changed')),
        (SCOPE, _('Scope changed')),
        (SUBMITTED, _('Decisions submitted')),
        (COMPLETED, _('Completed')),
        (CANCELLED, _('Canceled')),
        (REOPENED, _('Reopened')),
        (FOLLOW_UP_CLOSED, _('Follow-up closed')),
        (STATUS_CHANGED, _('Status changed')),
        (REVIEWERS, _('Reviewers changed')),
        (PROOF_ADDED, _('Proof added')),
        (PROOF_REMOVED, _('Proof removed')),
        (IMPORTED, _('Imported')),
    )


#
# Directory sources (Active Directory)
#

class SourceKindChoices(ChoiceSet):
    AD = 'ad'

    CHOICES = (
        (AD, _('Active Directory')),
    )


class AccountTypeChoices(ChoiceSet):
    """What kind of directory object a group member is."""
    USER = 'user'
    COMPUTER = 'computer'
    GROUP = 'group'
    OTHER = 'other'

    CHOICES = (
        (USER, _('User'), 'blue'),
        (COMPUTER, _('Computer'), 'gray'),
        (GROUP, _('Group'), 'purple'),
        (OTHER, _('Other'), 'gray'),
    )


class MemberSinceSourceChoices(ChoiceSet):
    """Where the 'member since' date of a membership comes from."""
    DIRECTORY = 'directory'
    FIRST_SEEN = 'first_seen'

    CHOICES = (
        # From the group's replication metadata (msDS-ReplValueMetaData).
        (DIRECTORY, _('Directory'), 'green'),
        # Not in the metadata: the first sync that saw the membership.
        (FIRST_SEEN, _('First seen by a sync'), 'yellow'),
    )
