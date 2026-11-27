"""The wiki system: page names, links to pages, extension interfaces."""

import pytest

from tracjo.core.components import Component, registry
from tracjo.core.config import Option, config
from tracjo.core.resource import (
    Resource,
    get_resource_description,
    get_resource_url,
    render_resource_link,
    resource_exists,
)
from tracjo.utils.html import tag
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest
from tracjo.wiki.api import (
    IWikiMacroProvider,
    IWikiSyntaxProvider,
    WikiSystem,
    validate_page_name,
)
from tracjo.wiki.formatter import format_to_html, format_to_oneliner
from tracjo.wiki.intertrac import InterTracDispatcher
from tracjo.wiki.interwiki import InterWikiMap
from tracjo.wiki.models import WikiPage
from tracjo.wiki.parser import WikiParser
from tracjo.wiki.testing import MockPerm
from tracjo.wiki.web_api import WikiRenderer

pytestmark = pytest.mark.django_db


def create_page(name, text="some content"):
    page = WikiPage.fetch(name)
    page.text = text
    page.save_changes("author", "no comment")
    return page


@pytest.fixture
def context():
    return web_context(MockRequest(), "wiki", "WikiStart")


def test_components_are_enabled():
    for component in (
        WikiSystem,
        WikiParser,
        InterWikiMap,
        InterTracDispatcher,
        WikiRenderer,
    ):
        assert registry.is_enabled(component), component


def test_options():
    wiki = WikiSystem()
    assert wiki.ignore_missing_pages is False
    assert wiki.split_page_names is False
    assert wiki.render_unsafe_content is False
    assert wiki.safe_schemes == [
        "cvs",
        "file",
        "ftp",
        "git",
        "irc",
        "http",
        "https",
        "news",
        "sftp",
        "smb",
        "ssh",
        "svn",
        "svn+ssh",
    ]
    assert wiki.safe_origins == ["data:"]
    for name in (
        "ignore_missing_pages",
        "split_page_names",
        "render_unsafe_content",
        "safe_schemes",
        "safe_origins",
    ):
        assert Option.registry["wiki", name].__doc__


def test_validate_page_name():
    assert validate_page_name("WikiStart")
    assert validate_page_name("Page/SubPage")
    assert validate_page_name("with space")
    assert not validate_page_name("")
    assert not validate_page_name(None)
    for name in ("../Page", "Page/..", "Page//SubPage", "Page/./SubPage", "/Page"):
        assert not validate_page_name(name), name


def test_pages():
    wiki = WikiSystem()
    assert wiki.pages == set()
    assert not wiki.has_page("WikiStart")
    for name in ("WikiStart", "TracGuide", "TracLinks", "Parent/Child"):
        create_page(name)
    assert wiki.pages == {"WikiStart", "TracGuide", "TracLinks", "Parent/Child"}
    assert sorted(wiki.get_pages()) == [
        "Parent/Child",
        "TracGuide",
        "TracLinks",
        "WikiStart",
    ]
    assert sorted(wiki.get_pages("Trac")) == ["TracGuide", "TracLinks"]
    assert wiki.has_page("WikiStart")
    assert wiki.has_page("Parent/Child/")
    assert not wiki.has_page("Parent")


def test_resolve_relative_name():
    wiki = WikiSystem()
    assert wiki.resolve_relative_name("./Child", "Parent") == "Parent/Child"
    assert wiki.resolve_relative_name("../Sibling", "Parent/Child") == "Parent/Sibling"
    assert wiki.resolve_relative_name("..", "Parent/Child") == "Parent"
    assert wiki.resolve_relative_name(".", "Parent/Child") == "Parent/Child"
    assert wiki.resolve_relative_name("../../Top", "Parent/Child") == "Top"
    assert wiki.resolve_relative_name("Other", "Parent/Child") == "Other"
    assert wiki.resolve_relative_name("/Other", "Parent/Child") == "/Other"


def test_format_page_name():
    wiki = WikiSystem()
    assert wiki.format_page_name("WikiStart") == "WikiStart"
    assert wiki.format_page_name("WikiStart", split=True) == "Wiki Start"
    config.set("wiki", "split_page_names", "true")
    assert wiki.format_page_name("WikiStart") == "Wiki Start"
    assert wiki.format_page_name("TracGuide/SubPage") == "Trac Guide/Sub Page"


