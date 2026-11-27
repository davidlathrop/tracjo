"""Template tags and filters for Trac's templates: ``{% load trac %}``.

Trac's Jinja2 templates call Python functions with arguments
(``${href.wiki(page.name, action='edit')}``), which Django's template
language does not allow. Those functions are tags and filters here::

    {% href 'wiki' page.name action='edit' %}
    {% pretty_dateinfo ticket.changetime %}
    {% authorinfo ticket.reporter %}
    {% if 'WIKI_MODIFY' in perm|on:page.resource %}...{% endif %}
    <tr{{ attrs|htmlattr }}>
"""

from django import template
from django.contrib import messages
from django.utils import translation
from django.utils.safestring import mark_safe

from tracjo.core import resource as resource_api
from tracjo.utils import datefmt, presentation
from tracjo.utils import html as html_utils
from tracjo.utils import text as text_utils
from tracjo.utils.translation import gettext
from tracjo.web.api import is_xhr as _is_xhr
from tracjo.web.chrome import Chrome, accesskey, chrome_resource_path
from tracjo.web.chrome import chrome_info_script as _chrome_info_script

register = template.Library()


# -- URLs, resources and rendering contexts


@register.simple_tag(takes_context=True)
def href(context, *args, **kwargs):
    """Build a site-relative URL: ``{% href 'ticket' ticket.id %}``.

    Positional arguments are path segments, keyword arguments are query
    parameters; `None` values are skipped. With ``as name`` the URL is
    stored in a variable.
    """
    return context["request"].href(*args, **kwargs)


@register.simple_tag(takes_context=True)
def abs_href(context, *args, **kwargs):
    """Build an absolute URL: ``{% abs_href 'ticket' ticket.id %}``."""
    return context["request"].abs_href(*args, **kwargs)


@register.simple_tag(takes_context=True)
def chrome_resource(context, filename):
    """Return the URL of a static resource: ``{% chrome_resource
    'common/trac_banner.png' %}``."""
    return chrome_resource_path(context["request"], filename)


@register.simple_tag(takes_context=True)
def url_of(context, resource, **kwargs):
    """Return the site-relative URL of a `Resource`."""
    return resource_api.get_resource_url(resource, context["request"].href, **kwargs)


@register.simple_tag(takes_context=True)
def abs_url_of(context, resource, **kwargs):
    """Return the absolute URL of a `Resource`."""
    return resource_api.get_resource_url(
        resource, context["request"].abs_href, **kwargs
    )


@register.filter
def name_of(resource):
    """Describe a `Resource`: "Ticket #123"."""
    return resource_api.get_resource_name(resource)


@register.filter
def shortname_of(resource):
    """Describe a `Resource` in short: "#123"."""
    return resource_api.get_resource_shortname(resource)


@register.filter
def summary_of(resource):
    """Describe a `Resource` at length."""
    return resource_api.get_resource_summary(resource)


@register.simple_tag(takes_context=True)
def resource_link(context, resource, format="default"):
    """Render a link to a `Resource`."""
    rendering_context = context.get("context")
    return _safe(resource_api.render_resource_link(rendering_context, resource, format))


@register.simple_tag
def resource_child(resource, realm, id=False, version=False):
    """Return a resource having `resource` as parent, as Trac's
    ``resource.child(realm, id, version=...)``."""
    return resource.child(realm, id, version)


@register.simple_tag
def child_context(context, realm=None, id=False, version=False, parent=False):
    """Derive a rendering context, as Trac's ``context.child(realm, id,
    parent=...)``: ``{% child_context context 'source' '/'
    parent=repos.resource as ctx %}``. A `parent` that the template could
    not resolve (the resource of a missing repository) is no parent."""
    if parent == "":
        parent = None
    return context.child(realm, id, version=version, parent=parent)


# -- requests


@register.filter
def is_xhr(request):
    """Whether the request was made by a script (``req.is_xhr`` in Trac's
    templates): ``{% if not req|is_xhr %}``."""
    return request is not None and _is_xhr(request)


# -- permissions


@register.filter
def on(perm, resource):
    """Narrow a permission cache down to a resource:
    ``{% if 'WIKI_MODIFY' in perm|on:page.resource %}``."""
    return perm(resource)


