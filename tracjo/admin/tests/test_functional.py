"""The scenarios of ``trac/admin/tests/functional.py``, which drive a
browser through the administration pages, played with Django's test
client.

Where Trac's scenarios use the permissions and the modules of the wiki and
of the ticket system, these ones use the permissions of a sample component
and the modules at hand.
"""

import logging
import re
import sys

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from tracjo.accounts.models import User
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.log import LOGGER_NAME
from tracjo.perm.api import IPermissionPolicy, PermissionSystem
from tracjo.perm.models import PermissionRule
from tracjo.utils.text import unicode_to_base64

pytestmark = pytest.mark.django_db

SAVED = "Your changes have been saved."


def text(response):
    return response.content.decode()


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


def remove_config(section, name):
    config.remove(section, name)
    config.save()


def login(username):
    client = Client()
    client.force_login(User.objects.get_or_create(username=username)[0])
    return client


@pytest.fixture
def admin(client):
    """The test client is logged in as an administrator."""
    user = User.objects.create(username="admin")
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    client.force_login(user)
    return user


@pytest.fixture
def resource_policy():
    """A permission policy granting permissions on resources, as Trac's
    authz policy does in its functional tests. Returns its rules, a dict
    mapping `(realm, id)` to `{username: action}`."""
    rules = {}

    class ResourcePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource is not None:
                granted = rules.get((resource.realm, resource.id), {})
                if granted.get(username) == action:
                    return True
            return None

    registry.enable_component(ResourcePolicy)
    set_config("trac", "permission_policies", "ResourcePolicy, DefaultPermissionPolicy")
    return rules


def go_to_admin(client, panel=None):
    response = client.get("/admin" + (f"/general/{panel}" if panel else ""))
    assert response.status_code == 200
    return text(response)


def submit(client, panel, data, **kwargs):
    """Post a form of a panel and return the page the browser ends on."""
    url = f"/admin/general/{panel}"
    response = client.post(url, data, **kwargs)
    assert response.status_code == 302
    assert response.url.partition("#")[0] == url
    return text(client.get(response.url))


def checkbox_value(subject, action):
    return f"{unicode_to_base64(subject)}:{unicode_to_base64(action)}"


def check_authorization(resource_policy, href, perms, h2_text):
    """Check permissions required to access an administration panel.

    :param href: the relative href of the administration panel
    :param perms: list or tuple of permissions required to access
                  the administration panel
    :param h2_text: the body of the h2 heading on the administration
                    panel"""
    client = login("user")
    if isinstance(perms, str):
        perms = (perms,)
    ps = PermissionSystem()

    h2 = re.compile(
        rf"<h2>[ \t\n]*{h2_text}[ \t\n]*"
        r'( <span class="trac-count">\(\d+\)</span>)?[ \t\n]*</h2>'
    )
    realm, _, id_ = href.strip("/").partition("/")

    def assert_no_panels():
        response = client.get(href)
        assert response.status_code == 404
        assert "No administration panels available" in text(response)

    for perm in perms:
        assert_no_panels()
        ps.grant_permission("user", perm)
        response = client.get(href)
        assert response.status_code == 200
        assert h2.search(text(response))
        ps.revoke_permission("user", perm)

        assert_no_panels()
        resource_policy[(realm, id_)] = {"user": perm}
        response = client.get(href)
        assert response.status_code == 200
        assert h2.search(text(response))
        resource_policy.clear()
    assert_no_panels()


def basics_form(**values):
    return {
        "name": "My Project",
        "url": "",
        "descr": "My example project",
        "default_handler": config.get("trac", "default_handler"),
        "default_timezone": "",
        "default_language": "",
        "default_date_format": "",
        "default_dateinfo_format": "relative",
        **values,
    }


# -- Basic settings


def test_basic_settings(client, admin):
    """Check basic settings."""
    go_to_admin(client)
    html = submit(client, "basics", basics_form(url="https://my.example.com/something"))
    assert "https://my.example.com/something" in html
    assert config.get("project", "url") == "https://my.example.com/something"

    html = submit(client, "basics", basics_form(default_dateinfo_format="absolute"))
    assert '<option selected="selected" value="absolute">' in html
    html = submit(client, "basics", basics_form(default_dateinfo_format="relative"))
    assert '<option selected="selected" value="relative">' in html

    remove_config("trac", "default_dateinfo_format")
    html = go_to_admin(client)
    assert '<option selected="selected" value="relative">' in html
    assert '<option value="absolute">' in html


