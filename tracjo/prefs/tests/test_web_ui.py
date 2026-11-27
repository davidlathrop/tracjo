"""Tests of the preference panels (ported from ``trac/prefs/tests/web_ui.py``).

The tests of Trac that change the key of the session
(``test_change_session_key`` and
``test_change_to_invalid_session_key_raises_exception``) have no
counterpart: the key of an anonymous session is the one Django generates.
"""

import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponseRedirect
from django.utils import translation

from tracjo.accounts.prefs import SESSION_KEY, RequestPreferences
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracValueError
from tracjo.prefs.api import (
    IPreferencePanelProvider,
    get_available_locales,
    get_locale_id,
    get_locale_name,
)
from tracjo.prefs.web_ui import PreferencesModule
from tracjo.web.api import HTTPNotFound
from tracjo.web.chrome import add_stylesheet
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def process_request(req, panel_id=None):
    return PreferencesModule().process_request(req, panel_id)


def notices(req):
    return [str(notice) for notice in req.chrome["notices"]]


def warnings(req):
    return [str(warning) for warning in req.chrome["warnings"]]


def save(req):
    """Do what the middleware does once the response is produced."""
    req.prefs.save()
    req.session.save()
    return req.session.session_key


def insert_session():
    """Create an anonymous session holding visitor attributes."""
    name = "First Last"
    email = "first.last@example.com"
    store = SessionStore()
    store[SESSION_KEY] = {"name": name, "email": email}
    store.save()
    return store.session_key, name, email


# -- AdvancedPreferencePanel


def test_session_key_is_shown():
    """The panel shows the key of the session, which is created if the
    visitor has none yet."""
    req = MockRequest(path_info="/prefs/advanced")
    assert req.session.session_key is None
    response = process_request(req, "advanced")
    assert response.template_name == "prefs_advanced.html"
    assert req.session.session_key
    assert response.context_data["session_id"] == req.session.session_key
    assert SessionStore(req.session.session_key).exists(req.session.session_key)


def test_session_key_cannot_be_changed():
    """Trac's "newsid" field is ignored."""
    req = MockRequest(path_info="/prefs/advanced")
    process_request(req, "advanced")
    sid = req.session.session_key
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"newsid": "a" * 32, "change": "Change"},
    )
    req.session = SessionStore(sid)
    response = process_request(req, "advanced")
    assert response.context_data["session_id"] == sid
    assert notices(req) == []


def test_load_session_key():
    """Load session key."""
    new_sid, name, email = insert_session()
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"loadsid": new_sid, "restore": True},
    )
    assert req.prefs.get("name") is None
    assert req.prefs.get("email") is None

    response = process_request(req, "advanced")

    assert "The session has been loaded." in notices(req)
    assert name == req.prefs.get("name")
    assert email == req.prefs.get("email")
    # The attributes are copied: the visitor keeps a session of their own.
    old_sid = response.context_data["session_id"]
    assert old_sid != new_sid
    save(req)
    assert SessionStore(old_sid)[SESSION_KEY] == {"name": name, "email": email}
    assert SessionStore(new_sid)[SESSION_KEY] == {"name": name, "email": email}


def test_load_session_key_replaces_the_attributes():
    new_sid, name, email = insert_session()
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"loadsid": new_sid, "restore": True},
    )
    req.prefs["tz"] = "UTC"
    req.prefs["name"] = "Other"
    process_request(req, "advanced")
    assert dict(req.prefs) == {"name": name, "email": email}


def test_load_invalid_session_key_raises_exception():
    """Loading session key with invalid session key raises
    TracValueError.
    """
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"loadsid": "a" * 23 + "$", "restore": True},
    )
    with pytest.raises(TracValueError) as excinfo:
        process_request(req, "advanced")
    assert str(excinfo.value) == "Session ID must be alphanumeric."


def test_load_unknown_session_key():
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"loadsid": "a" * 32, "restore": True},
    )
    req.prefs["name"] = "Kept"
    process_request(req, "advanced")
    assert notices(req) == []
    assert warnings(req) == [f"Session '{'a' * 32}' not found"]
    assert dict(req.prefs) == {"name": "Kept"}


def test_load_session_key_of_logged_in_user():
    """Only anonymous sessions can be loaded."""
    store = SessionStore()
    store["_auth_user_id"] = "1"
    store[SESSION_KEY] = {"name": "Secret"}
    store.save()
    req = MockRequest(
        method="POST",
        path_info="/prefs/advanced",
        args={"loadsid": store.session_key, "restore": True},
    )
    process_request(req, "advanced")
    assert notices(req) == []
    assert len(warnings(req)) == 1
    assert "name" not in req.prefs


