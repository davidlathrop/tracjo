import datetime
import doctest
import json
from types import SimpleNamespace

import pytest
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy

from tracjo.core.exceptions import TracError
from tracjo.utils import presentation
from tracjo.utils.html import tag


def test_doctests():
    failures, tests = doctest.testmod(presentation)
    assert tests > 0
    assert failures == 0


# -- filters


def test_htmlattr():
    assert presentation.htmlattr(
        {
            "class": {"my": 1, "list": True, "empty": False},
            "missing": None,
            "checked": 1,
            "selected": False,
            "autocomplete": True,
            "id": f"list-{42}",
            "style": {"border-radius": "3px", "background": "#f7f7f7"},
        }
    ) == (
        ' autocomplete="on" checked="checked" class="list my"'
        ' id="list-42"'
        ' style="background: #f7f7f7; border-radius: 3px"'
    )


def test_htmlattr_is_markup_with_escaped_values():
    attrs = presentation.htmlattr({"title": 'a "quoted" <b> & c'})
    assert type(attrs) is SafeString
    assert attrs == ' title="a &#34;quoted&#34; &lt;b&gt; &amp; c"'
    assert presentation.htmlattr([("id", "x")], autospace=False) == 'id="x"'
    assert presentation.htmlattr({}) == ""
    assert presentation.htmlattr(None) == ""
    assert presentation.htmlattr({"class": [], "title": None, "id": False}) == ""
    assert presentation.htmlattr({"value": "", "size": 0}) == ' size="0" value=""'
    assert type(presentation.htmlattr(None)) is SafeString


@pytest.mark.parametrize("name", ["a b", "a=b", "a>b", "a/b", "a\tb"])
def test_htmlattr_refuses_invalid_names(name):
    with pytest.raises(ValueError, match="Invalid character in attribute name"):
        presentation.htmlattr({name: "x"})


def test_min_max_trim_flatten():
    assert presentation.max_filter([1, 3, 2]) == 3
    assert presentation.max_filter([], 0) == 0
    assert presentation.max_filter([]) is None
    assert presentation.min_filter([1, 3, 2]) == 1
    assert presentation.min_filter([], 0) == 0
    assert presentation.trim_filter("  a b\n") == "a b"
    assert presentation.trim_filter("--a-", "-") == "a"
    assert presentation.trim_filter(42) == "42"
    assert presentation.flatten([[1, 2], (3,), []]) == [1, 2, 3]
    assert presentation.flatten_filter is presentation.flatten


def test_groupattr():
    Field = SimpleNamespace
    fields = [
        Field(name="summary", options=SimpleNamespace(wide=False)),
        Field(name="description", options=SimpleNamespace(wide=True)),
        Field(name="owner", options=SimpleNamespace(wide=False)),
        Field(name="cc", options=SimpleNamespace(wide=False)),
    ]
    rows = presentation.groupattr(fields, 2, "options.wide", lambda wide: not wide)
    assert [tuple(f and f.name for f in row) for row in rows] == [
        ("summary", None),
        ("description",),
        ("owner", "cc"),
    ]
    rows = presentation.groupattr([{"x": 1}, {"x": 0}, {"x": 2}], 2, "x")
    assert list(rows) == [({"x": 1}, None), ({"x": 0},), ({"x": 2}, None)]


def test_captioned_button():
    req = SimpleNamespace(prefs={})
    assert presentation.captioned_button(req, "x", "Clear") == "x Clear"
    req.prefs["ui.use_symbols"] = "1"
    assert presentation.captioned_button(req, "x", "Clear") == "x"


def test_istext():
    assert presentation.istext("text")
    assert not presentation.istext(mark_safe("<b>markup</b>"))
    assert not presentation.istext(tag.b("markup"))
    assert not presentation.istext(b"bytes")
    assert not presentation.istext(None)


# -- to_json


def test_simple_types():
    assert presentation.to_json(42) == "42"
    assert presentation.to_json(123.456) == "123.456"
    assert presentation.to_json(True) == "true"
    assert presentation.to_json(False) == "false"
    assert presentation.to_json(None) == "null"
    assert presentation.to_json("String") == '"String"'
    assert presentation.to_json('a " quote') == r'"a \" quote"'
    assert presentation.to_json("a ' single quote") == '''"a ' single quote"'''
    assert presentation.to_json("<b>&</b>") == r'"\u003cb\u003e\u0026\u003c/b\u003e"'
    assert presentation.to_json(
        "\x0a\x0d\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}"
    ) == (r'"\n\r\u2028\u2029"')


