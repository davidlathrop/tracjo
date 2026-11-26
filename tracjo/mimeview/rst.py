"""Support for reStructuredText, including a custom ``trac`` directive
(ported from ``trac.mimeview.rst``).

The ``trac`` role and directive insert `reference` nodes for TracLinks
into the document tree; the ``code-block`` role and directive hand their
content to a wiki processor.

Docutils is optional: this module can only be imported if the library is
installed, and `tracjo.mimeview.apps` registers its component only then.
"""

from docutils import __version__, nodes
from docutils.core import publish_parts
from docutils.parsers import rst
from docutils.readers import standalone
from docutils.writers import html4css1

from tracjo.core.components import Component
from tracjo.core.sysinfo import ISystemInfoProvider
from tracjo.utils.html import Element, Fragment, escape, find_element, striptags
from tracjo.utils.translation import _

from .api import IHTMLPreviewRenderer, content_to_unicode

__all__ = ["ReStructuredTextRenderer"]

__docformat__ = "reStructuredText"


# Register "trac" role handler and directive
#
# The rendering context is found on the inliner, as its `trac` attribute
# (see `ReStructuredTextRenderer.render`).


def trac_get_reference(context, rawtext, target, text):
    from tracjo.wiki.api import WikiSystem
    from tracjo.wiki.formatter import extract_link

    fulltext = target + " " + text if text else target
    link = extract_link(context, fulltext)
    uri = None
    missing = False
    if isinstance(link, (Element, Fragment)):
        linktext = striptags(link)
        # the following is a bit hackish, but it takes into account:
        #  - an eventual trailing '?' for missing wiki pages
        #  - space eventually introduced due to split_page_names option
        if linktext.rstrip("?").replace(" ", "") != target:
            text = linktext
        elt = find_element(link, "href", "missing")
        if elt is not None:
            uri = elt.attrib.get("href", "")
            missing = "missing" in elt.attrib.get("class", "").split()
    else:
        uri = context.href.wiki(target)
        missing = not WikiSystem().has_page(target)
    if uri or missing:
        reference = nodes.reference(rawtext, text or target)
        reference["refuri"] = uri
        if missing:
            reference["classes"].append("missing")
        return reference


def trac_directive(
    name,
    arguments,
    options,
    content,
    lineno,
    content_offset,
    block_text,
    state,
    state_machine,
):
    """Inserts a `reference` node into the document for a given
    `TracLink`_, based on the content of the arguments.

    Usage::

      .. trac:: target [text]

    ``target`` may be any `TracLink`_, provided it doesn't
    embed a space character (e.g. wiki:"..." notation won't work).

    ``[text]`` is optional.  If not given, ``target`` is
    used as the reference text.

    .. _TracLink: https://trac.edgewall.org/wiki/TracLinks
    """
    if hasattr(state.inliner, "trac"):
        context = state.inliner.trac
        link = arguments[0]
        text = arguments[1] if len(arguments) == 2 else None
        reference = trac_get_reference(context, block_text, link, text)
        if reference:
            if isinstance(state, rst.states.SubstitutionDef):
                return [reference]
            p = nodes.paragraph()
            p += reference
            return [p]
        # didn't find a match (invalid TracLink)
        msg = _("%(link)s is not a valid TracLink", link=arguments[0])
        # this is an user facing message, hence localized
    else:
        msg = "No trac context active while rendering"
        # this is more an internal error, not translated.
    # report a warning
    warning = state_machine.reporter.warning(
        msg, nodes.literal_block(block_text, block_text), line=lineno
    )
    return [warning]


def trac_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    if hasattr(inliner, "trac"):
        context = inliner.trac
        args = text.split(" ", 1)
        link = args[0]
        text = args[1] if len(args) == 2 else None
        reference = trac_get_reference(context, rawtext, link, text)
        if reference:
            return [reference], []
        msg = _("%(link)s is not a valid TracLink", link=rawtext)
    else:
        msg = "No trac context active while rendering"
    return nodes.warning(None, nodes.literal_block(text, msg)), []


# 1 required arg, 1 optional arg, spaces allowed in last arg
trac_directive.arguments = (1, 1, 1)
trac_directive.options = None
trac_directive.content = None
rst.directives.register_directive("trac", trac_directive)
rst.roles.register_canonical_role("trac", trac_role)

# Register "code-block" role handler and directive
# (code derived from the leo plugin rst2)


def code_formatter(context, language, text):
    from tracjo.wiki.formatter import Formatter, WikiProcessor

    processor = WikiProcessor(Formatter(context), language)
    html = processor.process(text)
    raw = nodes.raw("", str(html), format="html")
    return raw


