"""Tests of the administration panels (ported from
``trac/admin/tests/web_ui.py``)."""

import logging
import os

import pytest
from django.http import HttpResponseRedirect

from tracjo.admin.web_ui import (
    AdminModule,
    BasicsAdminPanel,
    PermissionAdminPanel,
    PluginAdminPanel,
    _save_config,
)
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.loader import load_py_files
from tracjo.core.log import LOGGER_NAME, LoggingSystem
from tracjo.perm.api import PermissionDenied, PermissionSystem
from tracjo.perm.models import PermissionRule
from tracjo.web.api import HTTPNotFound
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def notices(req):
    return [str(notice) for notice in req.chrome["notices"]]


def warnings(req):
    return [str(warning) for warning in req.chrome["warnings"]]


@pytest.fixture
def admin():
    """The name of a user holding ``TRAC_ADMIN``."""
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    return "admin"


def process_request(req, cat_id=None, panel_id=None, path_info=None):
    return AdminModule().process_request(req, cat_id, panel_id, path_info)


# -- PermissionAdminPanel


def render_perm_panel(req):
    return PermissionAdminPanel().render_admin_panel(req, "general", "perm", None)


def _test_invalid_user(admin, subject="", action="", target="", group=""):
    req = MockRequest(
        authname=admin,
        method="POST",
        args={
            "add": True,
            "subject": subject,
            "target": target,
            "group": group,
            "action": action,
        },
    )

    with pytest.raises(TracError) as excinfo:
        render_perm_panel(req)

    assert str(excinfo.value) == (
        "All upper-cased tokens are reserved for permission names."
    )


def test_grant_permission_invalid_username(admin, actions):
    _test_invalid_user(admin, subject="USER", action="SAMPLE_VIEW")


def test_add_subject_to_group_invalid_subject_or_group(admin, actions):
    _test_invalid_user(admin, subject="user", group="GROUP")
    _test_invalid_user(admin, subject="USER", group="group")


def test_copy_permissions_invalid_subject_or_target(admin, actions):
    _test_invalid_user(admin, subject="user1", target="USER2")
    _test_invalid_user(admin, subject="USER1", target="user2")


def test_grant_permission(admin, actions):
    req = MockRequest(
        authname=admin,
        method="POST",
        args={"add": True, "subject": " user1 ", "action": "SAMPLE_VIEW"},
    )
    response = render_perm_panel(req)

    assert isinstance(response, HttpResponseRedirect)
    assert response.url == "/admin/general/perm"
    assert notices(req) == [
        "The subject user1 has been granted the permission SAMPLE_VIEW."
    ]
    assert PermissionSystem().get_users_dict()["user1"] == ["SAMPLE_VIEW"]


def test_grant_permission_unknown_action(admin, actions):
    req = MockRequest(
        authname=admin,
        method="POST",
        args={"add": True, "subject": "user1", "action": "SAMPLE_NOPE"},
    )
    with pytest.raises(TracError, match="Unknown action"):
        render_perm_panel(req)


def test_grant_permission_action_already_granted(admin, actions):
    """Warning is added when granting an action that has already
    been granted.
    """
    PermissionSystem().grant_permission("anonymous", "SAMPLE_VIEW")
    req = MockRequest(
        authname=admin,
        method="POST",
        args={"add": True, "subject": "anonymous", "action": "SAMPLE_VIEW"},
    )

    assert isinstance(render_perm_panel(req), HttpResponseRedirect)

    assert "The user anonymous already has permission SAMPLE_VIEW." in warnings(req)


def test_grant_permission_group_already_granted(admin, actions):
    """Warning is added when adding a subject to a group and the
    subject is already a member of the group.
    """
    PermissionSystem().grant_permission("user1", "group1")
    req = MockRequest(
        authname=admin,
        method="POST",
        args={"add": True, "subject": "user1", "group": "group1"},
    )

    assert isinstance(render_perm_panel(req), HttpResponseRedirect)

    assert "The user user1 is already in the group group1." in warnings(req)


