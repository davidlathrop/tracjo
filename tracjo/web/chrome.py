"""Web site chrome (ported from ``trac.web.chrome``).

The *chrome* is everything around the content of a page: navigation bars,
logo, style sheets, scripts, warnings and notices. Views contribute to it
with the functions of this module, which all take the request::

    add_stylesheet(request, "common/css/wiki.css")
    add_script(request, "common/js/folding.js")
    add_ctxtnav(request, _("Last Change"), request.href.wiki(name, action="diff"))
    add_notice(request, _("Your changes have been saved."))

The data ends up in the ``chrome`` template variable, which ``layout.html``
and ``theme.html`` render. Warnings and notices are Django messages, so
they survive a redirect.
"""

import os
import re
from contextlib import contextmanager

from django.conf import settings
from django.contrib import messages
from django.contrib.staticfiles.storage import staticfiles_storage
from django.middleware.csrf import get_token
from django.utils import translation
from django.utils.functional import SimpleLazyObject
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext as _

import tracjo
from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.config import (
    BoolOption,
    ChoiceOption,
    ConfigSection,
    FloatOption,
    IntOption,
    Option,
)
from tracjo.core.href import Href
from tracjo.core.project import project
from tracjo.core.resource import Resource
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils import to_list
from tracjo.utils.html import Element, tag, to_fragment
from tracjo.utils.presentation import to_json
from tracjo.utils.text import (
    exception_to_unicode,
    obfuscate_email_address,
    to_js_string,
)
from tracjo.wiki.api import IWikiSyntaxProvider

from .api import INavigationContributor
from .context import RenderingContext

__all__ = [
    "Chrome",
    "INavigationContributor",
    "accesskey",
    "add_ctxtnav",
    "add_link",
    "add_meta",
    "add_notice",
    "add_script",
    "add_script_data",
    "add_stylesheet",
    "add_warning",
    "auth_link",
    "chrome_info_script",
    "chrome_resource_path",
    "component_guard",
    "prevnext_nav",
    "web_context",
]

default_mainnav_order = (
    "wiki",
    "timeline",
    "roadmap",
    "browser",
    "tickets",
    "newticket",
    "search",
    "admin",
)
default_metanav_order = ("login", "logout", "prefs", "help", "about")

JQUERY_VERSION = "3.6.3"
JQUERY_UI_VERSION = "1.13.0"


def accesskey(req, key):
    """Helper function for creating accesskey HTML attribute according
    to preference values"""
    return key if req.prefs.as_int("accesskeys") else None


def add_meta(req, content, http_equiv=None, name=None, scheme=None, lang=None):
    """Add a `<meta>` tag into the `<head>` of the generated HTML."""
    meta = {
        "content": content,
        "http-equiv": http_equiv,
        "name": name,
        "scheme": scheme,
        "lang": lang,
        "xml:lang": lang,
    }
    req.chrome.setdefault("metas", []).append(meta)


def add_link(req, rel, href, title=None, mimetype=None, classname=None, **attrs):
    """Add a link to the chrome info that will be inserted as <link> element in
    the <head> of the generated HTML
    """
    linkid = f"{rel}:{href}"
    linkset = req.chrome.setdefault("linkset", set())
    if linkid in linkset:
        return  # Already added that link

    link = {"href": href, "title": title, "type": mimetype, "class": classname}
    link.update(attrs)
    links = req.chrome.setdefault("links", {})
    links.setdefault(rel, []).append(link)
    linkset.add(linkid)


def add_stylesheet(req, filename, mimetype="text/css", **attrs):
    """Add a link to a style sheet to the chrome info so that it gets included
    in the generated HTML page.

    If `filename` is a network-path reference (i.e. starts with a protocol
    or `//`), the return value will not be modified. If `filename` is absolute
    (i.e. starts with `/`), the generated link will be based off the
    application root path. If it is relative, the link will be based off the
    `/chrome/` path.
    """
    href = chrome_resource_path(req, filename)
    add_link(req, "stylesheet", href, mimetype=mimetype, **attrs)


def add_script(req, filename, mimetype="text/javascript"):
    """Add a reference to an external javascript file to the template.

    If `filename` is a network-path reference (i.e. starts with a protocol
    or `//`), the return value will not be modified. If `filename` is absolute
    (i.e. starts with `/`), the generated link will be based off the
    application root path. If it is relative, the link will be based off the
    `/chrome/` path.
    """
    scriptset = req.chrome.setdefault("scriptset", set())
    if filename in scriptset:
        return False  # Already added that script

    href = chrome_resource_path(req, filename)
    script = {"attrs": {"src": href}}
    if mimetype != "text/javascript" and mimetype is not None:
        script["attrs"]["type"] = mimetype

    req.chrome.setdefault("scripts", []).append(script)
    scriptset.add(filename)
    return True


