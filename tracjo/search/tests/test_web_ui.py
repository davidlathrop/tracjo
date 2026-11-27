"""Tests of the search page (ported from ``trac/search/tests/web_ui.py``).

Trac's tests search the tickets and the wiki pages. The sources of those
are other modules; here the results come from a source defined by the
tests (the ``source`` fixture), which is told what tickets and pages
there are. The requests are made below ``/trac.cgi``, as in Trac's tests.
The tests after ``test_rendering_noquickjump_unicode_error`` have no
counterpart in Trac.
"""

import pytest
from django.urls import resolve

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionDenied, PermissionSystem
from tracjo.search.web_ui import SearchModule, search
from tracjo.utils.datefmt import datetime_now, format_datetime, utc
from tracjo.utils.html import tag
from tracjo.web.api import HTTPBadRequest, RequestArgs, handler_of
from tracjo.web.testing import MockPerm, MockRequest
from tracjo.wiki.api import IWikiSyntaxProvider, WikiSystem
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

ZWSP = chr(0x200B)


def mock_request(**kwargs):
    """A request of a visitor who is allowed everything, to a site below
    ``/trac.cgi``."""
    kwargs.setdefault("script_name", "/trac.cgi")
    req = MockRequest(**kwargs)
    req.perm = MockPerm()
    return req


def process_request(req):
    """Have the search module process a request that the URLconf routes
    to it (Trac's ``match_request``, then ``process_request``)."""
    view = resolve(req.path_info).func
    assert view is search
    assert handler_of(view) is SearchModule
    return SearchModule().process_request(req)


def render(response):
    return response.render().content.decode("utf-8")


def warnings(req):
    return [str(warning) for warning in req.chrome["warnings"]]


def notices(req):
    return [str(notice) for notice in req.chrome["notices"]]


@pytest.fixture
def pages(source):
    """The wiki pages of Trac's tests, which the source finds."""
    now = datetime_now(utc)
    for name in ("WikiStart", "TracModWSGI"):
        text = f"= {name} =\n\nThe text of {name}."
        WikiPage.objects.create(
            name=name,
            version=1,
            time=now,
            author="trac",
            text=text,
            comment="",
            readonly=0,
        )
        source.items.append(
            ("wiki", f"/wiki/{name}", f"{name}: {text}", now, "trac", text)
        )
    return source


def insert_ticket(source, summary):
    """Tell the source about a ticket."""
    id = len(source.items) + 1
    source.items.append(
        (
            "ticket",
            f"/ticket/{id}",
            f"#{id}: {summary}",
            datetime_now(utc),
            "joe",
            summary,
        )
    )


# -- SearchModuleTestCase


def test_process_request_page_in_range(source):
    for _ in range(21):
        insert_ticket(source, summary="Trac")
    req = mock_request(
        path_info="/search", args={"page": "3", "q": "Trac", "ticket": "on"}
    )

    data = process_request(req).context_data

    assert req.chrome["warnings"] == []
    assert data["results"].page == 2


def test_process_request_page_out_of_range(source):
    """Out of range value for page defaults to page 1."""
    for _ in range(20):
        insert_ticket(source, summary="Trac")
    req = mock_request(
        path_info="/search", args={"page": "3", "q": "Trac", "ticket": "on"}
    )

    data = process_request(req).context_data

    assert "Page 3 is out of range." in warnings(req)
    assert data["results"].page == 0


def test_results(source):
    for _ in range(21):
        insert_ticket(source, summary="Trac")
    req = mock_request(
        path_info="/search", args={"page": "2", "q": "Trac", "ticket": "on"}
    )

    data = process_request(req).context_data
    results = data["results"]

    assert {
        "href": "/trac.cgi/search?q=Trac&noquickjump=1&ticket=on&page=2",
        "class": None,
        "string": "2",
        "title": "Page 2",
    } in results.shown_pages
    assert len(results.shown_pages) == 3

    assert results.has_next_page
    assert {
        "href": "/trac.cgi/search?q=Trac&noquickjump=1&ticket=on&page=3",
        "title": "Next Page",
        "type": None,
        "class": None,
    } in req.chrome["links"]["next"]
    assert results.has_previous_page
    assert {
        "href": "/trac.cgi/search?q=Trac&noquickjump=1&ticket=on&page=1",
        "title": "Previous Page",
        "type": None,
        "class": None,
    } in req.chrome["links"]["prev"]


