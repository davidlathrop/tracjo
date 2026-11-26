"""The scenarios of ``trac/prefs/tests/functional.py``, which drive a
browser through the preferences pages, played with Django's test client."""

import re

import pytest
from django.contrib.sessions.backends.db import SessionStore

from tracjo.accounts.models import User
from tracjo.accounts.prefs import SESSION_KEY
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.prefs.api import IPreferencePanelProvider

pytestmark = pytest.mark.django_db

SAVED = "Your preferences have been saved."


def text(response):
    return response.content.decode()


@pytest.fixture
def admin(client):
    user = User.objects.create(username="admin")
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    client.force_login(user)
    return user


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


def go_to_preferences(client, panel=None):
    response = client.get("/prefs" + (f"/{panel}" if panel else ""))
    assert response.status_code == 200
    return text(response)


def submit(client, panel, data):
    """Post the form of a panel and return the page the browser ends on."""
    url = "/prefs" + (f"/{panel}" if panel else "")
    response = client.post(url, {"action": "save", **data})
    assert response.status_code == 302
    assert response.url == url
    return text(client.get(response.url))


def test_preferences(client, admin):
    """Set preferences for admin user"""
    html = go_to_preferences(client)
    assert SAVED not in html
    html = submit(
        client, None, {"name": " System Administrator ", "email": " admin@example.com "}
    )
    assert SAVED in html
    html = submit(client, "localization", {"tz": "GMT -10:00"})
    assert SAVED in html
    html = go_to_preferences(client)
    assert SAVED not in html
    assert 'value="System Administrator"' in html
    assert 'value="admin@example.com"' in html
    html = go_to_preferences(client, "localization")
    assert '<option selected="selected" value="GMT -10:00">GMT -10:00</option>' in html
    assert "In your time zone GMT -10:00, this would be displayed as" in html

    admin.refresh_from_db()
    assert (admin.name, admin.email) == ("System Administrator", "admin@example.com")
    assert dict(admin.preferences.values_list("name", "value")) == {"tz": "GMT -10:00"}

    html = submit(client, None, {"name": "", "email": ""})
    assert SAVED in html
    admin.refresh_from_db()
    assert (admin.name, admin.email) == ("", "")


def test_preferences_of_anonymous_visitor(client):
    html = go_to_preferences(client)
    assert "populate some forms on this site with your contact details" in html
    html = submit(client, None, {"name": "Jane", "email": "jane@example.org"})
    assert SAVED in html
    assert 'value="Jane"' in html
    assert client.session[SESSION_KEY] == {"name": "Jane", "email": "jane@example.org"}
    assert not User.objects.exists()


def test_default_handler(client, admin):
    """Set default handler."""
    selected = re.compile(r'<option[^>]+selected="selected"')
    set_config("trac", "default_handler", "WikiModule")

    # Project default_handler is selected.
    html = go_to_preferences(client, "userinterface")
    assert not selected.search(html)
    assert "Default: WikiModule" in html

    # Project default handler still selected after value is changed.
    hint = "AdminModule is not a valid IRequestHandler or is not enabled."
    set_config("trac", "default_handler", "AdminModule")
    html = go_to_preferences(client, "userinterface")
    assert not selected.search(html)
    assert "Default: AdminModule" in html
    assert hint not in html

    # Project default handler still selected after module is disabled.
    set_config("components", "tracjo.admin.web_ui.*", "disabled")
    html = go_to_preferences(client, "userinterface")
    assert not selected.search(html)
    assert "Default: AdminModule" in html
    assert hint in html
    config.remove("components", "tracjo.admin.web_ui.*")
    set_config("trac", "default_handler", "WikiModule")

    # Set session default handler and navigate to base URL.
    html = submit(client, "userinterface", {"default_handler": "AboutModule"})
    assert SAVED in html
    assert (
        '<option selected="selected" value="AboutModule">AboutModule</option>' in html
    )
    assert admin.preferences.get(name="default_handler").value == "AboutModule"
    assert "<h1>About Trac</h1>" in text(client.get("/"))

    # Clear session default handler.
    html = submit(client, "userinterface", {"default_handler": ""})
    assert SAVED in html
    assert not selected.search(html)
    assert "Default: WikiModule" in html
    assert not admin.preferences.filter(name="default_handler").exists()


def test_default_handler_that_is_not_valid_anymore(client, admin):
    """A stored default handler that cannot be used is still shown."""
    admin.preferences.create(name="default_handler", value="GoneModule")
    html = go_to_preferences(client, "userinterface")
    assert '<option selected="selected" value="GoneModule">GoneModule</option>' in html
    assert "GoneModule is not a valid IRequestHandler or is not enabled." in html