def test_basic_settings_page(client, admin):
    set_config("project", "descr", "Line 1\nLine <2>")
    response = client.get("/admin")
    html = text(response)
    assert response.templates[0].name == "admin_basics.html"
    assert "<title>Administration: Basics – My Project</title>" in html
    assert '<link rel="stylesheet" href="/chrome/common/css/admin.css"' in html
    assert '<script src="/chrome/common/js/resizer.js"></script>' in html
    assert re.search(r'<li class="active[^"]*"><a href="/admin">Admin</a></li>', html)
    assert re.search(
        r'<li class="active">\s+General\s+<ul>\s+<li class="active">\s+'
        r'<a href="/admin/general/basics">Basic Settings</a>\s+</li>\s+<li>\s+'
        r'<a href="/admin/general/logging">Logging</a>',
        html,
    )
    assert '<form class="mod" id="modbasic" method="post" action="/admin">' in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert '<input type="text" name="name" size="48" value="My Project" />' in html
    assert (
        '<textarea name="descr" class="trac-resizable" rows="3" cols="50">\n'
        "Line 1\nLine &lt;2&gt;</textarea>" in html
    )
    assert '<option value="">Server&#x27;s local time zone</option>' in html or (
        '<option value="">Server\'s local time zone</option>' in html
    )
    assert '<option value="Europe/Paris">Europe/Paris</option>' in html
    assert '<option value="iso8601">ISO 8601 format</option>' in html
    assert re.search(
        r'<div class="trac-help">\s+<strong>Note:</strong> See '
        r'<a href="/wiki/TracIni">TracIni</a> for help on configuration options.',
        html,
    )

    html = submit(
        client,
        "basics",
        basics_form(
            default_timezone="Europe/Paris",
            default_language="fr",
            default_date_format="iso8601",
        ),
    )
    assert SAVED in html
    assert '<option selected="selected" value="Europe/Paris">Europe/Paris' in html
    assert '<option selected="selected" value="fr">français</option>' in html
    assert '<option selected="selected" value="iso8601">' in html
    assert '<html lang="fr">' in html


def test_basic_settings_authorization(resource_policy, actions):
    """Check permissions required to access Basic Settings panel."""
    check_authorization(
        resource_policy, "/admin/general/basics", "TRAC_ADMIN", "Basic Settings"
    )


def test_default_handler(client, admin):
    """Set default handler from the Basic Settings page."""
    hint = (
        r'<span class="hint">\s*%s is not a valid '
        r"IRequestHandler or is not enabled.\s*</span>"
    )
    set_config("trac", "default_handler", "AboutModule")

    # Confirm default value.
    html = go_to_admin(client, "basics")
    assert (
        '<option selected="selected" value="AboutModule">AboutModule</option>' in html
    )
    assert "<h1>About Trac</h1>" in text(client.get("/"))

    # Set to another valid default handler.
    html = submit(client, "basics", basics_form(default_handler="PreferencesModule"))
    assert SAVED in html
    assert (
        '<option selected="selected" value="PreferencesModule">'
        "PreferencesModule</option>" in html
    )
    assert "<h1>Preferences</h1>" in text(client.get("/"))

    # Set to valid disabled default handler.
    set_config("components", "tracjo.prefs.web_ui.PreferencesModule", "disabled")
    html = go_to_admin(client, "basics")
    assert '<option value="PreferencesModule">PreferencesModule</option>' in html
    assert re.search(hint % "PreferencesModule", html)
    response = client.get("/")
    html = text(response)
    assert response.status_code == 500
    assert "<h1>Configuration Error</h1>" in html
    assert (
        "Cannot find an implementation of the "
        "<code>IRequestHandler</code> interface named "
        "<code>PreferencesModule</code>" in html
    )
    remove_config("components", "tracjo.prefs.web_ui.preferencesmodule")

    # Set to invalid default handler.
    set_config("trac", "default_handler", "LoginModule")
    html = go_to_admin(client, "basics")
    assert '<option value="LoginModule">LoginModule</option>' in html
    assert re.search(hint % "LoginModule", html)
    # Invalid value should not be replaced on submit
    html = submit(client, "basics", basics_form(default_handler="LoginModule"))
    assert '<option value="LoginModule">LoginModule</option>' in html
    assert re.search(hint % "LoginModule", html)
    html = text(client.get("/"))
    assert "<h1>Configuration Error</h1>" in html
    assert "<code>LoginModule</code> is not a valid default handler." in html


# -- Logging


def test_logging_none(client, admin, env_dir):
    """Turn off logging."""
    set_config("logging", "log_type", "file")
    html = go_to_admin(client, "logging")
    assert "trac.log" in html
    assert 'selected="selected" value="file">File</option' in html
    html = submit(client, "logging", {"log_type": "none"})
    assert 'selected="selected" value="none">None</option' in html
    assert config.get("logging", "log_type") == "none"


def test_logging_authorization(resource_policy):
    """Check permissions required to access Logging panel."""
    check_authorization(
        resource_policy, "/admin/general/logging", "TRAC_ADMIN", "Logging"
    )


def test_logging_to_file(client, admin, env_dir):
    """Turn logging back on."""
    logger = logging.getLogger(LOGGER_NAME)
    html = go_to_admin(client, "logging")
    assert "trac.log" in html
    html = submit(
        client,
        "logging",
        {"log_type": "file", "log_file": "trac.log2", "log_level": "INFO"},
    )
    assert SAVED in html
    assert 'selected="selected" value="file">File</option' in html
    assert re.search('id="log_file".*value="trac.log2"', html)
    assert 'selected="selected">INFO</option>' in html
    assert config.get("logging", "log_type") == "file"
    assert config.get("logging", "log_file") == "trac.log2"

    # The options were applied when the request for the page started.
    (handler,) = logger.handlers
    assert handler.baseFilename == str(env_dir.resolve() / "log" / "trac.log2")
    assert logger.level == logging.INFO
    handler.flush()
    log = (env_dir / "log" / "trac.log2").read_text()
    assert "environment startup [Tracjo" in log