def test_grant_permission_with_permission_grant(actions):
    """User can only grant permissions they possess."""
    ps = PermissionSystem()
    ps.grant_permission("user1", "PERMISSION_GRANT")
    ps.grant_permission("group1", "SAMPLE_ADMIN")
    req = MockRequest(
        method="POST",
        authname="user1",
        args={"add": True, "subject": "user2", "group": "group1"},
    )

    with pytest.raises(PermissionDenied) as excinfo:
        render_perm_panel(req)

    assert str(excinfo.value) == (
        "The subject <strong>user2</strong> was not added "
        "to the group <strong>group1</strong>. The "
        "group has <strong>SAMPLE_ADMIN</strong> permission "
        "and you cannot grant permissions you don't possess."
    )
    assert "group1" not in ps.get_groups_dict().get("group1", [])

    req = MockRequest(
        method="POST",
        authname="user1",
        args={"add": True, "subject": "user2", "action": "SAMPLE_VIEW"},
    )
    with pytest.raises(PermissionDenied):
        render_perm_panel(req)
    assert "user2" not in ps.get_users_dict()


def test_grant_undefined_permission_with_permission_grant(actions):
    """Undefined permission is granted without checking granter."""
    ps = PermissionSystem()
    ps.grant_permission("user1", "PERMISSION_GRANT")
    PermissionRule.objects.create(username="group1", action="TEST_PERM")
    req = MockRequest(
        method="POST",
        authname="user1",
        args={"add": True, "subject": "user2", "group": "group1"},
    )

    assert isinstance(render_perm_panel(req), HttpResponseRedirect)

    assert "TEST_PERM" in ps.get_user_permissions("group1", undefined=True)
    assert "user2" in ps.get_groups_dict()["group1"]
    assert notices(req) == ["The subject user2 has been added to the group group1."]


def test_copy_permissions_to_subject(admin, actions, caplog):
    """Copy permissions to subject.

    Undefined actions are skipped.
    """
    ps = PermissionSystem()
    ps.grant_permission("user1", "SAMPLE_VIEW")
    ps.grant_permission("user1", "REPORT_CREATE")
    PermissionRule.objects.create(username="user1", action="TEST_PERM")
    req = MockRequest(
        authname=admin,
        method="POST",
        args={"copy": True, "subject": "user1", "target": "user2"},
    )

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        assert isinstance(render_perm_panel(req), HttpResponseRedirect)

    assert ps.get_users_dict().get("user2") == ["REPORT_CREATE", "SAMPLE_VIEW"]
    assert len(notices(req)) == 2
    assert (
        "The subject user2 has been granted the permission REPORT_CREATE."
        in notices(req)
    )
    assert "The subject user2 has been granted the permission SAMPLE_VIEW." in notices(
        req
    )
    messages = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert (
        "WARNING",
        "Skipped granting TEST_PERM to user2: permission unavailable.",
    ) in messages
    assert ("INFO", "Granted permission for REPORT_CREATE to user2") in messages
    assert ("INFO", "Granted permission for SAMPLE_VIEW to user2") in messages


def test_copy_permissions_not_possessed(actions):
    """Permissions that the user doesn't have are not copied."""
    ps = PermissionSystem()
    ps.grant_permission("user1", "PERMISSION_GRANT")
    ps.grant_permission("user1", "SAMPLE_VIEW")
    ps.grant_permission("user3", "SAMPLE_VIEW")
    ps.grant_permission("user3", "SAMPLE_MODIFY")
    req = MockRequest(
        authname="user1",
        method="POST",
        args={"copy": True, "subject": "user3", "target": "user4"},
    )
    render_perm_panel(req)
    assert ps.get_users_dict().get("user4") == ["SAMPLE_VIEW"]
    assert warnings(req) == [
        "The permission SAMPLE_MODIFY was not granted to user3 because "
        "users cannot grant permissions they don't possess."
    ]

    req = MockRequest(
        authname="user1",
        method="POST",
        args={"copy": True, "subject": "nobody", "target": "user4"},
    )
    render_perm_panel(req)
    assert warnings(req) == ["The subject nobody does not have any permissions."]


