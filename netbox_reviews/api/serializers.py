from django.http import QueryDict
from rest_framework import serializers

from core.models import ObjectType
from netbox.api.fields import ChoiceField, ContentTypeField, RelatedObjectCountField
from netbox.api.serializers import NetBoxModelSerializer, ValidatedModelSerializer
from users.api.serializers import GroupSerializer, OwnerSerializer, UserSerializer

from ..access import items_with_visible_data
from ..choices import (
    AccountTypeChoices,
    CheckResultChoices,
    DecisionChoices,
    FollowUpChoices,
    MemberSinceSourceChoices,
    ReviewStatusChoices,
    RoundStatusChoices,
    ScopeChoices,
    SourceKindChoices,
)
from ..filters import reviewable_types
from ..models import (
    DirectoryAccount,
    DirectoryGroup,
    DirectoryMembership,
    Review,
    ReviewItem,
    ReviewPolicy,
    ReviewProof,
    Source,
)


def object_types():
    return ObjectType.objects.filter(pk__in=reviewable_types().values('pk'))


class ReviewPolicySerializer(NetBoxModelSerializer):
    object_type = ContentTypeField(queryset=object_types())
    reviewer_group = GroupSerializer(nested=True, required=False, allow_null=True)
    escalation_group = GroupSerializer(nested=True, required=False, allow_null=True)
    review_count = RelatedObjectCountField('reviews')

    class Meta:
        model = ReviewPolicy
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'description', 'object_type', 'filter', 'bundle_by',
            'columns', 'interval_days', 'review_days', 'due_soon_days', 'reminder_days', 'first_review_due',
            'reviewer_group', 'escalation_group', 'allow_bulk_approve', 'block_self_review', 'checklist',
            'require_proof', 'instructions', 'control_reference', 'follow_up_days', 'retired_statuses', 'enabled',
            'review_count', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'description')

    def to_internal_value(self, data):
        # In 0.1.0 "checklist" was a text, now called "instructions". Clients that still send a text keep working.
        if isinstance(data, dict) and not isinstance(data, QueryDict) and isinstance(data.get('checklist'), str):
            data = dict(data)
            data.setdefault('instructions', data.pop('checklist'))
        return super().to_internal_value(data)


class ReviewProofSerializer(serializers.ModelSerializer):
    """A file added to a review as proof. `url` opens it, also with an API token."""
    url = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ReviewProof
        fields = ('id', 'url', 'name', 'size', 'sha256', 'added_by', 'added_at')
        read_only_fields = fields

    def get_url(self, obj) -> str:
        # Event rules serialize without a request.
        request = self.context.get('request')
        return request.build_absolute_uri(obj.get_absolute_url()) if request else obj.get_absolute_url()


