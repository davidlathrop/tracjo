"""The chrome: what pages add to their head, navigation, authors and
dates (``trac/web/tests/chrome.py``).

Trac's ``Chrome`` also loads and renders the templates, with Jinja2;
Tracjo's views return Django's ``TemplateResponse`` and leave both to
Django's template engine, whose cached loader keeps the loaded templates.
The tests of ``ChromeTemplateRenderingTestCase`` that call
``Chrome.load_template``, ``render_template_string`` and
``render_template`` are therefore not ported; what scripts added while a
page renders become is checked in ``test_views.py``.
"""

from datetime import timedelta

import pytest
from django.utils.functional import lazy

from tracjo.accounts.models import User
from tracjo.contrib.perm.testing import enable_authz_permpolicy
from tracjo.core.components import Component, registry
from tracjo.core.config import ConfigurationError, config
from tracjo.core.resource import Resource
from tracjo.core.signals import environment_created
from tracjo.perm.api import IPermissionRequestor, PermissionSystem
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.utils.html import Fragment, tag
from tracjo.web.api import INavigationContributor, IRequestHandler
from tracjo.web.chrome import (
    Chrome,
    accesskey,
    add_ctxtnav,
    add_link,
    add_meta,
    add_notice,
    add_script,
    add_script_data,
    add_stylesheet,
    add_warning,
    auth_link,
    chrome_info_script,
    prevnext_nav,
    web_context,
)
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


@pytest.fixture
def req():
    request = MockRequest()
    # start from a clean slate, without the default links and scripts
    request.chrome.update(links={}, scripts=[], script_data={})
    request.chrome.pop("linkset", None)
    request.chrome.pop("scriptset", None)
    return request


# -- adding to the chrome (Trac's ChromeTestCase)


def test_add_meta(req):
    add_meta(req, "Jim Smith", name="Author", scheme="test", lang="en-us")
    add_meta(req, "Tue, 20 Aug 1996 14:25:27 GMT", http_equiv="Expires")
    metas = req.chrome["metas"]
    assert len(metas) == 2
    assert metas[0] == {
        "content": "Jim Smith",
        "http-equiv": None,
        "name": "Author",
        "scheme": "test",
        "lang": "en-us",
        "xml:lang": "en-us",
    }
    assert metas[1]["http-equiv"] == "Expires"


def test_add_link_simple(req):
    add_link(req, "start", "/trac/wiki")
    assert req.chrome["links"]["start"][0]["href"] == "/trac/wiki"


def test_add_link_advanced(req):
    add_link(req, "start", "/trac/wiki", "Start page", "text/html", "home")
    link = req.chrome["links"]["start"][0]
    assert link["href"] == "/trac/wiki"
    assert link["title"] == "Start page"
    assert link["type"] == "text/html"
    assert link["class"] == "home"


def test_add_link_is_unique(req):
    add_link(req, "up", "/trac/wiki")
    add_link(req, "up", "/trac/wiki")
    add_link(req, "next", "/trac/wiki")
    assert len(req.chrome["links"]["up"]) == 1
    assert len(req.chrome["links"]["next"]) == 1


def test_add_script(req):
    add_script(req, "common/js/trac.js")
    add_script(req, "common/js/trac.js")
    add_script(req, "http://example.com/trac.js")
    add_script(req, "//example.com/trac.js")
    add_script(req, "/dynamic.js")
    add_script(req, "plugin/js/plugin.js", mimetype="text/x-custom")
    scripts = req.chrome["scripts"]
    assert [script["attrs"]["src"] for script in scripts] == [
        "/chrome/common/js/trac.js",
        "http://example.com/trac.js",
        "//example.com/trac.js",
        "/dynamic.js",
        "/chrome/plugin/js/plugin.js",
    ]
    assert "type" not in scripts[0]["attrs"]
    assert scripts[4]["attrs"]["type"] == "text/x-custom"


def test_add_script_data(req):
    add_script_data(req, {"var1": 1, "var2": "Testing"})
    add_script_data(req, var2="More testing", var3=3)
    assert req.chrome["script_data"] == {"var1": 1, "var2": "More testing", "var3": 3}


def test_add_stylesheet(req):
    add_stylesheet(req, "common/css/trac.css")
    add_stylesheet(req, "common/css/trac.css")
    add_stylesheet(req, "https://example.com/trac.css")
    add_stylesheet(req, "//example.com/trac.css")
    add_stylesheet(req, "/dynamic.css")
    add_stylesheet(req, "plugin/css/plugin.css")
    links = req.chrome["links"]["stylesheet"]
    assert [link["href"] for link in links] == [
        "/chrome/common/css/trac.css",
        "https://example.com/trac.css",
        "//example.com/trac.css",
        "/dynamic.css",
        "/chrome/plugin/css/plugin.css",
    ]
    assert links[0]["type"] == "text/css"


def test_add_stylesheet_media(req):
    add_stylesheet(req, "foo.css", media="print")
    assert req.chrome["links"]["stylesheet"][0]["media"] == "print"


def test_add_warning_is_unique(req):
    add_warning(req, "This is a warning.")
    add_warning(req, "This is a warning.")
    add_warning(req, "This is a %s", "warning.")
    assert req.chrome["warnings"] == ["This is a warning."]
    assert [str(message) for message in req._messages] == ["This is a warning."]


