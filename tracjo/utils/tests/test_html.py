import doctest
import hashlib
import sys

import pytest
from django.template import Context, Template
from django.utils.functional import lazystr
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import SafeString, mark_safe
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy

from tracjo.core.exceptions import TracError
from tracjo.utils import html
from tracjo.utils.html import (
    Deuglifier,
    Element,
    Fragment,
    Markup,
    TracHTMLSanitizer,
    escape,
    find_element,
    html_attribute,
    is_safe_origin,
    plaintext,
    stripentities,
    striptags,
    tag,
    to_fragment,
    unescape,
    xml,
)
from tracjo.utils.translation import tgettext


def test_doctests():
    failures, tests = doctest.testmod(html)
    assert tests > 0
    assert failures == 0


# -- escape


def test_escape_element():
    expected = Markup('<b class="em&#34;ph&#34;">"1 &lt; 2"</b>')
    assert escape(tag.b('"1 < 2"', class_='em"ph"')) == expected
    assert escape(tag.b('"1 < 2"', class_='em"ph"'), quotes=False) == expected


def test_escape_fragment():
    expected = Markup('<b class="em&#34;ph&#34;">"1 &lt; 2"</b>')
    assert escape(tag(tag.b('"1 < 2"', class_='em"ph"'))) == expected
    assert escape(tag(tag.b('"1 < 2"', class_='em"ph"')), quotes=False) == expected


def test_escape_laxyproxy_string():
    lazyproxy = format_lazy(gettext_lazy("Back to {parent}"), parent="a&b<c>d\"e'f")
    assert escape(lazyproxy) == "Back to a&amp;b&lt;c&gt;d&#34;e'f"
    assert escape(lazyproxy, quotes=False) == "Back to a&amp;b&lt;c&gt;d\"e'f"


def test_escape_laxyproxy_fragment():
    # Tracjo's tgettext returns the fragment at once, Trac's a lazy proxy
    lazyproxy = tgettext(
        "Back to %(parent)s", parent=tag.a("a&b<c>d\"e'f", href="/a&b<c>d\"e'f")
    )
    assert escape(lazyproxy) == Markup(
        'Back to <a href="/a&amp;b&lt;c&gt;d&#34;e\'f">a&amp;b&lt;c&gt;d"e\'f</a>'
    )
    assert escape(lazyproxy, quotes=False) == Markup(
        'Back to <a href="/a&amp;b&lt;c&gt;d&#34;e\'f">a&amp;b&lt;c&gt;d"e\'f</a>'
    )


def test_escape_returns_safe_strings():
    for value in ("<b>", 42, None, tag.b("x"), Markup("<b>"), lazystr("<b>")):
        assert type(escape(value)) is SafeString
        assert type(escape(value, quotes=False)) is SafeString


def test_escape_none_is_empty():
    assert escape(None) == ""
    assert escape(None, quotes=False) == ""
    assert escape(0) == "0"
    assert escape("") == ""


def test_escape_passes_markup_through():
    markup = Markup('<b title="x">&amp;</b>')
    assert escape(markup) is markup
    assert escape(mark_safe("<i>")) == "<i>"

    class Widget:
        def __html__(self):
            return "<input>"

    assert escape(Widget()) == "<input>"
    assert escape(Widget(), quotes=False) == "<input>"


def test_escape_quotes():
    assert (
        escape("<a href=\"x\">'&'</a>") == "&lt;a href=&#34;x&#34;&gt;'&amp;'&lt;/a&gt;"
    )
    assert (
        escape("<a href=\"x\">'&'</a>", quotes=False)
        == "&lt;a href=\"x\"&gt;'&amp;'&lt;/a&gt;"
    )


# -- unescape, stripentities, striptags


def test_unescape():
    assert (
        unescape(Markup("1 &lt; 2 &amp;&#34;&#39;&hellip;&nbsp;"))
        == "1 < 2 &\"'\u2026\xa0"
    )
    # only markup is unescaped
    assert unescape("1 &lt; 2") == "1 &lt; 2"
    assert unescape(None) == ""
    assert unescape("") == ""
    element = tag.b("x")
    assert unescape(element) is element


def test_unescape_result_is_not_markup():
    assert type(unescape(Markup("&lt;b&gt;"))) is str
    assert type(unescape(Markup("<b>"))) is str


def test_stripentities():
    assert stripentities("&amp; &foo; &#65; &#x41 &nbsp") == "& foo A A &nbsp"
    assert stripentities("&apos;&quot;") == "'\""
    assert stripentities("&foo;&lt;", keepxmlentities=True) == "&amp;foo;&lt;"
    assert type(stripentities(Markup("&lt;b&gt;"))) is str
    assert type(stripentities(Markup("<b>"))) is str