def test_logging_to_file_normal(client, admin, env_dir):
    """Setting logging back to normal."""
    logger = logging.getLogger(LOGGER_NAME)
    handlers = logger.handlers[:]
    set_config("logging", "log_type", "file")
    set_config("logging", "log_file", "trac.log2")
    html = go_to_admin(client, "logging")
    assert "trac.log" in html
    html = submit(
        client,
        "logging",
        {"log_type": "file", "log_file": "trac.log", "log_level": "DEBUG"},
    )
    assert 'selected="selected" value="file">File</option' in html
    assert re.search('id="log_file".*value="trac.log"', html)
    assert 'selected="selected">DEBUG</option>' in html
    (handler,) = logger.handlers
    assert handler.baseFilename == str(env_dir.resolve() / "log" / "trac.log")
    assert logger.level == logging.DEBUG

    # Back to the logging configured in the Django settings.
    submit(client, "logging", {"log_type": "none"})
    assert logger.handlers == handlers


def test_logging_page(client, admin, env_dir):
    html = go_to_admin(client, "logging")
    assert "<title>Administration: Logging – My Project</title>" in html
    assert "$(\"#log_level\").enable(type !== 'none');" in html
    assert '<option selected="selected" value="none">None</option>' in html
    assert '<option value="stderr">Console</option>' in html
    disabled = 'disabled="disabled" ' if sys.platform != "win32" else ""
    assert f'<option {disabled}value="eventlog">Windows event log</option>' in html
    assert re.search(
        r"stored inside the <code>log</code> directory of the project\s+"
        rf"environment \(<code>{re.escape(str(env_dir.resolve() / 'log'))}</code>\)\.",
        html,
    )
    assert '<a href="/wiki/TracLogging">TracLogging</a>' in html

    # An unusable destination is reported and nothing is saved.
    html = submit(
        client,
        "logging",
        {"log_type": "file", "log_file": "missing/trac.log", "log_level": "INFO"},
    )
    assert "Changes not saved. Logger configuration error: <code>" in html
    assert SAVED not in html
    assert config.get("logging", "log_type") == "none"

    response = client.post("/admin/general/logging", {"log_type": "invalid"})
    assert response.status_code == 500
    assert "<h1>Error: Invalid log type</h1>" in text(response)
    assert "Unknown log type invalid" in text(response)


# -- Permissions


def test_permissions_authorization(resource_policy):
    """Check permissions required to access Permissions panel."""
    check_authorization(
        resource_policy,
        "/admin/general/perm",
        ("PERMISSION_GRANT", "PERMISSION_REVOKE"),
        "Manage Permissions and Groups",
    )


def test_create_permission_group(client, admin, actions):
    """Create a permissions group"""
    html = go_to_admin(client, "perm")
    assert "Manage Permissions" in html
    html = submit(
        client,
        "perm",
        {"add": "Add", "subject": "somegroup", "action": "REPORT_CREATE"},
    )
    assert checkbox_value("somegroup", "REPORT_CREATE") in html
    assert PermissionRule.objects.filter(
        username="somegroup", action="REPORT_CREATE"
    ).exists()


def test_remove_permission_group(client, admin, actions):
    """Remove a permissions group"""
    PermissionSystem().grant_permission("somegroup", "REPORT_CREATE")
    html = go_to_admin(client, "perm")
    assert "Manage Permissions" in html
    value = checkbox_value("somegroup", "REPORT_CREATE")
    assert value in html
    html = submit(client, "perm", {"remove": "Remove selected items", "sel": value})
    assert "The selected permissions have been revoked." in html
    assert value not in html
    assert "somegroup" not in html
    assert not PermissionRule.objects.filter(username="somegroup").exists()


def test_add_user_to_group(client, admin, actions):
    """Add a user to a permissions group"""
    ps = PermissionSystem()
    ps.grant_permission("authenticated", "SAMPLE_MODIFY")
    html = go_to_admin(client, "perm")
    assert "Manage Permissions" in html
    html = submit(
        client, "perm", {"add": "Add", "subject": "authenticated", "group": "somegroup"}
    )
    assert "The subject authenticated has been added to the group somegroup." in html
    assert checkbox_value("authenticated", "somegroup") in html
    assert ps.get_groups_dict() == {"somegroup": ["authenticated"]}

    revoke_checkbox = checkbox_value("anonymous", "PERMISSION_GRANT")
    html = submit(
        client,
        "perm",
        {"add": "Add", "subject": "anonymous", "action": "PERMISSION_GRANT"},
    )
    assert revoke_checkbox in html

    anonymous = Client()
    html = text(anonymous.get("/admin/general/perm"))
    assert 'id="addsubj"' in html
    # the visitor may grant but not revoke
    assert 'name="sel"' not in html
    assert "Remove selected items" not in html
    response = anonymous.post(
        "/admin/general/perm",
        {"add": "Add", "subject": "someuser", "group": "authenticated"},
    )
    assert response.status_code == 403
    assert (
        "The subject <strong>someuser</strong> was not added "
        "to the group <strong>authenticated</strong>. The group "
        "has <strong>SAMPLE_MODIFY</strong> permission and you "
        "cannot grant permissions you don't possess." in text(response)
    )
    assert "authenticated" not in ps.get_groups_dict()

    html = submit(client, "perm", {"remove": "Remove", "sel": revoke_checkbox})
    assert revoke_checkbox not in html