def test_camelcase_quickjump(pages):
    """CamelCase word does quick-jump."""
    req = mock_request(path_info="/search", args={"q": "WikiStart"})

    response = process_request(req)

    assert response.status_code == 302
    assert response.url == "/trac.cgi/wiki/WikiStart"
    assert "You arrived here through" in notices(req)[0]
    assert (
        '<a href="/trac.cgi/search?q=WikiStart&amp;noquickjump=1">here</a>'
    ) in notices(req)[0]


def test_non_camelcase_no_quickjump(pages):
    """Non-CamelCase word does not quick-jump."""
    req = mock_request(path_info="/search", args={"q": "TracModWSGI"})

    data = process_request(req).context_data

    results = list(data["results"])
    assert data["quickjump"] is None
    assert data["query"] == "TracModWSGI"
    assert len(results) == 1
    assert results[0]["href"] == "/trac.cgi/wiki/TracModWSGI"
    assert req.chrome["notices"] == []


@pytest.fixture
def ticket_links():
    """Make ``ticket:`` links available. They belong to the ticket system;
    until it provides them, a resolver that writes a list of tickets as
    Trac does stands in."""
    provided = any(
        namespace == "ticket"
        for provider in WikiSystem().syntax_providers
        for namespace, _resolver in provider.get_link_resolvers()
    )
    if provided:
        return

    class TicketLinks(Component, IWikiSyntaxProvider):
        def get_wiki_syntax(self):
            return []

        def get_link_resolvers(self):
            yield "ticket", self._format_link

        def _format_link(self, formatter, ns, target, label):
            ranges = "-".join(target.split(","))
            return tag.a(
                label.replace(",", "," + ZWSP), href=formatter.href.query(id=ranges)
            )

    registry.enable_component(TicketLinks)


def test_rendering_noquickjump_unicode_error(source, ticket_links):
    """Test for regression of https://trac.edgewall.org/ticket/13212"""

    def do_render(query):
        req = mock_request(path_info="/search", args={"q": query, "noquickjump": "1"})
        return render(process_request(req))

    assert (
        f'<a href="/trac.cgi/query?id=1-2">Quickjump to <em>ticket:1,{ZWSP}2</em></a>'
    ) in do_render("ticket:1,2")
    assert (
        '<a href="mailto:blah@example.org">Quickjump to <em>'
        f'<span class="icon">{ZWSP}</span>blah@example.org'
        "</em></a>"
    ) in do_render("blah@example.org")


# -- Not in Trac's tests: the module


def test_module():
    module = SearchModule()
    assert module.RESULTS_PER_PAGE == 10
    assert module.min_query_length == 3
    assert module.default_disabled_filters == []
    assert module.get_permission_actions() == ["SEARCH_VIEW"]
    assert module.get_active_navigation_item(mock_request()) == "search"


def test_get_navigation_items():
    PermissionSystem().grant_permission("user1", "SEARCH_VIEW")
    req = MockRequest(authname="user1")
    ((category, name, link),) = SearchModule().get_navigation_items(req)
    assert (category, name) == ("mainnav", "search")
    assert str(link) == '<a href="/search">Search</a>'
    req.prefs["accesskeys"] = "1"
    ((category, name, link),) = SearchModule().get_navigation_items(req)
    assert str(link) == '<a accesskey="4" href="/search">Search</a>'

    assert (
        list(SearchModule().get_navigation_items(MockRequest(authname="user2"))) == []
    )


def test_process_request_without_search_view():
    for path_info in ("/search", "/search/opensearch"):
        req = MockRequest(authname="user2", path_info=path_info)
        with pytest.raises(PermissionDenied):
            process_request(req)


