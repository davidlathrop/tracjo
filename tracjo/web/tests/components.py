"""Components used by the tests of the web app. Being defined in a test
module, they are disabled unless a test enables them."""

from tracjo.core.components import Component
from tracjo.utils.html import tag
from tracjo.web.api import INavigationContributor, IRequestFilter, IRequestHandler


class SampleModule(Component, IRequestHandler, INavigationContributor):
    def get_active_navigation_item(self, request):
        return "test"

    def get_navigation_items(self, request):
        yield "mainnav", "test", tag.a("Test", href=request.href.handled())

    def process_request(self, request):
        from django.http import HttpResponse

        return HttpResponse("start page of SampleModule")


class RecordingFilter(Component, IRequestFilter):
    def __init__(self):
        self.calls = []

    def pre_process_request(self, request, handler):
        self.calls.append(("pre", type(handler).__name__ if handler else None))
        return handler

    def post_process_request(self, request, template, data, metadata=None):
        self.calls.append(("post", template))
        if data is not None:
            data["value"] = "filtered"
        return template, data, metadata
