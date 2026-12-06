from rest_framework import serializers

from core.models import ObjectType
from netbox.api.fields import ChoiceField, ContentTypeField
from netbox.api.serializers import NetBoxModelSerializer, ValidatedModelSerializer
from tenancy.api.serializers import ContactSerializer
from users.api.serializers import GroupSerializer, UserSerializer

from ..choices import CheckResultChoices, ResultChoices
from ..filters import reviewable_types
from ..models import Review, ReviewPolicy, RiskException


def object_types():
    return ObjectType.objects.filter(pk__in=reviewable_types().values('pk'))


class ReviewPolicySerializer(NetBoxModelSerializer):
    object_type = ContentTypeField(queryset=object_types())
    reviewer_group = GroupSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = ReviewPolicy
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'description', 'object_type', 'filter', 'interval_days',
            'due_soon_days', 'first_review_due', 'reviewer_group', 'checklist', 'instructions', 'control_reference',
            'enabled',
            'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'description')


class ReviewSerializer(ValidatedModelSerializer):
    """Reviews are read here; a POST records one (see ReviewViewSet.create)."""
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_reviews-api:review-detail')
    policy = ReviewPolicySerializer(nested=True, read_only=True)
    object_type = ContentTypeField(read_only=True)
    result = ChoiceField(choices=ResultChoices, read_only=True)
    reviewed_by = UserSerializer(nested=True, read_only=True)

    class Meta:
        model = Review
        fields = (
            'id', 'url', 'display', 'policy', 'object_type', 'object_id', 'object_repr', 'result', 'comment',
            'reviewed_by', 'reviewer_name', 'reviewed_at', 'checks', 'snapshot',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display', 'object_repr', 'result', 'reviewed_at')


class RecordReviewSerializer(serializers.Serializer):
    """Input of POST /reviews/."""
    policy = serializers.PrimaryKeyRelatedField(queryset=ReviewPolicy.objects.filter(enabled=True))
    object_id = serializers.IntegerField(min_value=1)
    result = serializers.ChoiceField(choices=ResultChoices, default=ResultChoices.CONFIRMED)
    comment = serializers.CharField(required=False, allow_blank=True, default='')
    # One answer per checklist item of the policy, in the policy's order.
    checks = serializers.ListField(
        child=serializers.ChoiceField(choices=CheckResultChoices), required=False, default=list,
    )


class RiskExceptionSerializer(NetBoxModelSerializer):
    object_type = ContentTypeField(queryset=object_types())
    risk_owner = ContactSerializer(nested=True, required=False, allow_null=True)
    accepted_by = UserSerializer(nested=True, read_only=True)
    status = serializers.CharField(read_only=True)

    class Meta:
        model = RiskException
        fields = (
            'id', 'url', 'display_url', 'display', 'object_type', 'object_id', 'object_repr', 'finding', 'status',
            'reason', 'measures', 'risk_owner', 'accepted_by', 'accepted_at', 'expires', 'closed_at',
            'closing_note', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        read_only_fields = ('object_repr', 'accepted_at', 'closed_at', 'closing_note')
        brief_fields = ('id', 'url', 'display', 'object_repr', 'finding', 'status', 'expires')

    def create(self, validated_data):
        validated_data['accepted_by'] = self.context['request'].user
        return super().create(validated_data)