def test_revoke_permissions(admin, actions):
    from tracjo.utils.text import unicode_to_base64

    def sel(subject, action):
        return f"{unicode_to_base64(subject)}:{unicode_to_base64(action)}"

    ps = PermissionSystem()
    ps.grant_permission("üser", "SAMPLE_VIEW")
    ps.grant_permission("üser", "SAMPLE_MODIFY")
    ps.grant_permission("üser", "group1")
    req = MockRequest(
        authname=admin,
        method="POST",
        args={
            "remove": True,
            "sel": [
                sel("üser", "SAMPLE_VIEW"),
                sel("üser", "group1"),
                sel("nobody", "SAMPLE_VIEW"),
            ],
        },
    )
    assert isinstance(render_perm_panel(req), HttpResponseRedirect)
    assert notices(req) == ["The selected permissions have been revoked."]
    assert ps.get_users_dict()["üser"] == ["SAMPLE_MODIFY"]
    assert ps.get_groups_dict() == {}

    # PERMISSION_REVOKE is required
    ps.grant_permission("user1", "PERMISSION_GRANT")
    req = MockRequest(
        authname="user1",
        method="POST",
        args={"remove": True, "sel": sel("üser", "SAMPLE_MODIFY")},
    )
    with pytest.raises(PermissionDenied):
        render_perm_panel(req)
    assert ps.get_users_dict()["üser"] == ["SAMPLE_MODIFY"]


def test_permission_panel_template_data(actions):
    ps = PermissionSystem()
    ps.grant_permission("user1", "PERMISSION_GRANT")
    ps.grant_permission("user1", "SAMPLE_VIEW")
    ps.grant_permission("user2", "group1")
    req = MockRequest(authname="user1")
    template, data = render_perm_panel(req)
    assert template == "admin_perms.html"
    assert data["actions"] == ps.get_actions()
    assert {"PERMISSION_ADMIN", "PERMISSION_GRANT", "PERMISSION_REVOKE"} <= set(
        data["actions"]
    )
    assert data["allowed_actions"] == ["PERMISSION_GRANT", "SAMPLE_VIEW"]
    assert data["perms"] == {"user1": ["PERMISSION_GRANT", "SAMPLE_VIEW"]}
    assert data["groups"] == {"group1": ["user2"]}


# -- PluginAdminPanel


def render_plugin_panel(req):
    return PluginAdminPanel().render_admin_panel(req, "general", "plugin", None)


def test_abstract_component_not_visible(env_dir):
    class AbstractComponent(Component):
        abstract = True

    class NotAbstractComponent(Component):
        abstract = False

    req = MockRequest()
    data = render_plugin_panel(req)[1]

    components = []
    for plugin in data["plugins"]:
        if __name__ in plugin["modules"]:
            components = plugin["modules"][__name__]["components"]
    assert "AbstractComponent" not in components
    assert "NotAbstractComponent" in components


def test_single_file_plugin_metadata(env_dir, plugin_modules):
    """Metadata is read from single-file plugins."""
    plugin_metadata = {
        "author": "Trac Hacks",
        "author_email": "trac-hacks@domain.com",
        "home_page": "https://trac-hacks.org/wiki/SingleFilePlugin",
        "license": "BSD",
        "summary": "The single-file plugin",
        "trac": "https://my.trac.com",
    }
    plugin_content = """\
from tracjo.core.components import Component

author = '{author}'
author_email = '{author_email}'
home_page = '{home_page}'
license = '{license}'
summary = '{summary}'
trac = '{trac}'


class SingleFilePlugin(Component):
    pass
""".format(**plugin_metadata)

    file_path = env_dir / "plugins" / "single_file_plugin.py"
    file_path.write_text(plugin_content)
    load_py_files(env_dir / "plugins", auto_enable=True)

    req = MockRequest()
    template, data = render_plugin_panel(req)

    assert template == "admin_plugins.html"
    assert data["readonly"] is False
    assert data["show"] is None
    discovered_metadata = {}
    for item in data["plugins"]:
        if item["name"] == "single-file-plugin":
            discovered_metadata = item["info"]

    for key in plugin_metadata:
        assert discovered_metadata[key] == plugin_metadata[key]