def add_script_data(req, data=None, **kwargs):
    """Add data to be made available in javascript scripts as global variables.

    The keys in `data` and the keyword argument names provide the names of the
    global variables. The values are converted to JSON and assigned to the
    corresponding variables.
    """
    script_data = req.chrome.setdefault("script_data", {})
    script_data.update(data or {})
    script_data.update(kwargs)


def add_warning(req, msg, *args):
    """Add a non-fatal warning to the request object.

    When rendering pages, all warnings will be rendered to the user. Note that
    the message is escaped (and therefore converted to safe markup) before it
    is stored in the request object.
    """
    _add_message(req, "warnings", messages.WARNING, msg, args)


def add_notice(req, msg, *args):
    """Add an informational notice to the request object.

    When rendering pages, all notices will be rendered to the user. Note that
    the message is escaped (and therefore converted to safe markup) before it
    is stored in the request object.
    """
    _add_message(req, "notices", messages.INFO, msg, args)


def _add_message(req, name, level, msg, args):
    if args:
        msg %= args
    if not isinstance(msg, SafeString):
        msg = mark_safe(str(to_fragment(msg)))
    if msg not in req.chrome[name]:
        req.chrome[name].append(msg)
        # Django's messages are kept until a page displays them, which
        # carries them over a redirect.
        messages.add_message(req, level, msg, fail_silently=True)


def add_ctxtnav(req, elm_or_label, href=None, title=None):
    """Add an entry to the current page's ctxtnav bar."""
    if href:
        elm = tag.a(elm_or_label, href=href, title=title)
    else:
        elm = elm_or_label
    req.chrome.setdefault("ctxtnav", []).append(elm)


def prevnext_nav(req, prev_label, next_label, up_label=None):
    """Add Previous/Up/Next navigation links.

    :param        req: the request
    :param prev_label: the label to use for left (previous) link
    :param   up_label: the label to use for the middle (up) link
    :param next_label: the label to use for right (next) link
    """
    links = req.chrome["links"]
    prev_link = next_link = None

    if not any(lnk in links for lnk in ("prev", "up", "next")):  # Short circuit
        return

    if "prev" in links:
        prev = links["prev"][0]
        prev_link = tag.a(
            prev_label, href=prev["href"], title=prev["title"], class_="prev"
        )

    add_ctxtnav(
        req,
        tag.span(
            mark_safe("&larr; "),
            prev_link or prev_label,
            class_="missing" if not prev_link else None,
        ),
    )

    if up_label and "up" in links:
        up = links["up"][0]
        add_ctxtnav(req, tag.a(up_label, href=up["href"], title=up["title"]))

    if "next" in links:
        next_ = links["next"][0]
        next_link = tag.a(
            next_label, href=next_["href"], title=next_["title"], class_="next"
        )

    add_ctxtnav(
        req,
        tag.span(
            next_link or next_label,
            mark_safe(" &rarr;"),
            class_="missing" if not next_link else None,
        ),
    )


def web_context(
    req, resource=None, id=False, version=False, parent=False, absurls=False
):
    """Create a rendering context from a request.

    The `perm` and `href` properties of the context will be initialized
    from the corresponding properties of the request object.

    :param      req: the HTTP request object
    :param resource: the `Resource` object or realm
    :param       id: the resource identifier
    :param  version: the resource version
    :param  absurls: whether URLs generated by the ``href`` object should
                     be absolute (including the protocol scheme and host
                     name)
    :return: a new rendering context
    :rtype: `RenderingContext`
    """
    if req:
        href = req.abs_href if absurls else req.href
        perm = req.perm
    else:
        href = None
        perm = None
    self = RenderingContext(
        Resource(resource, id=id, version=version, parent=parent),
        href=href,
        perm=perm,
    )
    self.req = req
    return self


def auth_link(req, link):
    """Return an "authenticated" link to `link` for authenticated users.

    If the user is anonymous, returns `link` unchanged. For authenticated
    users, returns a link to `/login` that redirects to `link` after
    authentication.
    """
    if req.user.is_authenticated:
        return req.href.login(next=link)
    return link


def chrome_info_script(req, use_late=None):
    """Get script elements from chrome info of the request object during
    rendering template or after rendering.

    :param      req: the HTTP request object.
    :param use_late: if True, `late_links` will be used instead of `links`.
    """
    chrome = req.chrome
    if use_late:
        links = chrome.get("late_links", {}).get("stylesheet", [])
        scripts = chrome.get("late_scripts", [])
        script_data = chrome.get("late_script_data", {})
    else:
        links = (chrome.get("early_links") or {}).get("stylesheet", []) + chrome.get(
            "links", {}
        ).get("stylesheet", [])
        scripts = (chrome.get("early_scripts") or []) + chrome.get("scripts", [])
        script_data = {}
        script_data.update(chrome.get("early_script_data") or {})
        script_data.update(chrome.get("script_data", {}))

    content = []
    content.extend(
        f"jQuery.loadStyleSheet({to_js_string(link['href'])}, "
        f"{to_js_string(link['type'])});"
        for link in links or ()
    )
    content.extend(
        f"var {name}={to_json(value)};" for name, value in (script_data or {}).items()
    )

    fragment = tag()
    if content:
        fragment.append(
            tag.script(mark_safe("\n".join(content)), type="text/javascript")
        )
    for script in scripts:
        attrs = script["attrs"]
        fragment.append(
            tag.script(
                mark_safe(
                    f"jQuery.loadScript({to_js_string(attrs['src'])}, "
                    f"{to_js_string(attrs.get('type'))})"
                )
            )
        )

    return fragment