def test_add_notice_is_unique(req):
    add_notice(req, "This is a notice.")
    add_notice(req, "This is a notice.")
    assert req.chrome["notices"] == ["This is a notice."]


def test_add_warning_escapes_markup(req):
    add_warning(req, "<script>alert(1);</script>")
    add_warning(req, tag.b("bold & <safe>"))
    assert req.chrome["warnings"] == [
        "&lt;script&gt;alert(1);&lt;/script&gt;",
        "<b>bold &amp; &lt;safe&gt;</b>",
    ]


def test_add_notice_escapes_markup(req):
    add_notice(req, "<b>%s</b>", "&")
    assert req.chrome["notices"] == ["&lt;b&gt;&amp;&lt;/b&gt;"]


def test_add_ctxtnav_and_prevnext_nav(req):
    add_ctxtnav(req, "History", "/wiki/Page?action=history", "Show history")
    add_ctxtnav(req, tag.b("Plain"))
    assert [str(item) for item in req.chrome["ctxtnav"]] == [
        '<a href="/wiki/Page?action=history" title="Show history">History</a>',
        "<b>Plain</b>",
    ]

    req.chrome["ctxtnav"] = []
    prevnext_nav(req, "Previous", "Next", "Up")
    assert req.chrome["ctxtnav"] == []

    add_link(req, "prev", "/ticket/1", "Ticket #1")
    add_link(req, "up", "/query", "Back to query")
    prevnext_nav(req, "Previous Ticket", "Next Ticket", "Back to Query")
    assert [str(item) for item in req.chrome["ctxtnav"]] == [
        '<span>&larr; <a class="prev" href="/ticket/1" title="Ticket #1">'
        "Previous Ticket</a></span>",
        '<a href="/query" title="Back to query">Back to Query</a>',
        '<span class="missing">Next Ticket &rarr;</span>',
    ]


def test_default_links():
    request = MockRequest()
    links = request.chrome["links"]
    assert links["start"][0]["href"] == "/wiki"
    assert links["search"][0]["href"] == "/search"
    assert links["help"][0]["href"] == "/wiki/TracGuide"
    assert links["stylesheet"][0]["href"] == "/chrome/common/css/trac.css"
    assert [script["attrs"]["src"] for script in request.chrome["scripts"]] == [
        "/chrome/common/js/jquery.js",
        "/chrome/common/js/babel.js",
        "/chrome/common/js/trac.js",
        "/chrome/common/js/search.js",
        "/chrome/common/js/folding.js",
    ]


def test_javascript_messages_follow_the_language():
    request = MockRequest(language="fr")
    scripts = [script["attrs"]["src"] for script in request.chrome["scripts"]]
    assert "/chrome/common/js/messages/fr.js" in scripts
    request = MockRequest(language="pt_BR")
    scripts = [script["attrs"]["src"] for script in request.chrome["scripts"]]
    assert "/chrome/common/js/messages/pt_BR.js" in scripts


def test_jquery_location_option():
    config.set("trac", "jquery_location", "https://cdn.example.org/jquery.js")
    config.save()
    request = MockRequest()
    assert (
        request.chrome["scripts"][0]["attrs"]["src"]
        == "https://cdn.example.org/jquery.js"
    )


def test_htdocs_location():
    request = MockRequest()
    assert request.chrome["htdocs_location"] == "/chrome/common/"
    config.set("trac", "htdocs_location", "https://static.example.org/trac")
    config.save()
    request = MockRequest()
    assert request.chrome["htdocs_location"] == "https://static.example.org/trac/"
    links = request.chrome["links"]["stylesheet"]
    assert links[0]["href"] == "https://static.example.org/trac/css/trac.css"


def test_logo():
    chrome = Chrome()
    request = MockRequest()

    # Verify that no logo data is put in the chrome if no logo is configured
    config.set("header_logo", "src", "")
    assert "src" not in chrome.get_logo_data(request.href, request.abs_href)

    # Test with a relative path to the logo image
    config.set("header_logo", "src", "foo.png")
    logo = chrome.get_logo_data(request.href, request.abs_href)
    assert logo["src"] == "/chrome/common/foo.png"
    assert logo["src_abs"] == "http://testserver/chrome/common/foo.png"

    # Test with a location in project htdocs
    config.set("header_logo", "src", "site/foo.png")
    logo = chrome.get_logo_data(request.href, request.abs_href)
    assert logo["src"] == "/chrome/site/foo.png"
    assert logo["src_abs"] == "http://testserver/chrome/site/foo.png"

    # Test with a server-relative path to the logo image
    config.set("header_logo", "src", "/img/foo.png")
    logo = chrome.get_logo_data(request.href, request.abs_href)
    assert logo["src"] == logo["src_abs"] == "/img/foo.png"

    # Test with an absolute path to the logo image
    config.set("header_logo", "src", "http://www.example.org/foo.png")
    config.set("header_logo", "width", "100")
    config.set("header_logo", "link", "http://www.example.org/")
    logo = chrome.get_logo_data(request.href, request.abs_href)
    assert logo["src"] == logo["src_abs"] == "http://www.example.org/foo.png"
    assert logo["width"] == 100
    assert logo["height"] is None
    assert logo["link"] == "http://www.example.org/"