def test_make_label_from_target():
    wiki = WikiSystem()
    assert wiki.make_label_from_target("WikiStart") == "WikiStart"
    assert wiki.make_label_from_target("WikiStart?version=1#frag") == "WikiStart"
    assert wiki.make_label_from_target("../../Other/Page") == "Other/Page"
    assert wiki.make_label_from_target("/Top") == "Top"
    assert wiki.make_label_from_target("#frag") == "#frag"
    assert wiki.make_label_from_target("..") == ".."
    config.set("wiki", "split_page_names", "true")
    assert wiki.make_label_from_target("./WikiStart") == "Wiki Start"


def test_is_safe_origin():
    wiki = WikiSystem()
    assert wiki.is_safe_origin("/local/image.png")
    assert wiki.is_safe_origin("data:image/png,foo")
    assert not wiki.is_safe_origin("http://example.org/image.png")
    config.set("wiki", "safe_origins", "data:, http://example.org")
    assert wiki.is_safe_origin("http://example.org/image.png")
    config.set("wiki", "safe_origins", "*")
    assert wiki.is_safe_origin("http://example.net/image.png")


# -- IResourceManager


def test_resource_description():
    main = Resource("wiki", "WikiStart")
    assert get_resource_description(main) == "WikiStart"
    assert get_resource_description(main(version=3)) == "WikiStart"
    assert get_resource_description(main(version=3), format="summary") == "WikiStart"
    config.set("wiki", "split_page_names", "true")
    assert get_resource_description(main(version=3)) == "Wiki Start"


def test_resource_exists():
    assert resource_exists(Resource("wiki", "WikiStart")) is False
    main = create_page("WikiStart")
    assert resource_exists(main.resource) is True
    assert resource_exists(Resource("wiki", "WikiStart", 1)) is True
    assert resource_exists(Resource("wiki", "WikiStart", 2)) is False
    assert resource_exists(Resource("wiki", "WikiStart", "x")) is False
    assert resource_exists(Resource("wiki", "Other")) is False


def test_resource_url_and_link(context):
    main = Resource("wiki", "WikiStart")
    href = context.href
    assert get_resource_url(main, href) == "/wiki/WikiStart"
    assert get_resource_url(main(version=3), href) == "/wiki/WikiStart?version=3"
    assert str(render_resource_link(context, main)) == (
        '<a class="wiki missing" href="/wiki/WikiStart" rel="nofollow">WikiStart</a>'
    )
    create_page("WikiStart")
    assert str(render_resource_link(context, main)) == (
        '<a class="wiki" href="/wiki/WikiStart">WikiStart</a>'
    )


# -- links to wiki pages and permissions


def test_links_and_permissions(context, wiki_permissions):
    create_page("WikiStart")
    create_page("TracGuide")
    text = "TracGuide and MissingPage"

    # WIKI_VIEW only
    assert format_to_oneliner(context, text) == (
        '<a class="wiki" href="/wiki/TracGuide">TracGuide</a> and '
        '<a class="missing wiki">MissingPage</a>'
    )

    wiki_permissions.grant_permission("anonymous", "WIKI_CREATE")
    context = web_context(MockRequest(), "wiki", "WikiStart")
    assert format_to_oneliner(context, text) == (
        '<a class="wiki" href="/wiki/TracGuide">TracGuide</a> and '
        '<a class="missing wiki" href="/wiki/MissingPage" rel="nofollow">'
        "MissingPage</a>"
    )

    wiki_permissions.revoke_permission("anonymous", "WIKI_VIEW")
    wiki_permissions.revoke_permission("anonymous", "WIKI_CREATE")
    context = web_context(MockRequest(), "wiki", "WikiStart")
    forbidden = (
        '<a class="forbidden wiki" title="no permission to view this wiki page">{}</a>'
    )
    assert format_to_oneliner(context, text) == (
        forbidden.format("TracGuide") + " and " + forbidden.format("MissingPage")
    )


