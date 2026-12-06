from django.urls import path

from netbox.api.routers import NetBoxRouter

from . import views

router = NetBoxRouter()
router.register('policies', views.ReviewPolicyViewSet)
router.register('reviews', views.ReviewViewSet)

urlpatterns = [
    path('status/', views.ReviewStatusView.as_view(), name='status'),
] + router.urls
