"""The wiki syntax, as specified by Trac's golden files ``wiki-tests.txt``
and ``wikicreole-tests.txt`` (``trac/wiki/tests/formatter.py``)."""

import doctest
from pathlib import Path

import pytest

from tracjo.core.config import config
from tracjo.core.href import Href
from tracjo.core.resource import Resource
from tracjo.web.chrome import web_context
from tracjo.web.context import RenderingContext
from tracjo.web.testing import MockRequest
from tracjo.wiki import api, formatter, parser
from tracjo.wiki.formatter import (
    extract_link,
    format_to,
    format_to_html,
    format_to_oneliner,
    wiki_to_outline,
)
from tracjo.wiki.testing import MockPerm, run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db

HERE = Path(__file__).parent

_NO_MACROLIST = (
    "needs the [[MacroList]] macro, which comes with the built-in macros "
    "(chunk 5: wiki app)"
)
_NO_TICKETS = "needs the ticket link syntax (chunk 6: ticket core)"

#: The golden cases that cannot match yet, with the reason.
EXPECTED_FAILURES = {
    "wiki-tests.txt": {
        ("Macro help shortcut (with content)", "html"): _NO_MACROLIST,
        ("Macro help shortcut (no content)", "html"): _NO_MACROLIST,
        # `!#8977` is an escaped ticket link
        "Simple Table with colspan": _NO_TICKETS,
    },
    "wikicreole-tests.txt": {
        # `[[ticket:12536|""]]`
        "Links - Internal, External and Interwiki": _NO_TICKETS,
    },
}

CASES = [
    case
    for filename in ("wiki-tests.txt", "wikicreole-tests.txt")
    for case in wikisyntax_test_cases(
        file=HERE / filename, xfail=EXPECTED_FAILURES[filename]
    )
]


