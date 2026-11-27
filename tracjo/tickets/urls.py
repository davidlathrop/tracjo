"""URLs of the ticket subsystem.

Each module with pages has its own URL module, ``urls_<module>.py``
(``urls_web_ui``, ``urls_query``, ``urls_report``, ``urls_roadmap``,
``urls_batch``...), included here when it exists. This lets the modules be
ported independently of one another.
"""

import importlib.util

from django.urls import include, path

URL_MODULES = (
    "web_ui",
    "query",
    "report",
    "batch",
    "roadmap",
)

urlpatterns = [
    path("", include(f"{__package__}.urls_{module}"))
    for module in URL_MODULES
    if importlib.util.find_spec(f"{__package__}.urls_{module}") is not None
]