def test_icon_links():
    chrome = Chrome()
    request = MockRequest()

    # No icon set in config, so no icon links
    config.set("project", "icon", "")
    assert chrome.get_icon_data(request) == {}

    # Relative URL for icon config option
    config.set("project", "icon", "foo.ico")
    icon = chrome.get_icon_data(request)
    assert icon["src"] == "/chrome/common/foo.ico"
    assert icon["abs_src"] == "http://testserver/chrome/common/foo.ico"

    # URL relative to the server root for icon config option
    config.set("project", "icon", "/favicon.ico")
    icon = chrome.get_icon_data(request)
    assert icon["src"] == icon["abs_src"] == "/favicon.ico"

    # Absolute URL for icon config option
    config.set("project", "icon", "http://example.com/favicon.ico")
    icon = chrome.get_icon_data(request)
    assert icon["src"] == icon["abs_src"] == "http://example.com/favicon.ico"
    assert icon["mimetype"] in ("image/x-icon", "image/vnd.microsoft.icon")


def test_icon_link_comes_before_the_links_of_the_handler():
    # Trac links the icon when it prepares the chrome, so the <link> comes
    # before those that the handler adds.
    request = MockRequest()
    add_link(request, "alternate", "/wiki/WikiStart?format=txt", "Plain Text")
    rels = list(request.chrome["links"])
    assert rels.index("stylesheet") < rels.index("icon") < rels.index("alternate")
    assert request.chrome["icon"]["src"] == "/chrome/common/trac.ico"


def test_accesskey_and_auth_link():
    request = MockRequest()
    assert accesskey(request, "f") is None
    request.prefs["accesskeys"] = "1"
    assert accesskey(request, "f") == "f"
    assert auth_link(request, "/timeline") == "/timeline"
    assert auth_link(MockRequest(authname="joe"), "/timeline") == (
        "/login?next=%2Ftimeline"
    )


def test_web_context():
    request = MockRequest()
    context = web_context(request)
    assert context.href is request.href
    assert context.perm.username == request.perm.username
    assert context.perm._cache is request.perm._cache
    assert context.req is request
    context = web_context(request, "wiki", "WikiStart", absurls=True)
    assert context.resource == Resource("wiki", "WikiStart")
    assert context.href is request.abs_href
    assert context.perm._resource == Resource("wiki", "WikiStart")
    assert web_context(None).perm is None


def test_cc_list():
    chrome = Chrome()
    assert chrome.cc_list("u1@example.org,,u2@example.org, u3; u4 ;") == [
        "u1@example.org",
        "u2@example.org",
        "u3",
        "u4",
    ]
    assert chrome.cc_list("") == []
    assert chrome.cc_list(None) == []


def test_cc_list_is_empty():
    """Empty list is returned when input is `None` or empty."""
    chrome = Chrome()
    assert chrome.cc_list(None) == []
    assert chrome.cc_list("") == []
    assert chrome.cc_list([]) == []


# -- the date and time pickers (Chrome.add_jquery_ui)


def _get_jquery_ui_script_data(lc_time):
    req = MockRequest(language="en_US", lc_time=lc_time)
    Chrome().add_jquery_ui(req)
    return req.chrome["script_data"]["jquery_ui"]


def test_add_jquery_ui_is_iso8601():
    data = _get_jquery_ui_script_data("iso8601")
    assert {"value": -60, "label": "-01:00"} in data["timezone_list"]
    assert {"value": 0, "label": "+00:00"} in data["timezone_list"]
    assert {"value": 60, "label": "+01:00"} in data["timezone_list"]


def test_add_jquery_ui_default_format():
    data = _get_jquery_ui_script_data(None)
    assert data["timezone_list"] is None


def test_add_jquery_ui_first_week_day():
    def first_week_day(locale, lc_time, languages):
        """The first day of the week for a user whose language is
        `locale`, with the date format `lc_time` (``'iso8601'`` or that of
        the language) and a browser asking for `languages`."""
        headers = {"accept-language": ",".join(languages)} if languages else None
        req = MockRequest(language=locale, lc_time=lc_time, headers=headers)
        Chrome().add_jquery_ui(req)
        return req.chrome["script_data"]["jquery_ui"]["first_week_day"]

    assert first_week_day(None, None, None) == 0
    assert first_week_day(None, "iso8601", None) == 1
    assert first_week_day("en_US", None, []) == 0
    assert first_week_day("en_US", "iso8601", []) == 1
    assert first_week_day("ja", None, []) == 0
    assert first_week_day("ja", None, ["ja", "ja-jp"]) == 0
    assert first_week_day("de", None, []) == 1
    assert first_week_day("de", None, ["de", "de-de"]) == 1
    assert first_week_day("fr", None, []) == 1
    assert first_week_day("fr", None, ["fr", "fr-fr"]) == 1
    assert first_week_day("fr", None, ["fr", "fr-ca"]) == 0
    # invalid locale identifier (#12408)
    assert first_week_day("fr", None, ["fr", "fr-"]) == 1
    assert first_week_day("fr", None, ["fr", "fr-", "fr-ca"]) == 0