def test_remove_user_from_group(client, admin, actions):
    """Remove a user from a permissions group"""
    ps = PermissionSystem()
    ps.grant_permission("authenticated", "somegroup")
    html = go_to_admin(client, "perm")
    assert "Manage Permissions" in html
    membership = checkbox_value("authenticated", "somegroup")
    assert membership in html
    html = submit(client, "perm", {"remove": "Remove", "sel": membership})
    assert membership not in html
    assert "No group memberships" in html
    assert ps.get_groups_dict() == {}


def test_copy_permissions(client, admin, actions):
    """Tests for the Copy Permissions functionality
    added in https://trac.edgewall.org/ticket/11099."""
    grant_msg = "The subject %s has been granted the permission %s."
    ps = PermissionSystem()

    def grant_permission(subject, action):
        html = submit(
            client, "perm", {"add": "Add", "subject": subject, "action": action}
        )
        assert grant_msg % (subject, action) in html
        assert checkbox_value(subject, action) in html

    def copy_permissions(subject, target, client=client):
        return submit(
            client, "perm", {"copy": "Add", "subject": subject, "target": target}
        )

    # Copy permissions from subject to target
    ps.grant_permission("anonymous", "SAMPLE_VIEW")
    ps.grant_permission("anonymous", "REPORT_CREATE")
    anon_perms = ps.store.get_user_permissions("anonymous")
    html = go_to_admin(client, "perm")
    for perm in anon_perms:
        assert checkbox_value("anonymous", perm) in html
        assert checkbox_value("user1", perm) not in html
    html = copy_permissions("anonymous", "user1")
    for perm in anon_perms:
        assert grant_msg % ("user1", perm) in html
        assert checkbox_value("user1", perm) in html

    # Subject doesn't have any permissions
    html = copy_permissions("noperms", "user1")
    assert "The subject noperms does not have any permissions." in html

    # Subject belongs to group but doesn't directly have any permissions
    grant_permission("group1", "SAMPLE_MODIFY")
    html = submit(
        client, "perm", {"add": "Add", "subject": "noperms", "group": "group1"}
    )
    assert "The subject noperms has been added to the group group1." in html
    html = copy_permissions("noperms", "user1")
    assert "The subject noperms does not have any permissions." in html

    # Target uses reserved all upper-case form
    reserved = "All upper-cased tokens are reserved for permission names."
    response = client.post(
        "/admin/general/perm", {"copy": "Add", "subject": "noperms", "target": "USER1"}
    )
    assert response.status_code == 500
    assert reserved in text(response)

    # Subject users reserved all upper-case form
    response = client.post(
        "/admin/general/perm", {"copy": "Add", "subject": "USER1", "target": "noperms"}
    )
    assert reserved in text(response)

    # Target already possess one of the permissions
    grant_permission("user2", anon_perms[0])
    html = copy_permissions("anonymous", "user2")
    assert grant_msg % ("user2", anon_perms[0]) not in html
    for perm in anon_perms[1:]:
        assert grant_msg % ("user2", perm) in html
        assert checkbox_value("user2", perm) in html

    # Subject has a permission that is no longer defined
    PermissionRule.objects.create(username="anonymous", action="NOTDEFINED_PERMISSION")
    html = go_to_admin(client, "perm")
    assert checkbox_value("anonymous", "NOTDEFINED_PERMISSION") in html
    anon_perms = ps.store.get_user_permissions("anonymous")
    assert "NOTDEFINED_PERMISSION" in anon_perms
    html = copy_permissions("anonymous", "user3")
    for perm in anon_perms:
        msg = grant_msg % ("user3", perm)
        if perm == "NOTDEFINED_PERMISSION":
            assert msg not in html
            assert checkbox_value("user3", perm) not in html
        else:
            assert msg in html
            assert checkbox_value("user3", perm) in html
    ps.revoke_permission("anonymous", "NOTDEFINED_PERMISSION")

    # Actor doesn't posses permission
    grant_permission("anonymous", "PERMISSION_GRANT")
    grant_permission("user3", "TRAC_ADMIN")
    html = copy_permissions("user3", "user4", client=Client())
    for perm in ps.get_users_dict()["user3"]:
        if perm != "TRAC_ADMIN":
            assert grant_msg % ("user4", perm) in html
    assert re.search(
        r"The\s+permission\s+TRAC_ADMIN\s+was\s+not\s+granted\s+to\s+user3\s+", html
    )
    assert "TRAC_ADMIN" not in ps.get_users_dict()["user4"]


