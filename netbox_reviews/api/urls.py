from django.urls import path

from netbox.api.routers import NetBoxRouter

from . import views

router = NetBoxRouter()
router.register('policies', views.ReviewPolicyViewSet)
router.register('reviews', views.ReviewViewSet)
router.register('exceptions', views.RiskExceptionViewSet)

urlpatterns = [
    path('status/', views.ReviewStatusView.as_view(), name='status'),
    path('findings/', views.FindingsView.as_view(), name='findings'),
] + router.urls