def test_opensearch():
    req = mock_request(path_info="/search/opensearch")
    config.set("project", "name", "My <Project>")
    response = process_request(req)
    assert response.template_name == "opensearch.xml"
    assert response.context_data == {}
    assert response.headers["Content-Type"] == (
        "application/opensearchdescription+xml;charset=utf-8"
    )
    assert render(response) == (
        '<?xml version="1.0"?>\n'
        '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">\n'
        "\n"
        "  <ShortName>Search My &lt;Project&gt;</ShortName>\n"
        "  <InputEncoding>UTF-8</InputEncoding>\n"
        '  <Image width="16" height="16" type="image/x-icon">'
        "http://testserver/trac.cgi/chrome/common/trac.ico</Image>\n"
        '  <Url type="text/html"\n'
        '       template="http://testserver/trac.cgi/search?q={searchTerms}'
        '&amp;page={startPage}"/>\n'
        "</OpenSearchDescription>"
    )


def test_opensearch_without_icon():
    config.set("project", "icon", "")
    response = process_request(mock_request(path_info="/search/opensearch"))
    assert render(response) == (
        '<?xml version="1.0"?>\n'
        '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">\n'
        "\n"
        "  <ShortName>Search My Project</ShortName>\n"
        "  <InputEncoding>UTF-8</InputEncoding>\n"
        '  <Url type="text/html"\n'
        '       template="http://testserver/trac.cgi/search?q={searchTerms}'
        '&amp;page={startPage}"/>\n'
        "</OpenSearchDescription>"
    )


# -- Not in Trac's tests: the terms of a query


@pytest.mark.parametrize(
    "query, terms",
    [
        ("", []),
        ("   ", []),
        ("foo", ["foo"]),
        ("foo bar", ["foo", "bar"]),
        ("  foo \t bar\n", ["foo", "bar"]),
        ('"foo bar"', ["foo bar"]),
        ("'foo bar' baz", ["foo bar", "baz"]),
        ('one "two three" four', ["one", "two three", "four"]),
        ("""'a "b" c' "d 'e'" """, ['a "b" c', "d 'e'"]),
        ('foo"bar baz"', ["foo", "bar baz"]),
        ('"unterminated quote', ['"unterminated', "quote"]),
        ("don't", ["don't"]),
        # as in Trac, empty quotes make an empty term
        ('""', [""]),
        ('"" foo', ["", "foo"]),
        ("été ÉTÉ", ["été", "ÉTÉ"]),
    ],
)
def test_get_search_terms(query, terms):
    """Terms are separated by white space, or quoted."""
    assert SearchModule()._get_search_terms(query) == terms


@pytest.mark.parametrize(
    "query, terms",
    [
        ("foo", ["foo"]),
        ("a b", ["a", "b"]),
        ('"a b"', ["a b"]),
        ("ab", None),
        ("'ab'", None),
        ("", None),
    ],
)
def test_parse_query(query, terms):
    """A query of one term shorter than [search] min_query_length is
    refused."""
    req = mock_request()
    assert SearchModule()._parse_query(req, query) == terms
    assert warnings(req) == (
        []
        if terms
        else ["Search query too short. Query must be at least 3 characters long."]
    )


def test_min_query_length_option(source):
    insert_ticket(source, summary="A summary")
    config.set("search", "min_query_length", "1")
    req = mock_request(path_info="/search", args={"q": "a"})
    data = process_request(req).context_data
    assert len(data["results"]) == 1
    assert warnings(req) == []

    config.set("search", "min_query_length", "5")
    req = mock_request(path_info="/search", args={"q": "summ"})
    data = process_request(req).context_data
    assert data["results"] == []
    assert warnings(req) == [
        "Search query too short. Query must be at least 5 characters long."
    ]


# -- Not in Trac's tests: searching


def test_no_query(source):
    req = mock_request(path_info="/search")
    response = process_request(req)
    assert response.template_name == "search.html"
    assert response.context_data == {
        "filters": [
            {"name": "changeset", "label": "Changesets", "active": True},
            {"name": "milestone", "label": "Milestones", "active": True},
            {"name": "ticket", "label": "Tickets", "active": True},
            {"name": "wiki", "label": "Wiki", "active": True},
        ],
        "query": None,
        "quickjump": None,
        "results": [],
    }
    assert source.calls == []
    stylesheets = [link["href"] for link in req.chrome["links"]["stylesheet"]]
    assert "/trac.cgi/chrome/common/css/search.css" in stylesheets