def test_advanced_panel_is_for_anonymous_visitors_only():
    assert process_request(MockRequest(), "advanced").status_code == 200
    with pytest.raises(HTTPNotFound) as excinfo:
        process_request(MockRequest(authname="joe"), "advanced")
    assert str(excinfo.value) == "Unknown preference panel 'advanced'"


# -- UserInterfacePreferencePanel


def prepare_prefs_post_request(args, sid=None):
    args["action"] = "save"
    req = MockRequest(method="POST", path_info="/prefs/userinterface", args=args)
    if sid:
        # the same visitor again
        req.session = SessionStore(sid)
        req.prefs = RequestPreferences(req)
    return req


def _test_auto_preview_timeout(timeout, sid=None):
    req = prepare_prefs_post_request({"ui.auto_preview_timeout": timeout}, sid)

    response = process_request(req, "userinterface")

    assert isinstance(response, HttpResponseRedirect)
    assert response.url == "/prefs/userinterface"
    assert notices(req) == ["Your preferences have been saved."]
    return req


def test_save_auto_preview_timeout():
    timeout = "3"
    req = _test_auto_preview_timeout(timeout)

    assert timeout == req.prefs["ui.auto_preview_timeout"]


def _test_auto_preview_timeout_value_invalid(val):
    timeout = "3"
    req = _test_auto_preview_timeout(timeout)
    req = _test_auto_preview_timeout(val, save(req))

    assert warnings(req) == [
        f'Discarded invalid value "{val}" for auto preview timeout.'
    ]
    assert timeout == req.prefs["ui.auto_preview_timeout"]


def test_auto_preview_timeout_value_is_char():
    _test_auto_preview_timeout_value_invalid("A")


def test_auto_preview_timeout_value_is_inf():
    _test_auto_preview_timeout_value_invalid("inf")


def test_auto_preview_timeout_value_is_nan():
    _test_auto_preview_timeout_value_invalid("NaN")


def test_auto_preview_timeout_value_is_negative():
    _test_auto_preview_timeout_value_invalid("-1")


def test_delete_auto_preview_timeout():
    req = _test_auto_preview_timeout("1")
    req = _test_auto_preview_timeout("", save(req))

    assert "ui.auto_preview_timeout" not in req.prefs


def _test_default_handler(default_handler, sid=None):
    req = prepare_prefs_post_request({"default_handler": default_handler}, sid)

    process_request(req, "userinterface")

    assert warnings(req) == []
    assert notices(req) == ["Your preferences have been saved."]
    return req


def test_get_template_data_default_values_in_config():
    req = MockRequest(path_info="/prefs/userinterface")
    data = process_request(req, "userinterface").context_data

    assert data["project_default_handler"] == "WikiModule"
    handlers = data["valid_default_handlers"]
    assert handlers == sorted(handlers)
    assert {"AboutModule", "AdminModule", "PreferencesModule"} <= set(handlers)
    assert "LoginModule" not in handlers
    assert data["default_auto_preview_timeout"] == 2.0


def test_get_template_data_empty_values_in_config():
    config.set("trac", "default_handler", "")
    config.set("trac", "auto_preview_timeout", "")
    req = MockRequest(path_info="/prefs/userinterface")
    data = process_request(req, "userinterface").context_data

    assert data["project_default_handler"] == "WikiModule"
    assert data["default_auto_preview_timeout"] == 0


def test_get_template_data_custom_values_in_config():
    config.set("trac", "default_handler", "TimelineModule")
    config.set("trac", "auto_preview_timeout", "3.0")
    req = MockRequest(path_info="/prefs/userinterface")
    data = process_request(req, "userinterface").context_data

    assert data["project_default_handler"] == "TimelineModule"
    assert data["default_auto_preview_timeout"] == 3.0


def test_set_default_handler():
    default_handler = "TimelineModule"
    req = _test_default_handler(default_handler)
    assert default_handler == req.prefs["default_handler"]

    req = _test_default_handler("", save(req))
    assert "default_handler" not in req.prefs


def test_checkbox_fields_are_cleared_when_unchecked():
    req = prepare_prefs_post_request({"accesskeys": "1", "accesskeys_cb": ""})
    process_request(req, "userinterface")
    assert req.prefs["accesskeys"] == "1"

    req = prepare_prefs_post_request({"accesskeys_cb": ""}, save(req))
    process_request(req, "userinterface")
    assert "accesskeys" not in req.prefs


