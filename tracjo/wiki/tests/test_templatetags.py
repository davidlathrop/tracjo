"""The template tags rendering wiki text."""

import pytest
from django.template import Context, Template

from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def render(source, **data):
    data.setdefault("context", web_context(MockRequest(), "wiki", "WikiStart"))
    return Template("{% load wiki %}" + source).render(Context(data))


def test_wiki_to_html():
    assert render("{% wiki_to_html context text %}", text="Some ''text''") == (
        "<p>\nSome <em>text</em>\n</p>\n"
    )
    assert render("{% wiki_to_html context text %}", text="1 < 2") == (
        "<p>\n1 &lt; 2\n</p>\n"
    )
    assert render("{% wiki_to_html context text %}", text="") == ""
    assert render("{% wiki_to_html context text %}", text=None) == ""


def test_wiki_to_html_escape_newlines():
    source = "{% wiki_to_html context text escape_newlines=preserve_newlines %}"
    assert render(source, text="a\nb", preserve_newlines=True) == (
        "<p>\na<br />\nb<br />\n</p>\n"
    )
    assert render(source, text="a\nb", preserve_newlines=False) == "<p>\na\nb\n</p>\n"
    assert render("{% wiki_to_html context text True %}", text="a\nb") == (
        "<p>\na<br />\nb<br />\n</p>\n"
    )


def test_wiki_to_oneliner():
    assert render("{% wiki_to_oneliner context text %}", text="Some ''text''") == (
        "Some <em>text</em>"
    )
    long_text = "word " * 30
    assert render("{% wiki_to_oneliner context text %}", text=long_text) == (
        long_text.strip()
    )
    shortened = render(
        "{% wiki_to_oneliner context text shorten=True %}", text=long_text
    )
    assert len(shortened) < 80
    assert shortened.endswith("\u2026")


def test_wiki_to():
    text = "Some ''text''"
    assert render("{% wiki_to 'oneliner' context text %}", text=text) == (
        "Some <em>text</em>"
    )
    assert render("{% wiki_to 'html' context text %}", text=text) == (
        "<p>\nSome <em>text</em>\n</p>\n"
    )
    assert render("{% wiki_to flavor context text %}", text=text, flavor=None) == (
        "<p>\nSome <em>text</em>\n</p>\n"
    )
    assert render(
        "{% wiki_to 'html' context text escape_newlines=True %}", text="a\nb"
    ) == ("<p>\na<br />\nb<br />\n</p>\n")
    assert render("{% wiki_to 'oneliner' context text shorten=True %}", text="a " * 60)[
        -1
    ] == ("\u2026")


def test_context_of_a_resource():
    # as in Trac's templates: wiki_to_html(context.child(resource), text)
    req = MockRequest()
    context = web_context(req).child("wiki", "Parent/Child")
    html = render("{% wiki_to_oneliner context text %}", context=context, text="[..]")
    assert html == (
        '<a class="forbidden wiki" title="no permission to view this wiki page">..</a>'
    )


def test_result_can_be_kept():
    html = render(
        "{% wiki_to_oneliner context text as rendered %}<b>{{ rendered }}</b>",
        text="''x'' & y",
    )
    assert html == "<b><em>x</em> &amp; y</b>"
