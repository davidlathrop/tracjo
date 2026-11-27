import re

import pytest
from django.test import Client

from tracjo.accounts.models import User
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.perm.api import IPermissionRequestor, PermissionSystem

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.web.tests.urls")]


def text(response):
    return response.content.decode()


# -- the page layout


def test_page_layout(client):
    config.set("project", "name", "My <Project>")
    config.save()
    html = text(client.get("/page"))
    assert "<title>Test page – My &lt;Project&gt;</title>" in html
    assert '<html lang="en">' in html
    assert (
        '<link rel="stylesheet" href="/chrome/common/css/trac.css" type="text/css" />'
        in html
    )
    assert (
        '<link rel="stylesheet" href="/chrome/common/css/wiki.css" type="text/css" />'
        in html
    )
    assert '<link rel="start" href="/wiki" />' in html
    assert '<link rel="icon" href="/chrome/common/trac.ico"' in html
    assert '<script src="/chrome/common/js/jquery.js"></script>' in html
    assert '<script src="/chrome/common/js/wiki.js"></script>' in html
    assert '<div id="metanav" class="nav">' in html
    assert '<li class="first"><a href="/about">About Trac</a></li>' in html
    assert '<a href="/login">Login</a>' in html
    assert '<div id="content">value=original</div>' in html
    assert '<div id="footer">' in html
    assert 'Powered by <a href="/about"><strong>Tracjo' in html
    assert html.index('id="content"') < html.index('jQuery("body").addClass')
    assert (
        html.index('id="banner"') < html.index('id="mainnav"') < html.index('id="main"')
    )


def test_page_head_has_the_compatibility_meta(client):
    # Trac's layout.html writes it in every HTML page.
    html = text(client.get("/page"))
    assert '<meta http-equiv="X-UA-Compatible" content="IE=edge" />' in html


def test_header_logo(client):
    html = text(client.get("/page"))
    assert '<a id="logo" href="/wiki/TracIni#header_logo-section">' in html
    assert '<img src="/chrome/site/your_project_logo.png"' in html
    config.set("header_logo", "src", "")
    config.set("header_logo", "link", "https://example.org/")
    config.set("project", "name", "Proj")
    config.save()
    html = text(client.get("/page"))
    assert '<h1><a href="https://example.org/">Proj</a></h1>' in html


def test_search_box_and_opensearch_link(client):
    from tracjo.core.components import Component

    class SearchPermissions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return ["SEARCH_VIEW"]

    registry.enable_component(SearchPermissions)
    assert 'id="proj-search"' not in text(client.get("/page"))
    PermissionSystem().grant_permission("anonymous", "SEARCH_VIEW")
    html = text(client.get("/page"))
    assert '<input type="text" id="proj-search" name="q" size="18" value="" />' in html
    assert 'rel="search"\n          href="/search/opensearch"' in html


def test_accesskeys_preference(client):
    from tracjo.core.components import Component

    class SearchPermissions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return ["SEARCH_VIEW"]

    registry.enable_component(SearchPermissions)
    PermissionSystem().grant_permission("authenticated", "SEARCH_VIEW")
    joe = User.objects.create(username="joe")
    joe.preferences.create(name="accesskeys", value="1")
    client.force_login(joe)
    html = text(client.get("/page"))
    assert 'size="18" accesskey="f" value=""' in html
    assert 'logged in as <span class="trac-author-user">joe</span>' in html
    assert (
        '<form action="/logout" class="trac-logout" id="logout" method="post">' in html
    )


def test_ui_preferences_set_classes_on_main(client):
    joe = User.objects.create(username="joe")
    client.force_login(joe)
    assert '<div id="main">' in text(client.get("/page"))
    joe.preferences.create(name="ui.use_symbols", value="1")
    joe.preferences.create(name="ui.hide_help", value="1")
    assert '<div id="main" class="uinohelp uisymbols">' in text(client.get("/page"))


def test_warnings_and_notices(client):
    html = text(client.get("/page?warn=1&notice=1"))
    assert '<div id="warning" class="warning system-message">' in html
    assert "Careful &lt;now&gt;" in html
    assert '<div id="notice" class="notice system-message">' in html
    assert "All good" in html
    # shown once
    html = text(client.get("/page"))
    assert 'class="warning system-message"' not in html
    assert 'class="notice system-message"' not in html