def test_plugin_panel_readonly_without_plugins_directory(settings, tmp_path):
    settings.TRACJO_PLUGINS_DIR = tmp_path / "missing"
    assert render_plugin_panel(MockRequest())[1]["readonly"] is True
    settings.TRACJO_PLUGINS_DIR = None
    assert render_plugin_panel(MockRequest())[1]["readonly"] is True
    assert render_plugin_panel(MockRequest(args={"show": "Tracjo"}))[1]["show"] == (
        "Tracjo"
    )


def test_update_components():
    """Components are enabled and disabled in the [components] section."""
    name = "tracjo.prefs.web_ui.AdvancedPreferencePanel"
    other = "tracjo.prefs.web_ui.GeneralPreferencePanel"
    from tracjo.prefs.web_ui import AdvancedPreferencePanel

    req = MockRequest(
        method="POST",
        args={"component": [name, other], "enable": [other], "plugin": "0"},
    )
    response = render_plugin_panel(req)
    assert response.url == "/admin/general/plugin#no1"
    assert config.get("components", name) == "disabled"
    assert not config.has_option("components", other, defaults=False)
    assert not registry.is_enabled(AdvancedPreferencePanel)
    assert notices(req) == [
        "The following component has been disabled:"
        '<table class="trac-pluglist"><tbody><tr>'
        '<td class="trac-name">AdvancedPreferencePanel</td>'
        '<td class="trac-name">(tracjo.prefs.web_ui.*)</td>'
        "</tr></tbody></table>"
    ]

    req = MockRequest(
        method="POST", args={"component": [name, other], "enable": [name, other]}
    )
    response = render_plugin_panel(req)
    assert response.url == "/admin/general/plugin"
    assert config.get("components", name) == "enabled"
    assert registry.is_enabled(AdvancedPreferencePanel)
    assert notices(req)[0].startswith("The following component has been enabled:")

    # nothing to change
    req = MockRequest(
        method="POST", args={"component": [name, other], "enable": [name, other]}
    )
    render_plugin_panel(req)
    assert notices(req) == []


def test_update_components_sets_option_defaults():
    """The defaults of the options of a component are stored when the
    component gets enabled."""
    from tracjo.core.config import Option

    class Configurable(Component):
        setting = Option("test-plugin", "setting", "default value")

    name = f"{__name__}.Configurable"
    assert not config.has_option("test-plugin", "setting", defaults=False)
    req = MockRequest(method="POST", args={"component": name, "enable": name})
    render_plugin_panel(req)
    assert config.get("components", name) == "enabled"
    assert registry.is_enabled(Configurable)
    assert config.get("test-plugin", "setting") == "default value"
    assert config.has_option("test-plugin", "setting", defaults=False)

    # several changes at once
    req = MockRequest(
        method="POST",
        args={
            "component": [name, "tracjo.prefs.web_ui.AdvancedPreferencePanel"],
            "enable": [],
        },
    )
    render_plugin_panel(req)
    notice = notices(req)[0]
    assert notice.startswith("The following components have been disabled:")
    # sorted by their full names
    assert notice.index("Configurable") < notice.index("AdvancedPreferencePanel")


# -- LoggingAdminPanel


def test_render_admin_panel(env_dir, admin):
    """GET request for admin panel."""
    req = MockRequest(authname=admin, path_info="/admin/general/logging")

    response = process_request(req, "general", "logging")
    data = response.context_data

    assert response.template_name == "admin_logging.html"
    assert data["log"]["type"] == "none"
    assert [t["name"] for t in data["log"]["types"]] == [
        "none",
        "stderr",
        "file",
        "syslog",
        "eventlog",
    ]
    assert [t["name"] for t in data["log"]["types"] if t["selected"]] == ["none"]
    assert data["log"]["level"] == "INFO"
    assert data["log"]["levels"] == ["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]
    assert data["log"]["file"] == "trac.log"
    assert data["log"]["dir"] == LoggingSystem().log_dir
    assert data["log"]["dir"] == os.path.realpath(env_dir / "log")


def test_invalid_log_type_raises(env_dir, admin):
    """Invalid log type raises TracError."""
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "invalid"},
    )

    with pytest.raises(TracError, match="Unknown log type invalid"):
        process_request(req, "general", "logging")


