import io

from tracjo.utils import as_bool, as_float, as_int, to_list
from tracjo.utils.text import (
    empty,
    print_table,
    text_width,
    to_unicode,
    unicode_quote,
    unicode_quote_plus,
    unicode_urlencode,
    wrap,
)


def test_as_bool():
    for value in ("yes", "TRUE", " enabled ", "on", "1", "2.5", True, 1, [0]):
        assert as_bool(value) is True
    for value in ("no", "false", "disabled", "off", "0", "0.0", False, 0, None, ""):
        assert as_bool(value) is False
    assert as_bool("maybe") is False
    assert as_bool("maybe", default=None) is None


def test_as_int_and_as_float():
    assert as_int("42") == 42
    assert as_int("x") is None
    assert as_int(None, 7) == 7
    assert as_int("42", min=50) == 50
    assert as_int("42", max=10) == 10
    assert as_float("1.5") == 1.5
    assert as_float("x", 0.5) == 0.5
    assert as_float("9", max=2) == 2.0


def test_to_list():
    assert to_list("a, b,, c ") == ["a", "b", "c"]
    assert to_list("a|b", "|") == ["a", "b"]
    assert to_list(None) == []


def test_to_unicode():
    assert to_unicode(b"\xc3\xa9") == "é"
    assert to_unicode(b"\xe9") == "é"
    assert to_unicode(42) == "42"
    assert to_unicode(ValueError("bad")) == "bad"
    assert to_unicode(ValueError()) == "ValueError"


def test_quoting():
    assert unicode_quote("a b/é") == "a%20b/%C3%A9"
    assert unicode_quote("a/b", safe="") == "a%2Fb"
    assert unicode_quote_plus("a b&é") == "a+b%26%C3%A9"
    assert unicode_urlencode({"b": 2, "a": "x y"}) == "a=x+y&b=2"
    assert unicode_urlencode([("b", 2), ("a", empty)]) == "b=2&a"


def test_text_width():
    assert text_width("abc") == 3
    assert text_width("漢字") == 4
    assert text_width("±") == 1
    assert text_width("±", ambiwidth=2) == 2


def test_print_table():
    out = io.StringIO()
    print_table(
        [("anonymous", "WIKI_VIEW"), ("joe", None)], ["User", "Action"], out=out
    )
    assert out.getvalue() == (
        "\n"
        "User       Action\n"
        "--------------------\n"
        "anonymous  WIKI_VIEW\n"
        "joe        \n"
        "\n"
    )


def test_print_table_without_headers_or_rows():
    out = io.StringIO()
    print_table([], out=out)
    assert out.getvalue() == ""
    print_table([], ["Name", "Owner"], out=out)
    assert out.getvalue() == "\nName  Owner\n-----------\n\n"


def test_print_table_with_multiline_and_wide_cells():
    out = io.StringIO()
    print_table([("a\nb", "漢字", "x")], out=out)
    assert out.getvalue() == "\na  漢字  x\nb        \n\n"


def test_wrap():
    text = "aaa bbb ccc ddd eee"
    assert wrap(text, cols=8, linesep="\n") == "aaa bbb\nccc ddd\neee"
    assert (
        wrap(text, cols=9, initial_indent=" ", subsequent_indent=" ", linesep="\n")
        == " aaa bbb\n ccc ddd\n eee"
    )
    assert wrap("one\n\ntwo", linesep="\n") == "one\n\ntwo"
    # CJK text can be broken anywhere
    assert wrap("漢字漢字漢字", cols=8, linesep="\n") == "漢字漢字\n漢字"