@register.simple_tag(takes_context=True)
def has_perm(context, action, realm_or_resource=None, id=False, version=False):
    """Check a permission, optionally on a resource given as a `Resource`
    or as realm, id and version: ``{% has_perm 'TICKET_VIEW' 'ticket' 42
    as can_view %}``."""
    perm = context["request"].perm
    if realm_or_resource:
        perm = perm(realm_or_resource, id, version)
    return action in perm


# -- HTML helpers


def _safe(value):
    """Return `value` as a string Django won't escape again, if it is
    markup; plain strings are returned unchanged and get auto-escaped."""
    if hasattr(value, "__html__"):
        return mark_safe(value.__html__())
    return value


@register.filter
def htmlattr(attrs):
    """Render a dict as HTML attributes, with a leading space:
    ``<li{{ attrs|htmlattr }}>``. Attributes that are `None` or `False`
    are left out; ``class`` and ``style`` may be dicts or lists."""
    return mark_safe(presentation.htmlattr(attrs))


@register.simple_tag
def classes(*args, **kwargs):
    """Build a ``class`` attribute value from the names given as arguments
    and the keywords that are true: ``{% classes 'nav' active=item.active %}``."""
    return presentation.classes(*args, **kwargs) or ""


@register.simple_tag
def class_attr(*args, **kwargs):
    """Like `classes`, but renders the whole ``class="..."`` attribute, or
    nothing if there is no class."""
    value = presentation.classes(*args, **kwargs)
    return mark_safe(presentation.htmlattr({"class": value})) if value else ""


@register.filter
def to_json(value):
    """Serialize a value to JSON that is safe inside a `<script>`."""
    return mark_safe(presentation.to_json(value))


@register.filter
def markup(value):
    """Output a markup fragment (the result of a wiki formatter or of the
    `tag` builder) without escaping it again."""
    return _safe(value)


@register.simple_tag(takes_context=True, name="accesskey")
def accesskey_tag(context, key):
    """Render an ``accesskey`` attribute if the user enabled access keys."""
    key = accesskey(context["request"], key)
    if not key:
        return ""
    return mark_safe(presentation.htmlattr({"accesskey": key}))


@register.simple_tag(takes_context=True)
def captioned_button(context, symbol, text):
    """The label of a button: the symbol, followed by the translated text
    unless the user prefers symbols only (Trac's ``captioned_button``):
    ``value="{% captioned_button '✎' 'Edit' %}"``."""
    return presentation.captioned_button(context["request"], symbol, gettext(text))


@register.simple_tag(takes_context=True)
def chrome_info_script(context):
    """Render the scripts loading the style sheets, scripts and script data
    of the request, for a fragment of page loaded by a script (Trac's
    ``chrome_info_script(req)``)."""
    return _safe(_chrome_info_script(context["request"]))


class SetBlockNode(template.Node):
    def __init__(self, name, nodelist):
        self.name = name
        self.nodelist = nodelist

    def render(self, context):
        context[self.name] = mark_safe(self.nodelist.render(context).strip())
        return ""


@register.tag
def setblock(parser, token):
    """Render a block of template into a variable, as safe markup::

        {% setblock guide %}<a href="{% href 'wiki' 'TracGuide' %}">guide</a>
        {% endsetblock %}
        {% blocktranslate trimmed %}See the {{ guide }}.{% endblocktranslate %}

    This is how Trac's ``# set name ... # endset`` blocks are ported.
    """
    bits = token.split_contents()
    if len(bits) != 2:
        raise template.TemplateSyntaxError("'setblock' takes one argument: a name")
    nodelist = parser.parse(("endsetblock",))
    parser.delete_first_token()
    return SetBlockNode(bits[1], nodelist)


# -- system messages


@register.inclusion_tag("system_messages.html", takes_context=True)
def system_messages(context):
    """Render the warnings and notices of the request.

    They are Django messages: showing them here removes them, and those
    not shown (because the response was a redirect) wait for the next
    page.
    """
    warnings = []
    notices = []
    request = context.get("request")
    if request is not None:
        for message in messages.get_messages(request):
            text = message.message
            target = warnings if message.level >= messages.WARNING else notices
            if text not in target:
                target.append(text)
    return {"warnings": warnings, "notices": notices}