# -- GeneralPreferencePanel and LocalizationPreferencePanel


def test_general_panel_is_the_default():
    req = MockRequest(path_info="/prefs")
    response = process_request(req)
    assert response.template_name == "prefs_general.html"
    data = response.context_data
    assert data["active_panel"] is None
    assert data["panels"][0] == (None, "General")
    assert ("localization", "Localization") in data["panels"]
    assert data["session"] is req.prefs


def test_save_general_preferences_of_a_user():
    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/prefs",
        args={"name": " Joe Bloggs ", "email": " joe@example.org "},
    )
    response = process_request(req)
    assert response.url == "/prefs"
    req.prefs.save()
    req.user.refresh_from_db()
    assert (req.user.name, req.user.email) == ("Joe Bloggs", "joe@example.org")


def test_localization_template_data():
    config.set("trac", "default_timezone", "Europe/Paris")
    config.set("trac", "default_language", "fr")
    config.set("trac", "default_dateinfo_format", "absolute")
    config.set("trac", "default_date_format", "iso8601")
    req = MockRequest(path_info="/prefs/localization", tz="Etc/GMT-2", language="pt-BR")
    data = process_request(req, "localization").context_data

    assert str(data["default_timezone"]) == "Europe/Paris"
    assert data["default_language"] == "français"
    assert data["default_time_format"] == "absolute"
    assert data["default_date_format"] == "iso8601"
    assert data["session_tzname"] == "Etc/GMT-2"
    assert data["selected_tzname"] == "GMT +2:00"
    assert data["now_tzname"] == "GMT +2:00"
    assert data["now_utc"].endswith("Z")
    assert data["now_formatted"].endswith("+02:00")
    assert data["session_language"] == "pt_BR"
    assert ("pt_BR", "Português Brasileiro") in data["languages"]
    assert data["languages"] == sorted(data["languages"])
    assert "GMT +2:00" in data["timezones"]


def test_localization_template_data_defaults():
    req = MockRequest(path_info="/prefs/localization")
    data = process_request(req, "localization").context_data

    assert str(data["default_timezone"]) == "UTC"
    assert data["default_language"] == "Browser's language"
    assert data["default_time_format"] == "relative"
    assert data["default_date_format"] == "locale"
    assert data["session_tzname"] is None
    assert data["selected_tzname"] is None
    assert data["session_language"] == ""


def test_save_localization_preferences():
    req = MockRequest(
        method="POST",
        path_info="/prefs/localization",
        args={"tz": "GMT -10:00", "lc_time": "iso8601", "dateinfo": "absolute"},
    )
    response = process_request(req, "localization")
    assert response.url == "/prefs/localization"
    assert dict(req.prefs) == {
        "tz": "GMT -10:00",
        "lc_time": "iso8601",
        "dateinfo": "absolute",
    }


def test_invalid_time_zone_removes_the_preference():
    req = MockRequest(
        method="POST",
        path_info="/prefs/localization",
        tz="Europe/Paris",
        args={"tz": "Mars/Olympus"},
    )
    process_request(req, "localization")
    assert "tz" not in req.prefs


def test_changing_the_language_activates_it():
    """The notice telling that the preferences were saved is in the new
    language (Trac's ticket 11515)."""
    req = MockRequest(
        method="POST", path_info="/prefs/localization", args={"language": "fr"}
    )
    assert req.locale == "en"
    process_request(req, "localization")
    assert req.prefs["language"] == "fr"
    assert req.locale == "fr"
    assert translation.get_language() == "fr"


# -- PreferencesModule


@pytest.fixture
def panel_providers():
    class ParentPanel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "panel1", "Panel One"

        def render_preference_panel(self, request, panel):
            return "prefs_panel_1.html", {"greeting": "Hello"}, None

    class Child1Panel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "child1", "Child 1", "panel1"

        def render_preference_panel(self, request, panel):
            return "prefs_child_1.html", {"title": "Child 1"}

    class Child2Panel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "child2", "Child 2", "panel1"

        def render_preference_panel(self, request, panel):
            return "prefs_child_2.html", {"title": "Child 2"}

    classes = (ParentPanel, Child1Panel, Child2Panel)
    for cls in classes:
        registry.enable_component(cls)
    return classes


