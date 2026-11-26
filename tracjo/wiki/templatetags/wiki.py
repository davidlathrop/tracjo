"""Template tags rendering wiki text: ``{% load wiki %}``.

They are the ``wiki_to_html``, ``wiki_to_oneliner`` and ``wiki_to``
functions that Trac gives to all its templates, with the same arguments::

    {% wiki_to_html context page.text %}
    {% wiki_to_html context change.comment escape_newlines=preserve_newlines %}
    {% wiki_to_oneliner context item.comment shorten=True %}
    {% wiki_to flavor context text %}

The first argument is a rendering context: the ``context`` variable of the
page or one derived from it in the view (``context.child(resource)``). The
result is markup, which is not escaped again; ``as name`` stores it in a
variable instead of writing it.
"""

from django import template

from tracjo.wiki import formatter

register = template.Library()


@register.simple_tag
def wiki_to_html(context, wikidom, escape_newlines=None):
    """Format wiki text to HTML, in the given rendering context."""
    return formatter.format_to_html(context, wikidom, escape_newlines)


@register.simple_tag
def wiki_to_oneliner(context, wikidom, shorten=None):
    """Format wiki text to inline HTML: block-level content is discarded
    or compacted."""
    return formatter.format_to_oneliner(context, wikidom, shorten)


@register.simple_tag
def wiki_to(flavor, context, wikidom, **options):
    """Format wiki text in the given flavor, ``'html'`` or ``'oneliner'``;
    without a flavor, the ``wiki_flavor`` hint of the context decides."""
    return formatter.format_to(flavor, context, wikidom, **options)
