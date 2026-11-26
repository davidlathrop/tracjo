"""Template tags and filters for the administration panels:
``{% load trac_admin %}``.

They stand for the functions that Trac's admin templates call with
arguments::

    <a href="{% panel_href item.name %}">            panel_href(item.name)
    {% for name, module in modules|sorted_items %}   modules|dictsort
    value="{{ subject|unicode_to_base64 }}"          unicode_to_base64(subject)
    {% safe_wiki_to_html context component.description %}
"""

import logging

from django import template

from tracjo.utils import text as text_utils
from tracjo.utils.html import tag
from tracjo.wiki.templatetags.wiki import wiki_to_html

register = template.Library()

log = logging.getLogger(__name__)


@register.simple_tag(takes_context=True)
def panel_href(context, *args, **kwargs):
    """Build a URL below the active admin panel: ``{% panel_href item.name
    %}``. Positional arguments are path segments, keyword arguments are
    query parameters."""
    return context["panel_href"](*args, **kwargs)


@register.filter
def sorted_items(mapping, case_sensitive=False):
    """Return the `(key, value)` pairs of a dict sorted by key, as
    Jinja2's ``dictsort`` filter does: ``{% for key, value in
    mapping|sorted_items %}``. Pass a true argument to tell upper and lower
    case apart."""

    def sort_key(item):
        key = item[0]
        if not case_sensitive and isinstance(key, str):
            key = key.lower()
        return key

    return sorted((mapping or {}).items(), key=sort_key)


@register.filter
def unicode_to_base64(text):
    """Encode a text in base64, for values of form fields that may hold
    any character."""
    return text_utils.unicode_to_base64(text)


@register.simple_tag
def safe_wiki_to_html(context, text):
    """Format wiki text as ``{% wiki_to_html %}`` does, but show a text
    that cannot be rendered as it is written instead of failing: the
    documentation of components comes from plugins."""
    try:
        return wiki_to_html(context, text)
    except Exception as e:
        log.error(
            "Unable to render component documentation: %s",
            text_utils.exception_to_unicode(e, traceback=True),
        )
        return tag.pre(text)
