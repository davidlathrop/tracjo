"""Rendering of wiki text on behalf of the browser (ported from
``trac.wiki.web_api``): the automatic preview posts the text being edited to
``/wiki_render`` and shows what comes back."""

from django.http import HttpResponse

from tracjo.core.components import Component
from tracjo.core.resource import Resource
from tracjo.web.api import IRequestHandler, handled_by
from tracjo.web.chrome import chrome_info_script, web_context

from .api import WikiSystem
from .formatter import format_to

__all__ = ["WikiRenderer", "wiki_render"]


class WikiRenderer(Component, IRequestHandler):
    """Wiki text renderer."""

    is_valid_default_handler = False

    # IRequestHandler methods

    def process_request(self, request):
        # Allow all POST requests (with a valid CSRF token, ensuring that
        # the client has at least some permission). Additionally, allow GET
        # requests from TRAC_ADMIN for testing purposes.
        if request.method != "POST":
            request.perm.require("TRAC_ADMIN")
        realm = request.args.get("realm", WikiSystem.realm)
        id = request.args.get("id")
        version = request.args.getint("version")
        text = request.args.get("text", "")
        flavor = request.args.get("flavor")
        options = {}
        if "escape_newlines" in request.args:
            options["escape_newlines"] = request.args.getbool("escape_newlines", False)
        if "shorten" in request.args:
            options["shorten"] = request.args.getbool("shorten", False)

        resource = Resource(realm, id=id, version=version)
        context = web_context(request, resource)
        rendered = format_to(flavor, context, text, **options)
        # What the rendering needs: style sheets, scripts and script data.
        rendered += str(chrome_info_script(request))
        response = HttpResponse(rendered, content_type="text/html;charset=utf-8")
        response["Cache-Control"] = "must-revalidate"
        response["Expires"] = "Fri, 01 Jan 1999 00:00:00 GMT"
        return response


@handled_by(WikiRenderer)
def wiki_render(request):
    """Render the wiki text given in the ``text`` parameter, in the
    context of the resource given by ``realm``, ``id`` and ``version``."""
    return WikiRenderer().process_request(request)
