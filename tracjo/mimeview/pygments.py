"""Syntax highlighting with Pygments (ported from ``trac.mimeview.pygments``).

Pygments is optional: this module can only be imported if the library is
installed, and `tracjo.mimeview.apps` registers its component only then.
"""

import io
import os
import sys
from datetime import datetime

import pygments
from django.http import HttpResponse, HttpResponseNotModified
from django.shortcuts import redirect
from pygments.formatters.html import HtmlFormatter
from pygments.lexers import get_all_lexers, get_lexer_by_name
from pygments.styles import get_all_styles, get_style_by_name

from tracjo.core.components import Component
from tracjo.core.config import ConfigSection, ListOption, Option
from tracjo.core.sysinfo import ISystemInfoProvider
from tracjo.prefs.api import IPreferencePanelProvider
from tracjo.utils import get_pkginfo, lazy
from tracjo.utils.datefmt import http_date, localtz
from tracjo.utils.html import Markup
from tracjo.utils.text import to_unicode
from tracjo.utils.translation import _
from tracjo.web.api import HTTPNotFound, IRequestHandler, handled_by
from tracjo.web.chrome import add_notice, add_script_data, add_stylesheet

from .api import IHTMLPreviewRenderer, Mimeview

__all__ = ["PygmentsRenderer", "style_sheet"]


class PygmentsRenderer(
    Component,
    ISystemInfoProvider,
    IHTMLPreviewRenderer,
    IPreferencePanelProvider,
    IRequestHandler,
):
    """HTML renderer for syntax highlighting based on Pygments."""

    is_valid_default_handler = False

    pygments_lexer_options = ConfigSection(
        "pygments-lexer",
        """Configure Pygments [%(url)s lexer] options.

        For example, to set the
        [%(url)s#lexers-for-php-and-related-languages PhpLexer] options
        `startinline` and `funcnamehighlighting`:
        {{{#!ini
        [pygments-lexer]
        php.startinline = True
        php.funcnamehighlighting = True
        }}}

        The lexer name is derived from the class name, with `Lexer` stripped
        from the end. The lexer //short names// can also be used in place
        of the lexer name.
        """,
        doc_args={"url": "http://pygments.org/docs/lexers/"},
    )

    default_style = Option(
        "mimeviewer",
        "pygments_default_style",
        "trac",
        """The default style to use for Pygments syntax highlighting.""",
    )

    pygments_modes = ListOption(
        "mimeviewer",
        "pygments_modes",
        "",
        doc="""List of additional MIME types known by Pygments.

        For each, a tuple `mimetype:mode:quality` has to be
        specified, where `mimetype` is the MIME type,
        `mode` is the corresponding Pygments mode to be used
        for the conversion and `quality` is the quality ratio
        associated to this conversion. That can also be used
        to override the default quality ratio used by the
        Pygments render.""",
    )

    expand_tabs = True
    returns_source = True

    QUALITY_RATIO = 7

    EXAMPLE = """<!DOCTYPE html>
<html lang="en">
  <head>
    <title>Hello, world!</title>
    <script>
      jQuery(function($) {
        $("h1").fadeIn("slow");
      });
    </script>
  </head>
  <body>
    <h1>Hello, world!</h1>
  </body>
</html>"""

    # ISystemInfoProvider methods

    def get_system_info(self):
        yield "Pygments", get_pkginfo(pygments).get("version")

    # IHTMLPreviewRenderer methods

    def get_extra_mimetypes(self):
        # Prefer text/* type in order to prevent wrongly rendering as an image
        # because Pygments 2.11+ returns text/* and image/* types for *.c
        # filename.
        def keyfunc(type_):
            return int(type_.startswith("text/")), type_

        for _name, aliases, _filenames, mimetypes in get_all_lexers():
            for mimetype in sorted(mimetypes, key=keyfunc):
                yield mimetype, aliases

    def get_quality_ratio(self, mimetype):
        # Extend default MIME type to mode mappings with configured ones
        try:
            return self._types[mimetype][1]
        except KeyError:
            return 0

    def render(self, context, mimetype, content, filename=None, rev=None):
        req = context.req
        style = req.prefs.get("pygments_style", self.default_style)
        add_stylesheet(req, f"/pygments/{style}.css")
        try:
            if len(content) > 0:
                mimetype = mimetype.split(";", 1)[0]
                language = self._types[mimetype][0]
                return self._generate(language, content, context)
        except (KeyError, ValueError) as e:
            raise Exception(
                f"No Pygments lexer found for mime-type '{mimetype}'."
            ) from e

    # IPreferencePanelProvider methods

    def get_preference_panels(self, req):
        yield "pygments", _("Syntax Highlighting")

    def render_preference_panel(self, req, panel):
        styles = list(get_all_styles())

        if req.method == "POST":
            style = req.args.get("style")
            if style and style in styles:
                req.prefs["pygments_style"] = style
            elif not style and "pygments_style" in req.prefs:
                del req.prefs["pygments_style"]
            add_notice(req, _("Your preferences have been saved."))
            return redirect(req.href.prefs(panel or None))

        for style in sorted(styles):
            add_stylesheet(req, f"/pygments/{style}.css", title=style.title())
        output = self._generate("html", self.EXAMPLE)
        add_script_data(req, default_style=self.default_style.title())
        return "prefs_pygments.html", {
            "output": output,
            "selection": req.prefs.get("pygments_style"),
            "default_style": self.default_style,
            "styles": sorted(styles),
        }

    # Internal methods

    @lazy
    def _lexer_alias_name_map(self):
        lexer_alias_name_map = {}
        for lexer_name, aliases, _filenames, _mimetypes in get_all_lexers():
            name = aliases[0] if aliases else lexer_name
            for alias in aliases:
                lexer_alias_name_map[alias] = name
        return lexer_alias_name_map

    @lazy
    def _lexer_options(self):
        lexer_options = {}
        for key, lexer_option_value in self.pygments_lexer_options.options():
            try:
                lexer_name_or_alias, lexer_option_name = key.split(".")
            except ValueError:
                pass
            else:
                lexer_name = self._lexer_alias_to_name(lexer_name_or_alias)
                lexer_option = {lexer_option_name: lexer_option_value}
                lexer_options.setdefault(lexer_name, {}).update(lexer_option)
        return lexer_options

    @lazy
    def _types(self):
        types = {}
        for lexer_name, aliases, _filenames, mimetypes in get_all_lexers():
            name = aliases[0] if aliases else lexer_name
            for mimetype in mimetypes:
                types[mimetype] = (name, self.QUALITY_RATIO)

        # Pygments < 1.4 doesn't know application/javascript
        if "application/javascript" not in types:
            js_entry = types.get("text/javascript")
            if js_entry:
                types["application/javascript"] = js_entry

        types.update(Mimeview().configured_modes_mapping("pygments"))
        return types

    def _generate(self, language, content, context=None):
        lexer_name = self._lexer_alias_to_name(language)
        lexer_options = {"stripnl": False}
        lexer_options.update(self._lexer_options.get(lexer_name, {}))
        if context:
            lexer_options.update(context.get_hint("lexer_options", {}))
        lexer = get_lexer_by_name(lexer_name, **lexer_options)
        out = io.StringIO()
        # Specify `lineseparator` to workaround exception with Pygments 2.2.0:
        # "TypeError: str argument expected, got 'bytes'" with newline input
        formatter = HtmlFormatter(nowrap=True, lineseparator="\n")
        formatter.format(lexer.get_tokens(content), out)
        return Markup(out.getvalue())

    def _lexer_alias_to_name(self, alias):
        return self._lexer_alias_name_map.get(alias, alias)


