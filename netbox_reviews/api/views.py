"""
REST API: /api/plugins/reviews/.

Decisions go through the same functions as the web pages (recording.py),
with the same checks. Reviews and review objects are read-only apart from
their actions; source data is read-only apart from a group's review
settings. status/ is a read-only view of computed data.
"""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from netbox.api.authentication import IsAuthenticatedOrLoginNotRequired, TokenPermissions
from netbox.api.viewsets import NetBoxModelViewSet, NetBoxReadOnlyModelViewSet

from .. import filtersets, public, reports
from ..filters import covered_objects
from ..models import DirectoryAccount, DirectoryGroup, DirectoryMembership, Review, ReviewItem, ReviewPolicy, Source
from ..recording import cancel_review, complete_review, decide, record_review, reopen_review
from ..status import can_review
from . import serializers


def _errors(error):
    """A Django ValidationError as a DRF one."""
    return ValidationError(getattr(error, 'message_dict', None) or {'detail': error.messages})


class ActionPermissions(TokenPermissions):
    """
    NetBox asks for "add" on every POST. The actions in the viewset's
    `action_permissions` ask for the permission named there instead. The
    check that the token may write stays.
    """

    def _use_action(self, view):
        if permission := getattr(view, 'action_permissions', {}).get(view.action):
            self.perms_map = {**self.perms_map, 'POST': [f'%(app_label)s.{permission}_%(model_name)s']}

    def has_permission(self, request, view):
        self._use_action(view)
        return super().has_permission(request, view)

    def has_object_permission(self, request, view, obj):
        self._use_action(view)
        return super().has_object_permission(request, view, obj)


class ActionPermissionsMixin:
    """Uses `action_permissions` ({action: permission}) also to pick the objects an action may touch."""
    permission_classes = [ActionPermissions]
    action_permissions = {}

    def initial(self, request, *args, **kwargs):
        queryset = self.queryset
        super().initial(request, *args, **kwargs)
        if permission := self.action_permissions.get(self.action):
            self.queryset = queryset.restrict(request.user, permission)


def _mark_reviewed(request):
    """Mark one object reviewed under a one-object-per-review policy, and return the decision."""
    if not request.user.has_perm('netbox_reviews.change_reviewitem'):
        raise PermissionDenied()
    data = serializers.MarkReviewedSerializer(data=request.data, user=request.user)
    data.is_valid(raise_exception=True)
    policy = data.validated_data['policy']
    if not policy.per_object:
        raise ValidationError({'policy': (
            'This policy reviews several objects together. Make the decision in the open review of the policy.'
        )})
    model = policy.object_type.model_class()
    if model is None:
        raise ValidationError({'policy': 'The object type of this policy is not installed.'})
    obj = reports.visible(request.user, model).filter(pk=data.validated_data['object_id']).first()
    if obj is None or not covered_objects(policy).filter(pk=obj.pk).exists():
        raise ValidationError({'object_id': 'This policy does not apply to this object.'})
    if not can_review(request.user, policy, obj):
        raise PermissionDenied('You do not have permission to review this object with this policy.')
    try:
        item = record_review(
            policy, obj, request.user, data.validated_data['decision'], data.validated_data['comment'],
            checks=data.validated_data['checks'], proof=data.validated_data['proof'],
        )
    except DjangoPermissionDenied as error:
        raise PermissionDenied(str(error))
    except DjangoValidationError as error:
        raise _errors(error)
    return Response(serializers.ReviewItemSerializer(item, context={'request': request}).data,
                    status=http_status.HTTP_201_CREATED)


class ReviewPolicyViewSet(NetBoxModelViewSet):
    queryset = ReviewPolicy.objects.select_related('object_type', 'reviewer_group', 'escalation_group')
    serializer_class = serializers.ReviewPolicySerializer
    filterset_class = filtersets.ReviewPolicyFilterSet


class ReviewViewSet(ActionPermissionsMixin, NetBoxReadOnlyModelViewSet):
    queryset = Review.objects.select_related('policy', 'reviewer', 'reviewer_group', 'owner').prefetch_related('proof')
    serializer_class = serializers.ReviewSerializer
    filterset_class = filtersets.ReviewFilterSet
    # Completing, canceling and reopening also depend on who the reviewers are,
    # and marking reviewed on the change permission on review objects: checked further on.
    action_permissions = {'complete': 'view', 'cancel': 'change', 'reopen': 'change', 'create': 'view'}

    def create(self, request, *args, **kwargs):
        """Mark one object reviewed: the 0.1.0 address of POST /review-objects/, still accepted."""
        return _mark_reviewed(request)

    def _close(self, request, pk, close):
        review = self.get_object()
        data = serializers.CloseSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            review = close(review, data.validated_data)
        except DjangoPermissionDenied as error:
            raise PermissionDenied(str(error))
        except DjangoValidationError as error:
            raise _errors(error)
        return Response(self.get_serializer(review).data)

    @action(detail=True, methods=['post'])
    def complete(self, request, pk):
        """
        Submit the review: every object must have a decision, and proof must be added if required.
        It is completed once no follow-up is open.
        """
        return self._close(request, pk, lambda review, data: complete_review(
            review, request.user, data['comment'], proof=data['proof'],
        ))

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk):
        """Cancel an open review; for its reviewers and those who manage its policy (status.can_manage)."""
        return self._close(request, pk, lambda review, data: cancel_review(review, request.user, data['reason']))

    @action(detail=True, methods=['post'])
    def reopen(self, request, pk):
        """Reopen a canceled review; needs the same permission as canceling."""
        return self._close(request, pk, lambda review, data: reopen_review(review, request.user, data['reason']))