@pytest.mark.parametrize(
    "entity",
    ["&#1114112;", "&#x110000;", "&#99999999999999999999;", "&#xD800;", "&#57343;"],
)
def test_stripentities_invalid_code_point(entity):
    assert stripentities(entity) == "\ufffd"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a <b>x</b>  <!-- c -->\n y &amp; ", "a x y &"),
        ("a<!-- x", "a<!-- x"),
        ("a < b > c", "a c"),
        ('<a\nhref="x">y</a> <!-- <b> --> z -->', "y z -->"),
        ("x<!-- a --> y <!-- <b> -->", "x y"),
        ("&lt;b&gt; &amp;amp; &#65;", "<b> &amp; A"),
        ("no tags", "no tags"),
        ("", ""),
    ],
)
def test_striptags(text, expected):
    assert striptags(text) == expected
    assert striptags(Markup(text)) == expected
    assert type(striptags(Markup(text))) is str


def test_striptags_fragment():
    assert striptags(tag.b("x  y", tag.i("&"))) == "x y&"


# -- html_attribute


def test_html_attribute_special_None():
    assert html_attribute("async", True) == "async"
    assert html_attribute("async", False) is None
    assert html_attribute("async", None) is None


def test_html_attribute_special_no_yes():
    assert html_attribute("translate", True) == "yes"
    assert html_attribute("translate", False) == "no"
    assert html_attribute("translate", None) == "no"


def test_html_attribute_special_off_on():
    assert html_attribute("autocomplete", True) == "on"
    assert html_attribute("autocomplete", False) == "off"
    assert html_attribute("autocomplete", None) == "off"


def test_html_attribute_special_false_true():
    assert html_attribute("spellcheck", True) == "true"
    assert html_attribute("spellcheck", False) == "false"
    assert html_attribute("spellcheck", None) == "false"


def test_html_attribute_normal():
    assert (
        html_attribute("src", "https://trac.edgewall.org")
        == "https://trac.edgewall.org"
    )
    assert html_attribute("src", None) is None


def test_html_attribute_class_and_style():
    assert html_attribute("class", {"a": 1, "b": 0, "c": True}) == "a c"
    assert html_attribute("class", ["a", None, "b"]) == "a b"
    assert html_attribute("class", "a b") == "a b"
    assert html_attribute("class", []) is None
    assert html_attribute("class", {"a": False}) is None
    assert html_attribute("style", {"color": "red", "top": None}) == "color: red"
    assert html_attribute("style", ["a: b", None, {"c": "d"}]) == "a: b; c: d"
    assert html_attribute("style", "") is None
    assert html_attribute("style", {}) is None


def test_html_attribute_false_is_omitted():
    assert html_attribute("title", False) is None
    assert html_attribute("class", False) is None
    assert html_attribute("style", False) is None
    assert html_attribute("value", 0) == "0"
    assert html_attribute("value", "") == ""


def test_html_attribute_is_escaped():
    assert html_attribute("title", '<&">') == "&lt;&amp;&#34;&gt;"
    assert html_attribute("title", 0) == "0"
    assert html_attribute("title", True) == "True"
    assert type(html_attribute("title", "x")) is SafeString


# -- Fragment


def test_zeros():
    assert Markup(tag(0, tag.b(0), " and ", tag.b(0.0))) == "0<b>0</b> and <b>0</b>"


def test_fragment_unicode():
    assert str(tag(tag.b("M"), "ess\xe4ge")) == "<b>M</b>ess\xe4ge"


def test_fragment_call():
    t = tag()
    assert str(t(tag.b("M"))) == "<b>M</b>"
    t = tag()
    assert str(t(tag.b("M"), "ess\xe4ge")) == "<b>M</b>ess\xe4ge"


def test_fragment_false_values_are_ignored():
    assert str(tag(None, False, "", [], (), {})) == ""
    assert str(tag.b(False)) == "<b></b>"
    assert str(tag(True, 1, 2.5)) == "True12.5"


def test_fragment_iterables_are_flattened():
    t = tag.p("a", ["b", ("c", tag.i("d"))], (x for x in "ef"), 1)
    assert str(t) == "<p>abc<i>d</i>ef1</p>"
    assert len(t.children) == 7


def test_fragment_children_are_escaped_unless_markup():
    class Widget:
        def __html__(self):
            return "<input>"

        def __iter__(self):  # like a Django form, which yields its fields
            return iter(["<field>"])

    fragment = tag("1 < 2", Markup("<br />"), Widget(), b"<", tag.b('"&"'))
    assert str(fragment) == "1 &lt; 2<br /><input>b'&lt;'<b>\"&amp;\"</b>"


def test_fragment_lazy_string_child():
    fragment = tag.b(lazystr("1 < 2"), gettext_lazy("&"))
    assert len(fragment.children) == 2
    assert str(fragment) == "<b>1 &lt; 2&amp;</b>"
    assert fragment.as_text() == "1 < 2&"


def test_fragment_renders_as_safe_string():
    fragment = tag("1 < 2", tag.b("&"))
    for rendered in (str(fragment), fragment.__html__(), str(tag.b("&"))):
        assert type(rendered) is SafeString
    assert str(fragment) == fragment.__html__() == "1 &lt; 2<b>&amp;</b>"
    assert Markup(fragment) == "1 &lt; 2<b>&amp;</b>"
    # a rendered fragment is markup: it is not escaped a second time
    assert str(tag.p(str(tag.b("&")))) == "<p><b>&amp;</b></p>"


