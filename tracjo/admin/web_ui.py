"""The web administration (ported from ``trac.admin.web_ui``).

``/admin`` shows panels contributed by `IAdminPanelProvider` components,
grouped in categories. This module provides the panels of the *General*
category: basic settings, logging, permissions and plugins.
"""

import itertools
import os
import sys
from functools import partial
from pathlib import Path

from django.conf import settings
from django.http import HttpResponseBase
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from tracjo.core.components import Component, ExtensionPoint, component_name, registry
from tracjo.core.exceptions import TracError
from tracjo.core.loader import get_plugin_info, load_py_files
from tracjo.core.log import (
    LOG_LEVEL_ALIASES,
    LOG_LEVEL_ALIASES_MAP,
    LOG_LEVEL_MAP,
    LOG_LEVELS,
    LoggingSystem,
)
from tracjo.perm.api import (
    IPermissionRequestor,
    PermissionExistsError,
    PermissionSystem,
)
from tracjo.prefs.api import get_available_locales, get_locale_id, get_locale_name
from tracjo.utils.datefmt import all_timezones
from tracjo.utils.html import tag
from tracjo.utils.text import exception_to_unicode, unicode_from_base64
from tracjo.utils.translation import _, ngettext, tag_
from tracjo.web.api import (
    HTTPNotFound,
    INavigationContributor,
    IRequestHandler,
    handled_by,
    is_valid_default_handler,
)
from tracjo.web.chrome import Chrome, add_notice, add_stylesheet, add_warning
from tracjo.web.main import RequestDispatcher

from .api import IAdminPanelProvider

__all__ = [
    "AdminModule",
    "BasicsAdminPanel",
    "LoggingAdminPanel",
    "PermissionAdminPanel",
    "PluginAdminPanel",
    "admin",
]

_valid_log_levels = set()
_valid_log_levels.update(LOG_LEVELS)
_valid_log_levels.update(LOG_LEVEL_ALIASES)


class AdminModule(Component, INavigationContributor, IRequestHandler):
    """Web administration interface provider and panel manager."""

    panel_providers = ExtensionPoint(IAdminPanelProvider)

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "admin"

    def get_navigation_items(self, request):
        # The 'Admin' navigation item is only visible if at least one
        # admin panel is available
        panels, _providers = self._get_panels(request)
        if panels:
            yield "mainnav", "admin", tag.a(_("Admin"), href=request.href.admin())

    # IRequestHandler methods

    def process_request(self, request, cat_id=None, panel_id=None, path_info=None):
        panels, providers = self._get_panels(request)
        if not panels:
            raise HTTPNotFound(_("No administration panels available"))

        def _panel_order(panel):
            items = panel[::2]
            return items[0] != "general", items != ("general", "basics"), items

        panels.sort(key=_panel_order)

        cat_id = cat_id or panels[0][0]
        if not panel_id:
            try:
                panel_id = next(panel for panel in panels if panel[0] == cat_id)[2]
            except StopIteration:
                raise HTTPNotFound(_("Unknown administration panel")) from None

        provider = providers.get((cat_id, panel_id))
        if not provider:
            raise HTTPNotFound(_("Unknown administration panel"))

        resp = provider.render_admin_panel(request, cat_id, panel_id, path_info)
        if isinstance(resp, HttpResponseBase):
            return resp
        template, data = resp[:2]

        data.update(
            {
                "active_cat": cat_id,
                "active_panel": panel_id,
                "panel_href": partial(request.href, "admin", cat_id, panel_id),
                "panels": [
                    (category, list(category_panels))
                    for category, category_panels in itertools.groupby(
                        [
                            {
                                "category": {"id": panel[0], "label": panel[1]},
                                "panel": {"id": panel[2], "label": panel[3]},
                            }
                            for panel in panels
                        ],
                        lambda k: k["category"],
                    )
                ],
            }
        )

        add_stylesheet(request, "common/css/admin.css")
        return TemplateResponse(request, template, data)

    # Internal methods

    def _get_panels(self, request):
        """Return a list of available admin panels."""
        panels = []
        providers = {}

        for provider in self.panel_providers:
            p = list(provider.get_admin_panels(request) or [])
            for panel in p:
                providers[(panel[0], panel[2])] = provider
            panels += p

        return panels, providers


@handled_by(AdminModule)
def admin(request, cat_id=None, panel_id=None, path_info=None):
    """``/admin``, ``/admin/<category>``, ``/admin/<category>/<panel>`` and
    ``/admin/<category>/<panel>/<path>``."""
    return AdminModule().process_request(request, cat_id, panel_id, path_info)