@register.simple_tag
def warnings(messages, id="warning", close_message=True):
    """Render a list of warnings in a box, as Trac's ``jmacros.warnings``:
    ``{% warnings chrome.warnings 'trac-preview-warning' close_message=False %}``.
    """
    if not messages:
        return ""
    if len(messages) == 1:
        content = messages[0]
    else:
        content = html_utils.tag.ul(html_utils.tag.li(message) for message in messages)
    return _safe(
        html_utils.tag.div(
            html_utils.tag.a(
                html_utils.tag.span(gettext("close")),
                class_="trac-close-msg",
                href="#",
                title=gettext("Hide this warning"),
            )
            if close_message
            else None,
            html_utils.tag.strong(gettext("Warning:")),
            " ",
            content,
            id=id,
            class_="warning system-message",
        )
    )


# -- dates


@register.simple_tag(takes_context=True)
def pretty_dateinfo(context, date, format=None, dateonly=False):
    """Present a date as the user prefers, relative ("3 days ago") or
    absolute, with the other form as tooltip.

    A request filter can supply its own presentation as the
    ``pretty_dateinfo`` function of the template data, as Trac's timeline
    does to link dates to the timeline.
    """
    func = context.get("pretty_dateinfo")
    if callable(func):
        return _safe(func(date, format, dateonly))
    return _safe(Chrome().pretty_dateinfo(context["request"], date, format, dateonly))


@register.simple_tag(takes_context=True)
def dateinfo(context, date):
    """Present a date in relative form, without "ago" (or as the
    ``dateinfo`` function of the template data says, see
    `pretty_dateinfo`)."""
    func = context.get("dateinfo")
    if callable(func):
        return _safe(func(date))
    return _safe(Chrome().dateinfo(context["request"], date))


@register.simple_tag(takes_context=True)
def format_datetime(context, date=None, format=None):
    """Format a date and time in the user's time zone and locale."""
    args = (date,) if format is None else (date, format)
    return datefmt.user_time(context["request"], datefmt.format_datetime, *args)


@register.simple_tag(takes_context=True)
def format_date(context, date=None, format=None):
    """Format a date in the user's time zone and locale."""
    args = (date,) if format is None else (date, format)
    return datefmt.user_time(context["request"], datefmt.format_date, *args)


@register.simple_tag(takes_context=True)
def format_time(context, date=None, format=None):
    """Format a time in the user's time zone and locale."""
    args = (date,) if format is None else (date, format)
    return datefmt.user_time(context["request"], datefmt.format_time, *args)


@register.filter
def http_date(value):
    """Format a date as an HTTP date (RFC 1123)."""
    return datefmt.http_date(value)


@register.filter
def pretty_timedelta(value, other=None):
    """Describe the time elapsed since a date: "3 days"."""
    return datefmt.pretty_timedelta(value, other)


@register.filter
def from_utimestamp(value):
    """Convert microseconds since the epoch to a datetime."""
    return datefmt.from_utimestamp(value)


@register.filter
def utimestamp(value):
    """Convert a datetime to microseconds since the epoch (Trac's
    ``to_utimestamp``)."""
    return datefmt.to_utimestamp(value)


# -- authors


@register.simple_tag(takes_context=True)
def authorinfo(context, author, email_map=None, resource=None):
    """Render a user name, as full name or obfuscated e-mail address
    depending on the configuration and the permissions of the reader."""
    return _safe(Chrome().authorinfo(context["request"], author, email_map, resource))


@register.filter
def authorinfo_short(author):
    """Render a user name in short form (the local part of an address)."""
    return _safe(Chrome().authorinfo_short(author))


@register.simple_tag(takes_context=True)
def format_author(context, author, resource=None, show_email=None):
    """Format a user name as plain text."""
    return Chrome().format_author(context["request"], author, resource, show_email)


@register.simple_tag(takes_context=True)
def format_emails(context, value, sep=", "):
    """Format a list of e-mail addresses, obfuscating them if needed."""
    rendering_context = context.get("context") or context["request"]
    return Chrome().format_emails(rendering_context, value, sep)