# IRequestHandler: the view serving /pygments/<style>.css


@handled_by(PygmentsRenderer)
def style_sheet(request, style):
    """Serve the style sheet of the Pygments style called `style`, for
    highlighted code in ``div.code pre`` and ``table.code td``.

    This is ``PygmentsRenderer.process_request`` in Trac. The view
    returns an `HttpResponse`, or an `HttpResponseNotModified` when the
    ``If-Modified-Since`` header of the request is the modification time
    of the module defining the style.

    :raises HTTPNotFound: if Pygments has no style of that name
    """
    try:
        style_cls = get_style_by_name(style)
    except ValueError as e:
        raise HTTPNotFound(to_unicode(e)) from e

    last_modified = None
    filename = getattr(sys.modules.get(style_cls.__module__), "__file__", None)
    if filename and os.path.exists(filename):
        mtime = datetime.fromtimestamp(os.path.getmtime(filename), localtz)
        last_modified = http_date(mtime)
        if last_modified == request.headers.get("If-Modified-Since"):
            return HttpResponseNotModified()

    formatter = HtmlFormatter(style=style_cls)
    content = "\n\n".join(
        [
            formatter.get_style_defs("div.code pre"),
            formatter.get_style_defs("table.code td"),
        ]
    ).encode("utf-8")

    response = HttpResponse(content, content_type="text/css; charset=utf-8")
    if last_modified:
        response["Last-Modified"] = last_modified
    response["Content-Length"] = len(content)
    return response