def test_invalid_log_level_raises(env_dir, admin):
    """Invalid log level raises TracError."""
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "stderr", "log_level": "INVALID"},
    )

    with pytest.raises(TracError, match="Unknown log level INVALID"):
        process_request(req, "general", "logging")


def test_empty_log_file_raises(env_dir, admin):
    """Empty log file raises TracError."""
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "file", "log_level": "DEBUG", "log_file": ""},
    )

    with pytest.raises(TracError, match="You must specify a log file"):
        process_request(req, "general", "logging")


def test_invalid_log_configuration_not_saved(env_dir, admin):
    """Invalid log configuration is reverted and not saved."""
    logging_config = config["logging"]
    log_type = logging_config.get("log_type")
    log_file = logging_config.get("log_file")
    log_level = logging_config.get("log_level")
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={
            "log_type": "file",
            "log_level": log_level,
            "log_file": "/path/to/invalid/file",
        },
    )

    response = process_request(req, "general", "logging")

    assert isinstance(response, HttpResponseRedirect)
    assert len(warnings(req)) == 1
    assert "Changes not saved. Logger configuration error:" in warnings(req)[0]
    assert "<code>FileNotFoundError:" in warnings(req)[0]
    assert log_type != "file"
    assert log_type == logging_config.get("log_type")
    assert log_level == logging_config.get("log_level")
    assert log_file == logging_config.get("log_file")


def test_log_type_none(env_dir, admin):
    """When log type is none, TracError is not raised even if log level and
    log file in the parameters are missing.
    """
    logging_config = config["logging"]
    logging_config.set("log_type", "file")
    logging_config.set("log_level", "WARN")
    logging_config.set("log_file", os.devnull)

    req = MockRequest(authname=admin, path_info="/admin/general/logging")
    data = process_request(req, "general", "logging").context_data
    assert data["log"]["level"] == "WARNING"
    assert "WARNING" in data["log"]["levels"]

    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "none"},
    )
    assert isinstance(process_request(req, "general", "logging"), HttpResponseRedirect)
    assert logging_config.get("log_type") == "none"
    assert logging_config.get("log_level") == "WARN"
    assert logging_config.get("log_file") == os.devnull


def test_change_log_type(env_dir, admin):
    """Change the log type."""
    logging_config = config["logging"]
    log_type = logging_config.get("log_type")
    log_file = logging_config.get("log_file")
    log_level = logging_config.get("log_level")
    logger = logging.getLogger(LOGGER_NAME)
    logger_state = (logger.level, logger.handlers[:])
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "file", "log_level": log_level, "log_file": log_file},
    )

    response = process_request(req, "general", "logging")

    assert response.url == "/admin/general/logging"
    assert warnings(req) == []
    assert notices(req) == ["Your changes have been saved."]
    assert log_type != "file"
    assert logging_config.get("log_type") == "file"
    assert log_level == logging_config.get("log_level")
    assert log_file == logging_config.get("log_file")
    # Checking the configuration does not change the logger: the options
    # are applied when the next request starts.
    assert (logger.level, logger.handlers) == logger_state
    assert (env_dir / "log" / "trac.log").exists()


def test_change_log_level(env_dir, admin):
    """Change the log level."""
    logging_config = config["logging"]
    log_type = "stderr"
    logging_config.set("log_type", log_type)
    log_level = logging_config.get("log_level")
    log_file = logging_config.get("log_file")
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": log_type, "log_level": "ERROR", "log_file": log_file},
    )

    assert isinstance(process_request(req, "general", "logging"), HttpResponseRedirect)

    assert warnings(req) == []
    assert log_type == logging_config.get("log_type")
    assert log_level != "ERROR"
    assert logging_config.get("log_level") == "ERROR"
    assert log_file == logging_config.get("log_file")