def test_regression_ticket10752(client, admin, actions):
    """Test for regression of https://trac.edgewall.org/ticket/10752
    Permissions on the web admin page should be greyed out when they
    are no longer defined.
    """
    PermissionRule.objects.create(username="user", action="NOTDEFINED_PERMISSION")
    html = go_to_admin(client, "perm")
    assert (
        '<span class="missing" '
        'title="NOTDEFINED_PERMISSION is no longer defined">'
        "NOTDEFINED_PERMISSION</span>" in html
    )
    assert not re.search('<input type="checkbox" [^>]+ disabled="disabled"', html)
    assert not re.search(
        '<input type="checkbox" [^>]+'
        'title="You don\'t have permission to revoke this action" '
        "[^>]+>",
        html,
    )


def test_permissions_one_cannot_revoke(actions):
    """The permissions that a user doesn't have cannot be selected."""
    ps = PermissionSystem()
    ps.grant_permission("user", "PERMISSION_ADMIN")
    ps.grant_permission("user", "SAMPLE_VIEW")
    ps.grant_permission("other", "SAMPLE_MODIFY")
    PermissionRule.objects.create(username="other", action="NOTDEFINED_PERMISSION")
    html = go_to_admin(login("user"), "perm")

    def checkbox(subject, action):
        return re.search(
            r'<input type="checkbox" name="sel"\s+class="trac-disable-determinant"'
            r'\s+title="([^"]*)"\s+'
            rf'value="{re.escape(checkbox_value(subject, action))}"\s+(.*?)/>',
            html,
        ).groups()

    assert checkbox("user", "SAMPLE_VIEW") == ("", "")
    assert checkbox("other", "SAMPLE_MODIFY") == (
        "You don't have permission to revoke this action",
        'disabled="disabled" ',
    )
    assert checkbox("other", "NOTDEFINED_PERMISSION") == ("", "")


def test_regression_ticket11069(actions):
    """Test for regression of https://trac.edgewall.org/ticket/11069
    The permissions list should only be populated with permissions that
    the user can grant."""
    ps = PermissionSystem()
    ps.grant_permission("user", "PERMISSION_GRANT")
    ps.grant_permission("user", "SAMPLE_VIEW")
    user_perms = ps.get_user_permissions("user")
    all_actions = ps.get_actions()
    assert set(user_perms) == {"PERMISSION_GRANT", "SAMPLE_VIEW"}
    html = go_to_admin(login("user"), "perm")
    for action in all_actions:
        option = f"<option>{action}</option>"
        if action in user_perms and user_perms[action] is True:
            assert option in html
        else:
            assert option not in html


def test_regression_ticket11095(client, admin, actions):
    """Test for regression of https://trac.edgewall.org/ticket/11095
    The permission is truncated if it overflows the available space (CSS)
    and the full permission name is shown in the title on hover.
    """
    ps = PermissionSystem()
    ps.grant_permission("anonymous", "SAMPLE_VIEW")
    ps.grant_permission("anonymous", "REPORT_CREATE")
    html = go_to_admin(client, "perm")
    assert '<span title="SAMPLE_VIEW">SAMPLE_VIEW</span>' in html
    assert '<span title="REPORT_CREATE">REPORT_CREATE</span>' in html
    assert '<span title="TRAC_ADMIN">TRAC_ADMIN</span>' in html
    # subjects are in alphabetical order, upper case first
    ps.grant_permission("Zoe", "SAMPLE_VIEW")
    html = go_to_admin(client, "perm")
    assert (
        html.index("<td>Zoe</td>")
        < html.index("<td>admin</td>")
        < html.index("<td>anonymous</td>")
    )
    assert re.search(r'<tr class="odd">\s+<td>Zoe</td>', html)
    assert re.search(r'<tr class="even">\s+<td>admin</td>', html)
    assert "No permissions" not in html
    assert "No group memberships" in html


# -- Basic settings: hints


def test_regression_ticket11117(client, admin, monkeypatch):
    """Test for regression of https://trac.edgewall.org/ticket/11117
    Hint should be shown on the Basic Settings admin panel when the time
    zone database is not installed.
    """
    hint = "Install tzdata for a complete list of timezones."
    assert hint not in go_to_admin(client, "basics")

    gmt_only = ["UTC", "GMT -1:00", "GMT", "GMT +1:00"]
    monkeypatch.setattr("tracjo.admin.web_ui.all_timezones", gmt_only)
    html = go_to_admin(client, "basics")
    assert hint in html
    assert '<option value="GMT +1:00">GMT +1:00</option>' in html


def test_regression_ticket11257(client, admin, settings):
    """Test for regression of https://trac.edgewall.org/ticket/11257
    The language select of the Basic Settings admin panel is disabled when
    translations are not available.
    """
    language_select = '<select name="default_language">'
    disabled_language_select = (
        '<select disabled="disabled" name="default_language" '
        'title="Translations are currently unavailable">'
    )

    html = go_to_admin(client, "basics")
    assert language_select in html
    assert '<option value="pt_BR">Português Brasileiro</option>' in html

    settings.USE_I18N = False
    html = go_to_admin(client, "basics")
    assert disabled_language_select in html
    assert '<option value="pt_BR">' not in html


# -- Plugins