def test_search_results(source):
    now = datetime_now(utc)
    source.items = [
        (
            "wiki",
            "/wiki/Old",
            "Old: about cats",
            now.replace(year=2020),
            "joe",
            "Cats!",
        ),
        ("ticket", "/ticket/1", "#1: cats and dogs", now, None, "Cats and dogs."),
        ("ticket", "/ticket/2", "#2: dogs", now, "jim", "Dogs only."),
    ]
    req = mock_request(path_info="/search", args={"q": "cats"})
    data = process_request(req).context_data

    assert source.calls == [(["cats"], ["changeset", "milestone", "ticket", "wiki"])]
    results = data["results"]
    # the most recent first
    assert list(results) == [
        {
            "href": "/trac.cgi/ticket/1",
            "title": "#1: cats and dogs",
            "date": format_datetime(now, tzinfo=req.tz, locale=req.lc_time),
            "author": None,
            "excerpt": "Cats and dogs.",
        },
        {
            "href": "/trac.cgi/wiki/Old",
            "title": "Old: about cats",
            "date": format_datetime(
                now.replace(year=2020), tzinfo=req.tz, locale=req.lc_time
            ),
            "author": "joe",
            "excerpt": "Cats!",
        },
    ]
    assert (results.page, results.num_items, results.num_pages) == (0, 2, 1)
    assert results.shown_pages == [
        {
            "href": "/trac.cgi/search?q=cats&noquickjump=1&changeset=on&milestone=on"
            "&ticket=on&wiki=on&page=1",
            "class": None,
            "string": "1",
            "title": "Page 1",
        }
    ]
    assert results.current_page == {
        "href": None,
        "class": "current",
        "string": "1",
        "title": None,
    }
    assert data["page_href"] == (
        "/trac.cgi/search?q=cats&noquickjump=1&changeset=on&milestone=on"
        "&ticket=on&wiki=on"
    )
    assert "next" not in req.chrome["links"]
    assert "prev" not in req.chrome["links"]


def test_search_several_terms(source):
    insert_ticket(source, summary="Cats and dogs")
    insert_ticket(source, summary="Cats")
    req = mock_request(path_info="/search", args={"q": 'dogs "cats and"'})
    data = process_request(req).context_data
    assert source.calls == [
        (["dogs", "cats and"], ["changeset", "milestone", "ticket", "wiki"])
    ]
    assert [result["title"] for result in data["results"]] == ["#1: Cats and dogs"]


def test_invalid_page(source):
    insert_ticket(source, summary="Trac")
    for page in ("0", "-1", "x"):
        req = mock_request(path_info="/search", args={"q": "Trac", "page": page})
        if page == "x":
            with pytest.raises(HTTPBadRequest):
                process_request(req)
        else:
            assert process_request(req).context_data["results"].page == 0


def test_invalid_noquickjump(source):
    req = mock_request(path_info="/search", args={"q": "Trac", "noquickjump": "x"})
    with pytest.raises(HTTPBadRequest):
        process_request(req)


# -- Not in Trac's tests: the filters


def test_filters_of_the_request(source):
    insert_ticket(source, summary="Trac")
    req = mock_request(
        path_info="/search", args={"q": "Trac", "wiki": "on", "milestone": "on"}
    )
    data = process_request(req).context_data
    assert source.calls == [(["Trac"], ["milestone", "wiki"])]
    assert data["results"] == []
    assert [f["name"] for f in data["filters"] if f["active"]] == ["milestone", "wiki"]
    # stored by the form of the page only
    assert "search.filters" not in req.prefs


def test_filters_are_stored_by_the_form(source):
    req = mock_request(
        path_info="/search",
        args={"q": "Trac", "wiki": "on", "milestone": "on", "noquickjump": "1"},
    )
    process_request(req)
    assert req.prefs["search.filters"] == "milestone,wiki"

    # ... and apply when the request names none
    req.prefs["search.filters"] = "wiki,gone,ticket"
    req.args = RequestArgs(q="Trac")
    data = process_request(req).context_data
    assert source.calls[-1] == (["Trac"], ["wiki", "ticket"])
    assert [f["name"] for f in data["filters"] if f["active"]] == ["ticket", "wiki"]


