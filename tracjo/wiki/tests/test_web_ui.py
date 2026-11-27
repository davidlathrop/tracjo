"""The wiki pages (``trac/wiki/tests/web_ui.py``), followed by tests of
what Trac only checks with its functional tests: the navigation items,
the plain text export, the timeline events and the search results."""

import io
import re
from datetime import timedelta

import pytest
from django.urls import resolve

from tracjo.core.config import config
from tracjo.core.resource import Resource
from tracjo.mimeview.api import Mimeview
from tracjo.perm.api import DefaultPermissionStore, PermissionCache, PermissionSystem
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import Chrome, web_context
from tracjo.web.testing import MockPerm, MockRequest
from tracjo.wiki.models import WikiPage
from tracjo.wiki.web_ui import DefaultWikiPolicy, WikiModule, wiki

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """The attachments of the pages are looked up there."""
    settings.MEDIA_ROOT = tmp_path / "files"


def make_request(**kwargs):
    """Return a request by somebody who is allowed everything, as the
    ``MockRequest`` of Trac's tests is when no user is named."""
    request = MockRequest(**kwargs)
    if "authname" not in kwargs:
        request.perm = MockPerm()
    return request


def dispatch(request):
    """Give the request to the view of the wiki pages (in Trac's tests:
    ``match_request``, then ``process_request``)."""
    match = resolve(request.path_info)
    assert match.func is wiki
    return match.func(request, *match.args, **match.kwargs)


def render(response):
    return response.render().content.decode("utf-8")


def insert_page(name, text=None, author="trac", comment="create page"):
    page = WikiPage.fetch(name)
    page.text = f"Contents for {name}\n" if text is None else text
    page.save_changes(author, comment)
    return page


# -- DefaultWikiPolicyTestCase


@pytest.fixture
def readonly_page():
    config.set(
        "trac", "permission_policies", "DefaultWikiPolicy,DefaultPermissionPolicy"
    )
    store = DefaultPermissionStore()
    store.grant_permission("user1", "WIKI_ADMIN")
    store.grant_permission("user2", "WIKI_DELETE")
    store.grant_permission("user2", "WIKI_MODIFY")
    store.grant_permission("user2", "WIKI_RENAME")
    page = WikiPage.fetch("SomePage")
    page.text = "This is a readonly page."
    page.readonly = 1
    page.save_changes("user", "readonly page added")
    return page


def test_user_with_wiki_admin_can_modify_readonly_page(readonly_page):
    """User with WIKI_ADMIN can modify a readonly page."""
    policy = DefaultWikiPolicy()
    perm_cache = PermissionCache("user1", readonly_page.resource)
    assert "WIKI_ADMIN" in perm_cache
    for perm in ("WIKI_DELETE", "WIKI_MODIFY", "WIKI_RENAME"):
        assert perm in perm_cache
        assert (
            policy.check_permission(
                perm, perm_cache.username, readonly_page.resource, perm_cache
            )
            is None
        )


def test_user_without_wiki_admin_cannot_modify_readonly_page(readonly_page):
    """User without WIKI_ADMIN cannot modify a readonly page."""
    policy = DefaultWikiPolicy()
    perm_cache = PermissionCache("user2", readonly_page.resource)
    assert "WIKI_ADMIN" not in perm_cache
    for perm in ("WIKI_DELETE", "WIKI_MODIFY", "WIKI_RENAME"):
        assert perm not in perm_cache
        assert (
            policy.check_permission(
                perm, perm_cache.username, readonly_page.resource, perm_cache
            )
            is False
        )


