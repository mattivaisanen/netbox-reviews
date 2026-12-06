"""
REST API: /api/plugins/reviews/.

Reviews are append-only: POST /reviews/ records one (same checks as the
web page), there is no PUT or PATCH. status/ and findings/ are read-only
views of computed data.
"""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as http_status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from netbox.api.authentication import IsAuthenticatedOrLoginNotRequired
from netbox.api.viewsets import NetBoxModelViewSet, NetBoxReadOnlyModelViewSet

from .. import filtersets, public, reports
from ..filters import covered_objects
from ..models import Review, ReviewPolicy, RiskException
from ..recording import record_review
from ..status import can_review
from . import serializers


class ReviewPolicyViewSet(NetBoxModelViewSet):
    queryset = ReviewPolicy.objects.select_related('object_type', 'reviewer_group').prefetch_related('tags')
    serializer_class = serializers.ReviewPolicySerializer
    filterset_class = filtersets.ReviewPolicyFilterSet


class ReviewViewSet(NetBoxReadOnlyModelViewSet):
    queryset = Review.objects.select_related('policy', 'object_type', 'reviewed_by')
    serializer_class = serializers.ReviewSerializer
    filterset_class = filtersets.ReviewFilterSet

    def create(self, request, *args, **kwargs):
        if not request.user.has_perm('netbox_reviews.add_review'):
            raise PermissionDenied()
        data = serializers.RecordReviewSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        policy = data.validated_data['policy']
        model = policy.object_type.model_class()
        obj = reports.visible(request.user, model).filter(pk=data.validated_data['object_id']).first()
        covered = covered_objects(policy)
        if obj is None or covered is None or not covered.filter(pk=obj.pk).exists():
            raise ValidationError({'object_id': 'This policy does not cover such an object.'})
        if not can_review(request.user, policy, obj):
            raise PermissionDenied('You may not review this object under this policy.')
        try:
            review = record_review(
                policy, obj, request.user, data.validated_data['result'], data.validated_data['comment'],
                checks=data.validated_data['checks'],
            )
        except DjangoValidationError as error:
            raise ValidationError(error.message_dict)
        serializer = self.get_serializer(review)
        return Response(serializer.data, status=http_status.HTTP_201_CREATED)


class RiskExceptionViewSet(NetBoxModelViewSet):
    queryset = RiskException.objects.select_related('object_type', 'risk_owner', 'accepted_by').prefetch_related(
        'tags',
    )
    serializer_class = serializers.RiskExceptionSerializer
    filterset_class = filtersets.RiskExceptionFilterSet


def _object(request):
    """The object named by ?object_type=app_label.model&object_id=N."""
    try:
        app_label, model_name = request.query_params.get('object_type', '').split('.')
        content_type = ContentType.objects.get_by_natural_key(app_label, model_name)
        object_id = int(request.query_params.get('object_id', ''))
    except (ValueError, ContentType.DoesNotExist):
        raise ValidationError('Give object_type (app_label.model) and object_id.')
    model = content_type.model_class()
    obj = reports.visible(request.user, model).filter(pk=object_id).first() if model else None
    if obj is None:
        raise NotFound()
    return obj


class ReviewStatusView(APIView):
    """GET ?object_type=dcim.device&object_id=1: the object's review status
    under every policy that covers it."""
    permission_classes = [IsAuthenticatedOrLoginNotRequired]

    def get(self, request):
        if not request.user.has_perm('netbox_reviews.view_reviewpolicy'):
            raise PermissionDenied()
        obj = _object(request)
        return Response([
            {
                'policy': state.policy_id, 'policy_name': state.policy_name, 'last_reviewed': state.last_reviewed,
                'reviewed_by': state.reviewed_by, 'due': state.due, 'status': state.status,
            }
            for state in public.review_status(obj)
        ])


class FindingsView(APIView):
    """GET [?check=key]: open findings the user may see."""
    permission_classes = [IsAuthenticatedOrLoginNotRequired]

    def get(self, request):
        if not request.user.has_perm('netbox_reviews.view_riskexception'):
            raise PermissionDenied()
        rows = reports.finding_rows(request.user, keys=request.query_params.getlist('check'))
        return Response([
            {
                'check': row.check.key, 'label': str(row.check.label),
                'object_type': f'{row.content_type.app_label}.{row.content_type.model}',
                'object_id': row.object.pk, 'object': str(row.object), 'detail': str(row.detail),
            }
            for row in rows
        ])