def test_add_jquery_ui_timezone_list_has_default_timezone():
    chrome = Chrome()

    def verify_tzprops(lc_time, tz, tz_default, tz_label):
        req = MockRequest(language="en_US", lc_time=lc_time, tz=tz)
        chrome.add_jquery_ui(req)
        data = req.chrome["script_data"]["jquery_ui"]
        assert data["default_timezone"] == tz_default
        if tz_label is not None:
            assert {"value": tz_default, "label": tz_label} in data["timezone_list"]

    verify_tzprops("iso8601", "UTC", 0, "+00:00")
    verify_tzprops(None, "UTC", 0, None)
    verify_tzprops("iso8601", "GMT -7:00", -420, "-07:00")
    verify_tzprops(None, "GMT -7:00", -420, None)
    verify_tzprops("iso8601", "GMT +4:00", 240, "+04:00")
    verify_tzprops(None, "GMT +4:00", 240, None)
    # must use timezones which does not use DST
    verify_tzprops("iso8601", "Pacific/Guam", 600, "+10:00")
    verify_tzprops(None, "Pacific/Guam", 600, None)
    verify_tzprops("iso8601", "Africa/Monrovia", 0, "+00:00")
    verify_tzprops(None, "Africa/Monrovia", 0, None)
    verify_tzprops("iso8601", "America/Panama", -300, "-05:00")
    verify_tzprops(None, "America/Panama", -300, None)


# -- static resources (Trac's ChromeTestCase2): Django's static files views
#    serve them, the directories of `[inherit] htdocs_dir` (/chrome/shared/)
#    and of the environment's htdocs (/chrome/site/) being STATICFILES_DIRS.


def test_malicious_filename_raises(client, settings, tmp_path):
    (tmp_path / "htdocs").mkdir()
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "trac.ini").write_text("[trac]\nsecret = yes\n")
    settings.STATICFILES_DIRS = [("site", tmp_path / "htdocs")]
    for path in ("/chrome/site/../conf/trac.ini", "/chrome/site/../../conf/trac.ini"):
        response = client.get(path)
        assert response.status_code in (400, 404)  # Trac: TracError
        assert b"secret" not in response.content


def test_empty_shared_htdocs_dir_raises_file_not_found(client, settings):
    assert not any(
        isinstance(entry, tuple) and entry[0] == "shared"
        for entry in settings.STATICFILES_DIRS
    )
    assert client.get("/chrome/shared/trac_logo.png").status_code == 404


def test_shared_htdocs_dir_file_is_found(client, settings, tmp_path):
    shared_htdocs_dir = tmp_path / "chrome" / "shared"
    shared_htdocs_dir.mkdir(parents=True)
    (shared_htdocs_dir / "trac_logo.png").write_bytes(b"PNG")
    settings.STATICFILES_DIRS = [("shared", shared_htdocs_dir)]
    response = client.get("/chrome/shared/trac_logo.png")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"PNG"


def test_permission_requestor():
    assert Chrome().get_permission_actions() == ["EMAIL_VIEW"]
    assert "EMAIL_VIEW" in PermissionSystem().get_actions()


def test_invalid_default_dateinfo_format_raises_exception():
    config.set("trac", "default_dateinfo_format", "ābšolute")
    with pytest.raises(ConfigurationError):
        _ = Chrome().default_dateinfo_format


def test_environment_created_sets_the_navigation_order(tmp_path, settings):
    settings.TRACJO_ENV_DIR = tmp_path
    (tmp_path / "templates").mkdir()
    environment_created.send(sender=None, default_data=True)
    assert config.getfloat("mainnav", "wiki.order") == 1.0
    assert config.getfloat("mainnav", "admin.order") == 8.0
    assert config.getfloat("metanav", "about.order") == 5.0
    sample = (tmp_path / "templates" / "site_head.html.sample").read_text()
    assert "rename the file to site_head.html" in sample
    assert "{% static 'site/style.css' %}" in sample
    assert (tmp_path / "templates" / "site_footer.html.sample").exists()


# -- navigation (Trac's NavigationContributorTestCase and
#    NavigationCustomizationTestCase)


@pytest.fixture
def contributors():
    class TestNavigationContributor1(Component, INavigationContributor):
        def get_active_navigation_item(self, request):
            return "test1"

        def get_navigation_items(self, request):
            yield "metanav", "test1", tag.a("Test 1", href=request.href.test("1"))

    class TestNavigationContributor2(
        Component, INavigationContributor, IPermissionRequestor
    ):
        def get_active_navigation_item(self, request):
            return "test2"

        def get_permission_actions(self):
            return ["TEST2_VIEW"]

        def get_navigation_items(self, request):
            if "TEST2_VIEW" in request.perm:
                yield "metanav", "test2", tag.a("Test 2", href=request.href.test("2"))

    class TestNavigationContributor3(
        Component, INavigationContributor, IPermissionRequestor, IRequestHandler
    ):
        def get_permission_actions(self):
            return ["TEST3_VIEW"]

        def get_active_navigation_item(self, request):
            return "test3"

        def get_navigation_items(self, request):
            yield "mainnav", "test3", tag.a("Test 3", href=request.href.test("3"))

    classes = (
        TestNavigationContributor1,
        TestNavigationContributor2,
        TestNavigationContributor3,
    )
    for cls in classes:
        registry.enable_component(cls)
    PermissionSystem().grant_permission("anonymous", "TEST2_VIEW")
    return classes


