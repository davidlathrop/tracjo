"""Support for Textile (ported from ``trac.mimeview.txtl``).

See also: https://github.com/textile/python-textile

Textile is optional: this module can only be imported if the library is
installed, and `tracjo.mimeview.apps` registers its component only then.
"""

import textile

from tracjo.core.components import Component
from tracjo.core.sysinfo import ISystemInfoProvider
from tracjo.utils import get_pkginfo, lazy
from tracjo.utils.html import Markup, TracHTMLSanitizer

from .api import IHTMLPreviewRenderer

__all__ = ["TextileRenderer", "render_textile"]


def render_textile(text):
    return textile.textile(text)


class TextileRenderer(Component, IHTMLPreviewRenderer, ISystemInfoProvider):
    """Renders plain text in Textile format as HTML."""

    # IHTMLPreviewRenderer methods

    def get_quality_ratio(self, mimetype):
        if mimetype == "text/x-textile":
            return 8
        return 0

    @lazy
    def _sanitizer(self):
        from tracjo.wiki.api import WikiSystem

        wikisys = WikiSystem()
        return TracHTMLSanitizer(
            safe_schemes=wikisys.safe_schemes, safe_origins=wikisys.safe_origins
        )

    def render(self, context, mimetype, content, filename=None, rev=None):
        from tracjo.wiki.api import WikiSystem

        output = render_textile(content)
        if WikiSystem().render_unsafe_content:
            return Markup(output)
        return self._sanitizer.sanitize(output)

    # ISystemInfoProvider methods

    def get_system_info(self):
        # textile.__version__ is available since 2.1.6
        version = get_pkginfo(textile).get("version") or getattr(
            textile, "__version__", "n/a"
        )
        yield "Textile", version