def test_regression_rev5785(client, admin):
    """Test for regression of the fix in r5785"""
    set_config("trac", "default_handler", "AboutModule")
    go_to_preferences(client)
    response = client.post("/logout", {"logout": "logout"}, follow=True)
    assert response.status_code == 200
    assert '<a href="/login">Login</a>' in text(response)


def test_regression_ticket5765(client, admin):
    """Test for regression of https://trac.edgewall.org/ticket/5765
    Unable to turn off 'Enable access keys' in Preferences
    """
    checked = re.compile(r'name="accesskeys".*checked="checked"')
    html = submit(client, "userinterface", {"accesskeys": "1", "accesskeys_cb": ""})
    assert checked.search(html)
    assert admin.preferences.get(name="accesskeys").value == "1"
    html = submit(client, "userinterface", {"accesskeys_cb": ""})
    assert not checked.search(html)
    assert not admin.preferences.filter(name="accesskeys").exists()


def test_regression_ticket11319(client):
    """Test for regression of https://trac.edgewall.org/ticket/11319
    Only alphanumeric characters can be used for session key in advanced
    panel.
    """
    go_to_preferences(client, "advanced")
    response = client.post(
        "/prefs/advanced", {"loadsid": "śeśśion_id", "restore": "Load"}
    )
    html = text(response)
    assert response.status_code == 500
    assert "Session ID must be alphanumeric" in html
    assert "Oops" not in html
    assert "<h1>Trac Error</h1>" in html


def test_regression_ticket11337(client, admin, settings):
    """Test for regression of https://trac.edgewall.org/ticket/11337
    The language select will be disabled if translations are not available
    and a hint will be shown. The text of the hint is dependent on whether
    the user has TRAC_ADMIN.
    """
    admin_hint = "Translations are switched off"
    nonadmin_hint = re.compile(
        r"Please\s+contact\s+your\s+Trac\s+administrator\s+"
        r"to\s+enable\s+existing\s+translations"
    )
    language_select = '<select id="language" name="language">'
    disabled_language_select = (
        '<select id="language" name="language" disabled="disabled" '
        'title="Translations are currently unavailable">'
    )

    html = go_to_preferences(client, "localization")
    assert language_select in html
    assert admin_hint not in html
    assert not nonadmin_hint.search(html)
    assert '<option value="fr">français</option>' in html

    settings.USE_I18N = False
    html = go_to_preferences(client, "localization")
    assert disabled_language_select in html
    assert admin_hint in html
    assert not nonadmin_hint.search(html)
    assert '<option value="locale">' not in html

    # For users without TRAC_ADMIN
    client.logout()
    html = go_to_preferences(client, "localization")
    assert disabled_language_select in html
    assert admin_hint not in html
    assert nonadmin_hint.search(html)

    set_config("project", "admin", "admin@example.org")
    html = go_to_preferences(client, "localization")
    assert '<a href="mailto:admin@example.org">Trac administrator</a>' in html

    settings.USE_I18N = True
    html = go_to_preferences(client, "localization")
    assert language_select in html
    assert not nonadmin_hint.search(html)


def test_regression_ticket11515(client, admin):
    """Test for regression of https://trac.edgewall.org/ticket/11515
    Show a notice message with new language setting after it is changed.
    """
    html = go_to_preferences(client, "localization")
    assert '<html lang="en">' in html
    html = submit(client, "localization", {"language": "fr"})
    assert '<html lang="fr">' in html
    assert '<option selected="selected" value="fr">français</option>' in html
    assert admin.preferences.get(name="language").value == "fr"

    html = submit(client, "localization", {"language": ""})  # revert to default
    assert '<html lang="en">' in html
    assert "Your preferences have been saved" in html
    assert not admin.preferences.filter(name="language").exists()


def test_regression_ticket11531(client, admin):
    """Test for regression of https://trac.edgewall.org/ticket/11531
    PreferencesModule can be set as the default_handler."""
    set_config("trac", "default_handler", "PreferencesModule")
    response = client.get("/")
    html = text(response)
    assert response.status_code == 200
    assert "<h1>Preferences</h1>" in html
    assert '<form id="userprefs" action="/" method="post">' in html
    # the form of the start page works too
    response = client.post("/", {"name": "Admin"})
    assert response.status_code == 302
    admin.refresh_from_db()
    assert admin.name == "Admin"


# -- pages


