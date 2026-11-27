"""Template tags rendering wiki text: ``{% load wiki %}``.

They are the ``wiki_to_html``, ``wiki_to_oneliner`` and ``wiki_to``
functions that Trac gives to all its templates, with the same arguments::

    {% wiki_to_html context page.text %}
    {% wiki_to_html context change.comment escape_newlines=preserve_newlines %}
    {% wiki_to_oneliner context item.comment shorten=True %}
    {% wiki_to flavor context text %}

The first argument is a rendering context: the ``context`` variable of the
page or one derived from it, in the view or with the ``child`` filter
(``context|child:resource``). The result is markup, which is not escaped
again; ``as name`` stores it in a variable instead of writing it.

The library also has what the templates of the wiki pages need and
Django's template language lacks.
"""

from django import template

from tracjo.utils import translation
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


@register.filter
def child(context, resource):
    """Derive the rendering context of a resource from another context,
    Trac's ``context.child(resource)``:
    ``{% wiki_to_html context|child:page.resource comment %}``."""
    return context.child(resource)


# -- the wiki pages


@register.filter
def wiki_page_path(name):
    """Split the name of a page along its hierarchy, for the links of
    ``wiki_page_path.html``: ``Parent/Page`` gives ``("Parent", "Parent")``
    and ``("Page", "Parent/Page")``."""
    parts = name.split("/")
    return [(part, "/".join(parts[: index + 1])) for index, part in enumerate(parts)]


@register.simple_tag
def edit_rows_choices():
    """Return the heights offered for the text area of the editor."""
    return [str(rows) for rows in range(8, 42, 4)]


@register.filter
def has_comment(history):
    """Return whether an item of a history has a comment, be it empty:
    ``history_view.html`` then shows the column of the comments."""

    def comment_of(item):
        if isinstance(item, dict):
            return item.get("comment")
        return getattr(item, "comment", None)

    return any(comment_of(item) is not None for item in history or ())


# -- messages
#
# ``{% translate %}`` and ``{% blocktranslate %}`` cover Trac's messages
# except those whose placeholders are not ``%(name)s``: Django would make
# another message of ``%(num)d version``.


@register.simple_tag
def gettext(message, **kwargs):
    """Translate a message of Trac and fill in its placeholders:
    ``{% gettext 'Delete version %(version)d' version=new_version %}``."""
    return translation.gettext(message, **kwargs)


@register.simple_tag
def ngettext(singular, plural, num, **kwargs):
    """Translate the singular or the plural form of a message of Trac,
    depending on `num`, which is its ``%(num)d``:
    ``{% ngettext '%(num)d version' '%(num)d versions' num_versions %}``."""
    return translation.ngettext(singular, plural, num, **kwargs)
