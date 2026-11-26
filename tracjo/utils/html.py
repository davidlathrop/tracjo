"""HTML helpers ported from ``trac.util.html``.

Trac builds markup with `markupsafe.Markup` strings and its own `tag`
builder. Tracjo keeps the builder and uses Django's "safe string" in place
of `Markup`:

* `Markup` is `django.utils.safestring.SafeString`, and `escape` returns
  one;
* a `Fragment` or `Element` renders to a `SafeString`, both through
  ``str()`` and ``__html__()``, so that templates, `conditional_escape`
  and `format_html` output it as is;
* as a child of a fragment, a `SafeString` or any object with an
  ``__html__`` method is inserted as is, anything else is escaped.

`SafeString` has none of the methods of `Markup`. Use instead:

* ``striptags(markup)`` for ``markup.striptags()``;
* ``unescape(markup)`` for ``markup.unescape()``;
* ``escape(text)`` for ``Markup.escape(text)``;
* ``format_html("<b>{}</b>", x)`` or ``tag.b(x)`` for
  ``Markup("<b>%s</b>") % x``;
* ``format_html_join(", ", "{}", ((x,) for x in seq))`` for
  ``Markup(", ").join(seq)``.

Mind the last two: with a `SafeString` the ``%`` operator and ``join``
are those of `str`, which escape nothing and return a plain string.

A significant part of this code comes, through Trac, from the Genshi
project: the escape and strip utilities, the tag builder API and the HTML
sanitizer.
"""

import io
import re
from html import entities
from html import unescape as _unescape_entities
from html.parser import HTMLParser

from django.utils.functional import Promise
from django.utils.safestring import SafeData, SafeString

from tracjo.core.exceptions import TracError

from .text import to_unicode

__all__ = [
    "Deuglifier",
    "Element",
    "Fragment",
    "Markup",
    "TracHTMLSanitizer",
    "XMLElement",
    "classes",
    "escape",
    "find_element",
    "html",
    "html_attribute",
    "is_safe_origin",
    "plaintext",
    "stripentities",
    "striptags",
    "styles",
    "tag",
    "to_fragment",
    "unescape",
    "valid_html_bytes",
    "xml",
]

#: The type of strings holding markup, which are not escaped again.
Markup = SafeString

_name2codepoint = entities.name2codepoint.copy()
_name2codepoint["apos"] = 39  # single quote


def _plain(text):
    """Return `text` as a `str` that is no longer marked as safe."""
    if not isinstance(text, str):
        text = str(text)
    return text if type(text) is str else str.__str__(text)