def test_default_filters(source):
    """Filters are enabled unless their source or the
    [search] default_disabled_filters option says otherwise."""
    source.filters = (
        ("ticket", "Tickets"),
        ("wiki", "Wiki", True),
        ("milestone", "Milestones", False),
        ("changeset", "Changesets"),
    )
    config.set("search", "default_disabled_filters", "changeset, other")
    req = mock_request(path_info="/search", args={"q": "Trac"})
    data = process_request(req).context_data
    assert source.calls == [(["Trac"], ["ticket", "wiki"])]
    assert data["filters"] == [
        {"name": "changeset", "label": "Changesets", "active": False},
        {"name": "milestone", "label": "Milestones", "active": False},
        {"name": "ticket", "label": "Tickets", "active": True},
        {"name": "wiki", "label": "Wiki", "active": True},
    ]
    # ... which the user can override
    req = mock_request(path_info="/search", args={"q": "Trac", "changeset": "on"})
    process_request(req)
    assert source.calls[-1] == (["Trac"], ["changeset"])


# -- Not in Trac's tests: quick jump


def test_quickjump_to_repository_path(source):
    req = mock_request(path_info="/search", args={"q": "/trunk/setup.py"})
    response = process_request(req)
    assert response.status_code == 302
    assert response.url == "/trac.cgi/browser/trunk/setup.py"
    assert (
        "To instead search for the term <strong>/trunk/setup.py</strong>, click "
        '<a href="/trac.cgi/search?q=%2Ftrunk%2Fsetup.py&amp;noquickjump=1">here</a>.'
    ) in notices(req)[0]

    req = mock_request(
        path_info="/search", args={"q": "/trunk/setup.py", "noquickjump": "1"}
    )
    data = process_request(req).context_data
    assert data["quickjump"]["href"] == "/trac.cgi/browser/trunk/setup.py"
    assert str(data["quickjump"]["name"]) == "<em>/trunk/setup.py</em>"
    assert data["quickjump"]["description"] == "Browse repository path /trunk/setup.py"
    assert req.chrome["notices"] == []


def test_noquickjump(pages):
    """With `noquickjump`, the shortcut is offered above the results."""
    req = mock_request(path_info="/search", args={"q": "WikiStart", "noquickjump": "1"})
    response = process_request(req)
    data = response.context_data
    assert data["quickjump"]["href"] == "/trac.cgi/wiki/WikiStart"
    assert str(data["quickjump"]["name"]) == "<em>WikiStart</em>"
    assert len(data["results"]) == 1
    html = render(response)
    assert (
        '<dt id="quickjump">\n            <a href="/trac.cgi/wiki/WikiStart">'
        "Quickjump to <em>WikiStart</em></a>"
    ) in html


def test_quickjump_escaped_term_in_notice(pages):
    req = mock_request(path_info="/search", args={"q": "[wiki:WikiStart <b>&]"})
    response = process_request(req)
    assert response.url == "/trac.cgi/wiki/WikiStart"
    assert "<strong>[wiki:WikiStart &lt;b&gt;&amp;]</strong>" in notices(req)[0]
    assert (
        '<a href="/trac.cgi/wiki/TracSearch#Quicksearches">quick-jump</a>'
    ) in notices(req)[0]


def test_quickjump_with_query_string(pages):
    """The target of the redirect is the URL of the link, not its markup."""
    req = mock_request(
        path_info="/search", args={"q": "[wiki:WikiStart?action=diff&version=1]"}
    )
    response = process_request(req)
    assert response.url == "/trac.cgi/wiki/WikiStart?action=diff&version=1"

    req.args["noquickjump"] = "1"
    html = render(process_request(req))
    assert (
        '<a href="/trac.cgi/wiki/WikiStart?action=diff&amp;version=1">Quickjump to'
    ) in html


@pytest.fixture
def elsewhere():
    """An ``elsewhere:`` link, to the same path on another host."""

    class ElsewhereLinks(Component, IWikiSyntaxProvider):
        def get_wiki_syntax(self):
            return []

        def get_link_resolvers(self):
            yield "elsewhere", self._format_link

        def _format_link(self, formatter, ns, target, label):
            return tag.a(label, href="//example.org" + formatter.href(target))

    registry.enable_component(ElsewhereLinks)


