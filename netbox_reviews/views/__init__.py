"""
The plugin's pages. Importing this package registers the model views
(register_model_view) that urls.py includes.

- policies.py: review policies, and opening a review by hand;
- reviews.py: reviews with their tabs, deciding object by object, bulk
  approve, completing, and "Mark reviewed";
- reports.py: My Reviews, Review Status, Audit Summary and downloads;
- sources.py: sources, Add groups, Sync now, and the directory data.
"""
from . import policies, reports, reviews, sources  # noqa: F401