PLUGIN = b'''"""A plugin for the tests.

It lists [wiki:WikiStart links] and `code`.
"""

from tracjo.core.components import Component

summary = "Sample <plugin>"
author = "Trac Hacks"
author_email = "hacks@example.org"
home_page = "https://example.org/sample"
license = "BSD"
version = "0.3"


class SamplePlugin(Component):
    """Does nothing.

    Really ''nothing''.
    """


class Undocumented(Component):
    pass
'''


def test_plugin_settings(client, admin, env_dir):
    """Check plugin settings."""
    html = go_to_admin(client, "plugin")
    assert "Manage Plugins" in html
    assert "Install Plugin" in html


def test_plugins_authorization(resource_policy):
    """Check permissions required to access Logging panel."""
    check_authorization(
        resource_policy, "/admin/general/plugin", "TRAC_ADMIN", "Manage Plugins"
    )


def test_plugins_page(client, admin, env_dir):
    html = go_to_admin(client, "plugin")
    assert "<title>Administration: Plugins – My Project</title>" in html
    assert re.search(
        r'<h2>\s+Manage Plugins <span class="trac-count">\(1\)</span>\s+</h2>', html
    )
    assert (
        '<form id="addplug" class="addnew" method="post" '
        'enctype="multipart/form-data" action="/admin/general/plugin">' in html
    )
    assert "Upload a plugin made of a single Python source file." in html
    assert "The web server may need to be restarted" in html
    assert 'disabled="disabled" />\n            </label>' not in html
    assert '<form id="edit-plugin-tracjo" method="post"' in html
    assert '<div class="plugin" id="trac-plugin-Tracjo">' in html
    assert re.search(r'<h3 class="foldable">Tracjo \d+\.\d+', html)
    assert 'href="/admin/general/plugin?show=Tracjo#trac-plugin-Tracjo">+</a>' in html
    assert 'href="/admin/general/plugin#trac-plugin-Tracjo">&ndash;</a>' in html
    # the core is not a file of the plugins directory
    assert 'name="uninstall"' not in html

    # A module
    assert re.search(
        r'<td id="trac-mod-tracjo.web.about"\s+class="trac-module">\s+'
        r'<p class="trac-heading">\s+'
        r'<span class="trac-name">tracjo.web.about.\*</span>\s+'
        r'<span class="trac-summary"> &mdash; The &quot;About Trac&quot; page',
        html,
    )
    # A required component cannot be disabled
    assert re.search(
        r'<td class="sel trac-component">\s+'
        r'<input type="checkbox" name="enable"\s+'
        r'value="tracjo.web.about.AboutModule"\s+'
        r'checked="checked" disabled="disabled" />',
        html,
    )
    # A component with documentation, which is folded
    assert re.search(
        r'<td id="trac-comp-tracjo.accounts.api.LoginModule"\s+'
        r'class="trac-component collapsed">\s+'
        r'<p class="trac-heading foldable">\s+<a class="trac-name"\s+'
        r'href="/admin/general/plugin\?show=tracjo.accounts.api.LoginModule'
        r'#trac-comp-tracjo.accounts.api.LoginModule">LoginModule</a>\s+'
        r'<span class="trac-summary"> &mdash; User authentication manager.</span>'
        r"\s+</p>\s+<div><p>\s+Users log in through the form",
        html,
    )
    assert re.search(
        r'<input type="hidden" name="component"\s+'
        r'value="tracjo.accounts.api.LoginModule" />\s+'
        r'<input type="checkbox" name="enable"\s+'
        r'value="tracjo.accounts.api.LoginModule"\s+checked="checked" />',
        html,
    )
    assert '<input type="hidden" name="plugin" value="0" />' in html
    assert '<a href="/wiki/TracPlugins">TracPlugins</a>' in html

    # Showing the documentation of one component
    html = text(
        client.get("/admin/general/plugin?show=tracjo.accounts.api.LoginModule")
    )
    assert re.search(
        r'<td id="trac-comp-tracjo.accounts.api.LoginModule"\s+'
        r'class="trac-component">\s+<p class="trac-heading foldable">\s+'
        r'<a class="trac-name"\s+href="/admin/general/plugin'
        r'#trac-comp-tracjo.accounts.api.LoginModule">',
        html,
    )
    assert 'class="trac-component">' in html
    assert html.count('class="trac-component">') == 1
    # ... and of all the components of a plugin
    html = text(client.get("/admin/general/plugin?show=Tracjo"))
    assert 'class="trac-component collapsed">' not in html


def test_plugins_page_without_plugins_directory(client, admin, settings, tmp_path):
    settings.TRACJO_PLUGINS_DIR = tmp_path / "missing"
    html = go_to_admin(client, "plugin")
    assert "does not have sufficient permissions to store files" in html
    assert re.search(r'name="plugin_file"[^>]+disabled="disabled" />', html)
    assert re.search(r'name="install"[^>]+disabled="disabled" />', html)
    response = client.post(
        "/admin/general/plugin",
        {"install": "Install", "plugin_file": SimpleUploadedFile("x.py", b"")},
    )
    assert response.status_code == 500
    assert not (tmp_path / "missing").exists()