@pytest.mark.parametrize(
    "query, href",
    [
        (
            "https://example.org/trac.cgi/wiki/WikiStart",
            "https://example.org/trac.cgi/wiki/WikiStart",
        ),
        # on the same server, but not in the site
        ("[//other/wiki/WikiStart]", "/other/wiki/WikiStart"),
        ("blah@example.org", "mailto:blah@example.org"),
        # on another host, written without the scheme
        ("elsewhere:wiki/WikiStart", "//example.org/trac.cgi/wiki/WikiStart"),
    ],
)
def test_no_quickjump_to_another_site(pages, elsewhere, query, href):
    """Only links into the site are followed automatically."""
    req = mock_request(path_info="/search", args={"q": query})
    response = process_request(req)
    assert response.status_code == 200
    assert response.context_data["quickjump"]["href"] == href
    assert req.chrome["notices"] == []


def test_quickjump_to_the_server_root(pages):
    """A site at the root of its server follows the links to any path
    of the server."""
    req = mock_request(
        path_info="/search", args={"q": "[//other/wiki/WikiStart]"}, script_name=""
    )
    response = process_request(req)
    assert response.status_code == 302
    assert response.url == "/other/wiki/WikiStart"


def test_exclamation_mark_searches_for_a_link(pages):
    """A leading `!` prevents the quick jump, as it escapes the link."""
    req = mock_request(path_info="/search", args={"q": "!WikiStart"})
    data = process_request(req).context_data
    assert data["quickjump"] is None
    assert data["query"] == "!WikiStart"
    assert pages.calls[-1][0] == ["WikiStart"]
    assert len(data["results"]) == 1


# -- Not in Trac's tests: the page


def test_rendering(source):
    now = datetime_now(utc)
    source.items = [
        (
            "ticket",
            f"/ticket/{i}",
            f"#{i}: <Trac> & co",
            now,
            "joe" if i % 2 else "",
            "x",
        )
        for i in range(1, 13)
    ]
    req = mock_request(path_info="/search", args={"q": "x y", "noquickjump": "1"})
    config.set("search", "min_query_length", "1")
    req.args["q"] = "x"
    html = render(process_request(req))

    assert "<title>Search Results – My Project</title>" in html
    assert '<meta name="startIndex" content="1"/>' in html
    assert '<meta name="totalResults" content="12"/>' in html
    assert '<meta name="itemsPerPage" content="10"/>' in html
    assert '<form id="fullsearch" action="/trac.cgi/search" method="get">' in html
    assert (
        'name="q" class="trac-autofocus" size="40"\n                 value="x" />'
        in html
    )
    assert '<span class="numresults">(1 - 10 of 12)</span>' in html
    assert html.count('<div class="paging">') == 2
    assert '<span class="current">1</span>' in html
    assert (
        '<a href="/trac.cgi/search?q=x&amp;noquickjump=1&amp;changeset=on'
        '&amp;milestone=on&amp;ticket=on&amp;wiki=on&amp;page=2" '
        'title="Page 2">2</a>'
    ) in html
    assert '<span class="next">' in html
    assert '<span class="previous">' not in html
    assert (
        '<dt><a href="/trac.cgi/ticket/1"\n                 class="searchable">'
        "#1: &lt;Trac&gt; &amp; co</a></dt>\n"
        '          <dd class="searchable">x</dd>'
    ) in html
    assert 'By <span class="trac-author">joe</span> &mdash;' in html
    assert html.count('<dd><span class="date">') == 5
    assert '<a href="/trac.cgi/wiki/TracSearch">TracSearch</a>' in html
    assert 'id="notfound"' not in html


def test_rendering_without_query_or_results(source):
    html = render(process_request(mock_request(path_info="/search")))
    assert "<title>Search – My Project</title>" in html
    assert 'name="q" class="trac-autofocus" size="40" />' in html
    assert "<hr />\n      \n      <h2>" not in html
    assert 'id="notfound"' not in html
    assert 'id="results"' not in html
    assert '<meta name="startIndex"' not in html

    req = mock_request(path_info="/search", args={"q": "nothing"})
    html = render(process_request(req))
    assert "<title>Search Results – My Project</title>" in html
    assert '<div id="notfound">\n        No matches found.\n      </div>' in html
    assert 'id="results"' not in html