def chrome_resource_path(req, filename):
    """Get the path for a chrome resource given its `filename`.

    If `filename` is a network-path reference (i.e. starts with a protocol
    or `//`), the return value will not be modified. If `filename` is absolute
    (i.e. starts with `/`), the generated link will be based off the
    application root path. If it is relative, it names a static file
    (``common/css/trac.css``) and the link is Django's URL for that file,
    below `/chrome/` by default.
    """
    if filename.startswith(("http://", "https://", "//")):
        return filename
    if filename.startswith("common/") and "htdocs_location" in req.chrome:
        return Href(req.chrome["htdocs_location"])(filename[7:])
    if filename.startswith("/"):
        return req.href(filename)
    return staticfiles_storage.url(filename)


@contextmanager
def component_guard(req, component):
    """Traps any runtime exception raised when working with a
    component, logs the error and adds a warning for the user.
    """
    try:
        yield
    except Exception as e:
        component.log.error(
            "Component %s failed with %s",
            component,
            exception_to_unicode(e, traceback=True),
        )
        add_warning(
            req,
            _("%(component)s failed with %(exc)s")
            % {
                "component": type(component).__name__,
                "exc": exception_to_unicode(e),
            },
        )
        raise


class Chrome(Component, IPermissionRequestor, IWikiSyntaxProvider):
    """Web site chrome assembly manager.

    Chrome is everything that is not actual page content.
    """

    required = True

    navigation_contributors = ExtensionPoint(INavigationContributor)

    htdocs_location = Option(
        "trac",
        "htdocs_location",
        "",
        """Base URL for serving the core static resources below
        `/chrome/common/`.

        It can be left empty, and Trac will simply serve those resources
        itself.

        Advanced users can use this together with Django's `collectstatic`
        command to allow serving the static resources for Trac directly
        from the web server.""",
    )

    jquery_location = Option(
        "trac",
        "jquery_location",
        "",
        """Location of the jQuery !JavaScript library (version %(version)s).

        An empty value loads jQuery from the copy bundled with Trac.

        Alternatively, jQuery could be loaded from a CDN, for example:
        http://code.jquery.com/jquery-%(version)s.min.js,
        http://ajax.aspnetcdn.com/ajax/jQuery/jquery-%(version)s.min.js or
        https://ajax.googleapis.com/ajax/libs/jquery/%(version)s/jquery.min.js.
        """,
        doc_args={"version": JQUERY_VERSION},
    )

    jquery_ui_location = Option(
        "trac",
        "jquery_ui_location",
        "",
        """Location of the jQuery UI !JavaScript library (version %(version)s).

        An empty value loads jQuery UI from the copy bundled with Trac.

        Alternatively, jQuery UI could be loaded from a CDN, for example:
        https://ajax.googleapis.com/ajax/libs/jqueryui/%(version)s/jquery-ui.min.js
        or
        http://ajax.aspnetcdn.com/ajax/jquery.ui/%(version)s/jquery-ui.min.js.
        """,
        doc_args={"version": JQUERY_UI_VERSION},
    )

    jquery_ui_theme_location = Option(
        "trac",
        "jquery_ui_theme_location",
        "",
        """Location of the theme to be used with the jQuery UI !JavaScript
        library (version %(version)s).

        An empty value loads the custom Trac jQuery UI theme from the copy
        bundled with Trac.

        Alternatively, a jQuery UI theme could be loaded from a CDN, for
        example:
        https://ajax.googleapis.com/ajax/libs/jqueryui/%(version)s/themes/start/jquery-ui.css
        or
        http://ajax.aspnetcdn.com/ajax/jquery.ui/%(version)s/themes/start/jquery-ui.css.
        """,
        doc_args={"version": JQUERY_UI_VERSION},
    )

    mainnav = ConfigSection(
        "mainnav",
        """Configures the main navigation bar,
        which by default contains //Wiki//, //Timeline//, //Roadmap//,
        //Browse Source//, //View Tickets//, //New Ticket//, //Search// and
        //Admin//.

        The `label`, `href`, and `order` attributes can be specified. Entries
        can be disabled by setting the value of the navigation item to
        `disabled`.

        The following example renames the link to WikiStart to //Home//,
        links the //View Tickets// entry to a specific report and disables
        the //Search// entry.
        {{{#!ini
        [mainnav]
        wiki.label = Home
        tickets.href = /report/24
        search = disabled
        }}}

        See TracNavigation for more details.
        """,
    )

    metanav = ConfigSection(
        "metanav",
        """Configures the meta navigation
        entries, which by default are //Login//, //Logout//, //Preferences//,
        ''!Help/Guide'' and //About Trac//. The allowed attributes are the
        same as for `[mainnav]`. Additionally, a special entry is supported -
        `logout.redirect` is the page the user sees after hitting the logout
        button. For example:

        {{{#!ini
        [metanav]
        logout.redirect = wiki/Logout
        }}}

        See TracNavigation for more details.
        """,
    )

    logo_link = Option(
        "header_logo", "link", "", """URL to link to, from the header logo."""
    )

    logo_src = Option(
        "header_logo",
        "src",
        "site/your_project_logo.png",
        """URL of the image to use as header logo.
        It can be absolute, server relative or relative.

        If relative, it is relative to one of the `/chrome` locations:
        `site/your-logo.png` if `your-logo.png` is located in the `htdocs`
        folder within your TracEnvironment;
        `common/your-logo.png` if `your-logo.png` is located in the
        folder mapped to the [#trac-section htdocs_location] URL.
        Only specifying `your-logo.png` is equivalent to the latter.""",
    )

    logo_alt = Option(
        "header_logo",
        "alt",
        "(please configure the [header_logo] section in trac.ini)",
        """Alternative text for the header logo.""",
    )

    logo_width = IntOption(
        "header_logo", "width", -1, """Width of the header logo image in pixels."""
    )

    logo_height = IntOption(
        "header_logo", "height", -1, """Height of the header logo image in pixels."""
    )

    show_email_addresses = BoolOption(
        "trac",
        "show_email_addresses",
        "false",
        """Show email addresses instead of usernames. If false, email
        addresses are obfuscated for users that don't have EMAIL_VIEW
        permission.
        """,
    )

    show_full_names = BoolOption(
        "trac",
        "show_full_names",
        "true",
        """Show full names instead of usernames.""",
    )

    never_obfuscate_mailto = BoolOption(
        "trac",
        "never_obfuscate_mailto",
        "false",
        """Never obfuscate `mailto:` links explicitly written in the wiki,
        even if `show_email_addresses` is false or the user doesn't have
        EMAIL_VIEW permission.
        """,
    )

    resizable_textareas = BoolOption(
        "trac",
        "resizable_textareas",
        "true",
        """Make `<textarea>` fields resizable. Requires !JavaScript.
        """,
    )

    wiki_toolbars = BoolOption(
        "trac",
        "wiki_toolbars",
        "true",
        """Add a simple toolbar on top of Wiki <textarea>s.""",
    )

    auto_preview_timeout = FloatOption(
        "trac",
        "auto_preview_timeout",
        2.0,
        """Inactivity timeout in seconds after which the automatic wiki preview
        triggers an update. This option can contain floating-point values. The
        lower the setting, the more requests will be made to the server. Set
        this to 0 to disable automatic preview.
        """,
    )

    default_dateinfo_format = ChoiceOption(
        "trac",
        "default_dateinfo_format",
        ("relative", "absolute"),
        """The date information format. Valid options are 'relative' for
        displaying relative format and 'absolute' for displaying absolute
        format.""",
    )

    use_chunked_encoding = BoolOption(
        "trac",
        "use_chunked_encoding",
        "true",
        """If enabled, send contents as chunked encoding in HTTP/1.1.
        Otherwise, send contents with `Content-Length` header after entire of
        the contents are rendered.""",
    )

    # Environment setup

    SAMPLE_TEMPLATE = """\
{{% comment %}}
    This file allows customizing the appearance of the Trac installation.

    Add your customizations to the {kind} here
    and rename the file to {filename}.

    More information about site appearance customization can be found here:

      https://trac.edgewall.org/wiki/TracInterfaceCustomization#SiteAppearance
{{% endcomment %}}
{example}
"""

    def environment_created(self):
        """Add the sample templates to the environment templates dir and
        give the navigation items their default order."""
        templates_dir = settings.TRACJO_ENV_DIR / "templates"
        samples = (
            (
                "site_head.html",
                "the end of the HTML <head>",
                "{% load static %}\n"
                '<link rel="stylesheet" type="text/css" '
                "href=\"{% static 'site/style.css' %}\"/>\n",
            ),
            ("site_header.html", "the start of the HTML <body> content", ""),
            ("site_footer.html", "the end of the HTML <body> content", ""),
        )
        if templates_dir.is_dir():
            for filename, kind, example in samples:
                path = templates_dir / (filename + ".sample")
                if not path.exists():
                    path.write_text(
                        self.SAMPLE_TEMPLATE.format(
                            kind=kind, filename=filename, example=example
                        ),
                        encoding="utf-8",
                    )

        # Set default values for mainnav and metanav ConfigSections.
        for section, default in (
            ("mainnav", default_mainnav_order),
            ("metanav", default_metanav_order),
        ):
            for i, name in enumerate(default, 1):
                option = name + ".order"
                if not self.config.has_option(section, option, defaults=False):
                    self.config.set(section, option, float(i))
        self.config.save()

    # IPermissionRequestor methods

    def get_permission_actions(self):
        """`EMAIL_VIEW` permission allows for showing email addresses even
        if `[trac] show_email_addresses` is `false`."""
        return ["EMAIL_VIEW"]

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield ("htdocs", self._format_link)

    def _format_link(self, formatter, ns, file, label):
        file, query, fragment = formatter.split_link(file)
        href = formatter.href.chrome("site", file) + query + fragment
        return tag.a(label, href=href)

    # Public API methods

    def prepare_request(self, req, handler=None):
        """Prepare the basic chrome data for the request.

        :param     req: the request object
        :param handler: the `IRequestHandler` instance that is processing the
                        request
        """
        chrome = {
            "metas": [],
            "links": {},
            "scripts": [],
            "script_data": {},
            "ctxtnav": [],
            "warnings": [],
            "notices": [],
        }
        req.chrome = chrome

        htdocs_location = self.htdocs_location or staticfiles_storage.url("common/")
        chrome["htdocs_location"] = htdocs_location.rstrip("/") + "/"

        # HTML <head> links
        add_link(req, "start", req.href.wiki())
        add_link(req, "search", req.href.search())
        add_link(req, "help", req.href.wiki("TracGuide"))
        add_stylesheet(req, "common/css/trac.css")
        add_script(req, self.jquery_location or "common/js/jquery.js")
        # Only activate noConflict mode if requested to by the handler
        if handler is not None and getattr(handler, "jquery_noconflict", False):
            add_script(req, "common/js/noconflict.js")
        add_script(req, "common/js/babel.js")
        locale = self._js_locale(req)
        if locale:
            add_script(req, f"common/js/messages/{locale}.js")
        add_script(req, "common/js/trac.js")
        add_script(req, "common/js/search.js")
        add_script(req, "common/js/folding.js")

        # Shortcut icon: linked here, as in Trac, so that it comes before
        # the links that the handler adds.
        chrome["icon"] = self.get_icon_data(req)
        if chrome["icon"]:
            add_link(
                req,
                "icon",
                chrome["icon"]["src"],
                mimetype=chrome["icon"]["mimetype"],
            )

        # Default theme file
        chrome["theme"] = "theme.html"
        return chrome

    @staticmethod
    def _js_locale(req):
        """Return the name of the JavaScript message catalog matching the
        language of the request, if there is one."""
        language = getattr(req, "locale", None)
        if not language or language in ("en", "en-us"):
            return None
        locale = translation.to_locale(language)
        locale = _JS_LOCALES.get(locale, locale)
        for candidate in (locale, locale.split("_")[0]):
            if _js_catalog_exists(candidate):
                return candidate
        return None

    def get_chrome_data(self, req):
        """Return the ``chrome`` template variable for a page that is about
        to be rendered.

        From this point on, links, scripts and script data added to the
        request are *late* additions: the page head has been or is being
        produced, so the page loads them with JavaScript.
        """
        data = getattr(req, "_chrome_data", None)
        if data is not None:
            return data

        chrome = req.chrome
        handler = getattr(req, "handler", None)

        # Logo image
        chrome["logo"] = self.get_logo_data(req.href, req.abs_href)
        # Navigation links
        chrome["nav"] = self.get_navigation_items(req, handler)

        footer = project.footer
        data = {"footer": mark_safe(footer and translation.gettext(footer))}
        data.update(chrome)

        links = chrome.get("links")
        scripts = chrome.get("scripts")
        script_data = chrome.get("script_data")
        chrome.update(
            {
                "early_links": links,
                "early_scripts": scripts,
                "early_script_data": script_data,
                "links": {},
                "scripts": [],
                "script_data": {},
            }
        )
        data.update(
            {
                "late_links": chrome["links"],
                "late_scripts": chrome["scripts"],
                "late_script_data": chrome["script_data"],
            }
        )
        req._chrome_data = data
        return data

    def reset_chrome_data(self, req):
        """Undo `get_chrome_data`, so that another page (the error page)
        can be rendered for the same request."""
        chrome = req.chrome
        if getattr(req, "_chrome_data", None) is None:
            return
        chrome.update(
            {
                "links": chrome.pop("early_links", None) or {},
                "scripts": chrome.pop("early_scripts", None) or [],
                "script_data": chrome.pop("early_script_data", None) or {},
            }
        )
        linkset = chrome.get("linkset")
        if linkset:
            linkset.intersection_update(
                f"{rel}:{link['href']}"
                for rel, links in chrome["links"].items()
                for link in links
            )
        req._chrome_data = None

    def get_icon_data(self, req):
        icon = {}
        icon_src = icon_abs_src = project.icon
        if icon_src:
            if not icon_src.startswith("/") and icon_src.find("://") == -1:
                if "/" not in icon_src:
                    icon_src = "common/" + icon_src
                icon_src = chrome_resource_path(req, icon_src)
                icon_abs_src = req.build_absolute_uri(icon_src)
            icon = {
                "src": icon_src,
                "abs_src": icon_abs_src,
                "mimetype": _get_mimetype(icon_src),
            }
        return icon

    def get_logo_data(self, href, abs_href=None):
        logo_src = self.logo_src
        if logo_src:
            abs_href = abs_href or href
            if logo_src.startswith(("http://", "https://", "/")):
                # Nothing further can be calculated
                logo_src_abs = logo_src
            else:
                if "/" not in logo_src:
                    # Like 'trac_banner.png'
                    logo_src = "common/" + logo_src
                # Like 'common/trac_banner.png' or 'site/my_banner.png'
                path = staticfiles_storage.url(logo_src)
                logo_src_abs = _absolute(abs_href, href, path)
                logo_src = path
            width = self.logo_width if self.logo_width > -1 else None
            height = self.logo_height if self.logo_height > -1 else None
            return {
                "link": self.logo_link,
                "src": logo_src,
                "src_abs": logo_src_abs,
                "alt": self.logo_alt,
                "width": width,
                "height": height,
            }
        return {"link": self.logo_link, "alt": self.logo_alt}

    def get_navigation_items(self, req, handler):
        def get_item_attributes(category, name, text):
            section = self.config[category]
            href = section.get(name + ".href")
            label = section.get(name + ".label")
            if href and href.startswith("/"):
                href = req.href + href
            if isinstance(text, Element) and text.tag == "a":
                link = text
                if label:
                    link.children[0] = label
                if href:
                    link = link(href=href)
            elif href or label:
                link = tag.a(label or text or name, href=href)
            else:
                link = text
            return {
                "enabled": section.getbool(name, True),
                "order": section.getfloat(name + ".order", float("inf")),
                "label": label,
                "href": href,
                "link": link,
                "perm": section.get(name + ".permission"),
            }

        all_items = {}
        active = None
        for contributor in self.navigation_contributors:
            try:
                with component_guard(req, contributor):
                    for category, name, text in (
                        contributor.get_navigation_items(req) or []
                    ):
                        all_items.setdefault(category, {})[name] = get_item_attributes(
                            category, name, text
                        )
                    if contributor is handler:
                        active = contributor.get_active_navigation_item(req)
            except Exception:
                continue

        # Extra navigation items.
        categories = ("mainnav", "metanav")
        for category, other_category in zip(
            categories, reversed(categories), strict=True
        ):
            section = self.config[category]
            for name in section:
                if "." not in name and name not in all_items.get(category, []):
                    text = None
                    # Allow items to be moved between categories.
                    if (
                        other_category in all_items
                        and name in all_items[other_category]
                    ):
                        all_items.setdefault(category, {})[name] = all_items[
                            other_category
                        ][name]
                        del all_items[other_category][name]
                        text = all_items[category][name].get("link")
                    attributes = get_item_attributes(category, name, text)
                    all_items.setdefault(category, {})[name] = attributes
                    if attributes["href"] and attributes["href"] == req.href(
                        req.path_info
                    ):
                        active = name

        nav_items = {}
        for category, category_items in all_items.items():
            nav_items.setdefault(category, [])
            for name, attributes in sorted(
                category_items.items(),
                key=lambda name_attr: (name_attr[1]["order"], name_attr[0]),
            ):
                if (
                    attributes["enabled"]
                    and attributes["link"]
                    and (not attributes["perm"] or attributes["perm"] in req.perm)
                ):
                    nav_items[category].append(
                        {
                            "name": name,
                            "label": attributes["link"],
                            "active": name == active,
                        }
                    )
        return nav_items

    def get_interface_customization_files(self):
        """Returns a dictionary containing the lists of files present in the
        site templates and htdocs directories.
        """

        def list_dir(path, suffix=None):
            if not path or not os.path.isdir(path):
                return []
            return sorted(
                name
                for name in os.listdir(path)
                if suffix is None or name.endswith(suffix)
            )

        env_dir = settings.TRACJO_ENV_DIR
        site_templates = list_dir(env_dir / "templates", (".html", ".txt"))
        site_htdocs = list_dir(env_dir / "htdocs")
        if site_templates or site_htdocs:
            return {
                "site-templates": site_templates,
                "shared-templates": [],
                "site-htdocs": site_htdocs,
                "shared-htdocs": [],
            }
        return {}

    # E-mail formatting utilities

    def author_email(self, author, email_map):
        """Returns the author email from the `email_map` if `author`
        doesn't look like an email address."""
        if email_map and "@" not in author and email_map.get(author):
            author = email_map.get(author)
        return author

    def authorinfo(self, req, author, email_map=None, resource=None):
        """Format a username to HTML.

        Calls `Chrome.format_author` to format the username, and wraps
        the formatted username in a `span` with class `trac-author`,
        `trac-author-anonymous` or `trac-author-none`.

        :param req: the request object.
        :param author: the author string to be formatted.
        :param email_map: dictionary mapping usernames to email addresses.
        :param resource: optional `Resource` object for `EMAIL_VIEW`
                         fine-grained permissions checks.
        """
        author = self.author_email(author, email_map)
        return tag.span(
            self.format_author(req, author, resource),
            class_=self.author_class(req, author),
        )

    def author_class(self, req, author):
        suffix = ""
        if author == "anonymous":
            suffix = "-anonymous"
        elif not author:
            suffix = "-none"
        elif req and author == req.authname:
            suffix = "-user"
        return "trac-author" + suffix

    _long_author_re = re.compile(r".*<([^@]+)@[^@]+>\s*|([^@]+)@[^@]+")

    def authorinfo_short(self, author):
        shortened = None
        match = self._long_author_re.match(author or "")
        if match:
            shortened = match.group(1) or match.group(2)
        return self.authorinfo(None, shortened or author)

    def cc_list(self, cc_field):
        """Split a CC: value in a list of addresses."""
        return to_list(cc_field, r"[;,]")

    def format_author(self, req, author, resource=None, show_email=None):
        """Format a username in plain text.

        If `[trac]` `show_email_addresses` is `False`, email addresses
        will be obfuscated when the user doesn't have `EMAIL_VIEW`
        (for the resource) and the optional parameter `show_email` is
        `None`. Returns translated `anonymous` or `none`, when the
        author string is `anonymous` or evaluates to `False`,
        respectively.

        :param req: a request or `RenderingContext` object.
        :param author: the author string to be formatted.
        :param resource: an optional `Resource` object for performing
                         fine-grained permission checks for `EMAIL_VIEW`.
        :param show_email: an optional parameter that allows explicit
                           control of e-mail obfuscation.
        """
        from tracjo.accounts.api import get_known_users

        if author == "anonymous":
            return _("anonymous")
        if not author:
            return _("(none)")
        users = get_known_users(as_dict=True)
        if self.show_full_names and author in users:
            name = users[author][0]
            if name:
                return name
        if show_email is None:
            show_email = self.show_email_addresses
            if not show_email and req:
                show_email = "EMAIL_VIEW" in req.perm(resource)
        return author if show_email else obfuscate_email_address(author)

    def format_emails(self, context, value, sep=", "):
        """Normalize a list of e-mails and obfuscate them if needed.

        :param context: the context in which the check for obfuscation should
                        be done
        :param   value: a string containing a comma-separated list of e-mails
        :param     sep: the separator to use when rendering the list again
        """
        formatted = [
            self.format_author(context, author) for author in self.cc_list(value)
        ]
        return sep.join(formatted)

    def get_email_map(self):
        """Get the email addresses of all known users."""
        from tracjo.accounts.api import get_known_users

        email_map = {}
        if self.show_email_addresses:
            for username, _name, email in get_known_users():
                if email:
                    email_map[username] = email
        return email_map

    # Element modifiers

    def add_textarea_grips(self, req):
        """Make `<textarea class="trac-resizable">` fields resizable if enabled
        by configuration."""
        if self.resizable_textareas:
            add_script(req, "common/js/resizer.js")

    def add_wiki_toolbars(self, req):
        """Add wiki toolbars to `<textarea class="wikitext">` fields."""
        if self.wiki_toolbars:
            add_script(req, "common/js/wikitoolbar.js")
        self.add_textarea_grips(req)

    def add_auto_preview(self, req):
        """Setup auto-preview for `<textarea>` fields."""
        add_script(req, "common/js/auto_preview.js")
        auto_preview_timeout = req.prefs.as_float(
            "ui.auto_preview_timeout", self.auto_preview_timeout, min=0
        )
        add_script_data(
            req,
            auto_preview_timeout=auto_preview_timeout,
            form_token=get_token(req),
        )

    def add_jquery_ui(self, req):
        """Add a reference to the jQuery UI script and link the stylesheet."""
        from tracjo.utils.datefmt import (
            datetime_now,
            get_date_format_jquery_ui,
            get_day_names_jquery_ui,
            get_first_week_day_jquery_ui,
            get_hour_names_jquery_ui,
            get_month_names_jquery_ui,
            get_period_names_jquery_ui,
            get_time_format_jquery_ui,
            get_timepicker_separator_jquery_ui,
            get_timezone_list_jquery_ui,
            is_24_hours,
        )

        add_script(req, self.jquery_ui_location or "common/js/jquery-ui.js")
        add_stylesheet(
            req,
            self.jquery_ui_theme_location or "common/css/jquery-ui/jquery-ui.css",
        )
        add_script(req, "common/js/jquery-ui-addons.js")
        add_stylesheet(req, "common/css/jquery-ui-addons.css")
        is_iso8601 = req.lc_time == "iso8601"
        now = datetime_now(req.tz)
        tzoffset = now.strftime("%z")
        default_timezone = (-1 if tzoffset.startswith("-") else 1) * (
            int(tzoffset[1:3]) * 60 + int(tzoffset[3:5])
        )
        timezone_list = get_timezone_list_jquery_ui(now) if is_iso8601 else None
        add_script_data(
            req,
            jquery_ui={
                "month_names": get_month_names_jquery_ui(req),
                "day_names": get_day_names_jquery_ui(req),
                "date_format": get_date_format_jquery_ui(req.lc_time),
                "time_format": get_time_format_jquery_ui(req.lc_time),
                "ampm": not is_24_hours(req.lc_time),
                "period_names": get_period_names_jquery_ui(req),
                "hour_names": get_hour_names_jquery_ui(req),
                "first_week_day": get_first_week_day_jquery_ui(req),
                "timepicker_separator": get_timepicker_separator_jquery_ui(req),
                "show_timezone": is_iso8601,
                "default_timezone": default_timezone,
                "timezone_list": timezone_list,
                "timezone_iso8601": is_iso8601,
            },
        )
        add_script(req, "common/js/jquery-ui-i18n.js")

    # Date presentation

    def pretty_dateinfo(self, req, date, format=None, dateonly=False):
        """Return a `<span>` presenting `date` as the user prefers: relative
        ("3 days ago") with the absolute date as tooltip, or the other way
        round."""
        from tracjo.utils.datefmt import (
            datetime_now,
            format_date,
            format_datetime,
            format_time,
            localtz,
            pretty_timedelta,
            user_time,
        )

        if not date:
            return ""
        if format == "date":
            absolute = user_time(req, format_date, date)
        else:
            absolute = user_time(req, format_datetime, date)
        now = datetime_now(localtz)
        relative = pretty_timedelta(date, now)
        if not format:
            format = req.prefs.get("dateinfo", self.default_dateinfo_format)
        if date > now:
            in_or_ago = _("in %(relative)s") % {"relative": relative}
        else:
            in_or_ago = _("%(relative)s ago") % {"relative": relative}
        if format == "relative":
            label = in_or_ago if not dateonly else relative
            title = absolute
        else:
            if dateonly:
                label = absolute
            elif req.lc_time == "iso8601":
                label = _("at %(iso8601)s") % {"iso8601": absolute}
            elif format == "date":
                label = _("on %(date)s") % {"date": absolute}
            else:  # format == 'datetime'
                label = _("on %(date)s at %(time)s") % {
                    "date": user_time(req, format_date, date),
                    "time": user_time(req, format_time, date),
                }
            title = in_or_ago
        return tag.span(label, title=title)

    def dateinfo(self, req, date):
        return self.pretty_dateinfo(req, date, format="relative", dateonly=True)

    # Template data

    def populate_data(self, req):
        """Return the standard set of variables expected by templates.

        Functions that Trac's templates call with arguments (``href``,
        ``pretty_dateinfo``, ``authorinfo``...) are template tags in
        Tracjo: see `tracjo.web.templatetags.trac`.
        """
        href = req.href
        admin_href = None
        if project.admin_trac_url == ".":
            admin_href = href
        elif project.admin_trac_url:
            admin_href = Href(project.admin_trac_url)

        language = getattr(req, "locale", None) or "en"
        return {
            "trac": {
                "version": tracjo.__version__,
                "homepage": "https://trac.edgewall.org/",
            },
            "project": {
                "name": project.name,
                "descr": project.description,
                "url": project.url,
                "admin": project.admin,
                "admin_href": admin_href,
                "admin_trac_url": project.admin_trac_url,
            },
            "chrome": SimpleLazyObject(lambda: self.get_chrome_data(req)),
            "context": SimpleLazyObject(lambda: web_context(req)),
            "req": req,
            "href": href,
            "abs_href": req.abs_href,
            "perm": req.perm,
            "authname": req.authname,
            "prefs": req.prefs,
            "locale": language,
            "trac_lang": language,
            "dateinfo_format": SimpleLazyObject(
                lambda: req.prefs.get("dateinfo", self.default_dateinfo_format)
            ),
        }


#: Django locales whose JavaScript catalog has Trac's locale name.
_JS_LOCALES = {"zh_Hans": "zh_CN", "zh_Hant": "zh_TW"}


def _js_catalog_exists(locale):
    from django.contrib.staticfiles import finders

    return bool(finders.find(f"common/js/messages/{locale}.js"))


def _get_mimetype(filename):
    from mimetypes import guess_type

    return guess_type(filename)[0]


def _absolute(abs_href, href, path):
    """Turn a site-relative static file URL into an absolute one."""
    if path.startswith(("http://", "https://", "//")):
        return path
    base = abs_href.base
    prefix = href.base
    if prefix and path.startswith(prefix):
        path = path[len(prefix) :]
    return base + path