def test_readonly_flag_can_only_be_changed_by_wiki_admin(readonly_page):
    resource = readonly_page.resource
    assert "WIKI_CHANGE_READONLY" in PermissionCache("user1", resource)
    assert "WIKI_CHANGE_READONLY" not in PermissionCache("user2", resource)
    # other pages and other realms are none of the policy's business
    policy = DefaultWikiPolicy()
    perm_cache = PermissionCache("user2")
    assert policy.check_permission("WIKI_MODIFY", "user2", None, perm_cache) is None
    writable = insert_page("WritablePage").resource
    assert "WIKI_MODIFY" in PermissionCache("user2", writable)
    assert (
        policy.check_permission(
            "WIKI_MODIFY", "user2", Resource("ticket", 1), perm_cache
        )
        is None
    )


def test_without_the_policy_nobody_changes_the_readonly_flag(readonly_page):
    config.set("trac", "permission_policies", "DefaultPermissionPolicy")
    resource = readonly_page.resource
    assert "WIKI_CHANGE_READONLY" not in PermissionCache("user1", resource)
    assert "WIKI_MODIFY" in PermissionCache("user2", resource)


# -- WikiModuleTestCase


def _insert_templates():
    insert_page("PageTemplates/TheTemplate", "The template below /PageTemplates")
    insert_page("TheTemplate", "The template below /")


def test_invalid_post_request_raises_exception():
    req = make_request(method="POST")

    with pytest.raises(HTTPBadRequest):
        WikiModule().process_request(req)


def test_invalid_get_request_raises_exception():
    req = make_request(method="GET", args={"version": "a", "old_version": "1"})

    with pytest.raises(HTTPBadRequest) as excinfo:
        WikiModule().process_request(req)
    assert str(excinfo.value) == (
        "Invalid value for request argument <em>version</em>."
    )

    req = make_request(method="GET", args={"version": "2", "old_version": "a"})

    with pytest.raises(HTTPBadRequest) as excinfo:
        WikiModule().process_request(req)
    assert str(excinfo.value) == (
        "Invalid value for request argument <em>old_version</em>."
    )


def test_wiki_template_relative_path():
    _insert_templates()
    req = make_request(
        path_info="/wiki/NewPage",
        method="GET",
        args={"action": "edit", "page": "NewPage", "template": "TheTemplate"},
    )

    resp = WikiModule().process_request(req)

    assert resp.context_data["page"].text == "The template below /PageTemplates"


def test_wiki_template_absolute_path():
    _insert_templates()
    req = make_request(
        path_info="/wiki/NewPage",
        method="GET",
        args={"action": "edit", "page": "NewPage", "template": "/TheTemplate"},
    )

    resp = WikiModule().process_request(req)

    assert resp.context_data["page"].text == "The template below /"


def test_edit_action_with_empty_verion():
    """Universal edit button requires request with parameters string
    ?action=edit&version= and ?action=view&version= (#12937)
    """
    req = make_request(
        path_info="/wiki/NewPage",
        method="GET",
        args={"action": "view", "version": "", "page": "NewPage"},
    )

    resp = WikiModule().process_request(req)

    assert resp.template_name == "wiki_view.html"
    assert resp.context_data["version"] is None
    assert resp.context_data["page"].name == "NewPage"

    req = make_request(
        path_info="/wiki/NewPage",
        method="GET",
        args={"action": "edit", "version": "", "page": "NewPage"},
    )

    resp = WikiModule().process_request(req)

    assert resp.template_name == "wiki_edit.html"
    assert "version" not in resp.context_data
    assert resp.context_data["page"].name == "NewPage"


def test_wiki_page_path():
    for name in ("WikiStart", "Page", "Page/SubPage"):
        insert_page(name)

    def get_pagepath(path_info):
        content = _render_wiki_page(path_info)
        match = re.search(r'<div\s+id="pagepath"[^>]*>.*?</div>', content, re.DOTALL)
        return match and match.group(0)

    pagepath = get_pagepath("/wiki")
    assert ' href="/trac.cgi/wiki">wiki:</a>' in pagepath
    assert ' href="/trac.cgi/wiki/WikiStart"' in pagepath
    pagepath = get_pagepath("/wiki/Page")
    assert ' href="/trac.cgi/wiki">wiki:</a>' in pagepath
    assert ' href="/trac.cgi/wiki/Page"' in pagepath
    pagepath = get_pagepath("/wiki/Page/SubPage")
    assert ' href="/trac.cgi/wiki">wiki:</a>' in pagepath
    assert ' href="/trac.cgi/wiki/Page"' in pagepath
    assert ' href="/trac.cgi/wiki/Page/SubPage"' in pagepath