def _save_config(config, request, log, notices=None):
    """Try to save the config, and display either a success notice or a
    failure warning.
    """
    try:
        config.save()
        if notices is None:
            notices = [_("Your changes have been saved.")]
        for notice in notices:
            add_notice(request, notice)
    except Exception as e:
        log.error("Error saving the configuration: %s", exception_to_unicode(e))
        add_warning(
            request,
            _("Error saving the configuration. Your changes have not been saved."),
        )


class BasicsAdminPanel(Component, IAdminPanelProvider):
    # IAdminPanelProvider methods

    def get_admin_panels(self, request):
        if "TRAC_ADMIN" in request.perm("admin", "general/basics"):
            yield ("general", _("General"), "basics", _("Basic Settings"))

    def render_admin_panel(self, request, cat, page, path_info):
        valid_default_handlers = [
            name
            for name, handler in RequestDispatcher().request_handlers.items()
            if is_valid_default_handler(handler)
        ]
        locale_ids = get_available_locales()
        # don't use str(locale) to prevent storing expanded locale
        # identifier, see #11258
        languages = sorted((id_, get_locale_name(id_)) for id_ in locale_ids)

        if request.method == "POST":
            for option in ("name", "url", "descr"):
                self.config.set("project", option, request.args.get(option))

            default_handler = request.args.get("default_handler")
            self.config.set("trac", "default_handler", default_handler)

            default_timezone = request.args.get("default_timezone")
            if default_timezone not in all_timezones:
                default_timezone = ""
            self.config.set("trac", "default_timezone", default_timezone)

            default_language = request.args.get("default_language")
            if default_language not in locale_ids:
                default_language = ""
            self.config.set("trac", "default_language", default_language)

            default_date_format = request.args.get("default_date_format")
            if default_date_format != "iso8601":
                default_date_format = ""
            self.config.set("trac", "default_date_format", default_date_format)

            default_dateinfo_format = request.args.get("default_dateinfo_format")
            if default_dateinfo_format not in ("relative", "absolute"):
                default_dateinfo_format = "relative"
            self.config.set("trac", "default_dateinfo_format", default_dateinfo_format)

            _save_config(self.config, request, self.log)
            return redirect(request.href.admin(cat, page))

        default_handler = self.config.get("trac", "default_handler")
        default_timezone = self.config.get("trac", "default_timezone")
        default_language = self.config.get("trac", "default_language")
        default_date_format = self.config.get("trac", "default_date_format")
        default_dateinfo_format = self.config.get("trac", "default_dateinfo_format")

        data = {
            "default_handler": default_handler,
            "valid_default_handlers": sorted(valid_default_handlers),
            "default_timezone": default_timezone,
            "timezones": all_timezones,
            # without a time zone database, only "UTC" and "GMT +h:00" exist
            "has_tzdata": any("/" in tzname for tzname in all_timezones),
            "default_language": get_locale_id(default_language),
            "languages": languages,
            "default_date_format": default_date_format,
            "default_dateinfo_format": default_dateinfo_format,
        }
        Chrome().add_textarea_grips(request)
        return "admin_basics.html", data