def test_change_log_file(env_dir, admin):
    """Change the log file."""
    logging_config = config["logging"]
    log_type = "file"
    logging_config.set("log_type", log_type)
    log_level = logging_config.get("log_level")
    log_file = logging_config.get("log_file")
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": log_type, "log_level": log_level, "log_file": "trac.log.1"},
    )

    assert isinstance(process_request(req, "general", "logging"), HttpResponseRedirect)

    assert warnings(req) == []
    assert log_type == logging_config.get("log_type")
    assert log_level == logging_config.get("log_level")
    assert log_file != "trac.log.1"
    assert logging_config.get("log_file") == "trac.log.1"


def test_unchanged_log_configuration_is_not_saved(env_dir, admin):
    req = MockRequest(
        authname=admin,
        path_info="/admin/general/logging",
        method="POST",
        args={"log_type": "none"},
    )
    process_request(req, "general", "logging")
    assert notices(req) == []
    assert not config.has_option("logging", "log_type", defaults=False)


# -- AdminModule


def test_panels_are_sorted_and_grouped(admin, actions):
    from tracjo.admin.api import IAdminPanelProvider

    class TicketPanels(Component, IAdminPanelProvider):
        def get_admin_panels(self, request):
            yield ("ticket", "Ticket System", "versions", "Versions")
            yield ("ticket", "Ticket System", "components", "Components")
            yield ("accounts", "Accounts", "users", "Users")

        def render_admin_panel(self, request, category, page, path_info):
            return "admin_sample.html", {"page": page, "path_info": path_info}

    registry.enable_component(TicketPanels)
    # The real panels of the ticket system are left out.
    registry.disable_component("tracjo.tickets.admin")
    req = MockRequest(authname=admin, path_info="/admin")
    response = process_request(req)

    # Without a category, the first panel is shown: the basic settings.
    assert response.template_name == "admin_basics.html"
    data = response.context_data
    assert (data["active_cat"], data["active_panel"]) == ("general", "basics")
    assert data["panel_href"]() == "/admin/general/basics"
    assert data["panel_href"]("x", order="asc") == "/admin/general/basics/x?order=asc"
    panels = [
        (category["id"], category["label"], [item["panel"]["id"] for item in items])
        for category, items in data["panels"]
    ]
    assert panels == [
        ("general", "General", ["basics", "logging", "perm", "plugin"]),
        ("accounts", "Accounts", ["users"]),
        ("ticket", "Ticket System", ["components", "versions"]),
    ]
    assert data["panels"][0][1][0] == {
        "category": {"id": "general", "label": "General"},
        "panel": {"id": "basics", "label": "Basic Settings"},
    }

    # Without a panel, the first panel of the category is shown.
    response = process_request(MockRequest(authname=admin), "ticket")
    assert response.template_name == "admin_sample.html"
    data = response.context_data
    assert (data["active_cat"], data["active_panel"]) == ("ticket", "components")
    assert (data["page"], data["path_info"]) == ("components", None)

    response = process_request(
        MockRequest(authname=admin), "ticket", "versions", "1.0/x"
    )
    data = response.context_data
    assert (data["page"], data["path_info"]) == ("versions", "1.0/x")
    assert data["panel_href"]() == "/admin/ticket/versions"


def test_unknown_panel(admin):
    for args in (("nope",), ("general", "nope"), ("nope", "basics")):
        with pytest.raises(HTTPNotFound, match="Unknown administration panel"):
            process_request(MockRequest(authname=admin), *args)


def test_no_panels_available():
    req = MockRequest()
    with pytest.raises(HTTPNotFound, match="No administration panels available"):
        process_request(req)
    assert list(AdminModule().get_navigation_items(req)) == []


def test_navigation_item(admin):
    req = MockRequest(authname=admin)
    module = AdminModule()
    ((category, name, link),) = module.get_navigation_items(req)
    assert (category, name) == ("mainnav", "admin")
    assert str(link) == '<a href="/admin">Admin</a>'
    assert module.get_active_navigation_item(req) == "admin"