class ReviewItemViewSet(ActionPermissionsMixin, NetBoxReadOnlyModelViewSet):
    queryset = ReviewItem.objects.select_related('review', 'policy', 'object_type', 'decided_by')
    serializer_class = serializers.ReviewItemSerializer
    filterset_class = filtersets.ReviewItemFilterSet
    action_permissions = {'decide': 'change', 'create': 'change'}

    @action(detail=True, methods=['post'])
    def decide(self, request, pk):
        """Record the decision on one object of an open review."""
        item = self.get_object()
        data = serializers.DecideSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            item = decide(item, request.user, data.validated_data['decision'], data.validated_data['comment'],
                          checks=data.validated_data['checks'])
        except DjangoPermissionDenied as error:
            raise PermissionDenied(str(error))
        except DjangoValidationError as error:
            raise _errors(error)
        return Response(self.get_serializer(item).data)

    def create(self, request, *args, **kwargs):
        """Mark one object reviewed under a one-object-per-review policy."""
        return _mark_reviewed(request)


class SourceViewSet(ActionPermissionsMixin, NetBoxModelViewSet):
    queryset = Source.objects.prefetch_related('tags')
    serializer_class = serializers.SourceSerializer
    filterset_class = filtersets.SourceFilterSet
    action_permissions = {'sync': 'sync'}

    @action(detail=True, methods=['post'])
    def sync(self, request, pk):
        """Sync the source now, in the background worker. Returns the job."""
        from ..sources.jobs import SourceSync

        job = SourceSync.enqueue(instance=self.get_object(), user=request.user)
        return Response({'job': job.pk, 'url': request.build_absolute_uri(job.get_absolute_url())},
                        status=http_status.HTTP_202_ACCEPTED)


class DirectoryGroupViewSet(NetBoxModelViewSet):
    queryset = DirectoryGroup.objects.select_related('source', 'policy', 'reviewer', 'reviewer_group')
    serializer_class = serializers.DirectoryGroupSerializer
    filterset_class = filtersets.DirectoryGroupFilterSet
    # Groups are added from the source's Add Groups page.
    http_method_names = ['get', 'patch', 'put', 'delete', 'head', 'options']


class DirectoryAccountViewSet(NetBoxReadOnlyModelViewSet):
    queryset = DirectoryAccount.objects.select_related('source')
    serializer_class = serializers.DirectoryAccountSerializer
    filterset_class = filtersets.DirectoryAccountFilterSet


class DirectoryMembershipViewSet(NetBoxReadOnlyModelViewSet):
    queryset = DirectoryMembership.objects.select_related('group', 'account')
    serializer_class = serializers.DirectoryMembershipSerializer
    filterset_class = filtersets.DirectoryMembershipFilterSet


def _object(request):
    """The object named by ?object_type=app_label.model&object_id=N."""
    try:
        app_label, model_name = request.query_params.get('object_type', '').split('.')
        content_type = ContentType.objects.get_by_natural_key(app_label, model_name)
        object_id = int(request.query_params.get('object_id', ''))
    except (ValueError, ContentType.DoesNotExist):
        raise ValidationError('Enter object_type (app_label.model) and object_id.')
    model = content_type.model_class()
    obj = reports.visible(request.user, model).filter(pk=object_id).first() if model else None
    if obj is None:
        raise NotFound()
    return obj


class ReviewStatusView(APIView):
    """GET ?object_type=dcim.device&object_id=1: the object's review status
    under every policy that covers it."""
    permission_classes = [IsAuthenticatedOrLoginNotRequired]

    @extend_schema(
        parameters=[
            OpenApiParameter('object_type', str, required=True, description='For example, dcim.device'),
            OpenApiParameter('object_id', int, required=True),
        ],
        responses=serializers.ReviewStatusSerializer(many=True),
    )
    def get(self, request):
        if not request.user.has_perm('netbox_reviews.view_reviewpolicy'):
            raise PermissionDenied()
        obj = _object(request)
        return Response([
            {
                'policy': state.policy_id, 'policy_name': state.policy_name, 'last_reviewed': state.last_reviewed,
                'reviewed_by': state.reviewed_by, 'due': state.due, 'status': state.status,
                'open_review': state.open_review_id,
            }
            for state in public.review_status(obj, request.user)
        ])