def _escape(text, quotes=True):
    """Escape the special characters of the string `text`, whatever its
    type says about it being safe."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if quotes:
        text = text.replace('"', "&#34;")
    return text


def escape(text, quotes=True):
    """Create a `Markup` instance from a string and escape special
    characters it may contain (<, >, & and \").

    :param text: the string to escape; if not a string, it is assumed that
                 the input can be converted to a string
    :param quotes: if ``True``, double quote characters are escaped in
                   addition to the other special characters

    >>> escape('"1 < 2"')
    '&#34;1 &lt; 2&#34;'

    >>> escape(['"1 < 2"'])
    "['&#34;1 &lt; 2&#34;']"

    If the `quotes` parameter is set to `False`, the \" character is left
    as is. Escaping quotes is generally only required for strings that are
    to be used in attribute values.

    >>> escape('"1 < 2"', quotes=False)
    '"1 &lt; 2"'

    >>> escape(['"1 < 2"'], quotes=False)
    '[\\'"1 &lt; 2"\\']'

    However, `escape` behaves slightly differently with `Markup` and
    `Fragment` instances, and more generally with any object having an
    ``__html__`` method, as they are passed through unmodified.

    >>> escape(Markup('"1 < 2 &#39;"'))
    '"1 < 2 &#39;"'

    >>> escape(Markup('"1 < 2 &#39;"'), quotes=False)
    '"1 < 2 &#39;"'

    >>> escape(tag.b('"1 < 2"'))
    '<b>"1 &lt; 2"</b>'

    >>> escape(tag.b('"1 < 2"'), quotes=False)
    '<b>"1 &lt; 2"</b>'

    `None` gives the empty string and lazy translations are evaluated.

    >>> escape(None)
    ''

    :return: the escaped `Markup` string
    :rtype: `Markup`

    """
    if text is None:
        return SafeString()
    if isinstance(text, Promise):
        text = str(text)
    if isinstance(text, SafeData):
        return text
    to_html = getattr(text, "__html__", None)
    if to_html is not None:
        markup = to_html()
        return markup if isinstance(markup, SafeData) else SafeString(markup)
    return SafeString(_escape(str(text), quotes))


def _escape_attr(value):
    """Escape an attribute value. Double quotes are escaped even in
    markup, as a value is always written between double quotes."""
    value = escape(value)
    if '"' in value:
        value = SafeString(value.replace('"', "&#34;"))
    return value


def unescape(text):
    """Reverse-escapes &, <, >, and \" and returns a `str` object.

    >>> unescape(Markup('1 &lt; 2'))
    '1 < 2'

    If the provided `text` object is not a `Markup` instance, it is returned
    unchanged.

    >>> unescape('1 &lt; 2')
    '1 &lt; 2'

    :param text: the text to unescape
    :return: the unescsaped string
    :rtype: `str`
    """
    if not text:
        return ""
    if not isinstance(text, SafeData):
        return text
    return _unescape_entities(_plain(text))


_STRIPENTITIES_RE = re.compile(r"&(?:#((?:\d+)|(?:[xX][0-9a-fA-F]+));?|(\w+);)")


def stripentities(text, keepxmlentities=False):
    """Return a copy of the given text with any character or numeric entities
    replaced by the equivalent UTF-8 characters.

    >>> stripentities('1 &lt; 2')
    '1 < 2'
    >>> stripentities('more &hellip;')
    'more \u2026'
    >>> stripentities('&#8230;')
    '\u2026'
    >>> stripentities('&#x2026;')
    '\u2026'
    >>> stripentities(Markup('\u2026'))
    '\u2026'

    If the `keepxmlentities` parameter is provided and is a truth value, the
    core XML entities (&amp;, &apos;, &gt;, &lt; and &quot;) are left intact.

    >>> stripentities('1 &lt; 2 &hellip;', keepxmlentities=True)
    '1 &lt; 2 \u2026'

    A numeric entity which is not a character gives U+FFFD.

    >>> stripentities('&#x110000;')
    '\ufffd'

    :return: a `str` instance with entities removed
    :rtype: `str`
    """

    def _replace_entity(match):
        if match.group(1):  # numeric entity
            ref = match.group(1)
            try:
                if ref.startswith(("x", "X")):
                    ref = int(ref[1:], 16)
                else:
                    ref = int(ref, 10)
                if 0xD800 <= ref <= 0xDFFF:
                    return "\ufffd"
                return chr(ref)
            except ValueError, OverflowError:
                return "\ufffd"
        else:  # character entity
            ref = match.group(2)
            if keepxmlentities and ref in ("amp", "apos", "gt", "lt", "quot"):
                return f"&{ref};"
            try:
                return chr(_name2codepoint[ref])
            except KeyError:
                if keepxmlentities:
                    return f"&amp;{ref};"
                else:
                    return ref

    return _STRIPENTITIES_RE.sub(_replace_entity, _plain(text))


def striptags(text):
    """Return a copy of the text with any XML/HTML tags removed.

    >>> striptags('<span>Foo</span> bar')
    'Foo bar'
    >>> striptags('<span class="bar">Foo</span>')
    'Foo'
    >>> striptags('Foo<br />')
    'Foo'

    HTML/XML comments are stripped, too:

    >>> striptags('<!-- <blub>hehe</blah> -->test')
    'test'

    As with the `Markup.striptags` method that Trac uses, runs of
    whitespace become a single space and entities are replaced by the
    characters they stand for:

    >>> striptags('Main &raquo;\\t<em>About</em>')
    'Main \xbb About'

    :param text: the string to remove tags from
    :return: a `str` instance with all tags removed
    :rtype: `str`
    """
    value = _plain(text)
    parts = []
    pos = 0
    while (start := value.find("<", pos)) != -1:
        if value.startswith("<!--", start):
            end = value.find("-->", start + 4)
            if end == -1:  # unclosed comment
                break
            end += 3
        else:
            end = value.find(">", start)
            if end == -1:  # unclosed tag
                break
            end += 1
        parts.append(value[pos:start])
        pos = end
    if pos > 0:
        parts.append(value[pos:])
        value = "".join(parts)
    return _unescape_entities(" ".join(value.split()))


# -- Simplified genshi.builder API


NO_YES = ("no", "yes")
OFF_ON = ("off", "on")
FALSE_TRUE = ("false", "true")

SPECIAL_HTML_ATTRS = dict(
    autofocus=None,
    autoplay=None,
    checked=None,
    controls=None,
    default=None,
    defer=None,
    disabled=None,
    formnovalidate=None,
    hidden=None,
    ismap=None,
    loop=None,
    multiple=None,
    muted=None,
    novalidate=None,
    open=None,
    readonly=None,
    required=None,
    reversed=None,
    scoped=None,
    seamless=None,
    selected=None,
    contenteditable=FALSE_TRUE,
    draggable=FALSE_TRUE,
    spellcheck=FALSE_TRUE,
    translate=NO_YES,
    autocomplete=OFF_ON,
)
SPECIAL_HTML_ATTRS["async"] = None


def html_attribute(key, val):
    """Returns the actual value for the attribute ``key``, for the given
    ``value``.

    This follows the rules described in the HTML5_ spec (Double-quoted
    attribute value syntax).

    .. _HTML5: https://www.w3.org/TR/html-markup/global-attributes.html#global-attributes

    In addition, it treats the ``'class'`` and the ``'style'``
    attributes in a special way, as it processes them through
    `classes` and `styles`.

    An attribute set to `None` or `False` is omitted, unless it is one of
    those for which HTML defines a keyword meaning "false":

    >>> html_attribute('title', False) is None
    True
    >>> html_attribute('checked', False) is None
    True
    >>> html_attribute('autocomplete', False)
    'off'

    :rtype: a `Markup` object containing the escaped attribute value,
            but it can also be `None` to indicate that the attribute
            should be omitted from the output

    """
    if key == "class":
        if isinstance(val, dict):
            val = classes(**val) or None
        elif isinstance(val, list):
            val = classes(*val) or None
    elif key == "style":
        if isinstance(val, list):
            val = styles(*val) or None
        else:
            val = styles(val) or None
    elif key in SPECIAL_HTML_ATTRS:
        values = SPECIAL_HTML_ATTRS[key]
        if values is None:
            val = key if val else None
        else:
            val = values[bool(val)]
    return None if val is None or val is False else _escape_attr(val)


def classes(*args, **kwargs):
    """Helper function for dynamically assembling a list of CSS class
    names in templates.

    Any positional arguments are added to the list of class names. All
    positional arguments must be strings:

    >>> classes('foo', 'bar')
    'foo bar'

    In addition, the names of any supplied keyword arguments are added
    if they have a truth value:

    >>> classes('foo', bar=True)
    'foo bar'
    >>> classes('foo', bar=False)
    'foo'
    >>> classes(foo=True, bar=True)
    'bar foo'

    If none of the arguments are added to the list, this function
    returns `''`:

    >>> classes(bar=False)
    ''

    """
    classes = list(filter(None, args))
    classes.extend(k for k in sorted(kwargs) if kwargs[k])
    return " ".join(classes)


def styles(*args, **kwargs):
    """Helper function for dynamically assembling a list of CSS style name
    and values in templates.

    Any positional arguments are added to the list of styles. All
    positional arguments must be strings or dicts:

    >>> styles('foo: bar', 'fu: baz', {'bottom-right': '1em'})
    'foo: bar; fu: baz; bottom-right: 1em'

    In addition, the names of any supplied keyword arguments are added
    if they have a string value:

    >>> styles('foo: bar', fu='baz')
    'foo: bar; fu: baz'
    >>> styles('foo: bar', bar=False)
    'foo: bar'

    If none of the arguments are added to the list, this function
    returns `''`:

    >>> styles(bar=False)
    ''

    """
    d = {}
    styles = []
    for arg in filter(None, args):
        if isinstance(arg, dict):
            d.update(arg)
        else:
            styles.append(arg)
    d.update(kwargs)
    styles.extend(f"{k}: {v}" for k, v in sorted(d.items(), key=lambda i: i[0]) if v)
    return "; ".join(styles)


class Fragment:
    """A fragment represents a sequence of strings or elements.

    Its children are escaped when the fragment is rendered, unless they
    are markup: other fragments, `Markup` strings and objects with an
    ``__html__`` method.

    >>> str(Fragment('1 < 2 ', Markup('<br />'), Fragment('&')))
    '1 &lt; 2 <br />&amp;'
    """

    __slots__ = ("children",)

    def __init__(self, *args):
        self.children = []
        for arg in args:
            self.append(arg)

    def __html__(self):
        return self.__str__()

    def __str__(self):
        return SafeString("".join(escape(c, False) for c in self.children))

    def __add__(self, other):
        return Fragment(self, other)

    def __radd__(self, other):
        return Fragment(other, self)

    def __call__(self, *args):
        for arg in args:
            self.append(arg)
        return self

    def append(self, arg):
        if arg:  # ignore most false values (None, False, [], (), ''), except 0!
            if isinstance(arg, (Fragment, str, bytes, int, float, Promise)) or hasattr(
                arg, "__html__"
            ):
                self.children.append(arg)
            else:
                # support iterators and generators
                try:
                    for elt in arg:
                        self.append(elt)
                except TypeError:
                    self.children.append(arg)
        elif arg is not False and arg == 0:
            self.children.append("0")

    def as_text(self):
        return "".join(
            c.as_text() if isinstance(c, Fragment) else _plain(c) for c in self.children
        )


class XMLElement(Fragment):
    """An element represents an XML element, with a tag name, attributes
    and content.

    """

    __slots__ = ("attrib", "tag")

    VOID_ELEMENTS = ()

    CLOSE_TAG = "/>"

    def __init__(self, tag, *args, **kwargs):
        super().__init__(*args)
        self.tag = str(tag)
        self.attrib = self._dict_from_kwargs(kwargs) if kwargs else {}

    def _attr_value(self, k, v):
        return v

    def _dict_from_kwargs(self, kwargs):
        attrs = {}
        for k, v in kwargs.items():
            if v is not None:
                if k[-1:] == "_":
                    k = k[:-1]
                v = self._attr_value(k, v)
                if v is not None:
                    attrs[k] = _escape_attr(v)
        return attrs

    def __call__(self, *args, **kwargs):
        if kwargs:
            self.attrib.update(self._dict_from_kwargs(kwargs))
        for arg in args:
            self.append(arg)
        return self

    def __str__(self):
        elt = "<" + self.tag
        # Sorting the attributes makes the output predictable
        for k in sorted(self.attrib):
            v = self.attrib[k]
            if v:
                elt += f' {k}="{v}"'
        if self.children or (self.VOID_ELEMENTS and self.tag not in self.VOID_ELEMENTS):
            elt += ">" + Fragment.__str__(self) + "</" + self.tag + ">"
        else:
            elt += self.CLOSE_TAG
        return SafeString(elt)


class Element(XMLElement):
    """An element represents an HTML element, with a tag name, attributes
    and content.

    Some elements and attributes are rendered specially, according to
    the HTML5 specification (or going there...)

    >>> str(Element('a', 'Trac & co', href='/a?b=1&c=2', class_=['ext', None]))
    '<a class="ext" href="/a?b=1&amp;c=2">Trac &amp; co</a>'
    >>> str(Element('input', type='checkbox', checked=True, disabled=False))
    '<input checked="checked" type="checkbox" />'
    """

    VOID_ELEMENTS = {
        "area",
        "base",
        "br",
        "col",
        "command",
        "embed",
        "hr",
        "img",
        "input",
        "keygen",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    CLOSE_TAG = " />"

    __slots__ = ()

    def _attr_value(self, k, v):
        return html_attribute(k, v)


class XMLElementFactory:
    """An XML element factory can be used to build Fragments and
    XMLElements for arbitrary tag names.

    """

    element_class = XMLElement

    def __call__(self, *args):
        return Fragment(*args)

    def __getattr__(self, tag):
        if tag.startswith("__") and tag.endswith("__"):
            # not a tag name, but a protocol the factory doesn't support
            raise AttributeError(tag)
        return self.element_class(tag)


xml = XMLElementFactory()


class ElementFactory(XMLElementFactory):
    """An element factory can be used to build Fragments and Elements for
    arbitrary tag names.

    >>> str(tag.p('Hello ', tag.b('world'), class_='greeting'))
    '<p class="greeting">Hello <b>world</b></p>'
    >>> str(tag('1 < 2', tag.br))
    '1 &lt; 2<br />'
    """

    element_class = Element


tag = html = ElementFactory()


class TracHTMLSanitizer:
    """Sanitize HTML constructions which are potentially vector of
    phishing or XSS attacks, in user-supplied HTML.

    The usual way to use the sanitizer is to call the `sanitize`
    method on some potentially unsafe HTML content.

    See also `genshi.HTMLSanitizer`_ from which the TracHTMLSanitizer
    has evolved.

    .. _genshi.HTMLSanitizer:
       http://genshi.edgewall.org/wiki/Documentation/filters.html#html-sanitizer

    """

    # fmt: off
    SAFE_TAGS = frozenset(['a', 'abbr', 'acronym', 'address', 'area', 'b',
        'big', 'blockquote', 'br', 'button', 'caption', 'center', 'cite',
        'code', 'col', 'colgroup', 'dd', 'del', 'dfn', 'dir', 'div', 'dl', 'dt',
        'em', 'fieldset', 'font', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
        'hr', 'i', 'img', 'input', 'ins', 'kbd', 'label', 'legend', 'li', 'map',
        'menu', 'ol', 'optgroup', 'option', 'p', 'pre', 'q', 's', 'samp',
        'select', 'small', 'span', 'strike', 'strong', 'sub', 'sup', 'table',
        'tbody', 'td', 'textarea', 'tfoot', 'th', 'thead', 'tr', 'tt', 'u',
        'ul', 'var'])

    SAFE_ATTRS = frozenset(['abbr', 'accept', 'accept-charset', 'accesskey',
        'action', 'align', 'alt', 'axis', 'bgcolor', 'border', 'cellpadding',
        'cellspacing', 'char', 'charoff', 'charset', 'checked', 'cite', 'class',
        'clear', 'cols', 'colspan', 'color', 'compact', 'coords', 'datetime',
        'dir', 'disabled', 'enctype', 'for', 'frame', 'headers', 'height',
        'href', 'hreflang', 'hspace', 'id', 'ismap', 'label', 'lang',
        'longdesc', 'maxlength', 'media', 'method', 'multiple', 'name',
        'nohref', 'noshade', 'nowrap', 'prompt', 'readonly', 'rel', 'rev',
        'rows', 'rowspan', 'rules', 'scope', 'selected', 'shape', 'size',
        'span', 'src', 'start', 'style',
        'summary', 'tabindex', 'target', 'title',
        'type', 'usemap', 'valign', 'value', 'vspace', 'width'])

    SAFE_CSS = frozenset([
        # CSS 3 properties <http://www.w3.org/TR/CSS/#properties>
        'background', 'background-attachment', 'background-color',
        'background-image', 'background-position', 'background-repeat',
        'border', 'border-bottom', 'border-bottom-color',
        'border-bottom-style', 'border-bottom-left-radius',
        'border-bottom-right-radius', 'border-bottom-width',
        'border-collapse', 'border-color', 'border-left', 'border-left-color',
        'border-left-style', 'border-left-width', 'border-radius',
        'border-right', 'border-right-color', 'border-right-style',
        'border-right-width', 'border-spacing', 'border-style', 'border-top',
        'border-top-color', 'border-top-left-radius', 'border-top-right-radius',
        'border-top-style', 'border-top-width', 'border-width', 'bottom',
        'caption-side', 'clear', 'clip', 'color', 'content',
        'counter-increment', 'counter-reset', 'cursor', 'direction',
        'display', 'empty-cells', 'float', 'font', 'font-family', 'font-size',
        'font-style', 'font-variant', 'font-weight', 'height', 'left',
        'letter-spacing', 'line-height', 'list-style', 'list-style-image',
        'list-style-position', 'list-style-type', 'margin', 'margin-bottom',
        'margin-left', 'margin-right', 'margin-top', 'max-height', 'max-width',
        'min-height', 'min-width', 'opacity', 'orphans', 'outline',
        'outline-color', 'outline-style', 'outline-width', 'overflow',
        'padding', 'padding-bottom', 'padding-left', 'padding-right',
        'padding-top', 'page-break-after', 'page-break-before',
        'page-break-inside', 'position', 'quotes', 'right', 'table-layout',
        'text-align', 'text-decoration', 'text-indent', 'text-transform',
        'top', 'unicode-bidi', 'vertical-align', 'visibility', 'white-space',
        'widows', 'width', 'word-spacing', 'z-index',
    ])
    # fmt: on

    SAFE_SCHEMES = frozenset(["file", "ftp", "http", "https", "mailto", None])

    URI_ATTRS = frozenset(["action", "background", "dynsrc", "href", "lowsrc", "src"])

    SAFE_CROSS_ORIGINS = frozenset(["data:"])

    def __init__(
        self,
        safe_schemes=SAFE_SCHEMES,
        safe_css=SAFE_CSS,
        safe_tags=SAFE_TAGS,
        safe_attrs=SAFE_ATTRS,
        uri_attrs=URI_ATTRS,
        safe_origins=SAFE_CROSS_ORIGINS,
    ):
        """Note: safe_schemes and safe_css have to remain the first
        parameters, for backward-compatibility purpose.
        """
        self.safe_tags = safe_tags
        # The set of tag names that are considered safe.
        self.safe_attrs = safe_attrs
        # The set of attribute names that are considered safe.
        self.safe_css = safe_css
        # The set of CSS properties that are considered safe.
        self.uri_attrs = uri_attrs
        # The set of names of attributes that may contain URIs.
        self.safe_schemes = safe_schemes
        # The set of URI schemes that are considered safe.
        self.safe_origins = safe_origins
        # The set of URI cross origins that are considered safe.

    # IE6 <http://heideri.ch/jso/#80>
    # Each class also matches the fullwidth capital and small letters and,
    # for R, I and N, the "latin letter small capital" of the IPA extensions.
    _EXPRESSION_SEARCH = re.compile(
        "[eE\uff25\uff45]"
        "[xX\uff38\uff58]"
        "[pP\uff30\uff50]"
        "[rR\u0280\uff32\uff52]"
        "[eE\uff25\uff45]"
        "[sS\uff33\uff53]{2}"
        "[iI\u026a\uff29\uff49]"
        "[oO\uff2f\uff4f]"
        "[nN\u0274\uff2e\uff4e]"
    ).search

    # IE6 <http://openmya.hacker.jp/hasegawa/security/expression.txt>
    #     7) Particular bit of Unicode characters
    _URL_FINDITER = re.compile("[Uu][Rr\u0280][Ll\u029f]\\s*\\(([^)]+)").finditer

    def sanitize(self, html):
        """Transforms the incoming HTML by removing anything's that deemed
        unsafe.

        :param html: the input HTML
        :type: str
        :return: the sanitized content
        :rtype: Markup

        """
        transform = HTMLSanitization(self, io.StringIO())
        transform.feed(_plain(html))
        transform.close()
        return Markup(transform.out.getvalue())

    def is_safe_css(self, prop, value):
        """Determine whether the given css property declaration is to be
        considered safe for inclusion in the output.

        """
        if prop not in self.safe_css:
            return False
        # Position can be used for phishing, 'static' excepted
        if prop == "position":
            return value.lower() == "static"
        # Negative margins can be used for phishing
        if prop.startswith("margin"):
            return "-" not in value
        return True

    def is_safe_elem(self, tag, attrs):
        """Determine whether the given element should be considered safe for
        inclusion in the output.

        :param tag: the tag name of the element
        :type tag: str
        :param attrs: the element attributes
        :type attrs: list
        :return: whether the element should be considered safe
        :rtype: bool

        """
        if tag not in self.safe_tags:
            return False
        return not (tag == "input" and ("type", "password") in attrs)

    def is_safe_uri(self, uri):
        """Determine whether the given URI is to be considered safe for
        inclusion in the output.

        The default implementation checks whether the scheme of the URI is in
        the set of allowed URIs (`safe_schemes`).

        >>> sanitizer = TracHTMLSanitizer()
        >>> sanitizer.is_safe_uri('http://example.org/')
        True
        >>> sanitizer.is_safe_uri('javascript:alert(document.cookie)')
        False

        :param uri: the URI to check
        :return: `True` if the URI can be considered safe, `False` otherwise
        :rtype: `bool`

        """
        if "#" in uri:
            uri = uri.split("#", 1)[0]  # Strip out the fragment identifier
        if ":" not in uri:
            return True  # This is a relative URI
        chars = [char for char in uri.split(":", 1)[0] if char.isalnum()]
        return "".join(chars).lower() in self.safe_schemes

    def sanitize_attrs(self, tag, attrs):
        """Remove potentially dangerous attributes and sanitize the style
        attribute .

        :param tag: the tag name of the element
        :type attrs: dict corresponding to tag attributes
        :return: a dict containing only safe or sanitized attributes
        :rtype: dict

        """
        new_attrs = {}
        for attr, value in attrs.items():
            if value is None:
                value = attr
            if attr not in self.safe_attrs:
                continue
            elif attr in self.uri_attrs:
                # Don't allow URI schemes such as "javascript:"
                if not self.is_safe_uri(value):
                    continue
            elif attr == "style":
                # Remove dangerous CSS declarations from inline styles
                decls = self.sanitize_css(value)
                if not decls:
                    continue
                value = "; ".join(decls)
            new_attrs[attr] = value
        if (
            tag == "img"
            and "src" in new_attrs
            and not self._is_safe_origin(new_attrs["src"])
        ):
            attr = "crossorigin"
            new_attrs[attr] = "anonymous"
        return new_attrs

    def sanitize_css(self, text):
        """Remove potentially dangerous property declarations from CSS code.

        In particular, properties using the CSS ``url()`` function
        with a scheme that is not considered safe are removed:

        >>> sanitizer = TracHTMLSanitizer()
        >>> sanitizer.sanitize_css('''
        ...   background: url(javascript:alert("foo"));
        ...   color: #000;
        ... ''')
        ['color: #000']

        Also, the proprietary Internet Explorer function
        ``expression()`` is always stripped:

        >>> sanitizer.sanitize_css('''
        ...   background: #fff;
        ...   color: #000;
        ...   width: e/**/xpression(alert("F"));
        ... ''')
        ['background: #fff', 'color: #000', 'width: e xpression(alert("F"))']

        :param text: the CSS text; this is expected to be `str` and to not
                     contain any character or numeric references
        :return: a list of declarations that are considered safe
        :rtype: `list`

        """
        decls = []
        text = self._strip_css_comments(self._replace_unicode_escapes(text))
        for decl in filter(None, text.split(";")):
            decl = decl.strip()
            if not decl:
                continue
            try:
                prop, value = decl.split(":", 1)
            except ValueError:
                continue
            if not self.is_safe_css(prop.strip().lower(), value.strip()):
                continue
            if not self._EXPRESSION_SEARCH(decl) and all(
                self._is_safe_origin(match.group(1))
                for match in self._URL_FINDITER(decl)
            ):
                decls.append(decl.strip())
        return decls

    _NORMALIZE_NEWLINES = re.compile(r"\r\n").sub
    _UNICODE_ESCAPE = re.compile(
        r"""\\([0-9a-fA-F]{1,6})\s?|\\([^\r\n\f0-9a-fA-F'"{};:()#*])""", re.UNICODE
    ).sub

    def _is_safe_origin(self, uri):
        return self.is_safe_uri(uri) and is_safe_origin(self.safe_origins, uri)

    def _replace_unicode_escapes(self, text):
        def _repl(match):
            t = match.group(1)
            if t:
                code = int(t, 16)
                c = chr(code)
                if code <= 0x1F:
                    # replace space character because IE ignores control
                    # characters
                    c = " "
                elif c == "\\":
                    c = r"\\"
                return c
            t = match.group(2)
            if t == "\\":
                return r"\\"
            else:
                return t

        return self._UNICODE_ESCAPE(_repl, self._NORMALIZE_NEWLINES("\n", text))

    _CSS_COMMENTS = re.compile(r"/\*.*?\*/").sub

    def _strip_css_comments(self, text):
        """Replace comments with space character instead of superclass which
        removes comments to avoid problems when nested comments.
        """
        return self._CSS_COMMENTS(" ", text)


class Deuglifier:
    """Help base class used for cleaning up HTML riddled with ``<FONT
    COLOR=...>`` tags and replace them with appropriate ``<span
    class="...">``.

    The subclass must define a `rules()` static method returning a
    list of regular expression fragments, each defining a capture
    group in which the name will be reused for the span's class. Two
    special group names, ``font`` and ``endfont`` are used to emit
    ``<span>`` and ``</span>``, respectively.

    """

    def __new__(cls):
        self = object.__new__(cls)
        if not hasattr(cls, "_compiled_rules"):
            cls._compiled_rules = re.compile("(?:{})".format("|".join(cls.rules())))
        self._compiled_rules = cls._compiled_rules
        return self

    def format(self, indata):
        return re.sub(self._compiled_rules, self.replace, indata)

    def replace(self, fullmatch):
        for mtype, match in fullmatch.groupdict().items():
            if match:
                if mtype == "font":
                    return "<span>"
                elif mtype == "endfont":
                    return "</span>"
                return f'<span class="code-{mtype}">'


class HTMLTransform(HTMLParser):
    """Convenience base class for writing HTMLParsers.

    The default implementation of the HTMLParser ``handle_*`` methods
    do nothing, while in our case we try to rewrite the incoming
    document unmodified.

    """

    def __init__(self, out):
        super().__init__()
        self.out = out
        if isinstance(out, io.TextIOBase):
            self._convert = lambda v: v.decode("utf-8") if isinstance(v, bytes) else v
        elif isinstance(out, io.IOBase):
            self._convert = lambda v: v.encode("utf-8") if isinstance(v, str) else v
        else:
            self._convert = lambda v: v

    def handle_starttag(self, tag, attrs):
        self._write(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self._write(self.get_starttag_text())

    def handle_comment(self, data):
        self._write(f"<!--{data}-->")

    def handle_decl(self, data):
        self._write(f"<!{data}>")

    def handle_pi(self, data):
        self._write(f"<?{data}?>")

    def handle_data(self, data):
        self._write(data)

    def handle_endtag(self, tag):
        self._write("</" + tag + ">")

    def _write(self, data):
        self.out.write(self._convert(data))


class HTMLSanitization(HTMLTransform):
    """Sanitize parsed HTML using TracHTMLSanitizer."""

    def __init__(self, sanitizer, out):
        super().__init__(out)
        self.sanitizer = sanitizer
        self.waiting_for = None

    def _handle_start(self, tag, attrs, startend):
        if self.waiting_for:
            return
        if not self.sanitizer.is_safe_elem(tag, attrs):
            self.waiting_for = tag
            return

        new_attrs = self.sanitizer.sanitize_attrs(tag, dict(attrs))
        html_attrs = "".join(
            f' {name}="{_escape(str(new_attrs[name]))}"' for name in sorted(new_attrs)
        )
        self._write(f"<{tag}{html_attrs}{startend}>")

    def handle_starttag(self, tag, attrs):
        if not self.waiting_for:
            self._handle_start(tag, attrs, "")

    def handle_startendtag(self, tag, attrs):
        if not self.waiting_for:
            self._handle_start(tag, attrs, "/")

    def handle_comment(self, data):
        pass

    def handle_decl(self, data):
        if not self.waiting_for:
            self._write(f"<!{data}>")

    def handle_pi(self, data):
        if not self.waiting_for:
            self._write("<?{}?>".format(data.replace("?>", "")))

    def handle_data(self, data):
        if not self.waiting_for:
            self._write(_escape(data))

    def handle_endtag(self, tag):
        if self.waiting_for:
            if self.waiting_for == tag:
                self.waiting_for = None
        else:
            self._write("</" + tag + ">")


def plaintext(text, keeplinebreaks=True):
    """Extract the text elements from (X)HTML content

    >>> plaintext('<b>1 &lt; 2</b>')
    '1 < 2'

    >>> plaintext(tag('1 ', tag.b('<'), ' 2'))
    '1 < 2'

    >>> plaintext('''<b>1
    ... &lt;
    ... 2</b>''', keeplinebreaks=False)
    '1 < 2'

    :param text: `str` or `Fragment`
    :param keeplinebreaks: optionally keep linebreaks

    """
    if isinstance(text, Promise):
        text = str(text)
    if isinstance(text, Fragment):
        text = text.as_text()
    else:
        text = stripentities(striptags(text))
    if not keeplinebreaks:
        text = text.replace("\n", " ")
    return text


def find_element(frag, attr=None, cls=None, tag=None):
    """Return the first element in the fragment having the given
    attribute, class or tag, using a preorder depth-first search.

    """
    if isinstance(frag, Element):
        if attr is not None and attr in frag.attrib:
            return frag
        if cls is not None and cls in frag.attrib.get("class", "").split():
            return frag
        if tag is not None and tag == frag.tag:
            return frag
    if isinstance(frag, Fragment):
        for child in frag.children:
            elt = find_element(child, attr, cls, tag)
            if elt is not None:
                return elt


def is_safe_origin(safe_origins, uri, req=None):
    """Whether the given uri is a safe cross-origin."""
    if not uri or (":" not in uri and not uri.startswith("//")):
        return True
    if any(safe == "*" for safe in safe_origins):
        return True
    if uri.startswith("//") and req:
        uri = f"{req.scheme}:{uri}"

    normalize_re = re.compile(r"(?:[a-zA-Z][-a-zA-Z0-9+._]*:)?//[^/]+$")

    def normalize_uri(uri):
        if normalize_re.match(uri):
            uri += "/"
        return uri

    uri = normalize_uri(uri)
    for safe in safe_origins:
        safe = normalize_uri(safe)
        if safe == uri:
            return True
        if safe.endswith(":") and uri.startswith(safe):
            return True
        if uri.startswith(safe if safe.endswith("/") else safe + "/"):
            return True
    return False


def to_fragment(input):
    """Convert input to a `Fragment` object.

    The message of an exception is used, and markup is kept as is.
    """
    while True:
        if isinstance(input, TracError):
            input = input.message
        elif isinstance(input, Exception) and len(input.args) == 1:
            input = input.args[0]
        else:
            break
    if isinstance(input, Promise):
        input = str(input)
    if isinstance(input, Fragment):
        return input
    if hasattr(input, "__html__"):
        return tag(input)
    return tag(to_unicode(input))


# Mappings for removal of control characters
_invalid_control_chars = bytes(i for i in range(32) if i not in (0x09, 0x0A, 0x0D))


def valid_html_bytes(data):
    """Return only valid bytes in XML/HTML from the given data.

    >>> valid_html_bytes(b'blah')
    b'blah'

    >>> list(valid_html_bytes(bytes(range(33)) + b'\\x7F'))
    [9, 10, 13, 32, 127]

    """
    return data.translate(None, _invalid_control_chars)