def test_delete_page():
    insert_page("SandBox", "Contents for SandBox")

    req = make_request(
        path_info="/wiki/SandBox",
        method="GET",
        args={"action": "delete", "version": "1"},
    )
    resp = dispatch(req)
    assert resp.template_name == "wiki_delete.html"
    assert "Are you sure you want to completely delete this page?" in render(resp)

    req = make_request(
        path_info="/wiki/SandBox", method="POST", args={"action": "delete"}
    )
    resp = dispatch(req)
    assert (resp.status_code, resp.url) == (302, "/wiki")
    assert "The page SandBox has been deleted." in req.chrome.get("notices")
    assert WikiPage.fetch("SandBox").exists is False


def _render_wiki_page(path_info):
    req = make_request(path_info=path_info, method="GET", script_name="/trac.cgi")
    resp = dispatch(req)
    assert resp.template_name == "wiki_view.html"
    return render(resp)


# -- the start page


def test_process_request_serves_the_start_page():
    insert_page("WikiStart", "Welcome")
    resp = WikiModule().process_request(make_request())
    assert resp.template_name == "wiki_view.html"
    assert resp.context_data["page"].name == "WikiStart"
    # the title of the page is the name of the project
    assert resp.context_data["title"] == ""
    assert resp.context_data["resourcepath_template"] == "wiki_page_path.html"


def test_the_site_root_shows_the_start_page(client):
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    insert_page("WikiStart", "Welcome to the ''start'' page")
    html = client.get("/").content.decode()
    assert "Welcome to the <em>start</em> page" in html
    assert html == client.get("/wiki").content.decode()
    assert html == client.get("/wiki/WikiStart").content.decode()


def test_page_names_are_normalized():
    for path, target in (
        ("/wiki/Page/", "/wiki/Page"),
        ("/wiki//Page", "/wiki/Page"),
        ("/wiki/Parent//Page///Sub/", "/wiki/Parent/Page/Sub"),
    ):
        resp = dispatch(make_request(path_info=path))
        assert (resp.status_code, resp.url) == (302, target)


# -- INavigationContributor, IPermissionRequestor


def test_navigation_items():
    module = WikiModule()
    req = make_request()
    assert module.get_active_navigation_item(req) == "wiki"
    items = {
        name: (cat, str(link)) for cat, name, link in module.get_navigation_items(req)
    }
    assert items == {
        "wiki": ("mainnav", '<a href="/wiki">Wiki</a>'),
        "help": ("metanav", '<a href="/wiki/TracGuide">Help/Guide</a>'),
    }

    req = make_request()
    req.prefs["accesskeys"] = "1"
    items = {name: str(link) for cat, name, link in module.get_navigation_items(req)}
    assert items["wiki"] == '<a accesskey="1" href="/wiki">Wiki</a>'
    assert items["help"] == '<a accesskey="6" href="/wiki/TracGuide">Help/Guide</a>'

    # without the permission to view the wiki, there is no way to it
    assert list(module.get_navigation_items(MockRequest())) == []
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    assert len(list(module.get_navigation_items(MockRequest()))) == 2


def test_navigation_items_are_in_the_chrome():
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    req = MockRequest(path_info="/wiki")
    nav = Chrome().get_navigation_items(req, WikiModule())
    assert [(item["name"], item["active"]) for item in nav["mainnav"]] == [
        ("wiki", True)
    ]
    assert "help" in [item["name"] for item in nav["metanav"]]