def nav(request, handler=None):
    return Chrome().get_navigation_items(request, handler)


def names(items):
    return [item["name"] for item in items if item["name"].startswith("test")]


def find(items, name):
    return next(item for item in items if item["name"] == name)


def test_nav_contributor(contributors):
    items = nav(MockRequest())
    assert find(items["metanav"], "test1") == {
        "name": "test1",
        "label": find(items["metanav"], "test1")["label"],
        "active": False,
    }
    assert str(find(items["metanav"], "test1")["label"]) == (
        '<a href="/test/1">Test 1</a>'
    )


def test_nav_contributor_active(contributors):
    handler = contributors[0]()
    items = nav(MockRequest(), handler)
    assert find(items["metanav"], "test1")["active"] is True
    assert find(items["metanav"], "test2")["active"] is False


def test_navigation_item_customization(contributors):
    config.set("metanav", "test1.label", "Custom Test")
    config.set("metanav", "test1.href", "/custom/path")
    items = nav(MockRequest(script_name="/trac"))
    assert str(find(items["metanav"], "test1")["label"]) == (
        '<a href="/trac/custom/path">Custom Test</a>'
    )


def test_attributes_preserved_in_navigation_item():
    class WithAttributes(Component, INavigationContributor):
        def get_navigation_items(self, request):
            yield (
                "mainnav",
                "test",
                tag.a("Test", href="/t", target="blank", accesskey="t"),
            )

    registry.enable_component(WithAttributes)
    config.set("mainnav", "test.label", "Renamed")
    items = nav(MockRequest())
    assert str(find(items["mainnav"], "test")["label"]) == (
        '<a accesskey="t" href="/t" target="blank">Renamed</a>'
    )


def test_explicit_ordering(contributors):
    config.set("metanav", "test1.order", 2)
    config.set("metanav", "test2.order", 1)
    assert names(nav(MockRequest())["metanav"]) == ["test2", "test1"]


def test_partial_explicit_ordering(contributors):
    config.set("metanav", "test2.order", 1)
    assert names(nav(MockRequest())["metanav"]) == ["test2", "test1"]


def test_implicit_ordering(contributors):
    """When not specified, ordering is alphabetical."""
    config.set("metanav", "foo.order", 1)
    config.set("metanav", "bar.order", 2)
    assert names(nav(MockRequest())["metanav"]) == ["test1", "test2"]


def test_add_new_item(contributors):
    config.set("metanav", "tracguide", "enabled")
    config.set("metanav", "tracguide.href", "/wiki/TracGuide")
    config.set("metanav", "tracguide.label", "Trac Guide")
    config.set("mainnav", "google", "enabled")
    config.set("mainnav", "google.href", "https://google.com")
    items = nav(MockRequest(script_name="/trac"))
    assert str(find(items["mainnav"], "google")["label"]) == (
        '<a href="https://google.com">google</a>'
    )
    assert str(find(items["metanav"], "tracguide")["label"]) == (
        '<a href="/trac/wiki/TracGuide">Trac Guide</a>'
    )


def test_move_metanav_to_mainnav(contributors):
    config.set("mainnav", "test1", "enabled")
    config.set("metanav", "test3", "enabled")
    items = nav(MockRequest(), contributors[2]())
    assert "test1" in names(items["mainnav"])
    assert "test1" not in names(items["metanav"])
    test3 = find(items["metanav"], "test3")
    assert test3["active"] is True
    assert str(test3["label"]) == '<a href="/test/3">Test 3</a>'
    assert "test3" not in names(items["mainnav"])


def test_disable_items(contributors):
    config.set("mainnav", "test3", "disabled")
    config.set("metanav", "test1", "disabled")
    items = nav(MockRequest())
    assert names(items["mainnav"]) == []
    assert names(items["metanav"]) == ["test2"]


def test_permission_attribute(contributors):
    config.set("metanav", "test1.permission", "TEST3_VIEW")
    assert "test1" not in names(nav(MockRequest())["metanav"])
    PermissionSystem().grant_permission("joe", "TEST3_VIEW")
    assert "test1" in names(nav(MockRequest(authname="joe"))["metanav"])


def test_contributor_without_permission_adds_nothing(contributors):
    PermissionSystem().revoke_permission("anonymous", "TEST2_VIEW")
    assert names(nav(MockRequest())["metanav"]) == ["test1"]


def test_active_highlighting_of_configured_items(contributors):
    config.set("mainnav", "google", "enabled")
    config.set("mainnav", "google.href", "/some/page")
    items = nav(MockRequest(path_info="/some/page"))
    assert find(items["mainnav"], "google")["active"] is True
    items = nav(MockRequest(path_info="/other"))
    assert find(items["mainnav"], "google")["active"] is False


def test_active_highlighting(contributors):
    """The navigation item matching the path is highlighted as active."""
    config.set("mainnav", "test4", "enabled")
    config.set("mainnav", "test4.href", "/test/3/1")
    handler = contributors[2]()

    def mainnav(path_info):
        items = nav(MockRequest(path_info=path_info), handler)["mainnav"]
        return [item for item in items if item["name"].startswith("test")]

    items = mainnav("/test/3")
    assert len(items) == 2
    assert str(items[0]["name"]) == "test3"
    assert items[0]["active"] is True
    assert str(items[1]["name"]) == "test4"
    assert items[1]["active"] is False

    items = mainnav("/test/3/1")
    assert len(items) == 2
    assert str(items[0]["name"]) == "test3"
    assert items[0]["active"] is False
    assert str(items[1]["name"]) == "test4"
    assert items[1]["active"] is True