def test_fragment_in_django():
    fragment = tag.p("1 < 2", tag.b("&"), mark_safe("<i>x</i>"), class_='a"b')
    expected = '<p class="a&#34;b">1 &lt; 2<b>&amp;</b><i>x</i></p>'
    assert conditional_escape(fragment) == expected
    assert format_html("<div>{}{}</div>", fragment, "<x>") == (
        f"<div>{expected}&lt;x&gt;</div>"
    )
    template = Template("{{ fragment }}|{{ text }}")
    assert template.render(Context({"fragment": fragment, "text": "<x>"})) == (
        f"{expected}|&lt;x&gt;"
    )


def test_fragment_add():
    assert str(tag.b("x") + "<y>") == "<b>x</b>&lt;y&gt;"
    assert str("<y>" + tag.b("x")) == "&lt;y&gt;<b>x</b>"
    assert str(Markup("<y>") + tag.b("x")) == "<y><b>x</b>"
    assert type(Markup("<y>") + tag.b("x")) is Fragment


def test_fragment_as_text():
    fragment = tag.p("<a>", Markup("<b>"), tag.i("&", 1))
    assert fragment.as_text() == "<a><b>&1"
    assert type(tag(Markup("<b>")).as_text()) is str


# -- XMLElement, Element


def test_xml():
    assert Markup(
        xml(
            0,
            xml.a(0),
            " and ",
            xml.b(0.0),
            " and ",
            xml.c(None),
            " and ",
            xml.d("", class_=[b"a", b"", b"b"], more__=[b"a"]),
        )
    ) == (
        "0<a>0</a> and <b>0</b> and <c/> and "
        """<d class="[b'a', b'', b'b']" more_="[b'a']"/>"""
    )


def test_xml_attributes_are_not_special():
    assert str(xml.foo(bar=0, baz=False, qux=True, class_=None)) == (
        '<foo bar="0" baz="False" qux="True"/>'
    )


def test_element_tag():
    assert Markup(
        tag(
            0,
            tag.a(0, href=""),
            b" and ",
            tag.b(0.0),
            " and ",
            tag.c(None),
            " and ",
            tag.d("", class_=["a", "", "b"], more__=[b"a"]),
        )
    ) == (
        """0<a>0</a>b' and '<b>0</b> and <c></c>"""
        """ and <d class="a b" more_="[b'a']"></d>"""
    )


def test_element_unicode():
    assert str(tag.b("M", tag.em("ess\xe4ge"))) == "<b>M<em>ess\xe4ge</em></b>"


def test_element_attributes():
    assert str(tag.a("x", href=None, class_=[], style={}, title="")) == "<a>x</a>"
    assert str(tag.input(type="checkbox", checked=True, disabled=False, value=0)) == (
        '<input checked="checked" type="checkbox" value="0" />'
    )
    assert str(tag.a("x", href=Markup("a&amp;b"), title="a&b\"'")) == (
        '<a href="a&amp;b" title="a&amp;b&#34;\'">x</a>'
    )
    assert str(
        tag.div(class_={"a": True, "b": False}, style={"color": "red", "x": None})
    ) == ('<div class="a" style="color: red"></div>')
    assert str(tag.div(data_foo="x", for_="y", id=0)) == (
        '<div data_foo="x" for="y" id="0"></div>'
    )
    assert str(tag.a("x", **{"data-x": "1", "class": "c"})) == (
        '<a class="c" data-x="1">x</a>'
    )
    assert str(tag.div(title=False, lang=True, id=None)) == '<div lang="True"></div>'


def test_element_call_updates_attributes_and_children():
    element = tag.a(href="x")
    assert element(class_="y", href=None)("z", title="t") is element
    assert str(element) == '<a class="y" href="x" title="t">z</a>'
    # elements don't share their attributes
    first, second = tag.a, tag.a
    first(id="1")
    assert second.attrib == {}


def test_element_attribute_values_never_end_the_attribute():
    assert str(tag.a(title=Markup('say "hi" &amp; <b>'))) == (
        '<a title="say &#34;hi&#34; &amp; <b>"></a>'
    )
    assert str(tag.a(title=tag.b("x", class_="c"))) == (
        '<a title="<b class=&#34;c&#34;>x</b>"></a>'
    )


def test_void_elements():
    assert str(tag.br) == "<br />"
    assert str(tag.img(src="x")) == '<img src="x" />'
    assert str(tag.script()) == "<script></script>"
    assert str(tag.div) == "<div></div>"
    assert str(xml.br) == "<br/>"
    assert str(xml.a("x")) == "<a>x</a>"


def test_factory_has_no_special_attributes():
    assert not hasattr(tag, "__html__")
    assert not hasattr(xml, "__wrapped__")
    assert str(tag.html) == "<html></html>"
    assert html.html is tag


# -- TracHTMLSanitizer

safe_schemes = ("http", "data")
safe_origins = ("data:", "http://example.net", "https://example.org/")


def sanitize(html):
    sanitizer = TracHTMLSanitizer(safe_schemes=safe_schemes, safe_origins=safe_origins)
    return str(sanitizer.sanitize(html))


def fullwidth(text):
    """Return the fullwidth form of ASCII letters."""
    return "".join(chr(ord(c) + 0xFEE0) for c in text)