def test_notice_survives_a_redirect(client):
    response = client.get("/redirecting")
    assert response.status_code == 302
    html = text(client.get("/page"))
    assert "Saved." in html
    assert "Saved." not in text(client.get("/page"))


def test_late_additions_are_loaded_by_script(client):
    html = text(client.get("/page?late=1"))
    head, body = html.split("</head>")
    assert "late.css" not in head
    assert "late.js" not in head
    assert 'jQuery.loadStyleSheet("/chrome/common/css/late.css", "text/css");' in body
    assert 'jQuery.loadScript("/chrome/common/js/late.js", "");' in body
    assert 'var late_value=[1,"\\u003ctwo\\u003e"];' in body


def test_site_templates_customize_the_page(client, settings, tmp_path):
    (tmp_path / "site_head.html").write_text('<meta name="site" content="yes" />')
    (tmp_path / "site_header.html").write_text('<div id="siteheader">Hello</div>')
    (tmp_path / "site_footer.html").write_text('<div id="sitefooter">Bye</div>')
    settings.TEMPLATES = [
        {**settings.TEMPLATES[0], "DIRS": [tmp_path, *settings.TEMPLATES[0]["DIRS"]]}
    ]
    html = text(client.get("/page"))
    head, body = html.split("</head>")
    assert '<meta name="site" content="yes" />' in head
    assert body.index('id="siteheader"') < body.index('id="banner"')
    assert body.index('id="footer"') < body.index('id="sitefooter"')


def test_french_page(client):
    html = text(client.get("/page", headers={"accept-language": "fr"}))
    assert '<html lang="fr">' in html
    assert "/chrome/common/js/messages/fr.js" in html


# -- error pages


def test_trac_error_page(client):
    response = client.get("/trac-error")
    html = text(response)
    assert response.status_code == 500
    assert "<title>Error: Custom Title – My Project</title>" in html
    assert "<h1>Error: Custom Title</h1>" in html
    assert '<p class="message">Something &lt;b&gt;went&lt;/b&gt; wrong</p>' in html
    assert '<div id="mainnav" class="nav">' in html


def test_not_found_page(client):
    response = client.get("/not-found")
    html = text(response)
    assert response.status_code == 404
    assert "<h1>Error: Invalid page</h1>" in html
    assert "Page Missing does not exist." in html


def test_error_pages_load_the_code_style_sheet(client):
    # As Trac's _send_error, for the traceback and wiki text in messages.
    for path in ("/not-found", "/trac-error", "/forbidden"):
        html = text(client.get(path))
        assert (
            '<link rel="stylesheet" href="/chrome/common/css/code.css"'
            ' type="text/css" />'
        ) in html


def test_unknown_url(client):
    response = client.get("/no/such/page")
    html = text(response)
    assert response.status_code == 404
    assert "<h1>Error: Not Found</h1>" in html
    assert "No handler matched request to /no/such/page" in html


def test_forbidden_page_invites_to_log_in(client):
    response = client.get("/forbidden")
    html = text(response)
    assert response.status_code == 403
    assert "<h1>Error: Forbidden</h1>" in html
    assert "TEST_NOPE privileges are required to perform this operation." in html
    assert (
        "You are currently not logged in. You may want to "
        '<a href="/login">do so</a> now.'
    ) in html


def test_forbidden_page_for_a_logged_in_user(client):
    client.force_login(User.objects.create(username="joe"))
    response = client.get("/forbidden")
    html = text(response)
    assert response.status_code == 403
    assert "You are currently not logged in" not in html


def test_plain_django_permission_denied(client):
    response = client.get("/plain-forbidden")
    assert response.status_code == 403
    assert "<h1>Error: Forbidden</h1>" in text(response)


def test_bad_request_page(client):
    response = client.get("/bad-request")
    html = text(response)
    assert response.status_code == 400
    assert "<h1>Error: Bad Request</h1>" in html
    assert "Missing or invalid argument" in html
    assert client.get("/suspicious").status_code == 400


