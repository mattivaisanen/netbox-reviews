"""
The plugin's pages. Importing this package registers the model views
(register_model_view) that urls.py includes.

- policies.py: review policies, and opening a review by hand;
- reviews.py: reviews with their tabs, deciding object by object or
  several at once, completing, and "Mark Reviewed";
- reports.py: My Reviews, Review Status, Audit Summary and downloads;
- sources.py: sources, Add Groups, Sync Now, and the directory data.
"""
from . import policies, reports, reviews, sources  # noqa: F401
