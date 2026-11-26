"""InterWiki links (the ``[[InterWiki]]`` cases of
``trac/wiki/tests/macros.py``; the links themselves are tested with the
wiki syntax)."""
# ruff: noqa: E501 - the test data is kept as it is in Trac

import pytest

from tracjo.core.config import config
from tracjo.wiki.interwiki import InterWikiMap
from tracjo.wiki.models import WikiPage
from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db

INTERWIKI_MACRO_TEST_CASES = """
==============================
[[InterWiki]]
------------------------------
<p>
</p><table class="wiki interwiki">\
<tr><th><em>Prefix</em></th><th><em>Site</em></th></tr>\
<tr><td><a href="http://wikicreole.org/wiki/RecentChanges">CreoleWiki</a></td>\
<td><a href="http://wikicreole.org/wiki/">http://wikicreole.org/wiki/</a></td></tr>\
<tr><td><a href="https://img.shields.io/RecentChanges">shields</a></td>\
<td><a href="https://img.shields.io/">https://img.shields.io/</a></td></tr>\
<tr><td><a href="http://stackoverflow.com/questions/RecentChanges">SO</a></td>\
<td><a href="http://stackoverflow.com/questions/">Question $1 in StackOverflow</a></td></tr>\
<tr><td><a href="https://travis-ci.org/RecentChanges?branch=">travis</a></td>\
<td><a href="https://travis-ci.org/$1?branch=$2">Travis CI</a></td></tr>\
</table><p>
</p>
------------------------------
"""


def interwiki_setup(tc):
    config.set("interwiki", "shields", "https://img.shields.io/")
    config.set("interwiki", "travis", "https://travis-ci.org/$1?branch=$2 Travis CI")
    page = WikiPage.fetch()
    page.name = "InterMapTxt"
    page.text = """
The InterWikiTxt page
----
{{{
SO  http://stackoverflow.com/questions/ # Question $1 in StackOverflow
CreoleWiki   http://wikicreole.org/wiki/
}}}
"""
    page.save_changes("admin", "created page")


@pytest.mark.parametrize(
    "case",
    wikisyntax_test_cases(INTERWIKI_MACRO_TEST_CASES, interwiki_setup, __file__),
)
def test_interwiki_macro(case):
    run_wikisyntax_test(case)


def test_macro_description():
    interwiki = InterWikiMap()
    assert list(interwiki.get_macros()) == ["InterWiki"]
    assert interwiki.get_macro_description("InterWiki") == (
        "messages",
        "Provide a description list for the known InterWiki prefixes.",
    )


# -- the map


def _save_map(text, replace=False):
    page = WikiPage.fetch("InterMapTxt")
    page.text = text
    page.save_changes("admin", "", replace=replace)
    return page


MAP = """
----
{{{
MeatBall  http://www.usemod.com/cgi-bin/mb.pl? # $1 in MeatBall...
PEP       http://www.python.org/peps/pep-$1.html # Python Enhancement Proposal $1
js        javascript:
}}}
----
ignored   http://example.org/
"""


def test_map_is_read_from_the_page():
    interwiki = InterWikiMap()
    assert interwiki.keys() == []
    assert "MeatBall" not in interwiki
    _save_map(MAP)
    assert sorted(interwiki.keys()) == ["JS", "MEATBALL", "PEP"]
    assert "MeatBall" in interwiki
    assert "meatball" in interwiki
    assert "ignored" not in interwiki
    assert interwiki["meatball"] == (
        "MeatBall",
        "http://www.usemod.com/cgi-bin/mb.pl?",
        "$1 in MeatBall...",
    )
    assert interwiki["js"] == ("js", "javascript:", "js")


def test_url():
    _save_map(MAP)
    interwiki = InterWikiMap()
    assert interwiki.url("MeatBall", "InterMapTxt") == (
        "http://www.usemod.com/cgi-bin/mb.pl?InterMapTxt",
        "InterMapTxt in MeatBall...",
    )
    assert interwiki.url("pep", "8#naming") == (
        "http://www.python.org/peps/pep-8.html#naming",
        "Python Enhancement Proposal 8",
    )
    assert interwiki.url("MeatBall", "Page?action=edit") == (
        "http://www.usemod.com/cgi-bin/mb.pl?Page&action=edit",
        "Page in MeatBall...",
    )


def test_unsafe_url():
    _save_map(MAP)
    assert InterWikiMap().url("js", "alert(1)") == ("", "alert(1) in js")
    config.set("wiki", "render_unsafe_content", "true")
    assert InterWikiMap().url("js", "alert(1)") == (
        "javascript:alert(1)",
        "alert(1) in js",
    )


def test_configuration_overrides_the_page():
    _save_map(MAP)
    interwiki = InterWikiMap()
    config.set("interwiki", "MeatBall", "http://meatball.example.org/ The other one")
    config.set("interwiki", "tsvn", "tsvn:")
    assert interwiki["MeatBall"] == (
        "meatball",
        "http://meatball.example.org/",
        "The other one",
    )
    assert interwiki["tsvn"] == ("tsvn", "tsvn:", "tsvn")
    config.remove("interwiki", "tsvn")
    assert "tsvn" not in interwiki


def test_map_follows_the_page():
    interwiki = InterWikiMap()
    page = _save_map(MAP)
    assert "PEP" in interwiki

    # a new version
    page.text = "----\nRFC http://tools.ietf.org/html/rfc\n"
    page.save_changes("admin", "")
    assert interwiki.keys() == ["RFC"]

    # the text of the version replaced
    page.text = "----\nISSUE http://bugs.example.org/\n"
    page.save_changes("admin", "", replace=True)
    assert interwiki.keys() == ["ISSUE"]

    # a version deleted
    page.remove(version=2)
    assert sorted(interwiki.keys()) == ["JS", "MEATBALL", "PEP"]

    # the page renamed
    page.rename("OldInterMapTxt")
    assert interwiki.keys() == []
    page.rename("InterMapTxt")
    assert sorted(interwiki.keys()) == ["JS", "MEATBALL", "PEP"]

    # the page deleted
    page.remove()
    assert interwiki.keys() == []


def test_map_follows_rows_changed_by_other_means():
    interwiki = InterWikiMap()
    assert interwiki.keys() == []
    row = WikiPage.objects.create(
        name="InterMapTxt", version=1, text="----\nRFC http://tools.ietf.org/html/rfc\n"
    )
    assert interwiki.keys() == ["RFC"]
    row.text = "----\nISSUE http://bugs.example.org/\n"
    row.save()
    assert interwiki.keys() == ["ISSUE"]
    row.delete()
    assert interwiki.keys() == []