def test_input_type_password():
    html = '<input type="password" />'
    assert sanitize(html) == ""


def test_empty_attribute():
    html = '<option value="1236" selected>Family B</option>'
    assert sanitize(html) == (
        '<option selected="selected" value="1236">Family B</option>'
    )


def test_expression():
    html = '<div style="top:expression(alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_capital_expression():
    html = '<div style="top:EXPRESSION(alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_expression_with_comments():
    html = r'<div style="top:exp/**/ression(alert())">XSS</div>'
    assert sanitize(html) == '<div style="top:exp ression(alert())">XSS</div>'
    html = r'<div style="top:exp//**/**/ression(alert())">XSS</div>'
    assert sanitize(html) == '<div style="top:exp/ **/ression(alert())">XSS</div>'
    html = r'<div style="top:ex/*p*/ression(alert())">XSS</div>'
    assert sanitize(html) == '<div style="top:ex ression(alert())">XSS</div>'


def test_url_with_javascript():
    html = '<div style="background-image:url(javascript:alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_capital_url_with_javascript():
    html = '<div style="background-image:URL(javascript:alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_unicode_escapes():
    html = r'<div style="top:exp\72 ess\000069 on(alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    # escaped backslash
    html = r'<div style="top:exp\5c ression(alert())">XSS</div>'
    assert sanitize(html) == r'<div style="top:exp\\ression(alert())">XSS</div>'
    html = r'<div style="top:exp\5c 72 ession(alert())">XSS</div>'
    assert sanitize(html) == r'<div style="top:exp\\72 ession(alert())">XSS</div>'
    # escaped control characters
    html = r'<div style="top:exp\000000res\1f sion(alert())">XSS</div>'
    assert sanitize(html) == '<div style="top:exp res sion(alert())">XSS</div>'


def test_backslash_without_hex():
    html = r'<div style="top:e\xp\ression(alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = r'<div style="top:e\\xp\\ression(alert())">XSS</div>'
    assert sanitize(html) == r'<div style="top:e\\xp\\ression(alert())">XSS</div>'


def test_unsafe_props():
    html = '<div style="POSITION:RELATIVE">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = '<div style="position:STATIC">safe</div>'
    assert sanitize(html) == '<div style="position:STATIC">safe</div>'
    html = '<div style="behavior:url(test.htc)">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = '<div style="-ms-behavior:url(test.htc) url(#obj)">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = (
        """<div style="-o-link:'javascript:alert(1)';"""
        """-o-link-source:current">XSS</div>"""
    )
    assert sanitize(html) == "<div>XSS</div>"
    html = """<div style="-moz-binding:url(xss.xbl)">XSS</div>"""
    assert sanitize(html) == "<div>XSS</div>"


def test_nagative_margin():
    html = '<div style="margin-top:-9999px">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = '<div style="margin:0 -9999px">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_css_hack():
    html = '<div style="*position:static">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"
    html = '<div style="_margin:-10px">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_property_name():
    html = (
        '<div style="display:none;border-left-color:red;'
        'user_defined:1;-moz-user-selct:-moz-all">prop</div>'
    )
    assert sanitize(html) == (
        '<div style="display:none; border-left-color:red">prop</div>'
    )


def test_unicode_expression():
    # Fullwidth small letters
    html = f'<div style="top:{fullwidth("expression")}(alert())">XSS</div>'
    assert "\uff45\uff58\uff50\uff52\uff45\uff53\uff53\uff49\uff4f\uff4e" in html
    assert sanitize(html) == "<div>XSS</div>"
    # Fullwidth capital letters
    html = f'<div style="top:{fullwidth("EXPRESSION")}(alert())">XSS</div>'
    assert "\uff25\uff38\uff30\uff32\uff25\uff33\uff33\uff29\uff2f\uff2e" in html
    assert sanitize(html) == "<div>XSS</div>"
    # IPA extensions
    html = '<div style="top:exp\u0280ess\u026ao\u0274(alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


def test_unicode_url():
    # IPA extensions
    html = '<div style="background-image:u\u0280\u029f(javascript:alert())">XSS</div>'
    assert sanitize(html) == "<div>XSS</div>"


