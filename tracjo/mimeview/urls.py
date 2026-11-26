from django.urls import re_path

from .apps import import_optional

urlpatterns = []

pygments = import_optional("pygments")
if pygments is not None:
    urlpatterns.append(
        re_path(
            r"^pygments/(?P<style>[-\w]+)\.css$",
            pygments.style_sheet,
            name="pygments_style_sheet",
        )
    )
