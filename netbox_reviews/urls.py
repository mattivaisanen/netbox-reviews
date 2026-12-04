from django.urls import include, path

from utilities.urls import get_model_urls

from . import views  # noqa: F401 (registers the model views)
from .views import AuditSummaryView, FindingsReportView, RecordReviewView, StatusReportView

urlpatterns = [
    path('policies/', include(get_model_urls('netbox_reviews', 'reviewpolicy', detail=False))),
    path('policies/<int:pk>/', include(get_model_urls('netbox_reviews', 'reviewpolicy'))),

    path('history/', include(get_model_urls('netbox_reviews', 'review', detail=False))),
    path('history/<int:pk>/', include(get_model_urls('netbox_reviews', 'review'))),
    path('record/', RecordReviewView.as_view(), name='record_review'),

    path('exceptions/', include(get_model_urls('netbox_reviews', 'riskexception', detail=False))),
    path('exceptions/<int:pk>/', include(get_model_urls('netbox_reviews', 'riskexception'))),

    path('status/', StatusReportView.as_view(), name='status_report'),
    path('mine/', StatusReportView.as_view(mine_view=True), name='my_reviews'),
    path('findings/', FindingsReportView.as_view(), name='findings_report'),
    path('audit/', AuditSummaryView.as_view(), name='audit_summary'),
]