def test_lazyproxy_items():
    """Lazy labels (Babel's ``LazyProxy`` in Trac, Django's lazy objects
    here) are navigation items like the others."""

    class TestNavigationContributor1(Component, INavigationContributor):
        def get_active_navigation_item(self, request):
            return None

        def get_navigation_items(self, request):
            yield "metanav", "test1", lazy(lambda: "Test 1", str)()
            yield "metanav", "test2", lazy(tag, Fragment)("Test ", tag.b("2"))

    registry.enable_component(TestNavigationContributor1)
    metanav = [
        item
        for item in nav(MockRequest())["metanav"]
        if item["name"].startswith("test")
    ]
    assert metanav[0] == {"name": "test1", "label": "Test 1", "active": False}
    assert metanav[1]["name"] == "test2"
    assert str(metanav[1]["label"]) == "Test <b>2</b>"
    assert metanav[1]["active"] is False
    assert len(metanav) == 2


def test_failing_contributor_is_skipped_with_a_warning(contributors):
    class Broken(Component, INavigationContributor):
        def get_navigation_items(self, request):
            raise RuntimeError("no nav for you")

    registry.enable_component(Broken)
    request = MockRequest()
    items = nav(request)
    assert "test1" in names(items["metanav"])
    assert request.chrome["warnings"] == [
        "Broken failed with RuntimeError: no nav for you"
    ]


def test_login_module_navigation():
    items = nav(MockRequest())["metanav"]
    assert str(find(items, "login")["label"]) == '<a href="/login">Login</a>'
    assert "logout" not in [item["name"] for item in items]

    items = nav(MockRequest(authname="joe"))["metanav"]
    assert str(find(items, "login")["label"]) == (
        'logged in as <span class="trac-author-user">joe</span>'
    )
    logout = str(find(items, "logout")["label"])
    assert logout.startswith('<form action="/logout" class="trac-logout" id="logout"')
    assert 'name="csrfmiddlewaretoken"' in logout
    assert find(nav(MockRequest())["metanav"], "about")


# -- authors (Trac's FormatAuthorTestCase and AuthorInfoTestCase)


@pytest.fixture
def users():
    User.objects.create(username="user1", name="User One", email="user1@example.org")
    User.objects.create(username="user2", email="user2@example.org")
    system = PermissionSystem()
    system.grant_permission("user2", "EMAIL_VIEW")
    return Chrome()


def test_format_author_special_subjects(users):
    request = MockRequest()
    assert users.format_author(request, "anonymous") == "anonymous"
    assert users.format_author(request, "") == "(none)"
    assert users.format_author(request, None) == "(none)"
    assert users.format_author(None, "anonymous") == "anonymous"


def test_format_author_obfuscates_addresses(users):
    reader = MockRequest(authname="user1")
    admin = MockRequest(authname="user2")
    assert users.format_author(reader, "who@example.org") == "who@…"
    assert users.format_author(admin, "who@example.org") == "who@example.org"
    assert users.format_author(None, "who@example.org") == "who@…"
    assert users.format_author(reader, "Jim <who@example.org>") == "Jim <who@…>"
    # explicit control
    assert users.format_author(reader, "who@example.org", show_email=True) == (
        "who@example.org"
    )
    assert users.format_author(admin, "who@example.org", show_email=False) == "who@…"


def test_format_author_show_email_addresses(users):
    config.set("trac", "show_email_addresses", "true")
    assert users.format_author(MockRequest(), "who@example.org") == "who@example.org"
    assert users.format_author(None, "who@example.org") == "who@example.org"


def test_format_author_show_full_names(users):
    request = MockRequest()
    assert users.format_author(request, "user1") == "User One"
    assert users.format_author(request, "user2") == "user2"
    assert users.format_author(request, "stranger") == "stranger"
    config.set("trac", "show_full_names", "false")
    assert users.format_author(request, "user1") == "user1"


@pytest.fixture
def authz_users(users, tmp_path):
    """The permissions of Trac's ``FormatAuthorTestCase`` and
    ``AuthorInfoTestCase``: ``user1`` has ``EMAIL_VIEW``, ``user2`` has it
    on ``WikiStart`` only, through `AuthzPolicy`."""
    system = PermissionSystem()
    system.revoke_permission("user2", "EMAIL_VIEW")
    system.grant_permission("user1", "EMAIL_VIEW")
    config.set("trac", "permission_policies", "AuthzPolicy, DefaultPermissionPolicy")
    enable_authz_permpolicy(
        """
        [wiki:WikiStart]
        user2 = EMAIL_VIEW
        [wiki:TracGuide]
        user2 =
        """,
        directory=tmp_path,
    )
    return users


def test_format_author_email_view_for_resource(authz_users):
    request = MockRequest(authname="user2")
    address = "user@domain.com"
    format_author = authz_users.format_author
    assert format_author(request, address, Resource("wiki", "WikiStart")) == address
    assert format_author(request, address, Resource("wiki", "TracGuide")) == ("user@…")
    assert format_author(request, address) == "user@…"