@pytest.mark.parametrize("case", CASES)
def test_wiki_syntax(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_golden_files_are_complete():
    counts = {}
    for case in CASES:
        name = Path(case.values[0].file).name
        counts[name] = counts.get(name, 0) + 1
    assert counts == {"wiki-tests.txt": 266, "wikicreole-tests.txt": 13}


# -- e-mail addresses (the cases of ``trac/tests/wikisyntax.py``)

EMAIL_TEST_CASE_DEFAULT = """
============================== mailto: obfuscated by default, like plain email
user@example.org vs. mailto:user@example.org
and [mailto:user@example.org Joe User]
------------------------------
<p>
user@\u2026 vs. mailto:user@\u2026
and Joe User
</p>
------------------------------
"""


def email_default_context():
    class NoEmailViewPerm(MockPerm):
        def has_permission(
            self, action, realm_or_resource=None, id=False, version=False
        ):
            return action != "EMAIL_VIEW"

        __contains__ = has_permission

    context = RenderingContext(
        Resource("wiki", "WikiStart"), href=Href("/"), perm=NoEmailViewPerm()
    )
    context.req = None  # the formatter works without a request
    return context


EMAIL_TEST_CASE_NEVER_OBFUSCATE = """
============================== mailto: not obfuscated, unlike plain email
user@example.org vs. mailto:user@example.org
and [mailto:user@example.org Joe User]
------------------------------
<p>
user@\u2026 vs. <a class="mail-link" href="mailto:user@example.org"><span class="icon"></span>mailto:user@example.org</a>
and <a class="mail-link" href="mailto:user@example.org"><span class="icon"></span>Joe User</a>
</p>
------------------------------
"""  # noqa: E501


def email_never_obfuscate_setup(tc):
    config.set("trac", "never_obfuscate_mailto", True)


EMAIL_CASES = [
    *wikisyntax_test_cases(
        EMAIL_TEST_CASE_DEFAULT, file=__file__, context=email_default_context()
    ),
    *wikisyntax_test_cases(
        EMAIL_TEST_CASE_NEVER_OBFUSCATE,
        email_never_obfuscate_setup,
        __file__,
        context=email_default_context(),
    ),
]


@pytest.mark.parametrize("case", EMAIL_CASES)
def test_email_obfuscation(case):
    run_wikisyntax_test(case)


def test_obfuscated_email_is_escaped():
    # Trac writes the label as it is in the wiki text.
    context = email_default_context()
    assert format_to_oneliner(
        context, "[mailto:user@example.org <script>alert(1)</script>]"
    ) == ("&lt;script&gt;alert(1)&lt;/script&gt;")
    assert format_to_oneliner(context, '[[mailto:user@example.org|<i>"x"</i>]]') == (
        '&lt;i&gt;"x"&lt;/i&gt;'
    )
    assert format_to_oneliner(context, "mailto:a&b@example.org") == (
        "mailto:a&amp;b@\u2026"
    )
    assert format_to_oneliner(context, "<mailto:user@example.org>") == (
        "&lt;mailto:user@\u2026&gt;"
    )


def test_name_shown_for_email_is_escaped():
    from tracjo.accounts.models import User

    User.objects.create(username="joe@example.org", name="<b>Joe</b> & Co")
    context = email_default_context()
    assert format_to_oneliner(context, "by joe@example.org") == (
        "by &lt;b&gt;Joe&lt;/b&gt; &amp; Co"
    )
    assert format_to_oneliner(context, "[mailto:joe@example.org]") == (
        "&lt;b&gt;Joe&lt;/b&gt; &amp; Co"
    )


@pytest.mark.parametrize("module", [api, formatter, parser])
def test_doctests(module):
    failures, tests = doctest.testmod(module)
    assert tests > 0
    assert failures == 0


# -- the entry points


@pytest.fixture
def context():
    return web_context(MockRequest(), "wiki", "WikiStart")


def test_format_to_html(context):
    html = format_to_html(context, "Some ''text''\nmore")
    assert html == "<p>\nSome <em>text</em>\nmore\n</p>\n"
    assert hasattr(html, "__html__")  # markup, not escaped again
    assert format_to_html(context, "") == ""
    assert format_to_html(context, None) == ""


def test_format_to_html_escape_newlines(context):
    assert format_to_html(context, "a\nb", escape_newlines=True) == (
        "<p>\na<br />\nb<br />\n</p>\n"
    )
    # the default comes from the hints of the context
    context.set_hints(preserve_newlines=True)
    assert format_to_html(context, "a\nb") == "<p>\na<br />\nb<br />\n</p>\n"
    assert format_to_html(context, "a\nb", escape_newlines=False) == (
        "<p>\na\nb\n</p>\n"
    )


def test_format_to_oneliner(context):
    html = format_to_oneliner(context, "Some ''text''\n * item")
    assert html == "Some <em>text</em>\n * item"
    assert hasattr(html, "__html__")
    assert format_to_oneliner(context, "") == ""


def test_format_to_oneliner_shorten(context):
    text = "word " * 30
    assert format_to_oneliner(context, text) == text.strip()
    shortened = format_to_oneliner(context, text, shorten=True)
    assert len(shortened) < 80
    assert shortened.endswith("word \u2026")
    # the default comes from the hints of the context
    context.set_hints(shorten_lines=True)
    assert format_to_oneliner(context, text) == shortened


def test_format_to(context):
    text = "Some ''text''"
    assert format_to("html", context, text) == "<p>\nSome <em>text</em>\n</p>\n"
    assert format_to("oneliner", context, text) == "Some <em>text</em>"
    # without a flavor, the hint of the context decides
    assert format_to(None, context, text) == "<p>\nSome <em>text</em>\n</p>\n"
    context.set_hints(wiki_flavor="oneliner")
    assert format_to(None, context, text) == "Some <em>text</em>"
    assert format_to(None, context, "a " * 60, shorten=True).endswith("\u2026")


def test_extract_link(context):
    link = extract_link(context, "http://example.org/x and more")
    assert str(link) == (
        '<a class="ext-link" href="http://example.org/x">'
        '<span class="icon">\u200b</span>http://example.org/x</a>'
    )
    assert extract_link(context, "no link here") is None
    assert extract_link(context, "") == ""


def test_wiki_to_outline():
    req = MockRequest()
    outline = wiki_to_outline("= One =\n== Two ==\ntext\n", req=req)
    assert '<a href="#One">One</a>' in outline
    assert '<a href="#Two">Two</a>' in outline
    assert "text" not in outline
    outline = wiki_to_outline("= One =\n== Two ==\n", max_depth=1, req=req)
    assert "Two" not in outline
    assert wiki_to_outline("") == ""


def test_links_to_the_site_itself_are_not_external(context):
    html = format_to_oneliner(context, "http://testserver/wiki/Page")
    assert (
        html == '<a href="http://testserver/wiki/Page">http://testserver/wiki/Page</a>'
    )
    config.set("project", "url", "https://project.example.org")
    assert 'class="ext-link"' in format_to_oneliner(
        context, "http://testserver/wiki/Page"
    )
    assert 'class="ext-link"' not in format_to_oneliner(
        context, "https://project.example.org/doc"
    )