@pytest.mark.parametrize(
    ("expected", "content"),
    [
        ('<img src="data:image/png,...."/>', '<img src="data:image/png,...."/>'),
        (
            '<img crossorigin="anonymous" src="http://example.org/login"/>',
            '<img src="http://example.org/login"/>',
        ),
        (
            '<img crossorigin="anonymous" src="http://example.org/login"/>',
            '<img crossorigin="use-credentials" src="http://example.org/login"/>',
        ),
        (
            '<img src="http://example.net/bar.png"/>',
            '<img src="http://example.net/bar.png"/>',
        ),
        (
            '<img crossorigin="anonymous" src="http://example.net:443/qux.png"/>',
            '<img src="http://example.net:443/qux.png"/>',
        ),
        ('<img src="/path/foo.png"/>', '<img src="/path/foo.png"/>'),
        ('<img src="../../bar.png"/>', '<img src="../../bar.png"/>'),
        ('<img src="qux.png"/>', '<img src="qux.png"/>'),
        (
            "<div>x</div>",
            '<div style="background:url(http://example.org/login)">x</div>',
        ),
        (
            '<div style="background:url(http://example.net/1.png)">x</div>',
            '<div style="background:url(http://example.net/1.png)">x</div>',
        ),
        (
            "<div>x</div>",
            '<div style="background:url(http://example.net:443/1.png)">x</div>',
        ),
        (
            '<div style="background:url(data:image/png,...)">x</div>',
            '<div style="background:url(data:image/png,...)">x</div>',
        ),
        (
            "<div>x</div>",
            '<div style="background:url(//example.net/foo.png)">x</div>',
        ),
        (
            '<div style="background:url(/path/to/foo.png)">safe</div>',
            '<div style="background:url(/path/to/foo.png)">safe</div>',
        ),
        (
            '<div style="background:url(../../bar.png)">safe</div>',
            '<div style="background:url(../../bar.png)">safe</div>',
        ),
        (
            '<div style="background:url(qux.png)">safe</div>',
            '<div style="background:url(qux.png)">safe</div>',
        ),
    ],
)
def test_cross_origin(expected, content):
    assert sanitize(content) == expected


@pytest.mark.parametrize(
    ("expected", "content"),
    [
        ("<p>&amp;hellip;</p>", "<p>&amp;hellip;</p>"),
        ("<p>&amp;</p>", "<p>&amp;</p>"),
        ("<p>&amp;</p>", "<p>&</p>"),
        ("<p>&amp;&lt;&gt;</p>", "<p>&<></p>"),
        ("<p>&amp;&amp;</p>", "<p>&amp;&amp;</p>"),
        ("<p>&amp;\u2026</p>", "<p>&amp;&hellip;</p>"),
        ("<p>&amp;unknown;</p>", "<p>&unknown;</p>"),
        (
            "<p>\U0010fffd\ufffd</p>",
            "<p>&#1114109;&#1114110;&#1114111;&#1114112;</p>",
        ),
        (
            "<p>\U0010fffd\ufffd</p>",
            "<p>&#x10fffd;&#x10fffe;&#x10ffff;&#x110000;</p>",
        ),
        (
            "<p>\U0010fffd\ufffd</p>",
            "<p>&#x10FFFD;&#x10FFFE;&#x10FFFF;&#x110000;</p>",
        ),
        ("<p>&amp;#abcd;</p>", "<p>&#abcd;</p>"),
        ("<p>\ufffd</p>", f"<p>&#{sys.maxsize + 1};</p>"),
    ],
)
def test_special_characters_data(expected, content):
    assert sanitize(content) == expected


@pytest.mark.parametrize(
    ("expected", "content"),
    [
        ('<img title="&amp;"/>', '<img title="&amp;"/>'),
        (
            """<img title="&amp;&lt;&gt;&#34;'"/>""",
            """<img title="&amp;&lt;&gt;&quot;&apos;"/>""",
        ),
        (
            """<img title="&amp;&lt;&gt;&#34;'"/>""",
            """<img title="&#38;&#60;&#62;&#34;&#39;"/>""",
        ),
        ("""<img title="&amp;&lt;&gt;'"/>""", """<img title="&<>'"/>"""),
        ('<img title="&amp;&amp;"/>', '<img title="&amp;&amp;"/>'),
        ('<img title="&amp;\u2026"/>', '<img title="&amp;&hellip;"/>'),
        ('<img title="&amp;hellip;"/>', '<img title="&amp;hellip;"/>'),
        ('<img title="&amp;unknown;"/>', '<img title="&unknown;"/>'),
        (
            '<img title="\U0010fffd\ufffd"/>',
            '<img title="&#1114109;&#1114110;&#1114111;&#1114112;"/>',
        ),
        (
            '<img title="\U0010fffd\ufffd"/>',
            '<img title="&#x10fffd;&#x10fffe;&#x10ffff;&#x110000;"/>',
        ),
        (
            '<img title="\U0010fffd\ufffd"/>',
            '<img title="&#x10FFFD;&#x10FFFE;&#x10FFFF;&#x110000;"/>',
        ),
        ('<img title="&amp;#abcd;"/>', '<img title="&#abcd;"/>'),
        ('<img title="\ufffd"/>', f'<img title="&#{sys.maxsize + 1};"/>'),
    ],
)
def test_special_characters_attribute(expected, content):
    assert sanitize(content) == expected


@pytest.mark.parametrize(
    ("expected", "content"),
    [
        ("<p>&amp;&lt;&gt;&#34;'</p>", "<p>&amp;&lt;&gt;&quot;&apos;</p>"),
        ("<p>&amp;&lt;&gt;&#34;'</p>", "<p>&#38;&#60;&#62;&#34;&#39;</p>"),
    ],
)
def test_special_characters_data_jinja2(expected, content):
    assert sanitize(content) == expected