def test_authorinfo_email_view_for_resource(authz_users):
    request = MockRequest(authname="user2")
    address = "user@domain.com"

    def authorinfo(page):
        return str(
            authz_users.authorinfo(request, address, resource=Resource("wiki", page))
        )

    assert authorinfo("WikiStart") == '<span class="trac-author">user@domain.com</span>'
    assert authorinfo("TracGuide") == '<span class="trac-author">user@…</span>'
    assert str(authz_users.authorinfo_short(address)) == (
        '<span class="trac-author">user</span>'
    )


def test_format_emails(users):
    request = MockRequest(authname="user1")
    value = "user1, other@example.org; user2"
    assert users.format_emails(request, value) == "User One, other@…, user2"
    assert users.format_emails(MockRequest(authname="user2"), value, sep=" | ") == (
        "User One | other@example.org | user2"
    )
    assert users.format_emails(None, "") == ""


def test_authorinfo(users):
    request = MockRequest(authname="user1")
    assert str(users.authorinfo(request, "anonymous")) == (
        '<span class="trac-author-anonymous">anonymous</span>'
    )
    assert str(users.authorinfo(request, "")) == (
        '<span class="trac-author-none">(none)</span>'
    )
    assert str(users.authorinfo(request, "user1")) == (
        '<span class="trac-author-user">User One</span>'
    )
    assert str(users.authorinfo(request, "who@example.org")) == (
        '<span class="trac-author">who@…</span>'
    )
    assert str(users.authorinfo(None, "<b>")) == (
        '<span class="trac-author">&lt;b&gt;</span>'
    )


def test_authorinfo_with_email_map(users):
    request = MockRequest(authname="user2")
    assert users.get_email_map() == {}
    config.set("trac", "show_email_addresses", "true")
    email_map = users.get_email_map()
    assert email_map == {"user1": "user1@example.org", "user2": "user2@example.org"}
    assert users.author_email("user1", email_map) == "user1@example.org"
    assert users.author_email("x@example.org", email_map) == "x@example.org"
    assert users.author_email("stranger", email_map) == "stranger"
    config.set("trac", "show_full_names", "false")
    assert str(users.authorinfo(request, "user1", email_map)) == (
        '<span class="trac-author">user1@example.org</span>'
    )


def test_authorinfo_short(users):
    assert str(users.authorinfo_short("Jim Smith <jim@example.org>")) == (
        '<span class="trac-author">jim</span>'
    )
    assert str(users.authorinfo_short("jim@example.org")) == (
        '<span class="trac-author">jim</span>'
    )
    assert str(users.authorinfo_short("jim")) == '<span class="trac-author">jim</span>'
    assert str(users.authorinfo_short(None)) == (
        '<span class="trac-author-none">(none)</span>'
    )


def test_format_emails_actor_has_email_view(authz_users):
    req = MockRequest(authname="user1")
    context = web_context(req)
    format_emails = authz_users.format_emails
    to_format = "user1@example.org, user2; user3@example.org"

    assert format_emails(context, to_format) == (
        "user1@example.org, user2, user3@example.org"
    )


def test_format_emails_actor_no_email_view(authz_users):
    req = MockRequest(authname="user2")
    context = web_context(req)
    format_emails = authz_users.format_emails
    to_format = "user1@example.org, user2; user3@example.org"

    assert format_emails(context, to_format) == "user1@…, user2, user3@…"


# Trac's AuthorInfoTestCase (whose tests have the names of those of
# FormatAuthorTestCase)


def test_author_info_subject_is_anonymous(authz_users):
    chrome = authz_users
    req = MockRequest()
    assert str(chrome.authorinfo(req, "anonymous")) == (
        '<span class="trac-author-anonymous">anonymous</span>'
    )
    assert str(chrome.authorinfo_short("anonymous")) == (
        '<span class="trac-author-anonymous">anonymous</span>'
    )


def test_author_info_subject_is_none(authz_users):
    chrome = authz_users
    req = MockRequest()
    assert str(chrome.authorinfo(req, "(none)")) == (
        '<span class="trac-author">(none)</span>'
    )
    assert str(chrome.authorinfo(req, None)) == (
        '<span class="trac-author-none">(none)</span>'
    )
    assert str(chrome.authorinfo(req, "")) == (
        '<span class="trac-author-none">(none)</span>'
    )
    assert str(chrome.authorinfo_short("(none)")) == (
        '<span class="trac-author">(none)</span>'
    )
    assert str(chrome.authorinfo_short(None)) == (
        '<span class="trac-author-none">(none)</span>'
    )
    assert str(chrome.authorinfo_short("")) == (
        '<span class="trac-author-none">(none)</span>'
    )


def test_author_info_actor_has_email_view(authz_users):
    chrome = authz_users
    req = MockRequest(authname="user1")
    assert str(chrome.authorinfo(req, "user@domain.com")) == (
        '<span class="trac-author">user@domain.com</span>'
    )
    assert str(chrome.authorinfo(req, "User One <user@example.org>")) == (
        '<span class="trac-author">User One &lt;user@example.org&gt;</span>'
    )
    assert str(chrome.authorinfo_short("User One <user@example.org>")) == (
        '<span class="trac-author">user</span>'
    )
    assert str(chrome.authorinfo_short("user@example.org")) == (
        '<span class="trac-author">user</span>'
    )


