"""Template tags and filters for the diff and preview templates:
``{% load mimeview %}``.

``diff_div.html`` is included by the pages showing differences (wiki
history, changesets, tickets) and rendered on its own by the patch
renderer. What Trac's version does with Jinja2 expressions and macros is
done here::

    <a{% diff_link_attrs item new %}>{{ new.path }}</a>
    <tr{% htmlattrs class=forloop.counter0|first_last:lines %}>
    {{ block.changed.lines|item_at:forloop.counter0 }}
    {{ prop|property_name }} {{ prop.old|render_property }}

The library also has `trimblocks`, which gives a template the whitespace
handling of Trac's Jinja2 templates.
"""

from collections.abc import Mapping

from django import template
from django.template.base import Node, TextNode, VariableNode
from django.template.defaulttags import CommentNode, IfNode, LoadNode
from django.template.library import InclusionNode
from django.template.loader_tags import ExtendsNode, IncludeNode
from django.templatetags.i18n import BlockTranslateNode

from tracjo.utils import presentation
from tracjo.utils.html import Markup, escape, tag

register = template.Library()


# -- whitespace control


class TrimBlocksNode(Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        return self.nodelist.render(context)


@register.tag
def trimblocks(parser, token):
    """Handle whitespace as Trac's Jinja2 templates do, from this tag to
    the end of the template.

    Trac's templates are written with one statement per line (``# if``,
    ``# for``...), and such lines leave no trace in the output. With
    Django's template language, a line holding only ``{% if ... %}``
    gives an empty line. After ``{% trimblocks %}``:

    * a line consisting of block tags only produces nothing: the spaces
      before a block tag which starts a line are removed, and so is the
      end of line directly after a block tag (Jinja2's ``lstrip_blocks``
      and ``trim_blocks``);
    * a line consisting of a ``{# comment #}`` produces an empty line, as
      a ``## comment`` line does in Trac's templates;
    * the final end of line of the template is removed.

    Block tags are the tags with an end tag (``if``, ``for``, ``with``,
    ``blocktranslate``, ``comment``...), ``include``, ``load`` and the
    tags storing their result in a variable (``... as name``). Variables
    and the tags which output a value are left alone.

    This is for templates of which the exact output matters, as
    ``diff_div.html``::

        {% load mimeview %}{% trimblocks %}
        <ul>
          {% for item in items %}
          <li>{{ item }}</li>
          {% endfor %}
        </ul>

    The tag takes no arguments, has no end tag and must not be used
    inside another block tag.
    """
    if len(token.split_contents()) != 1:
        raise template.TemplateSyntaxError("'trimblocks' takes no arguments")
    nodelist = parser.parse()
    _trim_blocks(nodelist, _END)
    return TrimBlocksNode(nodelist)


# What a text node is next to.
_BLOCK = "block"  # a block tag
_COMMENT = "comment"  # a one-line comment, {# ... #}
_OUTPUT = "output"  # a variable, or a tag which outputs a value
_END = "end"  # the end of the template

#: Tags without child nodes which nevertheless stand for a block.
_STANDALONE_BLOCKS = (
    BlockTranslateNode,
    CommentNode,
    ExtendsNode,
    IncludeNode,
    InclusionNode,
    LoadNode,
)

#: Attributes naming the variable a tag stores its result in.
_TARGET_ATTRIBUTES = ("target_var", "asvar", "varname")


def _child_nodelists(node):
    if isinstance(node, IfNode):
        # Its `nodelist` is a copy joining the branches.
        return [nodelist for _condition, nodelist in node.conditions_nodelists]
    nodelists = (getattr(node, name, None) for name in node.child_nodelists)
    return [nodelist for nodelist in nodelists if nodelist is not None]


def _neighbour(node):
    if isinstance(node, TextNode):
        # The parser drops one-line comments: there was one in between.
        return _COMMENT
    if isinstance(node, VariableNode):
        return _OUTPUT
    if (
        isinstance(node, _STANDALONE_BLOCKS)
        or _child_nodelists(node)
        or any(getattr(node, name, None) for name in _TARGET_ATTRIBUTES)
    ):
        return _BLOCK
    return _OUTPUT


def _trim_blocks(nodelist, last=_BLOCK):
    """Remove the whitespace surrounding block tags from the text nodes
    of `nodelist`, which is followed by `last`."""
    nodes = list(nodelist)
    for index, node in enumerate(nodes):
        if isinstance(node, TextNode):
            before = _neighbour(nodes[index - 1]) if index else _BLOCK
            after = _neighbour(nodes[index + 1]) if index + 1 < len(nodes) else last
            node.s = _trim_text(node.s, before, after)
        else:
            for child in _child_nodelists(node):
                _trim_blocks(child)


def _trim_text(text, before, after):
    line_start = False
    if before == _BLOCK and text.startswith("\n"):
        text = text[1:]
        line_start = True
    if after in (_BLOCK, _COMMENT):
        start = text.rfind("\n") + 1
        if (start or line_start) and not text[start:].strip(" \t"):
            text = text[:start]
    elif after == _END and text.endswith("\n"):
        text = text[:-1]
    return text


# -- HTML helpers


@register.simple_tag
def htmlattrs(**attrs):
    """Render the keyword arguments as HTML attributes, with a leading
    space: ``<tr{% htmlattrs class=name title=hint %}>``.

    Attributes that are `None` are left out, an empty string gives an
    empty attribute. See `tracjo.utils.presentation.htmlattr`.
    """
    return presentation.htmlattr(attrs)


@register.filter
def first_last(index, seq):
    """Return ``first``, ``last`` or both according to the position
    `index` in the sequence: ``{{ forloop.counter0|first_last:lines }}``."""
    return presentation.first_last(index, seq)


@register.filter
def item_at(seq, index):
    """Return the item of a sequence at an index given by a variable, or
    the empty string if there is none:
    ``{{ lines|item_at:forloop.counter0 }}``."""
    try:
        index = int(index)
        if index < 0:
            return ""
        return seq[index]
    except IndexError, KeyError, TypeError, ValueError:
        return ""


# -- diff_div.html


def _lookup(obj, name, default=None):
    """Return the item `name` of a mapping, or the attribute `name` of
    another object."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@register.simple_tag
def diff_link_attrs(item, new):
    """Render the ``href`` and ``title`` attributes of the link heading
    an entry of a diff: those of the entry itself if it has them, those
    of its new file otherwise."""
    item = item or {}
    new = new or {}
    return presentation.htmlattr(
        {
            "href": item.get("href", new.get("href")),
            "title": item.get("title", new.get("title")),
        }
    )


@register.filter
def property_name(prop):
    """Render the name of a changed property (Trac's ``prop_name``
    macro). `prop` is an item of the ``props`` of a diff entry."""
    one = _lookup(prop, "old") or _lookup(prop, "new")
    rendered = _lookup(one, "rendered")
    if rendered:
        name = _lookup(rendered, "name")
        attrs = _lookup(rendered, "name_attributes")
    else:
        name = _lookup(prop, "name")
        attrs = None
    return Markup(
        f"<strong {presentation.htmlattr(attrs)}>{escape(name, quotes=False)}</strong>"
    )


@register.filter
def render_property(prop):
    """Render the old or the new value of a changed property (Trac's
    ``render_property`` macro)."""
    rendered = _lookup(prop, "rendered")
    if rendered:
        content = _lookup(rendered, "content")
        return "" if content is None else content
    value = _lookup(prop, "value")
    if presentation.istext(value):
        return tag.em(tag.code(value))
    return "" if value is None else value