@pytest.mark.parametrize(
    ("expected", "content"),
    [
        (
            "<a>x</a><b>y</b>",
            '<a href="javascript:alert(1)" onclick="x">x</a>'
            "<script>alert(1)</script><b>y</b>",
        ),
        ("<a>x</a>", '<a href="JaVa\tScRiPt:alert(1)">x</a>'),
        ("<a>x</a>", '<a href="&#106;avascript:alert(1)">x</a>'),
        (
            '<a href="http://x/#javascript:alert(1)">x</a>',
            '<a href="http://x/#javascript:alert(1)">x</a>',
        ),
        ("<b>x</b>", "<b onmouseover=alert(1)>x</b>"),
        ('<img src="x">', "<img src=x onerror=alert(1)>"),
        ("after", '<iframe src="x"></iframe>after'),
        ("after", "<svg onload=alert(1)>x</svg>after"),
        ("z", "<style>x</style><!-- c --><title>t</title>z"),
        ("<textarea>&lt;b&gt;x&lt;/b&gt;</textarea>", "<textarea><b>x</b></textarea>"),
        (
            "<form><button>go</button></form>",
            '<form action="data:x"><button>go</button></form>',
        ),
        # everything is dropped until the unsafe element is closed
        ("", "<script/>x<b>y</b>"),
        ("", "<input type=password><b>gone</b>"),
        ("<p>c", "<p><script>a</p>b</script>c"),
        # text is always escaped
        ("a &lt; b &amp; c &#34;d&#34;", 'a < b & c "d"'),
        ('<p title="a\'b&#34;c">x</p>', "<p title='a&apos;b\"c'>x</p>"),
    ],
)
def test_sanitize(expected, content):
    sanitizer = TracHTMLSanitizer()
    assert sanitizer.sanitize(content) == expected


def test_sanitize_returns_markup_and_takes_no_markup_for_granted():
    sanitizer = TracHTMLSanitizer()
    result = sanitizer.sanitize(Markup('<p onclick="x">a < b</p><script>x</script>'))
    assert type(result) is Markup
    assert result == "<p>a &lt; b</p>"


@pytest.mark.parametrize(
    ("name", "size", "digest"),
    [
        ("SAFE_TAGS", 71, "b053dce157e46ce1"),
        ("SAFE_ATTRS", 73, "53c532b9d121bf84"),
        ("SAFE_CSS", 101, "35bc12bc87df3955"),
        ("SAFE_SCHEMES", 6, "7c813fc878149c04"),
        ("URI_ATTRS", 6, "9a304835acb0e7d7"),
        ("SAFE_CROSS_ORIGINS", 1, "ff72caa36dca2baa"),
    ],
)
def test_sanitizer_safe_lists(name, size, digest):
    """The lists of what the sanitizer lets through are those of Trac 1.6:
    the digests were computed from ``trac.util.html``."""
    values = getattr(TracHTMLSanitizer, name)
    assert len(values) == size
    text = " ".join(sorted(map(str, values)))
    assert hashlib.sha256(text.encode()).hexdigest()[:16] == digest


def test_sanitizer_defaults():
    sanitizer = TracHTMLSanitizer()
    assert sanitizer.safe_tags is TracHTMLSanitizer.SAFE_TAGS
    assert sanitizer.safe_attrs is TracHTMLSanitizer.SAFE_ATTRS
    assert sanitizer.safe_css is TracHTMLSanitizer.SAFE_CSS
    assert sanitizer.safe_schemes == {"file", "ftp", "http", "https", "mailto", None}
    assert sanitizer.uri_attrs is TracHTMLSanitizer.URI_ATTRS
    assert sanitizer.safe_origins == {"data:"}
    for name in ("script", "style", "iframe", "object", "embed", "svg", "link", "meta"):
        assert name not in sanitizer.safe_tags
    assert not any(name.startswith("on") for name in sanitizer.safe_attrs)


def test_sanitizer_can_be_customized():
    sanitizer = TracHTMLSanitizer(
        safe_schemes=["http"], safe_css=["color"], safe_tags=["p"], safe_attrs=["style"]
    )
    assert sanitizer.sanitize(
        '<p style="color: red; top: 0" class="x">a</p><b>c</b>'
    ) == ('<p style="color: red">a</p>')
    assert not sanitizer.is_safe_uri("https://example.org/")


# -- Deuglifier


def test_deuglifier():
    class Sample(Deuglifier):
        @classmethod
        def rules(cls):
            return [
                r'(?P<comment><font color="red">)',
                r"(?P<font><font.*?>)",
                r"(?P<endfont></font>)",
            ]

    assert Sample().format('<font color="red">a</font><font size="1">b</font>') == (
        '<span class="code-comment">a</span><span>b</span>'
    )


# -- find_element


def test_find_element_with_tag():
    frag = tag(
        tag.p(
            "Paragraph with a ",
            tag.a("link", href="http://www.edgewall.org"),
            " and some ",
            tag.strong("strong text"),
        )
    )
    assert find_element(frag, tag="p") is not None
    result = find_element(frag, tag="a")
    assert result is not None
    assert str(result) == '<a href="http://www.edgewall.org">link</a>'
    result = find_element(frag, tag="strong")
    assert result is not None
    assert str(result) == "<strong>strong text</strong>"
    assert find_element(frag, tag="input") is None
    assert find_element(frag, tag="textarea") is None