class ReviewSerializer(ValidatedModelSerializer):
    """A review (round). Opened on schedule or from a policy's page; read here."""
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_reviews-api:review-detail')
    policy = ReviewPolicySerializer(nested=True, read_only=True)
    status = ChoiceField(choices=RoundStatusChoices, read_only=True)
    reviewer = UserSerializer(nested=True, read_only=True)
    reviewer_group = GroupSerializer(nested=True, read_only=True)
    owner = OwnerSerializer(nested=True, read_only=True)
    proof = ReviewProofSerializer(many=True, read_only=True)
    counts = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Review
        fields = (
            'id', 'url', 'display', 'name', 'policy', 'bundle_key', 'bundle_repr', 'status', 'due_date', 'data_as_of',
            'opened_by', 'submitted_at', 'submitted_by', 'completed_at', 'completed_by', 'closing_comment',
            'checklist', 'require_proof', 'proof', 'reviewer', 'reviewer_group', 'owner', 'imported_from', 'counts',
            'created', 'last_updated',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display', 'name', 'status', 'due_date')

    def get_counts(self, obj):
        return obj.counts()


class ReviewItemSerializer(ValidatedModelSerializer):
    """One object in one review, with its decision."""
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_reviews-api:reviewitem-detail')
    review = ReviewSerializer(nested=True, read_only=True)
    policy = ReviewPolicySerializer(nested=True, read_only=True)
    object_type = ContentTypeField(read_only=True)
    decision = ChoiceField(choices=DecisionChoices, read_only=True)
    scope_state = ChoiceField(choices=ScopeChoices, read_only=True)
    follow_up = ChoiceField(choices=FollowUpChoices, read_only=True)
    decided_by = UserSerializer(nested=True, read_only=True)
    # The object's data when decided (object_data). Null for users who may not view the object.
    snapshot = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ReviewItem
        fields = (
            'id', 'url', 'display', 'review', 'policy', 'object_type', 'object_id', 'object_repr', 'facts',
            'scope_state', 'decision', 'comment', 'checks', 'decided_by', 'decided_by_name', 'decided_at',
            'change_count', 'follow_up', 'follow_up_note', 'follow_up_at', 'follow_up_by', 'snapshot',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display', 'object_repr', 'decision', 'decided_at')

    def get_snapshot(self, obj) -> dict | None:
        # Checked once for all rows of a page. Event rules serialize without a request, so without a user.
        if not hasattr(self, '_visible'):
            request = self.context.get('request')
            page = self.parent.instance if isinstance(self.parent, serializers.ListSerializer) else None
            self._visible = items_with_visible_data(request.user if request else None, page or [obj])
        return obj.object_data if obj.pk in self._visible else None


class DecideSerializer(serializers.Serializer):
    """Input of POST review-objects/<id>/decide/."""
    decision = serializers.ChoiceField(choices=DecisionChoices.DECIDED)
    comment = serializers.CharField(required=False, allow_blank=True, default='')
    # One answer per checklist item of the review, in its order.
    checks = serializers.ListField(
        child=serializers.ChoiceField(choices=CheckResultChoices), required=False, default=list,
    )


class MarkReviewedSerializer(serializers.Serializer):
    """Input of POST review-objects/: mark one object reviewed under a one-object-per-review policy.
    "result" (confirmed, corrected, issues) is the 0.1 name of "decision" and still accepted."""
    policy = serializers.PrimaryKeyRelatedField(queryset=ReviewPolicy.objects.none())
    object_id = serializers.IntegerField(min_value=1)
    decision = serializers.ChoiceField(choices=DecisionChoices.DECIDED, required=False)
    result = serializers.ChoiceField(choices=('confirmed', 'corrected', 'issues'), required=False)
    comment = serializers.CharField(required=False, allow_blank=True, default='')
    checks = serializers.ListField(
        child=serializers.ChoiceField(choices=CheckResultChoices), required=False, default=list,
    )
    # Files, sent as multipart/form-data.
    proof = serializers.ListField(child=serializers.FileField(), required=False, default=list)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy'].queryset = ReviewPolicy.objects.restrict(user, 'view').filter(enabled=True)

    def validate(self, data):
        old = {'confirmed': DecisionChoices.APPROVE, 'corrected': DecisionChoices.CORRECTED,
               'issues': DecisionChoices.ISSUE}
        data['decision'] = data.get('decision') or old.get(data.get('result'), DecisionChoices.APPROVE)
        return data


class CloseSerializer(serializers.Serializer):
    """Input of complete/ (comment, and proof as multipart/form-data), cancel/ and reopen/ (reason)."""
    comment = serializers.CharField(required=False, allow_blank=True, default='')
    reason = serializers.CharField(required=False, allow_blank=True, default='')
    proof = serializers.ListField(child=serializers.FileField(), required=False, default=list)


class ReviewStatusSerializer(serializers.Serializer):
    """Output of GET status/: where an object stands under one policy."""
    policy = serializers.IntegerField()
    policy_name = serializers.CharField()
    last_reviewed = serializers.DateTimeField(allow_null=True)
    reviewed_by = serializers.CharField()
    due = serializers.DateField()
    status = serializers.ChoiceField(choices=ReviewStatusChoices)
    open_review = serializers.IntegerField(allow_null=True)


#
# Sources
#

class SourceSerializer(NetBoxModelSerializer):
    kind = ChoiceField(choices=SourceKindChoices)

    class Meta:
        model = Source
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'kind', 'description', 'enabled', 'sync_interval',
            'last_sync', 'last_error', 'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        read_only_fields = ('last_sync', 'last_error')
        brief_fields = ('id', 'url', 'display', 'name', 'kind')


class DirectoryGroupSerializer(NetBoxModelSerializer):
    """Groups are added from the source; only the review settings can be changed."""
    source = SourceSerializer(nested=True, read_only=True)
    policy = ReviewPolicySerializer(nested=True, required=False, allow_null=True)
    reviewer = UserSerializer(nested=True, required=False, allow_null=True)
    reviewer_group = GroupSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = DirectoryGroup
        fields = (
            'id', 'url', 'display_url', 'display', 'source', 'external_id', 'name', 'distinguished_name',
            'description', 'when_created', 'in_directory', 'last_synced', 'members_synced', 'policy', 'reviewer',
            'reviewer_group', 'first_review_at', 'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        read_only_fields = (
            'external_id', 'name', 'distinguished_name', 'description', 'when_created', 'in_directory',
            'last_synced', 'members_synced',
        )
        brief_fields = ('id', 'url', 'display', 'name')


class DirectoryAccountSerializer(NetBoxModelSerializer):
    source = SourceSerializer(nested=True, read_only=True)
    account_type = ChoiceField(choices=AccountTypeChoices, read_only=True)

    class Meta:
        model = DirectoryAccount
        fields = (
            'id', 'url', 'display_url', 'display', 'source', 'external_id', 'distinguished_name', 'account_type',
            'sam_account_name', 'display_name', 'user_principal_name', 'email', 'description', 'enabled',
            'when_created', 'last_logon', 'password_last_set', 'account_expires', 'last_synced', 'tags',
            'custom_fields', 'created', 'last_updated',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display', 'sam_account_name')


class DirectoryMembershipSerializer(NetBoxModelSerializer):
    group = DirectoryGroupSerializer(nested=True, read_only=True)
    account = DirectoryAccountSerializer(nested=True, read_only=True)
    member_since_source = ChoiceField(choices=MemberSinceSourceChoices, read_only=True)

    class Meta:
        model = DirectoryMembership
        fields = (
            'id', 'url', 'display_url', 'display', 'group', 'account', 'member_since', 'member_since_source',
            'first_seen', 'last_seen', 'removed_at', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display')