class LoggingAdminPanel(Component, IAdminPanelProvider):
    # IAdminPanelProvider methods

    def get_admin_panels(self, request):
        if "TRAC_ADMIN" in request.perm("admin", "general/logging"):
            yield ("general", _("General"), "logging", _("Logging"))

    def render_admin_panel(self, request, cat, page, path_info):
        system = LoggingSystem()
        log_type = system.log_type
        log_level = system.log_level
        log_file = system.log_file
        log_dir = system.log_dir

        log_types = [
            dict(
                name="none",
                label=_("None"),
                selected=log_type == "none",
                disabled=False,
            ),
            dict(
                name="stderr",
                label=_("Console"),
                selected=log_type == "stderr",
                disabled=False,
            ),
            dict(
                name="file",
                label=_("File"),
                selected=log_type == "file",
                disabled=False,
            ),
            dict(
                name="syslog",
                label=_("Syslog"),
                selected=log_type in ("unix", "syslog"),
                disabled=os.name != "posix",
            ),
            dict(
                name="eventlog",
                label=_("Windows event log"),
                selected=log_type in ("winlog", "eventlog", "nteventlog"),
                disabled=os.name != "nt",
            ),
        ]

        if request.method == "POST":
            changed = False

            new_type = request.args.get("log_type")
            if new_type not in [t["name"] for t in log_types]:
                raise TracError(
                    _("Unknown log type %(type)s", type=new_type),
                    _("Invalid log type"),
                )
            new_file = request.args.get("log_file", log_file)
            if not new_file:
                raise TracError(_("You must specify a log file"), _("Missing field"))
            new_level = request.args.get("log_level", log_level)
            if new_level not in _valid_log_levels:
                raise TracError(
                    _("Unknown log level %(level)s", level=new_level),
                    _("Invalid log level"),
                )

            # Create the log handler to be sure the configuration is valid.
            new_file_path = system.get_log_file_path(new_file)
            try:
                handler = system.create_handler(
                    new_type, new_file_path, system.log_format
                )
            except Exception as e:
                add_warning(
                    request,
                    tag_(
                        "Changes not saved. Logger configuration "
                        "error: %(error)s. Inspect the log for more "
                        "information.",
                        error=tag.code(exception_to_unicode(e)),
                    ),
                )
                self.log.error(
                    "Logger configuration error: %s",
                    exception_to_unicode(e, traceback=True),
                )
            else:
                handler.close()
                if new_type != log_type:
                    self.config.set("logging", "log_type", new_type)
                    changed = True
                    log_type = new_type

                if new_level != log_level:
                    self.config.set("logging", "log_level", new_level)
                    changed = True
                    log_level = new_level

                if new_file != log_file:
                    self.config.set("logging", "log_file", new_file)
                    changed = True
                    log_file = new_file

            if changed:
                _save_config(self.config, request, self.log)
            return redirect(request.href.admin(cat, page))

        # Order log levels by priority value, with aliases excluded.
        all_levels = sorted(LOG_LEVEL_MAP, key=LOG_LEVEL_MAP.get, reverse=True)
        log_levels = [level for level in all_levels if level in LOG_LEVELS]
        log_level = LOG_LEVEL_ALIASES_MAP.get(log_level, log_level)

        data = {
            "type": log_type,
            "types": log_types,
            "level": log_level,
            "levels": log_levels,
            "file": log_file,
            "dir": log_dir,
        }
        return "admin_logging.html", {"log": data}