def test_not_implemented_page(client):
    response = client.get("/not-implemented")
    html = text(response)
    assert response.status_code == 500
    assert "<h1>Not Implemented Error</h1>" in html
    assert "later" in html


def test_csrf_failure_is_a_forbidden_response():
    client = Client(enforce_csrf_checks=True)
    response = client.post("/login", {"username": "joe", "password": "x"})
    assert response.status_code == 403


def test_internal_error_page_for_users():
    client = Client(raise_request_exception=False)
    config.set("project", "admin", "admin@example.org")
    config.save()
    response = client.get("/crash?x=1")
    html = text(response)
    assert response.status_code == 500
    assert "<h1>Oops…</h1>" in html
    assert "<pre>boom</pre>" in html
    assert '<a href="mailto:admin@example.org">Trac administrator</a>' in html
    assert "<pre>GET: /crash</pre>" in html
    assert "raise RuntimeError" not in html
    assert '<div id="traceback">' not in html
    assert 'action="/newticket#"' in html
    assert "While doing a GET operation on `/crash`" in html


# Trac's SendErrorTestCase. Trac's offer to report the error on
# trac.edgewall.org ("Found a bug in Trac?") is not ported (docs/PORTING.md).


def raise_exception(type=None, admin=False, admin_trac_url="."):
    """The response to a view raising an exception (Trac's
    ``RaiseExceptionHandler``), for a user with ``TRAC_ADMIN`` if
    `admin`."""
    config.set("project", "admin_trac_url", admin_trac_url)
    config.save()
    client = Client(raise_request_exception=False)
    if admin:
        PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
        client.force_login(User.objects.create(username="admin"))
    return client.get("/raise-exception", {"type": type} if type else {})


def assert_internal_error(response):
    assert response.status_code == 500
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert "<h1>Oops…</h1>" in text(response)


def test_trac_error():
    response = raise_exception("tracerror")
    html = text(response)
    assert response.status_code == 500
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert "<h1>Trac Error</h1>" in html
    assert '<p class="message">The TracError message</p>' in html
    assert "<strong>Trac detected an internal error:</strong>" not in html
    assert "There was an internal error in Trac." not in html


def test_internal_error_for_non_admin():
    response = raise_exception()
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." in html
    assert re.search(r"<p>\s*To that end, you could", html)
    assert "This is probably a local installation issue." not in html
    assert "<h2>Found a bug in Trac?</h2>" not in html


def test_internal_error_with_admin_trac_url_for_non_admin():
    response = raise_exception(admin_trac_url="http://example.org/admin")
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." in html
    assert re.search(r"<p>\s*To that end, you could", html)
    assert ' action="http://example.org/admin/newticket#"' in html
    assert "This is probably a local installation issue." not in html
    assert "<h2>Found a bug in Trac?</h2>" not in html


def test_internal_error_without_admin_trac_url_for_non_admin():
    response = raise_exception(admin_trac_url="")
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." in html
    assert not re.search(r"<p>\s*To that end, you could", html)
    assert "This is probably a local installation issue." not in html
    assert "<h2>Found a bug in Trac?</h2>" not in html


def test_internal_error_for_admin():
    response = raise_exception(admin=True)
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." not in html
    assert "This is probably a local installation issue." in html
    assert "a ticket at the admin Trac to report" not in html


def test_internal_error_with_admin_trac_url_for_admin():
    response = raise_exception(admin=True, admin_trac_url="http://example.org/admin")
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." not in html
    assert "This is probably a local installation issue." in html
    assert "a ticket at the admin Trac to report" in html
    assert ' action="http://example.org/admin/newticket#"' in html
    # The report carries what administrators see, as Trac's does.
    description = html.split('<textarea name="description"', 1)[1]
    description = description.split("</textarea>", 1)[0]
    assert "==== System Information" in description
    assert "`Django`" in description
    assert "==== Enabled Plugins" in description
    assert "==== Python Traceback" in description
    assert "Traceback (most recent call last):" in description