def test_panels_require_permissions(actions):
    ps = PermissionSystem()
    # The panels of the General category only.
    registry.disable_component("tracjo.tickets.admin")

    def panels(authname):
        return [
            panel[2] for panel in AdminModule()._get_panels(MockRequest(authname))[0]
        ]

    assert panels("anonymous") == []
    ps.grant_permission("user1", "PERMISSION_GRANT")
    assert panels("user1") == ["perm"]
    ps.grant_permission("user2", "PERMISSION_REVOKE")
    assert panels("user2") == ["perm"]
    ps.grant_permission("user3", "SAMPLE_ADMIN")
    assert panels("user3") == []
    ps.grant_permission("user4", "TRAC_ADMIN")
    assert sorted(panels("user4")) == ["basics", "logging", "perm", "plugin"]


def test_save_config_reports_failure(monkeypatch, caplog):
    req = MockRequest()

    def fail():
        raise OSError("disk full")

    config.set("project", "name", "Changed")
    monkeypatch.setattr(config, "save", fail)
    _save_config(config, req, logging.getLogger("tracjo.admin.tests"))
    assert notices(req) == []
    assert warnings(req) == [
        "Error saving the configuration. Your changes have not been saved."
    ]
    assert "Error saving the configuration: OSError: disk full" in caplog.text


def test_save_config_notices():
    req = MockRequest()
    config.set("project", "name", "Changed")
    _save_config(config, req, logging.getLogger("tracjo.admin.tests"))
    assert notices(req) == ["Your changes have been saved."]
    req = MockRequest()
    _save_config(config, req, None, ["First", "Second"])
    assert notices(req) == ["First", "Second"]


# -- BasicsAdminPanel


def render_basics_panel(req):
    return BasicsAdminPanel().render_admin_panel(req, "general", "basics", None)


def test_basics_template_data():
    config.set("trac", "default_language", "pt-BR")
    template, data = render_basics_panel(MockRequest())
    assert template == "admin_basics.html"
    assert data["default_handler"] == "WikiModule"
    handlers = data["valid_default_handlers"]
    assert handlers == sorted(handlers)
    assert {"AboutModule", "AdminModule", "PreferencesModule"} <= set(handlers)
    assert "LoginModule" not in handlers
    assert data["default_timezone"] == ""
    assert "Europe/Paris" in data["timezones"]
    assert data["has_tzdata"] is True
    assert data["default_language"] == "pt_BR"
    assert ("fr", "français") in data["languages"]
    assert data["default_date_format"] == ""
    assert data["default_dateinfo_format"] == "relative"


def test_save_basic_settings():
    req = MockRequest(
        method="POST",
        args={
            "name": "The Project",
            "url": "https://example.org/",
            "descr": "Something",
            "default_handler": "AboutModule",
            "default_timezone": "Europe/Paris",
            "default_language": "fr",
            "default_date_format": "iso8601",
            "default_dateinfo_format": "absolute",
        },
    )
    response = render_basics_panel(req)
    assert response.url == "/admin/general/basics"
    assert notices(req) == ["Your changes have been saved."]
    assert config.get("project", "name") == "The Project"
    assert config.get("project", "url") == "https://example.org/"
    assert config.get("project", "descr") == "Something"
    assert config.get("trac", "default_handler") == "AboutModule"
    assert config.get("trac", "default_timezone") == "Europe/Paris"
    assert config.get("trac", "default_language") == "fr"
    assert config.get("trac", "default_date_format") == "iso8601"
    assert config.get("trac", "default_dateinfo_format") == "absolute"
    config.discard()
    assert config.get("trac", "default_timezone") == "Europe/Paris"


def test_save_basic_settings_invalid_values():
    req = MockRequest(
        method="POST",
        args={
            "name": "The Project",
            "default_handler": "NoSuchModule",
            "default_timezone": "Mars/Olympus",
            "default_language": "xx",
            "default_date_format": "bogus",
            "default_dateinfo_format": "bogus",
        },
    )
    render_basics_panel(req)
    assert config.get("project", "url") == ""
    assert config.get("project", "descr") == ""
    # Invalid value should not be replaced on submit
    assert config.get("trac", "default_handler") == "NoSuchModule"
    assert config.get("trac", "default_timezone") == ""
    assert config.get("trac", "default_language") == ""
    assert config.get("trac", "default_date_format") == ""
    assert config.get("trac", "default_dateinfo_format") == "relative"