class PermissionAdminPanel(Component, IAdminPanelProvider, IPermissionRequestor):
    # IPermissionRequestor methods
    def get_permission_actions(self):
        actions = ["PERMISSION_GRANT", "PERMISSION_REVOKE"]
        return [*actions, ("PERMISSION_ADMIN", actions)]

    # IAdminPanelProvider methods
    def get_admin_panels(self, request):
        perm = request.perm("admin", "general/perm")
        if "PERMISSION_GRANT" in perm or "PERMISSION_REVOKE" in perm:
            yield ("general", _("General"), "perm", _("Permissions"))

    def render_admin_panel(self, request, cat, page, path_info):
        perm = PermissionSystem()
        all_actions = perm.get_actions()

        if request.method == "POST":
            subject = request.args.get("subject", "").strip()
            target = request.args.get("target", "").strip()
            action = request.args.get("action")
            group = request.args.get("group", "").strip()

            if (
                (subject and subject.isupper())
                or (group and group.isupper())
                or (target and target.isupper())
            ):
                raise TracError(
                    _("All upper-cased tokens are reserved for permission names.")
                )

            # Grant permission to subject
            if "add" in request.args and subject and action:
                request.perm("admin", "general/perm").require("PERMISSION_GRANT")
                if action not in all_actions:
                    raise TracError(_("Unknown action"))
                request.perm.require(action)
                try:
                    perm.grant_permission(subject, action)
                except TracError as e:
                    add_warning(request, e)
                else:
                    add_notice(
                        request,
                        _(
                            "The subject %(subject)s has been "
                            "granted the permission %(action)s.",
                            subject=subject,
                            action=action,
                        ),
                    )

            # Add subject to group
            elif "add" in request.args and subject and group:
                request.perm("admin", "general/perm").require("PERMISSION_GRANT")
                for action in sorted(
                    perm.get_user_permissions(group, expand_meta=False)
                ):
                    request.perm.require(
                        action,
                        message=tag_(
                            "The subject %(subject)s was not added to the "
                            "group %(group)s. The group has %(perm)s "
                            "permission and you cannot grant permissions you "
                            "don't possess.",
                            subject=tag.strong(subject),
                            group=tag.strong(group),
                            perm=tag.strong(action),
                        ),
                    )
                try:
                    perm.grant_permission(subject, group)
                except TracError as e:
                    add_warning(request, e)
                else:
                    add_notice(
                        request,
                        _(
                            "The subject %(subject)s has been "
                            "added to the group %(group)s.",
                            subject=subject,
                            group=group,
                        ),
                    )

            # Copy permissions to subject
            elif "copy" in request.args and subject and target:
                request.perm("admin", "general/perm").require("PERMISSION_GRANT")

                subject_permissions = perm.get_users_dict().get(subject, [])
                if not subject_permissions:
                    add_warning(
                        request,
                        _(
                            "The subject %(subject)s does not have any permissions.",
                            subject=subject,
                        ),
                    )

                for action in subject_permissions:
                    if action not in all_actions:  # plugin disabled?
                        self.log.warning(
                            "Skipped granting %s to %s: permission unavailable.",
                            action,
                            target,
                        )
                    else:
                        if action not in request.perm:
                            add_warning(
                                request,
                                _(
                                    "The permission %(action)s was "
                                    "not granted to %(subject)s "
                                    "because users cannot grant "
                                    "permissions they don't possess.",
                                    action=action,
                                    subject=subject,
                                ),
                            )
                            continue
                        try:
                            perm.grant_permission(target, action)
                        except PermissionExistsError:
                            pass
                        else:
                            add_notice(
                                request,
                                _(
                                    "The subject %(subject)s has "
                                    "been granted the permission "
                                    "%(action)s.",
                                    subject=target,
                                    action=action,
                                ),
                            )
                return redirect(request.href.admin(cat, page))

            # Remove permissions action
            elif "remove" in request.args and "sel" in request.args:
                request.perm("admin", "general/perm").require("PERMISSION_REVOKE")
                for key in request.args.getlist("sel"):
                    subject, action = key.split(":", 1)
                    subject = unicode_from_base64(subject)
                    action = unicode_from_base64(action)
                    if (subject, action) in perm.get_all_permissions():
                        perm.revoke_permission(subject, action)
                add_notice(request, _("The selected permissions have been revoked."))

            return redirect(request.href.admin(cat, page))

        return "admin_perms.html", {
            "actions": all_actions,
            "allowed_actions": [a for a in all_actions if a in request.perm],
            "perms": perm.get_users_dict(),
            "groups": perm.get_groups_dict(),
        }