def test_ignore_missing_pages(context, wiki_permissions):
    create_page("TracGuide")
    config.set("wiki", "ignore_missing_pages", "true")
    text = "TracGuide, MissingPage, [MissingPage with label] and [wiki:MissingPage]"
    assert format_to_oneliner(context, text) == (
        '<a class="wiki" href="/wiki/TracGuide">TracGuide</a>, MissingPage, '
        '[MissingPage with label] and <a class="missing wiki">MissingPage</a>'
    )
    # also for those who may not view the wiki
    wiki_permissions.revoke_permission("anonymous", "WIKI_VIEW")
    context = web_context(MockRequest(), "wiki", "WikiStart")
    assert format_to_oneliner(context, "TracGuide, MissingPage") == (
        '<a class="forbidden wiki" title="no permission to view this wiki page">'
        "TracGuide</a>, MissingPage"
    )


def test_ignored_missing_page_is_escaped(context, wiki_permissions):
    # Trac writes `[MissingPage any text]` as it is in the wiki text.
    config.set("wiki", "ignore_missing_pages", "true")
    text = "[MissingPage <script>alert(1)</script>]"
    escaped = "[MissingPage &lt;script&gt;alert(1)&lt;/script&gt;]"
    assert format_to_oneliner(context, text) == escaped
    wiki_permissions.revoke_permission("anonymous", "WIKI_VIEW")
    context = web_context(MockRequest(), "wiki", "WikiStart")
    assert format_to_oneliner(context, text) == escaped


def test_link_to_start_page(context):
    context.req.perm = MockPerm()
    context = web_context(context.req, "wiki", "WikiStart")
    assert format_to_oneliner(context, "[wiki: start]") == (
        '<a class="missing wiki" href="/wiki/WikiStart" rel="nofollow">start</a>'
    )


# -- extension interfaces


@pytest.fixture
def without_tickets():
    """Trac's wiki tests run with the wiki components only: the ticket
    system's own `bug:`, `issue:` and `#123` syntax would get in the way."""
    registry.disable_component("tracjo.tickets")
    registry.reset()  # the parser compiles its rules once


def test_syntax_provider(context, without_tickets):
    class IssueSyntax(Component, IWikiSyntaxProvider):
        def get_wiki_syntax(self):
            def issue(formatter, match, fullmatch):
                number = fullmatch.group("issue_number")
                return tag.a(match, href=formatter.href.issue(number))

            yield (r"!?\bissue-(?P<issue_number>\d+)\b", issue)

        def get_link_resolvers(self):
            def issue_link(formatter, ns, target, label):
                return tag.a(label, href=formatter.href.issue(target), class_=ns)

            def issue_link_with_match(formatter, ns, target, label, fullmatch=None):
                return tag.em(label, class_="lhref" if fullmatch["lns"] else "shref")

            yield ("issue", issue_link)
            yield ("bug", issue_link_with_match)

    text = "issue-12, !issue-13, issue:14, [issue:15 <the> fifteenth], bug:1, [bug:2]"
    # without the provider, nothing of this is wiki syntax
    assert format_to_oneliner(context, text) == (
        "issue-12, !issue-13, issue:14, [issue:15 &lt;the&gt; fifteenth], "
        "bug:1, [bug:2]"
    )

    registry.enable_component(IssueSyntax)
    registry.reset()  # the parser compiles its rules once
    assert format_to_oneliner(context, text) == (
        '<a href="/issue/12">issue-12</a>, issue-13, '
        '<a class="issue" href="/issue/14">issue:14</a>, '
        '<a class="issue" href="/issue/15">&lt;the&gt; fifteenth</a>, '
        '<em class="shref">bug:1</em>, <em class="lhref">2</em>'
    )


