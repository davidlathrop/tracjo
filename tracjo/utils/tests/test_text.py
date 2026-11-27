import io
import os
import re
import socket
import textwrap
from pathlib import Path

import pytest

from tracjo.utils import as_bool, as_float, as_int, to_list
from tracjo.utils.text import (
    CRLF,
    _get_default_ambiwidth,
    breakable_path,
    cleandoc,
    console_print,
    empty,
    exception_to_unicode,
    expandtabs,
    fix_eol,
    is_obfuscated,
    javascript_quote,
    levenshtein_distance,
    normalize_whitespace,
    obfuscate_email_address,
    path_to_unicode,
    pretty_size,
    print_table,
    printerr,
    printferr,
    printfout,
    printout,
    quote_query_string,
    shorten_line,
    stream_encoding,
    strip_line_ws,
    stripws,
    sub_vars,
    text_width,
    to_js_string,
    to_unicode,
    to_utf8,
    unicode_from_base64,
    unicode_passwd,
    unicode_quote,
    unicode_quote_plus,
    unicode_to_base64,
    unicode_unquote,
    unicode_urlencode,
    unquote_label,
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


# -- Tests ported from Trac


def test_to_unicode_explicit_charset():
    uc = to_unicode(b"\xc3\xa7", "utf-8")
    assert isinstance(uc, str)
    assert uc == "\xe7"


def test_to_unicode_explicit_charset_with_replace():
    uc = to_unicode(b"\xc3", "utf-8")
    assert isinstance(uc, str)
    assert uc == "\xc3"


def test_to_unicode_implicit_charset():
    uc = to_unicode(b"\xc3\xa7")
    assert isinstance(uc, str)
    assert uc == "\xe7"


def test_to_unicode_from_exception_using_unicode_args():
    u = "\ub144"
    try:
        raise ValueError(f"{u} is not a number.")
    except ValueError as e:
        assert to_unicode(e) == "\ub144 is not a number."


@pytest.mark.skipif(os.name != "nt", reason="For OSError on Windows")
def test_to_unicode_from_windows_error():
    try:
        os.stat(r"non\existent\file.txt")
    except OSError as e:
        uc = to_unicode(e)
        assert isinstance(uc, str), uc
        assert isinstance(e.strerror, str)
        assert r": 'non\existent\file.txt'" in uc


@pytest.mark.skipif(os.name != "nt", reason="For OSError on Windows")
def test_to_unicode_from_windows_error_with_unicode_path():
    try:
        os.stat(r"nön\existént\file.txt")
    except OSError as e:
        uc = to_unicode(e)
        assert isinstance(uc, str), uc
        assert isinstance(e.strerror, str)
        assert r": 'nön\existént\file.txt'" in uc


@pytest.mark.skipif(os.name != "nt", reason="For OSError on Windows")
def test_to_unicode_from_socket_error():
    for res in socket.getaddrinfo("127.0.0.1", 65536, 0, socket.SOCK_STREAM):
        af, socktype, proto, _canonname, sa = res
        with socket.socket(af, socktype, proto) as s:
            try:
                s.connect(sa)
            except OSError as e:
                uc = to_unicode(e)
                assert isinstance(uc, str), uc
                assert isinstance(e.strerror, str)


def test_expandtabs_empty():
    x = expandtabs("", ignoring="\0")
    assert x == ""


def test_expandtabs_ingoring():
    x = expandtabs("\0\t", ignoring="\0")
    assert x == "\0        "


def test_expandtabs_tabstops():
    assert expandtabs("       \t") == "        "
    assert expandtabs("\t\t") == "                "


def test_javascript_quote_quoting():
    assert javascript_quote('Quote " in text') == r"Quote \" in text"
    assert javascript_quote("\\\"\b\f\n\r\t'") == r"\\\"\b\f\n\r\t\'"
    assert javascript_quote("\x02\x1e") == r"\u0002\u001e"
    assert javascript_quote("&<>") == r"\u0026\u003c\u003e"
    assert javascript_quote("\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}") == (
        r"\u2028\u2029"
    )
    assert javascript_quote("") == ""
    assert javascript_quote(None) == ""


def test_to_js_string():
    assert to_js_string('Quote " in text') == r'"Quote \" in text"'
    assert to_js_string("\\\"\b\f\n\r\t'") == r'''"\\\"\b\f\n\r\t'"'''
    assert to_js_string("\x02\x1e") == r'"\u0002\u001e"'
    assert to_js_string("&<>") == r'"\u0026\u003c\u003e"'
    assert to_js_string("") == '""'
    assert to_js_string(None) == '""'
    assert to_js_string("\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}") == (
        r'"\u2028\u2029"'
    )


def test_unicode_quote():
    assert unicode_quote("the Ü thing") == "the%20%C3%9C%20thing"
    assert unicode_quote("%20Ü %20") == "%2520%C3%9C%20%2520"


def test_unicode_quote_plus():
    assert unicode_quote_plus("the Ü thing") == "the+%C3%9C+thing"
    assert unicode_quote_plus("%20Ü %20") == "%2520%C3%9C+%2520"


def test_unicode_unquote():
    u = "the Ü thing"
    up = "%20Ü %20"
    assert unicode_unquote(unicode_quote(u)) == u
    assert unicode_unquote(unicode_quote(up)) == up
    assert unicode_unquote(b"the%20%C3%9C%20thing") == u


def test_unicode_urlencode():
    assert unicode_urlencode({"Ü": "thing", "thing": "Ü", "Üthing": empty}) == (
        "thing=%C3%9C&%C3%9C=thing&%C3%9Cthing"
    )


def test_quote_query_string():
    text = "type=the Ü thing&component=comp\x7fonent"
    assert quote_query_string(text) == "type=the+%C3%9C+thing&component=comp%7Fonent"


def test_to_utf8_unicode():
    assert to_utf8("à") == "à".encode()
    assert to_utf8("ç") == "ç".encode()


def test_to_utf8_boolean():
    assert to_utf8(True) == b"True"
    assert to_utf8(False) == b"False"


def test_to_utf8_int():
    assert to_utf8(-1) == b"-1"
    assert to_utf8(0) == b"0"
    assert to_utf8(1) == b"1"


def test_to_utf8_utf8():
    assert to_utf8("à".encode()) == "à".encode()
    assert to_utf8("ç".encode("latin1")) == "ç".encode()


def test_to_utf8_exception_with_unicode_message():
    assert to_utf8(Exception("thė mèssägē")) == "thė mèssägē".encode()


def test_normalize_whitespace_default():
    assert (
        normalize_whitespace(
            "Th\N{ZERO WIDTH SPACE}is\N{NO-BREAK SPACE}is "
            "te\N{ZERO WIDTH SPACE}xt\N{NO-BREAK SPACE}"
        )
        == "This is text "
    )
    assert (
        normalize_whitespace("Some\tother\ntext\r", to_space="\t\n", remove="\r")
        == "Some other text"
    )


def test_text_width_single():
    def tw1(text):
        return text_width(text, ambiwidth=1)

    assert tw1("Alphabet") == 8
    assert tw1("east asian width") == 16
    assert tw1("ひらがなカタカナ") == 16
    assert tw1("色は匂えど…酔ひもせず") == 21


def test_text_width_double():
    def tw2(text):
        return text_width(text, ambiwidth=2)

    assert tw2("Alphabet") == 8
    assert tw2("east asian width") == 16
    assert tw2("ひらがなカタカナ") == 16
    assert tw2("色は匂えど…酔ひもせず") == 22


def _validate_print_table(expected, data, **kwargs):
    out = io.StringIO()
    kwargs["out"] = out
    print_table(data, **kwargs)
    assert strip_line_ws(out.getvalue(), leading=False) == expected


def test_print_table_single_bytes():
    data = (
        ("Trac 0.12", "2010-06-13", "Babel"),
        ("Trac 0.11", "2008-06-22", "Genshi"),
        ("Trac 0.10", "2006-09-28", "Zengia"),
        ("Trac 0.9", "2005-10-31", "Vodun"),
        ("Trac 0.8", "2004-11-15", "Qualia"),
        ("Trac 0.7", "2004-05-18", "Fulci"),
        ("Trac 0.6", "2004-03-23", "Solanum"),
        ("Trac 0.5", "2004-02-23", "Incognito"),
    )
    headers = ("Version", "Date", "Name")
    expected = textwrap.dedent("""\

        Version     Date         Name
        ----------------------------------
        Trac 0.12 | 2010-06-13 | Babel
        Trac 0.11 | 2008-06-22 | Genshi
        Trac 0.10 | 2006-09-28 | Zengia
        Trac 0.9  | 2005-10-31 | Vodun
        Trac 0.8  | 2004-11-15 | Qualia
        Trac 0.7  | 2004-05-18 | Fulci
        Trac 0.6  | 2004-03-23 | Solanum
        Trac 0.5  | 2004-02-23 | Incognito

        """)
    _validate_print_table(expected, data, headers=headers, sep=" | ", ambiwidth=1)


def test_print_table_various_types():
    data = (
        ("NoneType", "None", None),
        ("bool", "True", True),
        ("bool", "False", False),
        ("int", "0", 0),
        ("float", "0.0", 0.0),
    )
    expected = textwrap.dedent("""\

        NoneType | None  |
        bool     | True  | True
        bool     | False | False
        int      | 0     | 0
        float    | 0.0   | 0.0

        """)
    _validate_print_table(expected, data, sep=" | ", ambiwidth=1)


def test_print_table_ambiwidth_1():
    data = (
        ("foo@localhost", "foo@localhost"),
        ("bar@….com", "bar@example.com"),
    )
    headers = ("Obfuscated", "Email")
    expected = textwrap.dedent("""\

        Obfuscated      Email
        -------------------------------
        foo@localhost | foo@localhost
        bar@….com     | bar@example.com

        """)
    _validate_print_table(expected, data, headers=headers, sep=" | ", ambiwidth=1)


def test_print_table_ambiwidth_2():
    data = (
        ("foo@localhost", "foo@localhost"),
        ("bar@….com", "bar@example.com"),
    )
    headers = ("Obfuscated", "Email")
    expected = textwrap.dedent("""\

        Obfuscated      Email
        -------------------------------
        foo@localhost | foo@localhost
        bar@….com    | bar@example.com

        """)
    _validate_print_table(expected, data, headers=headers, sep=" | ", ambiwidth=2)


def test_print_table_multilines_in_cell():
    data = (
        (41, "Trac", "Trac-Hacks"),
        (42, "blah", "foo\r\nbar\r\n"),
        (43, "alfa\r\nbravo\r\n", "zero\r\none\r\ntwo"),
    )
    headers = ("Id", "Column 1", "Column 2")
    expected = textwrap.dedent("""\

        Id   Column 1   Column 2
        --------------------------
        41 | Trac     | Trac-Hacks
        42 | blah     | foo
           |          | bar
        43 | alfa     | zero
           | bravo    | one
           |          | two

        """)
    _validate_print_table(expected, data, headers=headers, sep=" | ")


def test_wrap_ambiwidth_single():
    text = (
        "Lorem ipsum dolor sit amet, consectetur adipisicing "
        "elit, sed do eiusmod tempor incididunt ut labore et "
        "dolore magna aliqua. Ut enim ad minim veniam, quis "
        "nostrud exercitation ullamco laboris nisi ut aliquip ex "
        "ea commodo consequat. Duis aute irure dolor in "
        "reprehenderit in voluptate velit esse cillum dolore eu "
        "fugiat nulla pariatur. Excepteur sint occaecat "
        "cupidatat non proident, sunt in culpa qui officia "
        "deserunt mollit anim id est laborum."
    )
    wrapped = textwrap.dedent("""\
        > Lorem ipsum dolor sit amet, consectetur adipisicing elit,
        | sed do eiusmod tempor incididunt ut labore et dolore
        | magna aliqua. Ut enim ad minim veniam, quis nostrud
        | exercitation ullamco laboris nisi ut aliquip ex ea
        | commodo consequat. Duis aute irure dolor in reprehenderit
        | in voluptate velit esse cillum dolore eu fugiat nulla
        | pariatur. Excepteur sint occaecat cupidatat non proident,
        | sunt in culpa qui officia deserunt mollit anim id est
        | laborum.""")
    assert wrap(text, 59, "> ", "| ", "\n") == wrapped


def test_wrap_ambiwidth_double():
    # the "O" of "COPYING" is the cyrillic letter, an ambiguous character
    copying = "C\N{CYRILLIC CAPITAL LETTER O}PYING"
    text = (
        "Trac は BSD ライセンスのもとで配布されて"
        "います。[1:]このライセンスの全文は、𠀋"
        f"配布ファイルに含まれている[3:{copying}]ファ"
        "イルと同じものが[2:オンライン]で参照でき"
        "ます。"
    )
    wrapped = "\n".join(
        [
            "> Trac は BSD ライセンスのもとで配布されています。[1:]この",
            "| ライセンスの全文は、𠀋配布ファイルに含まれている",
            f"| [3:{copying}]ファイルと同じものが[2:オンライン]で参照でき",
            "| ます。",
        ]
    )
    assert wrap(text, 59, "> ", "| ", "\n", ambiwidth=2) == wrapped


def test_fix_eol_mixed_eol():
    text = "\nLine 2\rLine 3\r\nLine 4\n\r"
    assert fix_eol(text, "\n") == "\nLine 2\nLine 3\nLine 4\n\n"
    assert fix_eol(text, "\r") == "\rLine 2\rLine 3\rLine 4\r\r"
    assert fix_eol(text, "\r\n") == "\r\nLine 2\r\nLine 3\r\nLine 4\r\n\r\n"
    assert fix_eol(b"a\r\nb\n", "\r") == b"a\rb\r"


def test_to_and_from_base64_unicode():
    text = "Trac は ØÆÅ"
    text_base64 = unicode_to_base64(text)
    assert text_base64 == "VHJhYyDjga8gw5jDhsOF"
    assert unicode_from_base64(text_base64) == text


def test_to_and_from_base64_whitespace():
    # test that removing whitespace does not affect conversion
    text = "a space: "
    text_base64 = unicode_to_base64(text)
    assert text_base64 == "YSBzcGFjZTog"
    assert unicode_from_base64(text_base64) == text
    text = "two newlines: \n\n"
    text_base64 = unicode_to_base64(text)
    assert text_base64 == "dHdvIG5ld2xpbmVzOiAKCg=="
    assert unicode_from_base64(text_base64) == text
    text = "a test string " * 10000
    text_base64_strip = unicode_to_base64(text)
    text_base64_no_strip = unicode_to_base64(text, strip_newlines=False)
    assert text_base64_strip != text_base64_no_strip
    assert unicode_from_base64(text_base64_strip) == text
    assert unicode_from_base64(text_base64_no_strip) == text


ZWSP = "\N{ZERO WIDTH SPACE}"
IDEOGRAPHIC_SPACE = "\N{IDEOGRAPHIC SPACE}"
PUNCTUATION_SPACE = "\N{PUNCTUATION SPACE}"


def test_stripws():
    assert (
        stripws(f" {ZWSP}\t{IDEOGRAPHIC_SPACE}stripws {ZWSP}\t{PUNCTUATION_SPACE}")
        == "stripws"
    )
    assert (
        stripws(
            f"{ZWSP}\t{PUNCTUATION_SPACE} stripws {IDEOGRAPHIC_SPACE}\t",
            trailing=False,
        )
        == f"stripws {IDEOGRAPHIC_SPACE}\t"
    )
    assert (
        stripws(
            f" \t{IDEOGRAPHIC_SPACE}stripws {ZWSP}\t{PUNCTUATION_SPACE}",
            leading=False,
        )
        == f" \t{IDEOGRAPHIC_SPACE}stripws"
    )
    assert (
        stripws(
            f" \t{IDEOGRAPHIC_SPACE}stripws {ZWSP}\t{PUNCTUATION_SPACE}",
            leading=False,
            trailing=False,
        )
        == f" \t{IDEOGRAPHIC_SPACE}stripws {ZWSP}\t{PUNCTUATION_SPACE}"
    )


def test_strip_line_ws():
    text = f" a {ZWSP}\r\n\tb\t\n{IDEOGRAPHIC_SPACE}c \rd"
    assert strip_line_ws(text) == "a\r\nb\nc\rd"
    assert strip_line_ws(text, leading=False) == (f" a\r\n\tb\n{IDEOGRAPHIC_SPACE}c\rd")
    assert strip_line_ws(text, trailing=False) == f"a {ZWSP}\r\nb\t\nc \rd"


def test_levenshtein_distance():
    assert levenshtein_distance("kitten", "sitting") == 5
    assert levenshtein_distance("wii", "wiki") == 1
    assert levenshtein_distance("comfig", "config") == 2
    assert levenshtein_distance("update", "upgrade") == 5
    assert levenshtein_distance("milestone", "milestone") == 0


def test_sub_vars():
    subtext = sub_vars(
        "$USER's tickets for '$COMPONENT', $MILESTONE",
        {"USER": "user1", "COMPONENT": "component1"},
    )
    assert subtext == "user1's tickets for 'component1', $MILESTONE"


def test_shorten_line_less_than_maxlen():
    text = "123456789"
    assert shorten_line(text, 10) == text


def test_shorten_line_equalto_maxlen():
    text = "1234567890"
    assert shorten_line(text, 10) == text


def test_shorten_line_greater_than_maxlen():
    text = "word word word word"
    assert shorten_line(text, 15) == "word word ..."
    text = "abcdefghij"
    assert shorten_line(text, 9) == "abcde ..."


def test_shorten_line_empty():
    assert shorten_line(None) is None
    assert shorten_line("") == ""


@pytest.fixture
def locale_envs(monkeypatch):
    """Set the locale environment variables to the given values only."""

    def setenvs(**envs):
        for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
            monkeypatch.delenv(name, raising=False)
        for name, value in envs.items():
            monkeypatch.setenv(name, value)

    setenvs()
    return setenvs


def test_default_ambiwidth_no_locale_envs(locale_envs):
    assert _get_default_ambiwidth() == 1


@pytest.mark.parametrize(
    ("expected", "value"),
    [
        (1, "C"),
        (1, "POSIX"),
        (1, "de_DE"),
        (2, "ko"),
        (2, "ko_KR"),
        (2, "ja"),
        (2, "ja_JP"),
        (2, "zh_CN"),
        (2, "zh_TW"),
        (1, "en_US:ja:zh_TW"),
        (2, "zh_CN:en:ko"),
        (1, "*****"),
    ],
)
def test_default_ambiwidth_language(locale_envs, expected, value):
    locale_envs(LANGUAGE=value)
    assert _get_default_ambiwidth() == expected


@pytest.mark.parametrize("name", ["LC_ALL", "LC_MESSAGES", "LANG"])
@pytest.mark.parametrize(
    ("expected", "value"),
    [
        (1, "C"),
        (1, "POSIX"),
        (1, "en_US.UTF8"),
        (1, "de_DE.UTF8"),
        (2, "ko_KR.UTF8"),
        (2, "ja_JP.UTF8"),
        (2, "zh_CN.UTF8"),
        (2, "zh_TW.UTF8"),
        (1, "*****"),
    ],
)
def test_default_ambiwidth_simple_locale_env(locale_envs, name, expected, value):
    locale_envs(**{name: value})
    assert _get_default_ambiwidth() == expected


def test_default_ambiwidth_combined_locale_envs(monkeypatch, locale_envs):
    locale_envs(
        LANGUAGE="en_US",
        LC_ALL="zh_TW.UTF8",
        LC_MESSAGES="de_DE.UTF8",
        LANG="ko_KR.UTF8",
    )
    assert _get_default_ambiwidth() == 1
    monkeypatch.delenv("LANGUAGE")
    assert _get_default_ambiwidth() == 2
    monkeypatch.delenv("LC_ALL")
    assert _get_default_ambiwidth() == 1
    monkeypatch.delenv("LC_MESSAGES")
    assert _get_default_ambiwidth() == 2
    monkeypatch.delenv("LANG")
    assert _get_default_ambiwidth() == 1


def test_exception_to_unicode_without_traceback():
    try:
        raise ValueError("test")
    except ValueError as e:
        assert exception_to_unicode(e) == "ValueError: test"


def test_exception_to_unicode_with_traceback():
    try:
        raise ValueError("test")
    except ValueError as e:
        result = exception_to_unicode(e, traceback=True)
        result = re.sub(
            r'\n  File "[^"]+", line [0-9]+, ',
            '\n  File "<file>", line <line>, ',
            result,
        )
        assert result == (
            "\n"
            "Traceback (most recent call last):\n"
            '  File "<file>", line <line>, in '
            "test_exception_to_unicode_with_traceback\n"
            '    raise ValueError("test")\n'
            "ValueError: test"
        )


# -- Other tests


def test_exception_to_unicode_without_message():
    assert exception_to_unicode(ValueError()) == "ValueError: "
    assert exception_to_unicode(KeyError("key")) == "KeyError: 'key'"


def test_path_to_unicode():
    assert path_to_unicode("/tmp/été") == "/tmp/été"
    assert path_to_unicode("/tmp/été".encode()) == "/tmp/été"
    assert path_to_unicode(b"/tmp/\xe9t\xe9") == "/tmp/été"
    assert path_to_unicode(Path("/tmp/x")) == "/tmp/x"


def test_stream_encoding():
    assert stream_encoding(io.TextIOWrapper(io.BytesIO(), encoding="latin1")) == (
        "latin1"
    )
    assert stream_encoding(io.BytesIO()) == "utf-8"

    class Console:
        encoding = "cp0"

    assert stream_encoding(Console()) == "utf-8"


def test_console_print():
    out = io.StringIO()
    console_print(out, "a", 1, b"\xc3\xa9", ValueError("bad"))
    console_print(out, "no newline", newline=False)
    assert out.getvalue() == "a 1 é bad\nno newline"


def test_printout_and_printerr(capsys):
    printout("a", "b")
    printerr("c", newline=False)
    printfout("%d of %d", 1, 2)
    printferr("100%")
    captured = capsys.readouterr()
    assert captured.out == "a b\n1 of 2\n"
    assert captured.err == "c100%\n"


def test_unicode_passwd():
    password = unicode_passwd("secret")
    assert password == "secret"
    assert repr(password) == "*******"
    assert repr({"password": password}) == "{'password': *******}"


def test_obfuscate_email_address():
    assert obfuscate_email_address("joe@example.org") == "joe@…"
    assert obfuscate_email_address("Joe <joe@example.org>") == "Joe <joe@…>"
    assert obfuscate_email_address("joe") == "joe"
    assert obfuscate_email_address("") == ""
    assert obfuscate_email_address(None) is None
    assert is_obfuscated("joe@…")
    assert is_obfuscated("Joe <joe@…>")
    assert not is_obfuscated("joe@example.org")


def test_breakable_path():
    assert breakable_path("/trunk/my dir/file.txt") == (
        f"/trunk/{ZWSP}my\N{NO-BREAK SPACE}dir/{ZWSP}file.txt"
    )
    assert breakable_path("C:\\dir") == f"C:\\{ZWSP}dir"
    assert breakable_path("") == ""
    assert breakable_path(None) is None


def test_unquote_label():
    assert unquote_label('"a label"') == "a label"
    assert unquote_label("'a label'") == "a label"
    assert unquote_label("\"a label'") == "\"a label'"
    assert unquote_label("label") == "label"
    assert unquote_label("") == ""
    assert unquote_label(None) is None


def test_cleandoc():
    assert (
        cleandoc("""
        First line.

          Indented line.

        """)
        == "First line.\n\n  Indented line."
    )


def test_pretty_size():
    assert pretty_size(None) == ""
    assert pretty_size(0) == "0 bytes"
    assert pretty_size(1) == "1 byte"
    assert pretty_size(1023) == "1023 bytes"
    assert pretty_size(1024) == "1.0 KB"
    assert pretty_size(1536) == "1.5 KB"
    assert pretty_size(1024**2) == "1.0 MB"
    assert pretty_size(3 * 1024**3, format="%d") == "3 GB"
    assert pretty_size(1024**4) == "1.0 TB"
    assert pretty_size(1024**5) == "1024.0 TB"


def test_crlf():
    assert CRLF == "\r\n"