def test_author_info_actor_no_email_view(authz_users):
    req = MockRequest(authname="user2")
    authorinfo = authz_users.authorinfo
    assert str(authorinfo(req, "user@domain.com")) == (
        '<span class="trac-author">user@…</span>'
    )
    assert str(authorinfo(req, "User One <user@domain.com>")) == (
        '<span class="trac-author">User One &lt;user@…&gt;</span>'
    )


def test_author_info_actor_no_email_view_show_email_addresses(authz_users):
    config.set("trac", "show_email_addresses", True)
    req = MockRequest(authname="user2")
    authorinfo = authz_users.authorinfo
    assert str(authorinfo(req, "user@domain.com")) == (
        '<span class="trac-author">user@domain.com</span>'
    )
    assert str(authorinfo(req, "User One <user@domain.com>")) == (
        '<span class="trac-author">User One &lt;user@domain.com&gt;</span>'
    )


def test_author_info_actor_no_email_view_no_req(authz_users):
    authorinfo = authz_users.authorinfo
    assert str(authorinfo(None, "user@domain.com")) == (
        '<span class="trac-author">user@…</span>'
    )
    assert str(authorinfo(None, "User One <user@domain.com>")) == (
        '<span class="trac-author">User One &lt;user@…&gt;</span>'
    )


# -- dates


def test_pretty_dateinfo():
    chrome = Chrome()
    request = MockRequest(lc_time="iso8601", tz="UTC")
    now = datetime_now(utc)
    past = now - timedelta(days=3, minutes=5)
    future = now + timedelta(days=3, minutes=5)

    assert chrome.pretty_dateinfo(request, None) == ""

    relative = str(chrome.pretty_dateinfo(request, past))
    assert relative.startswith('<span title="')
    assert relative.endswith('">3 days ago</span>')
    assert past.strftime("%Y-%m-%dT%H:%M:%S") in relative

    assert str(chrome.pretty_dateinfo(request, future)).endswith(">in 3 days</span>")
    assert str(chrome.pretty_dateinfo(request, past, dateonly=True)).endswith(
        ">3 days</span>"
    )
    assert str(chrome.dateinfo(request, past)).endswith(">3 days</span>")

    absolute = str(chrome.pretty_dateinfo(request, past, format="absolute"))
    assert absolute.startswith('<span title="3 days ago">at ')
    assert past.strftime("%Y-%m-%dT%H:%M:%S") in absolute

    date = str(chrome.pretty_dateinfo(request, past, format="date"))
    assert date == f'<span title="3 days ago">at {past.strftime("%Y-%m-%d")}</span>'

    request.prefs["dateinfo"] = "absolute"
    assert str(chrome.pretty_dateinfo(request, past)).startswith(
        '<span title="3 days ago">at '
    )


def test_pretty_dateinfo_in_a_locale():
    request = MockRequest(tz="UTC", language="en_US")
    past = datetime_now(utc) - timedelta(hours=2, minutes=5)
    label = str(Chrome().pretty_dateinfo(request, past, format="absolute"))
    assert label.startswith('<span title="2 hours ago">on ')
    assert " at " in label


# -- scripts added while rendering


def test_chrome_info_script():
    request = MockRequest()
    request.chrome.update(links={}, scripts=[], script_data={})
    request.chrome.pop("linkset", None)
    request.chrome.pop("scriptset", None)
    assert str(chrome_info_script(request)) == ""

    add_stylesheet(request, "common/css/late.css")
    add_script(request, "common/js/late.js")
    add_script_data(request, late="</script>")
    markup = str(chrome_info_script(request))
    assert 'jQuery.loadStyleSheet("/chrome/common/css/late.css", "text/css");' in markup
    assert 'jQuery.loadScript("/chrome/common/js/late.js", "")' in markup
    assert "var late=" in markup
    assert "</script>" not in markup.split("var late=")[1].split(";")[0]


def test_get_chrome_data_separates_late_additions():
    request = MockRequest()
    add_script(request, "common/js/early.js")
    data = Chrome().get_chrome_data(request)
    assert Chrome().get_chrome_data(request) is data
    early = [script["attrs"]["src"] for script in data["scripts"]]
    assert "/chrome/common/js/early.js" in early
    assert data["late_scripts"] == []

    add_script(request, "common/js/late.js")
    add_script(request, "common/js/early.js")  # already loaded
    add_stylesheet(request, "common/css/late.css")
    add_script_data(request, answer=42)
    assert [script["attrs"]["src"] for script in data["late_scripts"]] == [
        "/chrome/common/js/late.js"
    ]
    assert data["late_links"]["stylesheet"][0]["href"] == "/chrome/common/css/late.css"
    assert data["late_script_data"] == {"answer": 42}
    assert "/chrome/common/js/late.js" not in early
    assert set(data["nav"]) >= {"metanav"}
    assert data["logo"]["alt"]
    assert data["icon"]["src"] == "/chrome/common/trac.ico"

    # the error page starts over, with everything in the page head
    Chrome().reset_chrome_data(request)
    data = Chrome().get_chrome_data(request)
    scripts = [script["attrs"]["src"] for script in data["scripts"]]
    assert "/chrome/common/js/early.js" in scripts