def test_shorthand_intertrac_helper(context, without_tickets):
    # what the ticket system does for `#T234`
    class TicketShorthand(Component, IWikiSyntaxProvider):
        def get_wiki_syntax(self):
            def ticket(formatter, match, fullmatch):
                link = formatter.shorthand_intertrac_helper(
                    "ticket", match[1:], match, fullmatch
                )
                return link or tag.a(match, href=formatter.href.ticket(match[1:]))

            yield (
                rf"!?(?<!&)#(?P<it_ticket>{WikiParser.INTERTRAC_SCHEME})[0-9]+",
                ticket,
            )

        def get_link_resolvers(self):
            return []

    registry.enable_component(TicketShorthand)
    config.set("intertrac", "T", "trac")
    config.set("intertrac", "th.url", "http://hacks.example.org")
    assert format_to_oneliner(context, "#12, #T234, #th5, #x6 and !#T7") == (
        '<a href="/ticket/12">#12</a>, '
        '<a class="ext-link" href="https://trac.edgewall.org/intertrac/ticket%3A234" '
        'title="ticket:234 in The Trac Project"><span class="icon">\u200b</span>'
        "#T234</a>, "
        '<a class="ext-link" href="http://hacks.example.org/intertrac/ticket%3A5" '
        'title="ticket:5 in Trac project th"><span class="icon">\u200b</span>#th5</a>, '
        "#x6 and #T7"
    )


def test_get_intertrac_url(context):
    from tracjo.wiki.formatter import Formatter

    formatter = Formatter(context)
    assert formatter.get_intertrac_url("trac", "ticket:1") == (
        "https://trac.edgewall.org/intertrac/ticket%3A1",
        "ticket:1 in The Trac Project",
    )
    assert formatter.get_intertrac_url("TRAC", "") == (
        "https://trac.edgewall.org/intertrac/",
        "The Trac Project",
    )
    assert formatter.get_intertrac_url("other", "ticket:1") is None
    config.set("intertrac", "other.url", "/projects/other")
    config.set("intertrac", "other.title", "The Other Project")
    assert formatter.get_intertrac_url("other", "wiki:Some Page") == (
        "/projects/other/intertrac/wiki%3ASome%20Page",
        "wiki:Some Page in The Other Project",
    )


def test_macro_provider(context):
    class Macros(Component, IWikiMacroProvider):
        def get_macros(self):
            return ["Inline", "Block", "Args"]

        def get_macro_description(self, name):
            return f"The {name} macro"

        def is_inline(self, content):
            return content != "block"

        def expand_macro(self, formatter, name, content, args=None):
            if name == "Args":
                return tag.pre(f"{content!r} {args!r} {formatter.flavor}")
            if name == "Block":
                return tag.div(content)
            return tag.b(content)

    registry.enable_component(Macros)

    assert format_to_html(context, "[[Inline(text)]]") == "<p>\n<b>text</b>\n</p>\n"
    assert format_to_html(context, "a [[Block(text)]] b") == (
        "<p>\na </p><div>text</div><p> b\n</p>\n"
    )
    assert format_to_html(context, "[[Args(a, b=c)]]") == (
        "<p>\n<pre>'a, b=c' None default</pre>\n</p>\n"
    )
    assert format_to_html(context, "[[Args]]") == (
        "<p>\n<pre>None None default</pre>\n</p>\n"
    )
    assert format_to_html(context, '{{{#!Args b=c d="e f" flag\na\n}}}') == (
        "<pre>'a\\n' {'b': 'c', 'd': 'e f', 'flag': True} default</pre>"
    )
    # in a single line, a macro is only expanded if it says it is inline
    assert format_to_oneliner(context, "[[Inline(text)]] [[Inline(block)]]") == (
        "<b>text</b> [[Inline(...)]]"
    )
    # case matters
    assert format_to_oneliner(context, "[[inline(text)]]") == (
        '<a class="forbidden wiki" title="no permission to view this wiki page">'
        "inline(text)</a>"
    )


def test_unknown_processor(context):
    assert format_to_html(context, "{{{#!NoSuchProcessor\ntext\n}}}") == (
        '<div class="system-message"><strong>Error: Failed to load processor '
        "<code>NoSuchProcessor</code></strong><pre>No macro or processor named "
        "'NoSuchProcessor' found</pre></div>"
    )


def test_html_processor_and_unsafe_content(context):
    text = '{{{#!html\n<script>alert("")</script><b onclick="x()">bold</b>\n}}}'
    assert format_to_html(context, text) == "<b>bold</b>\n"
    config.set("wiki", "render_unsafe_content", "true")
    assert format_to_html(context, text) == (
        '<script>alert("")</script><b onclick="x()">bold</b>\n'
    )