class PluginAdminPanel(Component, IAdminPanelProvider):
    # IAdminPanelProvider methods

    def get_admin_panels(self, request):
        if "TRAC_ADMIN" in request.perm("admin", "general/plugin"):
            yield ("general", _("General"), "plugin", _("Plugins"))

    def render_admin_panel(self, request, cat, page, path_info):
        if request.method == "POST":
            if "install" in request.args:
                self._do_install(request)
            elif "uninstall" in request.args:
                self._do_uninstall(request)
            else:
                self._do_update(request)
            anchor = ""
            if "plugin" in request.args:
                anchor = f"#no{request.args.getint('plugin') + 1}"
            return redirect(request.href.admin(cat, page) + anchor)

        return self._render_view(request)

    # Internal methods

    @property
    def plugins_dir(self):
        """The directory of the single-file plugins, or `None`."""
        plugins_dir = getattr(settings, "TRACJO_PLUGINS_DIR", None)
        return Path(plugins_dir) if plugins_dir else None

    def _do_install(self, request):
        """Install a plugin."""
        upload = request.FILES.get("plugin_file")
        if upload is None or not upload.name:
            raise TracError(_("No file uploaded"))
        plugin_filename = upload.name.replace("\\", "/").replace(":", "/")
        plugin_filename = os.path.basename(plugin_filename)
        if not plugin_filename:
            raise TracError(_("No file uploaded"))
        if not plugin_filename.endswith(".py"):
            raise TracError(_("Uploaded file is not a Python source file"))

        plugins_dir = self.plugins_dir
        if self._is_readonly(plugins_dir):
            raise TracError(
                _(
                    "The web server does not have sufficient permissions to "
                    "store files in the environment plugins directory."
                )
            )
        target_path = plugins_dir / plugin_filename
        if target_path.is_file():
            raise TracError(
                _("Plugin %(name)s already installed", name=plugin_filename)
            )

        self.log.info("Installing plugin %s", plugin_filename)
        flags = os.O_CREAT + os.O_WRONLY + os.O_EXCL
        # O_BINARY is not available on every platform
        flags += getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(target_path, flags, 0o666), "wb") as target_file:
            for chunk in upload.chunks():
                target_file.write(chunk)
            self.log.info("Plugin %s installed to %s", plugin_filename, target_path)
        # TODO: Validate that the uploaded file is a valid Trac plugin

        # Plugins are loaded when the server starts: do it now for this
        # process, the other ones find the file when they are restarted.
        load_py_files(plugins_dir, auto_enable=True)
        module_name = target_path.stem
        module = sys.modules.get(module_name)
        if module is not None and _same_file(module, target_path):
            add_notice(
                request,
                _(
                    "The plugin %(name)s has been installed. The web server "
                    "may need to be restarted for it to be available to all "
                    "requests.",
                    name=plugin_filename,
                ),
            )
        else:
            add_warning(
                request,
                _(
                    "The plugin %(name)s has been installed but could not "
                    "be loaded. Inspect the log for more information.",
                    name=plugin_filename,
                ),
            )

    def _do_uninstall(self, request):
        """Uninstall a plugin."""
        plugin_filename = request.args.get("plugin_filename")
        if not plugin_filename:
            return
        plugins_dir = self.plugins_dir
        # Only the single-file plugins of the plugins directory can be
        # removed, never a file designated by a path.
        if (
            plugins_dir is None
            or plugin_filename != os.path.basename(plugin_filename)
            or not plugin_filename.endswith(".py")
        ):
            return
        plugin_path = plugins_dir / plugin_filename
        if not plugin_path.is_file():
            return
        self.log.info("Uninstalling plugin %s", plugin_filename)

        # Forget the plugin in this process; the other ones do when they
        # are restarted.
        module_name = plugin_path.stem
        module = sys.modules.get(module_name)
        if module is not None and _same_file(module, plugin_path):
            for cls in registry.components:
                if cls.__module__ == module_name:
                    registry.deregister(cls)
            del sys.modules[module_name]
        os.remove(plugin_path)
        add_notice(
            request,
            _(
                "The plugin %(name)s has been uninstalled. The web server "
                "may need to be restarted for it to be gone from all "
                "requests.",
                name=plugin_filename,
            ),
        )

    def _do_update(self, request):
        """Update component enable state."""
        components = request.args.getlist("component")
        enabled = request.args.getlist("enable")
        added, removed = [], []
        classes = {component_name(cls): cls for cls in registry.components}

        # FIXME: this needs to be more intelligent and minimize multiple
        # component names to prefix rules

        for component in components:
            cls = classes.get(component)
            is_enabled = bool(cls is not None and registry.is_enabled(cls))
            must_enable = component in enabled
            if is_enabled != must_enable:
                self.config.set(
                    "components", component, "disabled" if is_enabled else "enabled"
                )
                self.log.info(
                    "%sabling component %s", "Dis" if is_enabled else "En", component
                )
                if must_enable:
                    added.append(component)
                else:
                    removed.append(component)

        if added or removed:

            def make_list(items):
                parts = [item.rsplit(".", 1) for item in items]
                return tag.table(
                    tag.tbody(
                        tag.tr(
                            tag.td(c, class_="trac-name"),
                            tag.td(f"({m}.*)", class_="trac-name"),
                        )
                        for m, c in parts
                    ),
                    class_="trac-pluglist",
                )

            added.sort()
            removed.sort()
            notices = []
            if removed:
                msg = ngettext(
                    "The following component has been disabled:",
                    "The following components have been disabled:",
                    len(removed),
                )
                notices.append(tag(msg, make_list(removed)))
            if added:
                msg = ngettext(
                    "The following component has been enabled:",
                    "The following components have been enabled:",
                    len(added),
                )
                notices.append(tag(msg, make_list(added)))

            # set the default value of options for only the enabled components
            for component in added:
                self.config.set_defaults(component=component)
            _save_config(self.config, request, self.log, notices)

    def _render_view(self, request):
        plugins = get_plugin_info(include_core=True)

        data = {
            "plugins": plugins,
            "show": request.args.get("show"),
            "readonly": self._is_readonly(self.plugins_dir),
        }
        return "admin_plugins.html", data

    @staticmethod
    def _is_readonly(plugins_dir):
        return plugins_dir is None or not os.access(plugins_dir, os.F_OK + os.W_OK)


def _same_file(module, path):
    """Return whether `module` was loaded from the file `path`."""
    module_file = getattr(module, "__file__", None)
    return bool(module_file) and os.path.realpath(module_file) == os.path.realpath(path)