def test_enable_and_disable_component(client, admin, env_dir):
    """Components are switched on and off in the [components] section."""
    name = "tracjo.prefs.web_ui.LocalizationPreferencePanel"
    enabled = re.compile(rf'name="enable"\s+value="{name}"\s+checked="checked" />')
    components = [
        "tracjo.prefs.web_ui.GeneralPreferencePanel",
        "tracjo.prefs.web_ui.UserInterfacePreferencePanel",
        name,
    ]
    html = go_to_admin(client, "plugin")
    assert enabled.search(html)

    response = client.post(
        "/admin/general/plugin",
        {"update": "Apply changes", "plugin": "0", "component": components,
         "enable": components[:2]},
    )  # fmt: skip
    assert response.status_code == 302
    assert response.url == "/admin/general/plugin#no1"
    html = text(client.get("/admin/general/plugin"))
    assert re.search(
        r"The following component has been disabled:"
        r'<table class="trac-pluglist"><tbody><tr>'
        r'<td class="trac-name">LocalizationPreferencePanel</td>'
        r'<td class="trac-name">\(tracjo.prefs.web_ui.\*\)</td>',
        html,
    )
    assert not enabled.search(html)
    assert config.get("components", name) == "disabled"
    assert dict(config["components"].options(defaults=False)) == {
        name.lower(): "disabled"
    }
    assert client.get("/prefs/localization").status_code == 404

    html = submit(
        client,
        "plugin",
        {"update": "Apply changes", "component": components, "enable": components},
    )
    assert "The following component has been enabled:" in html
    assert enabled.search(html)
    assert config.get("components", name) == "enabled"
    assert client.get("/prefs/localization").status_code == 200


def test_install_and_uninstall_plugin(client, admin, env_dir, plugin_modules):
    """A single-file plugin is uploaded to the plugins directory of the
    environment, and removed from it."""
    plugins_dir = env_dir / "plugins"
    go_to_admin(client, "plugin")
    upload = SimpleUploadedFile("tracjo_test_sample.py", PLUGIN)
    html = submit(client, "plugin", {"install": "Install", "plugin_file": upload})
    assert (plugins_dir / "tracjo_test_sample.py").read_bytes() == PLUGIN
    assert (
        "The plugin tracjo_test_sample.py has been installed. The web server "
        "may need to be restarted for it to be available to all requests." in html
    )

    # The plugin is loaded and its components are enabled
    assert "tracjo_test_sample" in sys.modules
    plugin = next(c for c in registry.components if c.__name__ == "SamplePlugin")
    assert registry.is_enabled(plugin)
    assert re.search(
        r'<h2>\s+Manage Plugins <span class="trac-count">\(2\)</span>', html
    )
    assert '<form id="edit-plugin-tracjo-test-sample" method="post"' in html
    assert '<div class="plugin" id="trac-plugin-tracjo-test-sample">' in html
    assert '<h3 class="foldable">tracjo-test-sample 0.3</h3>' in html
    assert '<p class="summary">Sample &lt;plugin&gt;</p>' in html
    assert re.search(
        r"<dt>Author:</dt>\s+<dd>\s+"
        r'<a href="mailto:hacks@example.org">\s+Trac Hacks\s+</a>\s+</dd>',
        html,
    )
    assert re.search(
        r"<dt>Home page:</dt>\s+<dd>\s+"
        r'<a onclick="window.open\(this.href\); return false"\s+'
        r'href="https://example.org/sample">https://example.org/sample</a>',
        html,
    )
    assert re.search(r"<dt>License:</dt>\s+<dd>BSD</dd>", html)
    assert "<dt>Maintainer:</dt>" not in html
    assert re.search(
        r'<input type="hidden" name="plugin_filename"\s+'
        r'value="tracjo_test_sample.py" />\s+'
        r'<input type="submit" name="uninstall" value="Uninstall"',
        html,
    )
    assert '<input type="hidden" name="plugin" value="1" />' in html
    # The documentation is formatted as wiki text
    assert re.search(
        r'<td id="trac-mod-tracjo_test_sample"\s+class="trac-module collapsed">', html
    )
    assert '<span class="trac-summary"> &mdash; A plugin for the tests.</span>' in html
    assert re.search(
        r"<div><p>\s+It lists <a [^>]*>links</a> and <code>code</code>", html
    )
    assert re.search(r"<div><p>\s+Really <em>nothing</em>.\s+</p>", html)
    assert re.search(
        r'<td id="trac-comp-tracjo_test_sample.Undocumented"\s+'
        r'class="trac-component collapsed">\s+<p class="trac-heading">\s+'
        r'<span class="trac-name">Undocumented</span>\s+</p>\s+</td>',
        html,
    )
    assert re.search(
        r'name="enable"\s+value="tracjo_test_sample.SamplePlugin"\s+'
        r'checked="checked" />',
        html,
    )

    # It is listed on the About page
    PermissionSystem().grant_permission("admin", "CONFIG_VIEW")
    html = text(client.get("/about"))
    assert re.search(
        r"<h2>Installed Plugins</h2>.*<tr>\s+<th>\s+"
        r'<a href="https://example.org/sample">tracjo-test-sample</a>\s+</th>\s+'
        r"<td>0.3</td>\s+"
        rf'<td class="file">{re.escape(str(plugins_dir.resolve()))}'
        r"/tracjo_test_sample.py</td>",
        html,
        re.S,
    )

    # Installing it again is refused
    upload = SimpleUploadedFile("tracjo_test_sample.py", b"")
    response = client.post(
        "/admin/general/plugin", {"install": "Install", "plugin_file": upload}
    )
    assert response.status_code == 500
    assert "Plugin tracjo_test_sample.py already installed" in text(response)
    assert (plugins_dir / "tracjo_test_sample.py").read_bytes() == PLUGIN

    # Uninstall
    html = submit(
        client,
        "plugin",
        {"uninstall": "Uninstall", "plugin_filename": "tracjo_test_sample.py",
         "plugin": "1"},
    )  # fmt: skip
    assert not (plugins_dir / "tracjo_test_sample.py").exists()
    assert (
        "The plugin tracjo_test_sample.py has been uninstalled. The web server "
        "may need to be restarted for it to be gone from all requests." in html
    )
    assert "tracjo_test_sample" not in sys.modules
    assert not [c for c in registry.components if c.__name__ == "SamplePlugin"]
    assert "trac-plugin-tracjo-test-sample" not in html
    assert "Installed Plugins" not in text(client.get("/about"))