def code_block_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    if not hasattr(inliner, "trac"):
        return [], []
    context = inliner.trac
    language = (options or {}).get("language")
    if not language:
        args = text.split(":", 1)
        language = args[0]
        text = args[1] if len(args) == 2 else ""
    return [code_formatter(context, language, text)], []


def code_block_directive(
    name,
    arguments,
    options,
    content,
    lineno,
    content_offset,
    block_text,
    state,
    state_machine,
):
    """
    Create a code-block directive for docutils.

    Usage: .. code-block:: language

    If the language can be syntax highlighted it will be.
    """
    if not hasattr(state.inliner, "trac"):
        return []
    context = state.inliner.trac
    language = arguments[0]
    text = "\n".join(content)
    return [code_formatter(context, language, text)]


# These are documented
# at http://docutils.sourceforge.net/spec/howto/rst-directives.html.
code_block_directive.arguments = (
    1,  # Number of required arguments.
    0,  # Number of optional arguments.
    0,  # True if final argument may contain whitespace.
)

# A mapping from option name to conversion function.
code_block_role.options = code_block_directive.options = {
    "language": rst.directives.unchanged  # Return the text argument, unchanged
}
code_block_directive.content = 1  # True if content is allowed.
# Register the directive with docutils.
rst.directives.register_directive("code-block", code_block_directive)
rst.roles.register_local_role("code-block", code_block_role)


class ReStructuredTextRenderer(Component, IHTMLPreviewRenderer, ISystemInfoProvider):
    """HTML renderer for plain text in reStructuredText format."""

    # ISystemInfoProvider methods

    def get_system_info(self):
        yield "Docutils", __version__

    # IHTMLPreviewRenderer methods

    def get_quality_ratio(self, mimetype):
        if mimetype in ("text/x-rst", "text/prs.fallenstein.rst"):
            return 8
        return 0

    def render(self, context, mimetype, content, filename=None, rev=None):
        from tracjo.wiki.api import WikiSystem

        req = getattr(context, "req", None)

        # Minimize visual impact of errors
        class TracHTMLTranslator(html4css1.HTMLTranslator):
            """Specialized translator with unobtrusive error reporting
            and some extra security features.
            """

            def __init__(self, *args, **kwargs):
                self._render_unsafe_content = wikisys.render_unsafe_content
                self._safe_schemes = set(wikisys.safe_schemes)
                html4css1.HTMLTranslator.__init__(self, *args, **kwargs)

            def visit_system_message(self, node):
                paragraph = node.children.pop(0)
                message = escape(paragraph.astext()) if paragraph else ""
                backrefs = node["backrefs"]
                if backrefs:
                    span = '<span class="system-message">{}</span>'.format(
                        "".join(
                            f'<a href="#{backref}" title="{message}">?</a>'
                            for backref in backrefs
                        )
                    )
                else:
                    span = f'<span class="system-message" title="{message}">?</span>'
                self.body.append(span)

            def depart_system_message(self, node):
                pass

            def visit_image(self, node):
                html4css1.HTMLTranslator.visit_image(self, node)
                uri = node.attributes.get("uri")
                if not wikisys.is_safe_origin(uri, req):
                    self.body[-1] = self.body[-1].replace(
                        "<img ", '<img crossorigin="anonymous" '
                    )

            def visit_reference(self, node):
                if self._is_safe_uri(node.get("refuri")):
                    html4css1.HTMLTranslator.visit_reference(self, node)

            def depart_reference(self, node):
                if self._is_safe_uri(node.get("refuri")):
                    html4css1.HTMLTranslator.depart_reference(self, node)

            def _is_safe_uri(self, uri):
                if self._render_unsafe_content or not uri:
                    return True
                else:
                    pos = uri.find(":")
                    return pos < 0 or uri[0:pos] in self._safe_schemes

        wikisys = WikiSystem()
        writer = html4css1.Writer()
        writer.translator_class = TracHTMLTranslator

        inliner = rst.states.Inliner()
        inliner.trac = context
        parser = rst.Parser(inliner=inliner)
        content = content_to_unicode(content, mimetype)
        # The default Reader is explicitly passed as a workaround for #11248
        parts = publish_parts(
            content,
            writer=writer,
            parser=parser,
            reader=standalone.Reader(parser),
            settings_overrides={
                "halt_level": 6,
                "file_insertion_enabled": 0,
                "raw_enabled": 0,
                "warning_stream": False,
            },
        )
        return parts["html_body"]
