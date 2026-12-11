from django.urls import path

from netbox.api.routers import NetBoxRouter

from . import views

router = NetBoxRouter()
router.register('policies', views.ReviewPolicyViewSet)
router.register('reviews', views.ReviewViewSet)
router.register('review-objects', views.ReviewItemViewSet)
router.register('sources', views.SourceViewSet)
router.register('groups', views.DirectoryGroupViewSet)
router.register('accounts', views.DirectoryAccountViewSet)
router.register('memberships', views.DirectoryMembershipViewSet)

urlpatterns = [
    path('status/', views.ReviewStatusView.as_view(), name='status'),
] + router.urls