def test_permission_actions():
    system = PermissionSystem()
    assert {
        "WIKI_ADMIN",
        "WIKI_CREATE",
        "WIKI_DELETE",
        "WIKI_MODIFY",
        "WIKI_RENAME",
        "WIKI_VIEW",
    } <= set(system.get_actions())
    system.grant_permission("joe", "WIKI_ADMIN")
    assert system.get_user_permissions("joe") == dict.fromkeys(
        (
            "WIKI_ADMIN",
            "WIKI_CREATE",
            "WIKI_DELETE",
            "WIKI_MODIFY",
            "WIKI_RENAME",
            "WIKI_VIEW",
        ),
        True,
    )


def test_options():
    module = WikiModule()
    assert module.max_size == 262144
    assert module.default_edit_area_height == 20
    assert (module.START_PAGE, module.TITLE_INDEX_PAGE) == ("WikiStart", "TitleIndex")
    assert module.PAGE_TEMPLATES_PREFIX == "PageTemplates/"
    assert module.DEFAULT_PAGE_TEMPLATE == "DefaultPage"


# -- IContentConverter


def test_plain_text_conversion():
    conversions = Mimeview().get_supported_conversions("text/x-trac-wiki")
    assert [
        (c.key, c.name, c.extension, c.out_mimetype, c.quality) for c in conversions
    ] == [("txt", "Plain Text", "txt", "text/plain", 9)]
    assert WikiModule().convert_content(None, "text/x-trac-wiki", "= Text", "txt") == (
        "= Text",
        "text/plain;charset=utf-8",
    )


def test_format_txt_sends_the_wiki_text():
    insert_page("Some/Page", "= The ''text'' =\n")
    insert_page("Some/Page", "= The other text =\n")
    resp = dispatch(make_request(path_info="/wiki/Some/Page", args={"format": "txt"}))
    assert b"".join(resp.streaming_content) == b"= The other text =\n"
    assert resp["Content-Type"] == "text/plain;charset=utf-8"
    assert "Page.txt" in resp["Content-Disposition"]

    resp = dispatch(
        make_request(
            path_info="/wiki/Some/Page", args={"format": "txt", "version": "1"}
        )
    )
    assert b"".join(resp.streaming_content) == b"= The ''text'' =\n"


# -- ITimelineEventProvider


def test_timeline_filters():
    module = WikiModule()
    assert list(module.get_timeline_filters(make_request())) == [
        ("wiki", "Wiki changes")
    ]
    assert list(module.get_timeline_filters(MockRequest())) == []


def test_timeline_events():
    now = datetime_now(utc)
    page = WikiPage.fetch("TimelinePage")
    page.text = "one"
    page.save_changes("joe", "the ''first'' version", now - timedelta(hours=2))
    page.text = "two"
    page.save_changes("jane", "the second version", now - timedelta(hours=1))
    old = WikiPage.fetch("OldPage")
    old.text = "old"
    old.save_changes("joe", "long ago", now - timedelta(days=30))

    module = WikiModule()
    req = make_request()
    start, stop = now - timedelta(days=1), now
    assert list(module.get_timeline_events(req, start, stop, ["ticket"])) == []
    events = sorted(
        module.get_timeline_events(req, start, stop, ["wiki"]), key=lambda e: e[1]
    )
    assert [(kind, date, author) for kind, date, author, data in events] == [
        ("wiki", now - timedelta(hours=2), "joe"),
        ("wiki", now - timedelta(hours=1), "jane"),
    ]
    created, edited = events
    assert created[3] == (Resource("wiki", "TimelinePage", 1), "the ''first'' version")

    context = web_context(req)
    assert module.render_timeline_event(context, "url", created) == (
        "/wiki/TimelinePage?version=1"
    )
    assert str(module.render_timeline_event(context, "title", created)) == (
        "<em>TimelinePage</em> created"
    )
    assert str(module.render_timeline_event(context, "description", created)) == (
        "<p>\nthe <em>first</em> version\n</p>\n"
    )
    assert module.render_timeline_event(context, "url", edited) == (
        "/wiki/TimelinePage?version=2"
    )
    assert str(module.render_timeline_event(context, "title", edited)) == (
        "<em>TimelinePage</em> edited"
    )
    assert str(module.render_timeline_event(context, "description", edited)) == (
        "<p>\nthe second version\n</p>\n"
        ' (<a href="/wiki/TimelinePage?action=diff&amp;version=2">diff</a>)'
    )

    # the events of the pages that the user may not see are left out
    assert list(module.get_timeline_events(MockRequest(), start, stop, ["wiki"])) == []