def test_internal_error_without_admin_trac_url_for_admin():
    response = raise_exception(admin=True, admin_trac_url="")
    html = text(response)
    assert_internal_error(response)
    assert "There was an internal error in Trac." not in html
    assert "This is probably a local installation issue." in html
    assert "a ticket at the admin Trac to report" not in html


# Trac's HTTPExceptionTestCase: the title and message of the error page of
# an exception (Trac's HTTPInternalServerError wrapping it).


def test_tracerror_with_string_as_argument():
    response = raise_exception("tracerror-string")
    assert response.status_code == 500
    assert "<h1>Trac Error</h1>" in text(response)
    assert '<p class="message">the message</p>' in text(response)


def test_tracerror_with_fragment_as_argument():
    response = raise_exception("tracerror-fragment")
    assert response.status_code == 500
    assert "<h1>Trac Error</h1>" in text(response)
    assert '<p class="message"><b>the message</b></p>' in text(response)


def test_exception_with_string_as_argument():
    response = raise_exception("exception-string")
    assert response.status_code == 500
    assert response.reason_phrase == "Internal Server Error"
    assert "<pre>the message</pre>" in text(response)


def test_exception_with_fragment_as_argument():
    response = raise_exception("exception-fragment")
    assert response.status_code == 500
    assert response.reason_phrase == "Internal Server Error"
    assert "<pre><b>the message</b></pre>" in text(response)


def test_fragment_with_unicode_as_argument():
    response = raise_exception("fragment-unicode")
    assert response.status_code == 500
    assert response.reason_phrase == "Internal Server Error"
    assert "<pre><b>thé méssägé</b></pre>" in text(response)


def test_internal_error_page_for_administrators():
    client = Client(raise_request_exception=False)
    client.force_login(User.objects.create(username="root", is_superuser=True))
    response = client.get("/crash")
    html = text(response)
    assert response.status_code == 500
    assert "<pre>boom</pre>" in html
    assert "Python Traceback" in html
    assert "RuntimeError: boom" in html
    assert "raise RuntimeError(&quot;boom&quot;)" in html
    assert '<div id="systeminfo">' in html


# -- the About page


def test_about_page(client):
    response = client.get("/about")
    html = text(response)
    assert response.status_code == 200
    assert "<title>About Trac – My Project</title>" in html
    assert '<li class="active first"><a href="/about">About Trac</a></li>' in html
    assert "Trac is a web-based software project management" in html
    assert 'src="/chrome/common/trac_banner.png"' in html
    assert 'id="environmentinfo"' not in html
    assert client.get("/about_trac").status_code == 200


def test_about_page_with_config_view(client):
    PermissionSystem().grant_permission("anonymous", "CONFIG_VIEW")
    config.set("project", "name", "Changed")
    config.save()
    html = text(client.get("/about"))
    assert '<div id="systeminfo">' in html
    assert "<th>Django</th>" in html
    assert '<div id="config">' in html
    assert '<tr class="modified">' in html
    assert '<td class="name">name</td>' in html
    assert '<td class="value">Changed</td>' in html
    assert "/chrome/common/js/jquery-ui.js" in html


def test_about_page_lists_interface_customization(client, settings, tmp_path):
    PermissionSystem().grant_permission("anonymous", "CONFIG_VIEW")
    settings.TRACJO_ENV_DIR = tmp_path
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "site_head.html").write_text("")
    (tmp_path / "htdocs").mkdir()
    (tmp_path / "htdocs" / "logo.png").write_text("")
    html = text(client.get("/about"))
    assert '<div id="interface">' in html
    assert '<td class="file">site_head.html</td>' in html
    assert '<td class="file">logo.png</td>' in html


# -- static resources


def test_static_resources_are_served(client):
    response = client.get("/chrome/common/css/trac.css")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/css")
    assert b"body" in b"".join(response.streaming_content)
    assert client.get("/chrome/common/css/missing.css").status_code == 404
    assert client.get("/chrome/common/../../settings.py").status_code in (400, 404)


def test_login_page_uses_the_layout(client):
    html = text(client.get("/login"))
    assert "<title>Login – My Project</title>" in html
    assert '<form method="post" action="/login" id="trac-login">' in html
    assert '<div id="footer">' in html