def test_render_child_preferences_panels(panel_providers, test_templates):
    req = MockRequest(path_info="/prefs/panel1")
    response = process_request(req, "panel1")

    assert response.template_name == "prefs_panel_1.html"
    children = response.context_data["children"]
    assert len(children) == 2
    assert children[0] == ("child1", "Child 1", "<h2>Child 1</h2>")
    assert children[1] == ("child2", "Child 2", "<h2>Child 2</h2>")
    assert hasattr(children[0][2], "__html__")
    assert response.context_data["active_panel"] == "panel1"
    assert ("panel1", "Panel One") in response.context_data["panels"]
    # child panels are not tabs
    names = [panel[0] for panel in response.context_data["panels"]]
    assert "child1" not in names


def test_child_panel_can_redirect(panel_providers, test_templates):
    from django.shortcuts import redirect

    child = panel_providers[1]
    child.render_preference_panel = lambda self, request, panel: redirect("/elsewhere")
    response = process_request(MockRequest(path_info="/prefs/panel1"), "panel1")
    assert response.url == "/elsewhere"


def test_prefs_style_sheet_comes_after_those_of_the_panel():
    # As in Trac, the module adds prefs.css once the panel is rendered.
    class StyledPanel(Component, IPreferencePanelProvider):
        def get_preference_panels(self, request):
            yield "styled", "Styled"

        def render_preference_panel(self, request, panel):
            add_stylesheet(request, "common/css/panel.css")
            return "prefs_general.html", {}

    registry.enable_component(StyledPanel)
    req = MockRequest(path_info="/prefs/styled")
    process_request(req, "styled")
    hrefs = [link["href"] for link in req.chrome["links"]["stylesheet"]]
    assert hrefs.index("/chrome/common/css/panel.css") < hrefs.index(
        "/chrome/common/css/prefs.css"
    )


def test_unknown_panel():
    with pytest.raises(HTTPNotFound) as excinfo:
        process_request(MockRequest(path_info="/prefs/nope"), "nope")
    assert str(excinfo.value) == "Unknown preference panel 'nope'"


def test_no_panels_available():
    for name in ("General", "Localization", "UserInterface", "Advanced"):
        registry.disable_component(f"tracjo.prefs.web_ui.{name}PreferencePanel")
    providers = PreferencesModule().panel_providers
    for provider in providers:
        registry.disable_component(type(provider))
    req = MockRequest(path_info="/prefs")
    with pytest.raises(HTTPNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No preference panels available"
    assert list(PreferencesModule().get_navigation_items(req)) == []


def test_navigation_item():
    req = MockRequest()
    module = PreferencesModule()
    ((category, name, link),) = module.get_navigation_items(req)
    assert (category, name) == ("metanav", "prefs")
    assert str(link) == '<a href="/prefs">Preferences</a>'
    assert module.get_active_navigation_item(req) == "prefs"


def test_save_prefs_with_xhr():
    req = MockRequest(
        method="POST",
        path_info="/prefs",
        headers={"X-Requested-With": "XMLHttpRequest"},
        args={
            "save_prefs": "true",
            "csrfmiddlewaretoken": "token",
            "ticket_comments_order": "newest",
        },
    )
    response = process_request(req)
    assert response.status_code == 204
    assert dict(req.prefs) == {"ticket_comments_order": "newest"}
    # saved at once
    assert req.session[SESSION_KEY] == {"ticket_comments_order": "newest"}


# -- languages


def test_get_available_locales(settings):
    locales = get_available_locales()
    assert {"fr", "pt_BR", "zh_Hans"} <= set(locales)
    settings.LANGUAGES = [("de", "German"), ("pt-br", "Brazilian Portuguese")]
    assert get_available_locales() == ["de", "pt_BR"]
    settings.USE_I18N = False
    assert get_available_locales() == []


def test_get_locale_id():
    assert get_locale_id("fr") == "fr"
    assert get_locale_id("fr_FR") == "fr"
    assert get_locale_id("pt-BR") == "pt_BR"
    assert get_locale_id("pt_BR") == "pt_BR"
    assert get_locale_id("zh_CN") == "zh_Hans"
    assert get_locale_id("xx") == ""
    assert get_locale_id("") == ""
    assert get_locale_id(None) == ""


def test_get_locale_name():
    assert get_locale_name("fr") == "français"
    assert get_locale_name("pt_BR") == "Português Brasileiro"
    assert get_locale_name("xx") is None
    assert get_locale_name("") is None