def test_install_plugin_checks_the_upload(client, admin, env_dir):
    plugins_dir = env_dir / "plugins"

    def install(**data):
        response = client.post("/admin/general/plugin", {"install": "Install", **data})
        assert response.status_code == 500
        assert list(plugins_dir.iterdir()) == []
        return text(response)

    assert "No file uploaded" in install()
    assert "No file uploaded" in install(plugin_file="plugin.py")
    egg = SimpleUploadedFile("Plugin-1.0-py3.egg", b"PK")
    assert "Uploaded file is not a Python source file" in install(plugin_file=egg)


def test_install_plugin_keeps_the_file_name_only(
    client, admin, env_dir, plugin_modules
):
    upload = SimpleUploadedFile("placeholder.py", b"")
    # what a browser on Windows may send
    upload.name = "C:\\plugins\\..\\tracjo_test_named.py"
    submit(client, "plugin", {"install": "Install", "plugin_file": upload})
    assert [path.name for path in (env_dir / "plugins").glob("*.py")] == [
        "tracjo_test_named.py"
    ]
    assert list(env_dir.glob("*.py")) == []


def test_install_plugin_that_cannot_be_loaded(client, admin, env_dir, plugin_modules):
    upload = SimpleUploadedFile("tracjo_test_broken.py", b"raise RuntimeError('no')\n")
    html = submit(client, "plugin", {"install": "Install", "plugin_file": upload})
    assert (
        "The plugin tracjo_test_broken.py has been installed but could not be "
        "loaded. Inspect the log for more information." in html
    )
    assert (env_dir / "plugins" / "tracjo_test_broken.py").exists()
    assert "tracjo_test_broken" not in sys.modules


def test_uninstall_only_removes_plugins(client, admin, env_dir):
    """Only the Python files of the plugins directory can be removed."""
    plugins_dir = env_dir / "plugins"
    (plugins_dir / "notes.txt").write_text("keep")
    (env_dir / "secret.py").write_text("keep")
    (plugins_dir / "sub").mkdir()
    (plugins_dir / "sub" / "module.py").write_text("keep")
    for filename in ("notes.txt", "../secret.py", "sub/module.py", "missing.py", ""):
        html = submit(
            client, "plugin", {"uninstall": "Uninstall", "plugin_filename": filename}
        )
        assert "has been uninstalled" not in html
    assert (plugins_dir / "notes.txt").exists()
    assert (env_dir / "secret.py").exists()
    assert (plugins_dir / "sub" / "module.py").exists()


def test_component_documentation_that_cannot_be_rendered(
    client, admin, env_dir, monkeypatch, caplog
):
    """The page shows the text of the documentation that the wiki engine
    fails to format."""

    def fail(context, text, *args):
        raise RuntimeError("cannot format")

    monkeypatch.setattr("tracjo.admin.templatetags.trac_admin.wiki_to_html", fail)
    html = go_to_admin(client, "plugin")
    assert "<div><pre>Users log in through the form at ``/login``" in html
    assert "Unable to render component documentation: " in caplog.text
    assert "RuntimeError: cannot format" in caplog.text


# -- URLs


def test_admin_urls(client, admin):
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/general").status_code == 200
    assert client.get("/admin/general/perm").status_code == 200
    # the rest of the path is for the panel
    assert client.get("/admin/general/perm/some/path").status_code == 200
    response = client.get("/admin/nope")
    assert response.status_code == 404
    assert "Unknown administration panel" in text(response)
    assert client.get("/admin/general/nope").status_code == 404
    response = client.get("/admin/")
    assert response.status_code == 301
    assert response.url == "/admin"


def test_admin_requires_a_panel(client):
    response = client.get("/admin")
    assert response.status_code == 404
    assert "No administration panels available" in text(response)
    assert 'href="/admin"' not in text(client.get("/prefs"))
    registry.disable_component("tracjo.admin.web_ui.AdminModule")
    assert client.get("/admin").status_code == 404
