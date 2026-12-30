from django.urls import include, path

from utilities.urls import get_model_urls

from . import views  # noqa: F401 (registers the model views)
from .views.proof import ProofFileView, RemoveProofView
from .views.reports import AuditSummaryView, MyReviewsView, StatusReportView
from .views.reviews import MarkReviewedView
from .views.utils import MovedView


def model_urls(prefix, model):
    """The list and detail URLs registered for one model."""
    return [
        path(f'{prefix}/', include(get_model_urls('netbox_reviews', model, detail=False))),
        path(f'{prefix}/<int:pk>/', include(get_model_urls('netbox_reviews', model))),
    ]


urlpatterns = [
    *model_urls('policies', 'reviewpolicy'),
    *model_urls('reviews', 'review'),
    *model_urls('decisions', 'reviewitem'),
    *model_urls('sources', 'source'),
    *model_urls('groups', 'directorygroup'),
    *model_urls('accounts', 'directoryaccount'),
    *model_urls('memberships', 'directorymembership'),

    path('reviews/<int:pk>/proof/<int:proof_pk>/', ProofFileView.as_view(), name='review_proof'),
    path('reviews/<int:pk>/proof/<int:proof_pk>/remove/', RemoveProofView.as_view(), name='review_proof_remove'),
    path('mark-reviewed/', MarkReviewedView.as_view(), name='record_review'),
    # Addresses used up to 0.1.0. What had an ID under history/ is now a decision.
    path('history/', MovedView.as_view(pattern_name='plugins:netbox_reviews:review_list')),
    path('history/<int:pk>/', MovedView.as_view(pattern_name='plugins:netbox_reviews:reviewitem')),
    path('record/', MovedView.as_view(pattern_name='plugins:netbox_reviews:record_review')),

    path('status/', StatusReportView.as_view(), name='status_report'),
    path('mine/', MyReviewsView.as_view(), name='my_reviews'),
    path('audit/', AuditSummaryView.as_view(), name='audit_summary'),
]