def test_preferences_page(client, admin):
    response = client.get("/prefs")
    html = text(response)
    assert response.templates[0].name == "prefs_general.html"
    assert "<title>Preferences: General – My Project</title>" in html
    assert '<link rel="stylesheet" href="/chrome/common/css/prefs.css"' in html
    assert re.search(
        r'<li class="active[^"]*"><a href="/prefs">Preferences</a></li>', html
    )
    assert re.search(r'<li class="active">\s+General\s+</li>', html)
    assert re.search(
        r'<li id="tab_localization">\s+'
        r'<a href="/prefs/localization">Localization</a>\s+</li>',
        html,
    )
    assert '<form id="userprefs" action="/prefs" method="post">' in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert '<input type="submit" value="Save changes" />' in html
    assert "associate your login name with your email address" in html
    # the session key is of no use to logged-in users
    assert "tab_advanced" not in html
    assert client.get("/prefs/advanced").status_code == 404

    response = client.get("/prefs/userinterface")
    html = text(response)
    assert "<title>Preferences: User Interface – My Project</title>" in html
    assert re.search(
        r'<li class="active" id="tab_userinterface">\s+User Interface', html
    )
    assert "(2.0 seconds)" in html
    assert '<a href="/wiki/TracAccessibility">TracAccessibility</a>' in html


def test_unknown_panel_page(client):
    response = client.get("/prefs/nope")
    assert response.status_code == 404
    assert "Unknown preference panel &#x27;nope&#x27;" in text(response)
    assert client.get("/prefs/general/more").status_code == 404


def test_disabled_module(client):
    registry.disable_component("tracjo.prefs.web_ui.PreferencesModule")
    assert client.get("/prefs").status_code == 404


def test_advanced_panel(client):
    """An anonymous visitor sees the key of their session and can load
    the settings made in another session."""
    html = go_to_preferences(client)
    assert re.search(
        r'<li id="tab_advanced">\s+<a href="/prefs/advanced">Advanced</a>', html
    )
    html = go_to_preferences(client, "advanced")
    sid = client.session.session_key
    assert sid
    assert f'value="{sid}" readonly="readonly"' in html
    assert 'name="newsid"' not in html
    assert '<input type="submit" name="restore" value="Load" />' in html
    # the panel has its own button
    assert "Save changes" not in html

    other = SessionStore()
    other[SESSION_KEY] = {"name": "First Last", "tz": "Europe/Paris"}
    other.save()
    response = client.post(
        "/prefs/advanced", {"loadsid": other.session_key, "restore": "Load"}
    )
    html = text(response)
    assert response.status_code == 200
    assert "The session has been loaded." in html
    assert f'value="{sid}" readonly="readonly"' in html
    assert client.session.session_key == sid
    assert client.session[SESSION_KEY] == {"name": "First Last", "tz": "Europe/Paris"}
    assert 'value="First Last"' in go_to_preferences(client)

    response = client.post("/prefs/advanced", {"loadsid": "x" * 32, "restore": "Load"})
    html = text(response)
    assert "The session has been loaded." not in html
    assert f"Session '{'x' * 32}' not found" in html
    assert client.session[SESSION_KEY] == {"name": "First Last", "tz": "Europe/Paris"}


def test_save_prefs_with_xhr(client, admin):
    response = client.post(
        "/prefs",
        {"save_prefs": "true", "ticket_comments_order": "newest"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert response.status_code == 204
    assert response.content == b""
    assert admin.preferences.get(name="ticket_comments_order").value == "newest"
    assert not admin.preferences.filter(name="save_prefs").exists()


def test_child_panels_page(client, test_templates):
    class ParentPanel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "panel1", "Panel One"

        def render_preference_panel(self, request, panel):
            return "prefs_panel_1.html", {"greeting": "Hello"}

    class ChildPanel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "child1", "Child <1>", "panel1"

        def render_preference_panel(self, request, panel):
            return "prefs_child_1.html", {"title": "Child & Co"}

    registry.enable_component(ParentPanel)
    registry.enable_component(ChildPanel)

    html = go_to_preferences(client, "panel1")
    assert "<title>Preferences: Panel One – My Project</title>" in html
    assert '<p id="panel1">Hello</p>' in html
    assert re.search(
        r'<div class="prefs_child">\s+'
        r'<h2 id="child1-section">Child &lt;1&gt;</h2>\s+'
        r"<h2>Child &amp; Co</h2>\s+</div>",
        html,
    )
    assert "tab_child1" not in html
    assert re.search(r'<li class="active" id="tab_panel1">\s+Panel One', html)
