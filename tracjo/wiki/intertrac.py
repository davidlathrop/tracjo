"""InterTrac links (ported from ``trac.wiki.intertrac``).

An InterTrac prefix (``trac:ticket:1234``) links to a resource of another
Trac site, which resolves the link itself when it is asked for
``/intertrac/ticket:1234``. The view of this module answers such requests.
"""

from contextlib import suppress

from django.http import HttpResponseRedirect

from tracjo.core.components import Component
from tracjo.core.config import ConfigSection
from tracjo.core.exceptions import TracError
from tracjo.utils.html import Element, Fragment, find_element, tag, unescape
from tracjo.utils.translation import N_, _, tag_
from tracjo.web.api import IRequestHandler, handled_by

from .api import IWikiMacroProvider
from .formatter import extract_link

__all__ = ["InterTracDispatcher", "intertrac"]


class InterTracDispatcher(Component, IRequestHandler, IWikiMacroProvider):
    """InterTrac dispatcher."""

    is_valid_default_handler = False

    intertrac_section = ConfigSection(
        "intertrac",
        """This section configures InterTrac prefixes. Option names in
        this section that contain a `.` are of the format
        `<name>.<attribute>`. Option names that don't contain a `.` define
        an alias.

        The `.url` attribute is mandatory and is used for locating the
        other Trac. This can be a relative path when the other Trac
        environment is located on the same server.

        The `.title` attribute is used for generating a tooltip when the
        cursor is hovered over an InterTrac link.

        Example configuration:
        {{{#!ini
        [intertrac]
        # -- Example of setting up an alias:
        t = trac

        # -- Link to an external Trac:
        genshi.title = Edgewall's Trac for Genshi
        genshi.url = https://genshi.edgewall.org
        }}}
        """,
    )

    # IRequestHandler methods

    def process_request(self, request, link=None):
        if link is None:
            link = request.args.get("link", "")
        parts = link.split(":", 1)
        if len(parts) > 1:
            resolver, target = parts
            if target[:1] + target[-1:] not in ('""', "''"):
                link = f'{resolver}:"{target}"'
        from tracjo.web.chrome import web_context

        link_frag = extract_link(web_context(request), link)
        if isinstance(link_frag, (Element, Fragment)):
            elt = find_element(link_frag, "href")
            if elt is None:
                raise TracError(
                    _(
                        "Can't view %(link)s. Resource doesn't exist or "
                        "you don't have the required permission.",
                        link=link,
                    )
                )
            href = unescape(elt.attrib.get("href"))
        else:
            href = request.href(link.rstrip(":"))
        return HttpResponseRedirect(href)

    # IWikiMacroProvider methods

    def get_macros(self):
        yield "InterTrac"

    def get_macro_description(self, name):
        return "messages", N_("Provide a list of known InterTrac prefixes.")

    def expand_macro(self, formatter, name, content):
        intertracs = {}
        for key, value in self.intertrac_section.options():
            idx = key.rfind(".")
            if idx > 0:  # 0 itself doesn't help much: .xxx = ...
                prefix, attribute = key[:idx], key[idx + 1 :]
                intertrac = intertracs.setdefault(prefix, {})
                with suppress(TypeError):  # alias
                    intertrac[attribute] = value
            else:
                intertracs[key] = value  # alias
        intertracs.setdefault(
            "trac",
            {"title": _("The Trac Project"), "url": "https://trac.edgewall.org"},
        )

        def generate_prefix(prefix):
            intertrac = intertracs[prefix]
            if isinstance(intertrac, str):
                yield tag.tr(
                    tag.td(tag.strong(prefix)),
                    tag.td(tag_("Alias for %(name)s", name=tag.strong(intertrac))),
                )
            else:
                url = intertrac.get("url")
                if url:
                    title = intertrac.get("title", url)
                    yield tag.tr(
                        tag.td(tag.a(tag.strong(prefix), href=url + "/timeline")),
                        tag.td(tag.a(title, href=url)),
                    )

        return tag.table(class_="wiki intertrac")(
            tag.tr(tag.th(tag.em(_("Prefix"))), tag.th(tag.em(_("Trac Site")))),
            [generate_prefix(p) for p in sorted(intertracs)],
        )


@handled_by(InterTracDispatcher)
def intertrac(request, link=""):
    """Redirect ``/intertrac/<link>`` to what the TracLink `link`
    designates on this site."""
    return InterTracDispatcher().process_request(request, link or None)