# -- text


@register.filter
def pretty_size(size, format="%.1f"):
    """Format a number of bytes: "1.5 KB"."""
    return text_utils.pretty_size(size, format)


@register.filter
def shorten_line(text, maxlen=75):
    """Truncate a text at a word boundary."""
    return text_utils.shorten_line(text, maxlen)


@register.filter
def plaintext(text, keeplinebreaks=True):
    """Strip the markup from a text."""
    return html_utils.plaintext(text, keeplinebreaks)


@register.filter
def is_obfuscated(text):
    """Return whether an e-mail address was obfuscated."""
    return text_utils.is_obfuscated(text)


@register.filter
def startswith(text, prefix):
    return str(text).startswith(prefix)


@register.filter
def capitalize(text):
    """Python's ``str.capitalize``, which Trac's templates use: the first
    character in upper case, the others in lower case (Django's
    ``capfirst`` leaves the others alone)."""
    return str(text).capitalize()


@register.filter
def splitlines(value):
    """The lines of a text (Python's ``str.splitlines``)."""
    return value.splitlines() if value else []


@register.filter
def get(mapping, key):
    """Look up a key that is not a valid template identifier:
    ``{{ interface|get:'site-templates' }}``."""
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def item(mapping, key):
    """Look up a key of a dict, which may start with an underscore and
    not be a valid template variable: ``{{ row|item:'__color__' }}``."""
    try:
        return mapping[key]
    except KeyError, TypeError:
        return None


@register.filter
def zip_with(items, others):
    """Pair the items of two lists, as Trac's templates do with
    ``others[loop.index0]``: ``{% for milestone, mstats in
    milestones|zip_with:milestone_stats %}``."""
    others = list(others or ())
    return [
        (item, others[index] if index < len(others) else None)
        for index, item in enumerate(items or ())
    ]


@register.filter
def none_if(value, other):
    """`None` if `value` equals `other`, `value` otherwise:
    ``{% href 'browser' path order=order|none_if:'name' %}``."""
    return None if value == other else value


@register.filter
def join_str(values, sep=" "):
    """Join values that may not be strings."""
    return sep.join(str(value) for value in values or ())


@register.filter
def sorted_items(mapping):
    """Return the items of a dict sorted by key (Jinja2's ``dictsort``)."""
    return sorted((mapping or {}).items())


@register.filter
def unicode_to_base64(text):
    """Encode a text in base64, for use as an HTML id or form value."""
    return text_utils.unicode_to_base64(text)


class WikiHelpNode(template.Node):
    def __init__(self, page, anchor, nodelist):
        self.page = page
        self.anchor = anchor
        self.nodelist = nodelist

    def render(self, context):
        page = self.page.resolve(context)
        anchor = self.anchor.resolve(context) if self.anchor else ""
        href = context["request"].href.wiki(page) + (anchor or "")
        with context.push(
            note=html_utils.tag.strong(translation.gettext("Note:")),
            page=html_utils.tag.a(page, href=href),
        ):
            content = self.nodelist.render(context)
        return mark_safe(f'<div class="trac-help">{content}</div>')


@register.tag
def wikihelp(parser, token):
    """Render one of Trac's help boxes pointing to a wiki page::

        {% wikihelp 'TracWiki' %}
        {% blocktranslate trimmed %}
        {{ note }} See {{ page }} for help on using the wiki.
        {% endblocktranslate %}
        {% endwikihelp %}

    Inside the block, ``note`` is the bold "Note:" label and ``page`` a
    link to the page, as with Trac's ``jmacros.wikihelp``. An optional
    second argument is appended to the link (an ``#anchor``).
    """
    bits = token.split_contents()
    if len(bits) not in (2, 3):
        raise template.TemplateSyntaxError(
            "'wikihelp' takes a page name and an optional anchor"
        )
    page = parser.compile_filter(bits[1])
    anchor = parser.compile_filter(bits[2]) if len(bits) == 3 else None
    nodelist = parser.parse(("endwikihelp",))
    parser.delete_first_token()
    return WikiHelpNode(page, anchor, nodelist)