def test_datetime():
    """A `datetime` is encoded as a microsecond timestamp; a naive one is
    taken as UTC."""
    assert (
        presentation.to_json(
            datetime.datetime(2019, 3, 6, 18, 10, 15, 12345, datetime.UTC)
        )
        == "1551895815012345"
    )
    assert (
        presentation.to_json(datetime.datetime(2019, 3, 6, 18, 10, 15, 12345))
        == "1551895815012345"
    )


def test_compound_types():
    assert presentation.to_json([1, 2, [True, False]]) == "[1,2,[true,false]]"
    assert presentation.to_json(
        {
            "one": 1,
            "two": 2,
            "other": [None, 0],
            "three": [3, "&<>'"],
            "\N{LINE SEPARATOR}\x0a": "\N{PARAGRAPH SEPARATOR}\x0d",
        }
    ) == (
        r'{"one":1,"other":[null,0],'
        r""""three":[3,"\u0026\u003c\u003e'"],"""
        r'"two":2,"\u2028\n":"\u2029\r"}'
    )


def test_to_json_is_safe_in_a_script_element():
    value = {
        "</script><script>alert(1)</script>": ["<!--", "-->", "]]>", "&amp;"],
        "text": "\u00e9\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}",
    }
    text = presentation.to_json(value)
    assert text.isascii()
    assert not set(text) & set("<>&")
    assert json.loads(text) == value


def test_to_json_markup_and_lazy_strings():
    assert presentation.to_json(mark_safe("<b>x</b>")) == (
        r'"\u003cb\u003ex\u003c/b\u003e"'
    )
    assert presentation.to_json({"label": gettext_lazy("a < b")}) == (
        r'{"label":"a \u003c b"}'
    )


def test_to_json_fragment():
    """As in Trac, a fragment becomes a string holding a quoted Javascript
    string."""
    assert presentation.to_json({"a": tag("x")}) == r'{"a":"\"x\""}'
    text = presentation.to_json(tag.b("x\"'"))
    assert text == r'''"\"\\u003cb\\u003ex\\\"\\'\\u003c/b\\u003e\""'''
    assert not set(text) & set("<>&")


def test_to_json_unknown_type():
    with pytest.raises(TypeError):
        presentation.to_json(object())


# -- Paginator


def test_paginate():
    """List of objects is paginated."""
    items = list(range(20))
    paginator = presentation.Paginator(items, 1)

    assert paginator.page == 1
    assert paginator.max_per_page == 10
    assert paginator.num_items == 20
    assert paginator.num_pages == 2
    assert paginator.span == (10, 20)


def test_page_out_of_range_raises_exception():
    """Out of range value for page raises a `TracError`."""
    items = list(range(20))

    with pytest.raises(TracError, match=r"Page 2 is out of range\."):
        presentation.Paginator(items, 2)


def test_paginator():
    paginator = presentation.Paginator(list(range(35)), 1, 10)
    assert list(paginator) == list(range(10, 20))
    assert len(paginator) == 10
    assert paginator
    assert paginator.has_more_pages
    assert paginator.has_next_page
    assert paginator.has_previous_page
    assert paginator.get_shown_pages() == [1, 2, 3, 4]
    assert paginator.get_shown_pages(2) == [1, 2]
    assert paginator.displayed_items() == "11 - 20 of 35"
    paginator[0] = "first"
    assert paginator.items[0] == "first"

    paginator = presentation.Paginator(list(range(31)), 3, 10)
    assert not paginator.has_next_page
    assert paginator.displayed_items() == "31 of 31"

    paginator = presentation.Paginator([])
    assert not paginator
    assert not paginator.has_more_pages
    assert paginator.get_shown_pages() == [1]


def test_paginator_with_known_number_of_items():
    paginator = presentation.Paginator(["a", "b"], 2, 2, num_items=7)
    assert paginator.items == ["a", "b"]
    assert paginator.num_pages == 4
    assert paginator.span == (4, 6)
    assert presentation.prepared_paginate([], 5, 0) == ([], 5, 1)