def test_find_laxyproxy_element_with_tag():
    lazyproxy = tgettext(
        "Text with a %(a)s and some %(b)s",
        a=tag.a("link", href="http://www.edgewall.org"),
        b=tag.strong("strong text"),
    )
    assert find_element(lazyproxy, tag="a") is not None
    assert (
        str(find_element(lazyproxy, tag="a"))
        == '<a href="http://www.edgewall.org">link</a>'
    )
    result = find_element(lazyproxy, tag="strong")
    assert result is not None
    assert str(result) == "<strong>strong text</strong>"
    assert find_element(lazyproxy, tag="input") is None
    assert find_element(lazyproxy, tag="textarea") is None


def test_find_element_with_attribute_or_class():
    frag = tag.div(tag.p(class_="a b"), tag.span(id="x"))
    assert find_element(frag, cls="b").tag == "p"
    assert find_element(frag, cls="c") is None
    assert find_element(frag, "id").tag == "span"
    assert find_element(xml.p(id="x"), "id") is None
    assert find_element("text", "id") is None


# -- is_safe_origin


def test_is_safe_origin_schemes():
    uris = ["data:", "https:"]
    assert is_safe_origin(uris, "data:text/plain,blah")
    assert not is_safe_origin(uris, "http://127.0.0.1/")
    assert is_safe_origin(uris, "https://127.0.0.1/")
    assert not is_safe_origin(uris, "blob:")
    assert is_safe_origin(uris, "/path/to")
    assert is_safe_origin(uris, "file.txt")


def test_is_safe_origin_wild_card():
    uris = ["*"]
    assert is_safe_origin(uris, "data:text/plain,blah")
    assert is_safe_origin(uris, "http://127.0.0.1/")
    assert is_safe_origin(uris, "https://127.0.0.1/")
    assert is_safe_origin(uris, "blob:")
    assert is_safe_origin(uris, "/path/to")
    assert is_safe_origin(uris, "file.txt")


def test_is_safe_origin_hostname():
    uris = ["https://example.org/", "http://example.net"]
    assert not is_safe_origin(uris, "data:text/plain,blah")
    assert is_safe_origin(uris, "https://example.org")
    assert is_safe_origin(uris, "https://example.org/")
    assert is_safe_origin(uris, "https://example.org/path/")
    assert is_safe_origin(uris, "http://example.net")
    assert is_safe_origin(uris, "http://example.net/")
    assert is_safe_origin(uris, "http://example.net/path")
    assert not is_safe_origin(uris, "https://example.com")
    assert not is_safe_origin(uris, "blob:")
    assert is_safe_origin(uris, "/path/to")
    assert is_safe_origin(uris, "file.txt")


def test_is_safe_origin_path():
    uris = ["https://example.org/path/to", "http://example.net/path/to/"]
    assert not is_safe_origin(uris, "https://example.org")
    assert not is_safe_origin(uris, "https://example.org/")
    assert not is_safe_origin(uris, "https://example.org/path")
    assert not is_safe_origin(uris, "https://example.org/path/")
    assert is_safe_origin(uris, "https://example.org/path/to")
    assert is_safe_origin(uris, "https://example.org/path/to/")
    assert is_safe_origin(uris, "https://example.org/path/to/image.png")
    assert not is_safe_origin(uris, "http://example.net")
    assert not is_safe_origin(uris, "http://example.net/")
    assert not is_safe_origin(uris, "http://example.net/path")
    assert not is_safe_origin(uris, "http://example.net/path/")
    assert not is_safe_origin(uris, "http://example.net/path/to")
    assert is_safe_origin(uris, "http://example.net/path/to/")
    assert is_safe_origin(uris, "http://example.net/path/to/image.png")
    assert not is_safe_origin(uris, "blob:")
    assert is_safe_origin(uris, "/path/to")
    assert is_safe_origin(uris, "file.txt")


def test_is_safe_origin_protocol_relative_uri(rf):
    uris = ["https://example.org/"]
    assert not is_safe_origin(uris, "//example.org/x.png")
    assert is_safe_origin(uris, "//example.org/x.png", rf.get("/", secure=True))
    assert not is_safe_origin(uris, "//example.org/x.png", rf.get("/"))


# -- plaintext


def test_plaintext_string():
    assert plaintext("Back to &amp;&lt;&gt;&#34;&#39;") == "Back to &<>\"'"


def test_plaintext_fragment():
    fragment = tag("Back to ", tag.span("&amp;&lt;&gt;&#34;&#39;"))
    assert plaintext(fragment) == "Back to &amp;&lt;&gt;&#34;&#39;"


def test_plaintext_laxyproxy_string():
    lazyproxy = format_lazy(
        gettext_lazy("Back to {parent}"), parent="&amp;&lt;&gt;&#34;&#39;"
    )
    assert plaintext(lazyproxy) == "Back to &<>\"'"


def test_plaintext_laxyproxy_fragment():
    lazyproxy = tgettext(
        "Back to %(parent)s", parent=tag.span("&amp;&lt;&gt;&#34;&#39;")
    )
    assert plaintext(lazyproxy) == "Back to &amp;&lt;&gt;&#34;&#39;"