def test_timeline_events_of_attachments():
    from tracjo.attachments.models import Attachment
    from tracjo.attachments.web_ui import AttachmentModule

    now = datetime_now(utc)
    insert_page("TimelinePage")
    attachment = Attachment.fetch("wiki", "TimelinePage")
    attachment.author = "joe"
    attachment.description = "a picture"
    attachment.insert("picture.png", io.BytesIO(b"x"), 1, now)

    module = WikiModule()
    req = make_request()
    start, stop = now - timedelta(minutes=1), now + timedelta(minutes=1)
    events = [
        event
        for event in module.get_timeline_events(req, start, stop, ["wiki"])
        if event[0] == "attachment"
    ]
    assert len(events) == 1
    _kind, date, author, data, provider = events[0]
    assert (date, author) == (now, "joe")
    assert data == (
        Resource("wiki", "TimelinePage").child("attachment", "picture.png"),
        "a picture",
    )
    assert provider is AttachmentModule()


# -- ISearchSource


def test_search_filters():
    module = WikiModule()
    assert list(module.get_search_filters(make_request())) == [("wiki", "Wiki")]
    assert list(module.get_search_filters(MockRequest())) == []


def test_search_results():
    page = insert_page("SearchPage", "The quick brown fox", author="joe")
    page.text = "jumps over the lazy dog"
    page.save_changes("jane", "second version")
    insert_page("OtherPage", "A quick note about dogs", author="joe")

    module = WikiModule()
    req = make_request()
    assert list(module.get_search_results(req, ["quick"], ["ticket"])) == []

    # only the latest version of a page is searched
    results = list(module.get_search_results(req, ["quick"], ["wiki"]))
    assert [
        (href, title, author, excerpt) for href, title, _, author, excerpt in results
    ] == [
        (
            "/wiki/OtherPage",
            "OtherPage: A quick note about dogs",
            "joe",
            "A quick note about dogs",
        )
    ]
    assert results[0][2] == WikiPage.fetch("OtherPage").time

    # every term must be found: in the name, the author or the text
    results = list(module.get_search_results(req, ["DOG", "jane"], ["wiki"]))
    assert [result[0] for result in results] == ["/wiki/SearchPage"]
    results = list(module.get_search_results(req, ["page"], ["wiki"]))
    assert sorted(result[0] for result in results) == [
        "/wiki/OtherPage",
        "/wiki/SearchPage",
    ]

    # the pages that the user may not see are left out
    assert list(module.get_search_results(MockRequest(), ["quick"], ["wiki"])) == []


def test_search_results_of_attachments():
    from tracjo.attachments.models import Attachment

    insert_page("SearchPage", "nothing to see")
    attachment = Attachment.fetch("wiki", "SearchPage")
    attachment.author = "joe"
    attachment.description = "the blueprint of the machine"
    attachment.insert("plan.txt", io.BytesIO(b"x"), 1)

    results = list(
        WikiModule().get_search_results(make_request(), ["blueprint"], ["wiki"])
    )
    assert [(href, author) for href, _title, _date, author, _excerpt in results] == [
        ("/attachment/wiki/SearchPage/plan.txt", "joe")
    ]
