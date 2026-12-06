from django.urls import include, path

from utilities.urls import get_model_urls

from . import views  # noqa: F401 (registers the model views)
from .views import AuditSummaryView, RecordReviewView, StatusReportView

urlpatterns = [
    path('policies/', include(get_model_urls('netbox_reviews', 'reviewpolicy', detail=False))),
    path('policies/<int:pk>/', include(get_model_urls('netbox_reviews', 'reviewpolicy'))),

    path('history/', include(get_model_urls('netbox_reviews', 'review', detail=False))),
    path('history/<int:pk>/', include(get_model_urls('netbox_reviews', 'review'))),
    path('record/', RecordReviewView.as_view(), name='record_review'),

    path('status/', StatusReportView.as_view(), name='status_report'),
    path('mine/', StatusReportView.as_view(mine_view=True), name='my_reviews'),
    path('audit/', AuditSummaryView.as_view(), name='audit_summary'),
]