def test_plaintext_keeplinebreaks():
    assert plaintext(tag("a\nb")) == "a\nb"
    assert plaintext(tag("a\nb"), keeplinebreaks=False) == "a b"
    # as in Trac, the white space of a string is always normalized
    assert plaintext("a\n<b>b</b>") == "a b"


# -- to_fragment


def test_to_fragment_unicode():
    rv = to_fragment("blah")
    assert type(rv) is Fragment
    assert str(rv) == "blah"


def test_to_fragment_fragment():
    rv = to_fragment(tag("blah"))
    assert type(rv) is Fragment
    assert str(rv) == "blah"


def test_to_fragment_element():
    rv = to_fragment(tag.p("blah"))
    assert type(rv) is Element
    assert str(rv) == "<p>blah</p>"


def test_to_fragment_tracerror():
    rv = to_fragment(TracError("blah"))
    assert type(rv) is Fragment
    assert str(rv) == "blah"


def test_to_fragment_tracerror_with_fragment():
    message = tag("Powered by ", tag.a("Trac", href="https://trac.edgewall.org/"))
    rv = to_fragment(TracError(message))
    assert type(rv) is Fragment
    assert str(rv) == 'Powered by <a href="https://trac.edgewall.org/">Trac</a>'


def test_to_fragment_tracerror_with_element():
    message = tag.p("Powered by ", tag.a("Trac", href="https://trac.edgewall.org/"))
    rv = to_fragment(TracError(message))
    assert type(rv) is Element
    assert str(rv) == '<p>Powered by <a href="https://trac.edgewall.org/">Trac</a></p>'


def test_to_fragment_tracerror_with_tracerror_with_fragment():
    message = tag("Powered by ", tag.a("Trac", href="https://trac.edgewall.org/"))
    rv = to_fragment(TracError(TracError(message)))
    assert type(rv) is Fragment
    assert str(rv) == 'Powered by <a href="https://trac.edgewall.org/">Trac</a>'


def test_to_fragment_tracerror_with_tracerror_with_element():
    message = tag.p("Powered by ", tag.a("Trac", href="https://trac.edgewall.org/"))
    rv = to_fragment(TracError(TracError(message)))
    assert type(rv) is Element
    assert str(rv) == '<p>Powered by <a href="https://trac.edgewall.org/">Trac</a></p>'


def test_to_fragment_error():
    rv = to_fragment(ValueError("invalid literal for int(): blah"))
    assert type(rv) is Fragment
    assert str(rv) == "invalid literal for int(): blah"


def test_to_fragment_error_with_fragment():
    rv = to_fragment(ValueError(tag("invalid literal for int(): ", tag.b("blah"))))
    assert type(rv) is Fragment
    assert str(rv) == "invalid literal for int(): <b>blah</b>"


def test_to_fragment_error_with_error_with_fragment():
    v1 = ValueError(tag("invalid literal for int(): ", tag.b("blah")))
    rv = to_fragment(ValueError(v1))
    assert type(rv) is Fragment
    assert str(rv) == "invalid literal for int(): <b>blah</b>"


def test_to_fragment_gettext():
    rv = to_fragment(format_lazy(gettext_lazy("{size} bytes"), size=0))
    assert type(rv) is Fragment
    assert str(rv) == "0 bytes"


def test_to_fragment_tracerror_with_gettext():
    e = TracError(format_lazy(gettext_lazy("{size} <bytes>"), size=0))
    rv = to_fragment(e)
    assert type(rv) is Fragment
    assert str(rv) == "0 &lt;bytes&gt;"


def test_to_fragment_tgettext():
    rv = to_fragment(
        tgettext(
            "Back to %(parent)s",
            parent=tag.a("WikiStart", href="http://localhost/"),
        )
    )
    assert type(rv) is Fragment
    assert str(rv) == 'Back to <a href="http://localhost/">WikiStart</a>'


def test_to_fragment_tracerror_with_tgettext():
    e = TracError(
        tgettext(
            "Back to %(parent)s",
            parent=tag.a("WikiStart", href="http://localhost/"),
        )
    )
    rv = to_fragment(e)
    assert type(rv) is Fragment
    assert str(rv) == 'Back to <a href="http://localhost/">WikiStart</a>'


def _ioerror(filename):
    try:
        with open(filename):
            pass
    except OSError as e:
        return e
    pytest.fail("OSError not raised")


def test_to_fragment_ioerror():
    rv = to_fragment(_ioerror("./notfound"))
    assert type(rv) is Fragment
    assert str(rv) == "[Errno 2] No such file or directory: './notfound'"


def test_to_fragment_error_with_ioerror():
    e = _ioerror("./notfound")
    rv = to_fragment(ValueError(e))
    assert type(rv) is Fragment
    assert str(rv) == "[Errno 2] No such file or directory: './notfound'"


def test_to_fragment_escapes_text_and_keeps_markup():
    assert str(to_fragment("1 < 2")) == "1 &lt; 2"
    assert str(to_fragment(ValueError("1 < 2"))) == "1 &lt; 2"
    assert str(to_fragment(Markup("<b>x</b>"))) == "<b>x</b>"
    assert str(to_fragment(TracError(Markup("<b>x</b>")))) == "<b>x</b>"
    assert str(to_fragment(42)) == "42"
