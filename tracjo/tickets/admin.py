"""Administration of the ticket system (ported from ``trac.ticket.admin``).

The panels of the *Ticket System* category of the web administration:
components, milestones, versions and the values of the enumerated fields
(priorities, resolutions, severities, ticket types).

The same classes declare the commands of ``tracjo-admin`` for these
objects, in Trac's form (`get_admin_commands`), and carry them out (their
``_do_*`` methods). The management commands of `tracjo.tickets.management`
are built on `TicketAdminCommand`, which turns such declarations into
subcommands: ``tracjo-admin component add <name> [owner]``. The ``_do_*``
methods take as first argument the command they write their output to.
"""

import io
import re
import textwrap

from django.db import transaction
from django.db.models import Count
from django.shortcuts import redirect

from tracjo.admin.api import (
    IAdminPanelProvider,
    console_date_format,
    console_datetime_format,
    get_console_locale,
)
from tracjo.admin.web_ui import _save_config
from tracjo.core.components import Component, registry
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.core.resource import ResourceNotFound
from tracjo.utils import as_int, getuser
from tracjo.utils.datefmt import (
    format_date,
    format_datetime,
    get_datetime_format_hint,
    parse_date,
    user_time,
)
from tracjo.utils.text import console_print
from tracjo.utils.translation import N_, _, gettext
from tracjo.web.chrome import Chrome, add_ctxtnav, add_notice, add_script, add_warning

from . import models as model
from .api import TicketSystem
from .roadmap import MilestoneModule, get_num_tickets_for_milestone, group_milestones

__all__ = [
    "AbstractEnumAdminPanel",
    "ComponentAdminPanel",
    "MilestoneAdminPanel",
    "PriorityAdminPanel",
    "ResolutionAdminPanel",
    "SeverityAdminPanel",
    "TicketAdmin",
    "TicketAdminCommand",
    "TicketAdminPanel",
    "TicketTypeAdminPanel",
    "VersionAdminPanel",
]


class TicketAdminPanel(Component, IAdminPanelProvider):
    abstract = True

    _type = "undefined"
    _label = N_("(Undefined)"), N_("(Undefined)")

    # i18n note: use gettext() whenever referring to the above as text labels,
    #            and don't use it whenever using them as field names (after
    #            a call to `.lower()`)

    # IAdminPanelProvider methods

    def get_admin_panels(self, req):
        if "TICKET_ADMIN" in req.perm("admin", "ticket/" + self._type):
            yield ("ticket", _("Ticket System"), self._type, gettext(self._label[1]))

    def render_admin_panel(self, req, cat, page, path_info):
        # Trap AssertionErrors and convert them to TracErrors
        try:
            return self._render_admin_panel(req, cat, page, path_info)
        except AssertionError as e:
            raise TracError(e) from e

    def _save_config(self, req):
        """Try to save the config, and display either a success notice or a
        failure warning.
        """
        _save_config(self.config, req, self.log)

    def _render_admin_panel(self, req, cat, page, path_info):
        raise NotImplementedError(
            "Class inheriting from TicketAdminPanel has not "
            "implemented the _render_admin_panel method."
        )

    # Admin commands

    def get_admin_commands(self):
        """Return the commands of ``tracjo-admin`` that the component
        provides, as ``(command, args, doc, complete, execute)`` tuples:
        ``("component add", "<name> [owner]", "Add component", ...)``."""
        return []


class ComponentAdminPanel(TicketAdminPanel):
    _type = "components"
    _label = N_("Component"), N_("Components")

    # TicketAdminPanel methods

    def _render_admin_panel(self, req, cat, page, component):
        # Detail view?
        if component:
            comp = model.Component.fetch(component)
            if req.method == "POST":
                if req.args.get("save"):
                    comp.name = req.args.get("name")
                    comp.owner = req.args.get("owner")
                    comp.description = req.args.get("description")
                    comp.update()
                    add_notice(req, _("Your changes have been saved."))
                    return redirect(req.href.admin(cat, page))
                elif req.args.get("cancel"):
                    return redirect(req.href.admin(cat, page))

            chrome = Chrome()
            chrome.add_wiki_toolbars(req)
            chrome.add_auto_preview(req)
            data = {"view": "detail", "component": comp}

        else:
            default = self.config.get("ticket", "default_component")
            if req.method == "POST":
                # Add Component
                if req.args.get("add") and req.args.get("name"):
                    comp = model.Component()
                    comp.name = req.args.get("name")
                    comp.owner = req.args.get("owner")
                    comp.insert()
                    add_notice(
                        req,
                        _('The component "%(name)s" has been added.', name=comp.name),
                    )

                # Remove components
                elif req.args.get("remove"):
                    sel = req.args.getlist("sel")
                    if not sel:
                        raise TracError(_("No component selected"))
                    with transaction.atomic():
                        for name in sel:
                            model.Component.fetch(name).delete()
                            if name == default:
                                self.config.set("ticket", "default_component", "")
                                self._save_config(req)
                    add_notice(req, _("The selected components have been removed."))

                # Set default component
                elif req.args.get("apply"):
                    name = req.args.get("default")
                    if name and name != default:
                        self.log.info("Setting default component to %s", name)
                        self.config.set("ticket", "default_component", name)
                        self._save_config(req)

                # Clear default component
                elif req.args.get("clear"):
                    self.log.info("Clearing default component")
                    self.config.set("ticket", "default_component", "")
                    self._save_config(req)

                return redirect(req.href.admin(cat, page))

            data = {
                "view": "list",
                "components": list(model.Component.select()),
                "default": default,
            }

        owners = TicketSystem().get_allowed_owners()
        if owners is not None:
            owners.insert(0, "")
        data.update({"owners": owners})

        return "admin_components.html", data

    # Admin commands

    def get_admin_commands(self):
        yield ("component list", "", "Show components", None, self._do_list)
        yield (
            "component add",
            "<name> [owner]",
            "Add component",
            self._complete_add,
            self._do_add,
        )
        yield (
            "component rename",
            "<name> <newname>",
            "Rename component",
            self._complete_name,
            self._do_rename,
        )
        yield (
            "component remove",
            "<name>",
            "Remove component",
            self._complete_name,
            self._do_remove,
        )
        yield (
            "component chown",
            "<name> <owner>",
            "Change component owner",
            self._complete_chown,
            self._do_chown,
        )

    def get_component_list(self):
        return [c.name for c in model.Component.select()]

    def get_user_list(self):
        return TicketSystem().get_allowed_owners()

    def _complete_add(self, args):
        if len(args) == 2:
            return self.get_user_list()

    def _complete_name(self, args):
        if len(args) == 1:
            return self.get_component_list()

    def _complete_chown(self, args):
        if len(args) == 1:
            return self.get_component_list()
        elif len(args) == 2:
            return self.get_user_list()

    def _do_list(self, console):
        console.print_table(
            [(c.name, c.owner) for c in model.Component.select()],
            [_("Name"), _("Owner")],
        )

    def _do_add(self, console, name, owner=None):
        component = model.Component()
        component.name = name
        component.owner = owner
        component.insert()

    def _do_rename(self, console, name, newname):
        component = model.Component.fetch(name)
        component.name = newname
        component.update()

    def _do_remove(self, console, name):
        model.Component.fetch(name).delete()

    def _do_chown(self, console, name, owner):
        component = model.Component.fetch(name)
        component.owner = owner
        component.update()


class MilestoneAdminPanel(TicketAdminPanel):
    _type = "milestones"
    _label = N_("Milestone"), N_("Milestones")

    # TicketAdminPanel methods

    def get_admin_panels(self, req):
        perm = req.perm("admin", "ticket/" + self._type)
        if "MILESTONE_ADMIN" in perm or (
            "MILESTONE_VIEW" in perm and "TICKET_ADMIN" in perm
        ):
            yield ("ticket", _("Ticket System"), self._type, gettext(self._label[1]))

    def _render_admin_panel(self, req, cat, page, milestone_name):
        perm_cache = req.perm("admin", "ticket/" + self._type)

        # Detail view
        if milestone_name:
            milestone = model.Milestone.fetch(milestone_name)
            milestone_module = MilestoneModule()
            if req.method == "POST":
                if "save" in req.args:
                    perm_cache.require("MILESTONE_MODIFY")
                    if milestone_module.save_milestone(req, milestone):
                        return redirect(req.href.admin(cat, page))

                elif "cancel" in req.args:
                    return redirect(req.href.admin(cat, page))

            data = {
                "view": "detail",
                "milestone": milestone,
                "default_due": milestone_module.get_default_due(req),
                "retarget_to": milestone_module.default_retarget_to,
            }
            milestones = [
                m
                for m in model.Milestone.select()
                if m.name != milestone.name and "MILESTONE_VIEW" in req.perm(m.resource)
            ]
            data["milestone_groups"] = group_milestones(
                milestones, "TICKET_ADMIN" in req.perm
            )
            data["num_open_tickets"] = get_num_tickets_for_milestone(
                milestone, exclude_closed=True
            )

            chrome = Chrome()
            chrome.add_wiki_toolbars(req)
            chrome.add_auto_preview(req)
            add_ctxtnav(req, _("View Milestone"), req.href.milestone(milestone_name))

        # List view
        else:
            ticket_default = self.config.get("ticket", "default_milestone")
            retarget_default = self.config.get("milestone", "default_retarget_to")
            if req.method == "POST":
                # Add milestone
                if "add" in req.args and req.args.get("name"):
                    perm_cache.require("MILESTONE_CREATE")
                    name = req.args.get("name")
                    try:
                        model.Milestone.fetch(name)
                    except ResourceNotFound:
                        milestone = model.Milestone()
                        milestone.name = name
                        MilestoneModule().save_milestone(req, milestone)
                    else:
                        add_warning(
                            req,
                            _(
                                'Milestone "%(name)s" already exists, please '
                                "choose another name.",
                                name=name,
                            ),
                        )

                # Remove milestone
                elif "remove" in req.args:
                    save = False
                    perm_cache.require("MILESTONE_DELETE")
                    sel = req.args.getlist("sel")
                    if not sel:
                        raise TracError(_("No milestone selected"))
                    with transaction.atomic():
                        for name in sel:
                            milestone = model.Milestone.fetch(name)
                            milestone.move_tickets(
                                None, req.authname, "Milestone deleted"
                            )
                            milestone.delete()
                            if name == ticket_default:
                                self.config.set("ticket", "default_milestone", "")
                                save = True
                            if name == retarget_default:
                                self.config.set("milestone", "default_retarget_to", "")
                                save = True
                    if save:
                        self._save_config(req)
                    add_notice(req, _("The selected milestones have been removed."))

                # Set default ticket milestone and retarget milestone
                elif "apply" in req.args:
                    save = False
                    perm_cache.require("TICKET_ADMIN")
                    name = req.args.get("ticket_default")
                    if name and name != ticket_default:
                        self.log.info("Setting default ticket milestone to %s", name)
                        self.config.set("ticket", "default_milestone", name)
                        save = True
                    retarget = req.args.get("retarget_default")
                    if retarget and retarget != retarget_default:
                        self.log.info(
                            "Setting default retargeting milestone to %s", retarget
                        )
                        self.config.set("milestone", "default_retarget_to", retarget)
                        save = True
                    if save:
                        self._save_config(req)

                # Clear default ticket milestone and retarget milestone
                elif "clear" in req.args:
                    perm_cache.require("TICKET_ADMIN")
                    self.log.info(
                        "Clearing default ticket milestone "
                        "and default retarget milestone"
                    )
                    self.config.set("ticket", "default_milestone", "")
                    self.config.set("milestone", "default_retarget_to", "")
                    self._save_config(req)

                return redirect(req.href.admin(cat, page))

            # Get ticket count
            num_tickets = dict(
                model.Ticket.objects.filter(milestone__isnull=False)
                .exclude(milestone="")
                .values_list("milestone")
                .annotate(count=Count("milestone"))
                .order_by()
            )

            def query_href(name):
                return req.href.query([("group", "status"), ("milestone", name)])

            milestones = model.Milestone.select()
            data = {
                "view": "list",
                "milestones": milestones,
                "query_href": query_href,
                "num_tickets": lambda m: num_tickets.get(m.name, 0),
                "ticket_default": ticket_default,
                "retarget_default": retarget_default,
                # What the template gets from the two functions above.
                "milestone_rows": [
                    (m, num_tickets.get(m.name, 0), query_href(m.name))
                    for m in milestones
                ],
            }

        Chrome().add_jquery_ui(req)

        data.update(
            {
                "datetime_hint": get_datetime_format_hint(req.lc_time),
                # What Trac's template asks of `req.perm('admin',
                # 'ticket/milestones')`.
                "can_create": "MILESTONE_CREATE" in perm_cache,
                "can_modify": "MILESTONE_MODIFY" in perm_cache,
                "can_remove": "MILESTONE_DELETE" in perm_cache,
                "can_config": "TICKET_ADMIN" in perm_cache,
                "can_view_tickets": "TICKET_VIEW" in perm_cache,
            }
        )
        return "admin_milestones.html", data

    # Admin commands

    def get_admin_commands(self):
        locale = get_console_locale()
        hints = {
            "datetime": get_datetime_format_hint(locale),
            "iso8601": get_datetime_format_hint("iso8601"),
        }
        yield ("milestone list", "", "Show milestones", None, self._do_list)
        yield ("milestone add", "<name> [due]", "Add milestone", None, self._do_add)
        yield (
            "milestone rename",
            "<name> <newname>",
            "Rename milestone",
            self._complete_name,
            self._do_rename,
        )
        yield (
            "milestone due",
            "<name> <due>",
            """Set milestone due date

            The <due> date must be specified in the "{datetime}"
            or "{iso8601}" (ISO 8601) format.
            Alternatively, "now" can be used to set the due date to the
            current time. To remove the due date from a milestone, specify
            an empty string ("").
            """.format(**hints),
            self._complete_name,
            self._do_due,
        )
        yield (
            "milestone completed",
            "<name> <completed>",
            """Set milestone complete date

            The <completed> date must be specified in the "{datetime}"
            or "{iso8601}" (ISO 8601) format.
            Alternatively, "now" can be used to set the completion date to
            the current time. To remove the completion date from a
            milestone, specify an empty string ("").
            """.format(**hints),
            self._complete_name,
            self._do_completed,
        )
        yield (
            "milestone remove",
            "<name>",
            "Remove milestone",
            self._complete_name,
            self._do_remove,
        )

    def get_milestone_list(self):
        return [m.name for m in model.Milestone.select()]

    def _complete_name(self, args):
        if len(args) == 1:
            return self.get_milestone_list()

    def _do_list(self, console):
        console.print_table(
            [
                (
                    m.name,
                    format_date(m.due, console_date_format) if m.due else None,
                    format_datetime(m.completed, console_datetime_format)
                    if m.completed
                    else None,
                )
                for m in model.Milestone.select()
            ],
            [_("Name"), _("Due"), _("Completed")],
        )

    def _do_add(self, console, name, due=None):
        milestone = model.Milestone()
        milestone.name = name
        if due is not None:
            milestone.due = parse_date(
                due, hint="datetime", locale=get_console_locale()
            )
        milestone.insert()

    def _do_rename(self, console, name, newname):
        milestone = model.Milestone.fetch(name)
        milestone.name = newname
        milestone.update(author=getuser())

    def _do_due(self, console, name, due):
        milestone = model.Milestone.fetch(name)
        milestone.due = (
            parse_date(due, hint="datetime", locale=get_console_locale())
            if due
            else None
        )
        milestone.update()

    def _do_completed(self, console, name, completed):
        milestone = model.Milestone.fetch(name)
        milestone.completed = (
            parse_date(completed, hint="datetime", locale=get_console_locale())
            if completed
            else None
        )
        milestone.update()

    def _do_remove(self, console, name):
        model.Milestone.fetch(name).delete()


class VersionAdminPanel(TicketAdminPanel):
    _type = "versions"
    _label = N_("Version"), N_("Versions")

    # TicketAdminPanel methods

    def _render_admin_panel(self, req, cat, page, version):
        # Detail view?
        if version:
            ver = model.Version.fetch(version)
            if req.method == "POST":
                if req.args.get("save"):
                    ver.name = req.args.get("name")
                    ver.time = self._get_user_time(req)
                    ver.description = req.args.get("description")
                    ver.update()
                    add_notice(req, _("Your changes have been saved."))
                    return redirect(req.href.admin(cat, page))
                elif req.args.get("cancel"):
                    return redirect(req.href.admin(cat, page))

            chrome = Chrome()
            chrome.add_wiki_toolbars(req)
            chrome.add_auto_preview(req)
            data = {"view": "detail", "version": ver}

        else:
            default = self.config.get("ticket", "default_version")
            if req.method == "POST":
                # Add Version
                if req.args.get("add") and req.args.get("name"):
                    ver = model.Version()
                    ver.name = req.args.get("name")
                    ver.time = self._get_user_time(req)
                    ver.insert()
                    add_notice(
                        req, _('The version "%(name)s" has been added.', name=ver.name)
                    )

                # Remove versions
                elif req.args.get("remove"):
                    sel = req.args.getlist("sel")
                    if not sel:
                        raise TracError(_("No version selected"))
                    with transaction.atomic():
                        for name in sel:
                            model.Version.fetch(name).delete()
                            if name == default:
                                self.config.set("ticket", "default_version", "")
                                self._save_config(req)
                    add_notice(req, _("The selected versions have been removed."))

                # Set default version
                elif req.args.get("apply"):
                    name = req.args.get("default")
                    if name and name != default:
                        self.log.info("Setting default version to %s", name)
                        self.config.set("ticket", "default_version", name)
                        self._save_config(req)

                # Clear default version
                elif req.args.get("clear"):
                    self.log.info("Clearing default version")
                    self.config.set("ticket", "default_version", "")
                    self._save_config(req)

                return redirect(req.href.admin(cat, page))

            data = {
                "view": "list",
                "versions": list(model.Version.select()),
                "default": default,
            }

        Chrome().add_jquery_ui(req)
        data.update({"datetime_hint": get_datetime_format_hint(req.lc_time)})

        return "admin_versions.html", data

    @classmethod
    def _get_user_time(cls, req):
        time = req.args.get("time")
        return user_time(req, parse_date, time, hint="datetime") if time else None

    # Admin commands

    def get_admin_commands(self):
        locale = get_console_locale()
        hints = {
            "datetime": get_datetime_format_hint(locale),
            "iso8601": get_datetime_format_hint("iso8601"),
        }
        yield ("version list", "", "Show versions", None, self._do_list)
        yield ("version add", "<name> [time]", "Add version", None, self._do_add)
        yield (
            "version rename",
            "<name> <newname>",
            "Rename version",
            self._complete_name,
            self._do_rename,
        )
        yield (
            "version remove",
            "<name>",
            "Remove version",
            self._complete_name,
            self._do_remove,
        )
        yield (
            "version time",
            "<name> <time>",
            """Set version date

            The <time> must be specified in the "{datetime}"
            or "{iso8601}" (ISO 8601) format.
            Alternatively, "now" can be used to set the version date to
            the current time. To remove the date from a version, specify
            an empty string ("").
            """.format(**hints),
            self._complete_name,
            self._do_time,
        )

    def get_version_list(self):
        return [v.name for v in model.Version.select()]

    def _complete_name(self, args):
        if len(args) == 1:
            return self.get_version_list()

    def _do_list(self, console):
        console.print_table(
            [
                (v.name, format_date(v.time, console_date_format) if v.time else None)
                for v in model.Version.select()
            ],
            [_("Name"), _("Time")],
        )

    def _do_add(self, console, name, time=None):
        version = model.Version()
        version.name = name
        version.time = (
            parse_date(time, hint="datetime", locale=get_console_locale())
            if time
            else None
        )
        version.insert()

    def _do_rename(self, console, name, newname):
        version = model.Version.fetch(name)
        version.name = newname
        version.update()

    def _do_remove(self, console, name):
        model.Version.fetch(name).delete()

    def _do_time(self, console, name, time):
        version = model.Version.fetch(name)
        version.time = (
            parse_date(time, hint="datetime", locale=get_console_locale())
            if time
            else None
        )
        version.update()


class AbstractEnumAdminPanel(TicketAdminPanel):
    abstract = True

    _type = "unknown"
    _enum_cls = None

    # TicketAdminPanel methods

    def _render_admin_panel(self, req, cat, page, path_info):
        label = [gettext(each) for each in self._label]
        data = {
            "label_singular": label[0],
            "label_plural": label[1],
            "type": self._type,
        }

        # Detail view?
        if path_info:
            enum = self._enum_cls.fetch(path_info)
            if req.method == "POST":
                if req.args.get("save"):
                    enum.name = req.args.get("name")
                    enum.description = req.args.get("description")
                    enum.update()
                    add_notice(req, _("Your changes have been saved."))
                    return redirect(req.href.admin(cat, page))
                elif req.args.get("cancel"):
                    return redirect(req.href.admin(cat, page))
            chrome = Chrome()
            chrome.add_wiki_toolbars(req)
            chrome.add_auto_preview(req)
            data.update({"view": "detail", "enum": enum})

        else:
            default = self.config.get("ticket", f"default_{self._type}")
            if req.method == "POST":
                # Add enum
                if req.args.get("add") and req.args.get("name"):
                    enum = self._enum_cls()
                    enum.name = req.args.get("name")
                    enum.insert()
                    add_notice(
                        req,
                        _(
                            'The %(field)s value "%(name)s" has been added.',
                            field=label[0],
                            name=enum.name,
                        ),
                    )

                # Remove enums
                elif req.args.get("remove"):
                    sel = req.args.getlist("sel")
                    if not sel:
                        raise TracError(_("No %s selected") % self._type)
                    with transaction.atomic():
                        for name in sel:
                            self._enum_cls.fetch(name).delete()
                            if name == default:
                                self.config.set("ticket", f"default_{self._type}", "")
                                # Trac saves without a notice of its own.
                                _save_config(self.config, req, self.log, notices=[])
                    add_notice(
                        req,
                        _(
                            "The selected %(field)s values have been removed.",
                            field=label[0],
                        ),
                    )

                # Apply changes
                elif req.args.get("apply"):
                    # Set default value
                    name = req.args.get("default")
                    if name and name != default:
                        self.log.info("Setting default %s to %s", self._type, name)
                        self.config.set("ticket", f"default_{self._type}", name)
                        self._save_config(req)

                    # Change enum values
                    order = {
                        str(int(key[6:])): str(req.args.getint(key))
                        for key in req.args
                        if key.startswith("value_")
                    }
                    values = dict.fromkeys(order.values(), True)
                    if len(order) != len(values):
                        raise TracError(_("Order numbers must be unique"))
                    changed = False
                    with transaction.atomic():
                        for enum in self._enum_cls.select():
                            new_value = order[enum.value]
                            if new_value != enum.value:
                                enum.value = new_value
                                enum.update()
                                changed = True

                    if changed:
                        add_notice(req, _("Your changes have been saved."))

                # Clear default
                elif req.args.get("clear"):
                    self.log.info("Clearing default %s", self._type)
                    self.config.set("ticket", f"default_{self._type}", "")
                    self._save_config(req)

                return redirect(req.href.admin(cat, page))

            Chrome().add_jquery_ui(req)
            add_script(req, "common/js/admin_enums.js")
            data.update(
                {
                    "enums": list(self._enum_cls.select()),
                    "default": default,
                    "view": "list",
                }
            )

        return "admin_enums.html", data

    # Admin commands

    _command_help = {
        "list": "Show possible ticket %s",
        "add": "Add a %s value option",
        "change": "Change a %s value",
        "remove": "Remove a %s value",
        "order": "Move a %s value up or down in the list",
    }

    def get_admin_commands(self):
        enum_type = getattr(self, "_command_type", self._type)
        label = tuple(each.lower() for each in self._label)
        yield (
            f"{enum_type} list",
            "",
            self._command_help["list"] % label[1],
            None,
            self._do_list,
        )
        yield (
            f"{enum_type} add",
            "<value>",
            self._command_help["add"] % label[0],
            None,
            self._do_add,
        )
        yield (
            f"{enum_type} change",
            "<value> <newvalue>",
            self._command_help["change"] % label[0],
            self._complete_change_remove,
            self._do_change,
        )
        yield (
            f"{enum_type} remove",
            "<value>",
            self._command_help["remove"] % label[0],
            self._complete_change_remove,
            self._do_remove,
        )
        yield (
            f"{enum_type} order",
            "<value> up|down",
            self._command_help["order"] % label[0],
            self._complete_order,
            self._do_order,
        )

    def get_enum_list(self):
        return [e.name for e in self._enum_cls.select()]

    def _complete_change_remove(self, args):
        if len(args) == 1:
            return self.get_enum_list()

    def _complete_order(self, args):
        if len(args) == 1:
            return self.get_enum_list()
        elif len(args) == 2:
            return ["up", "down"]

    def _do_list(self, console):
        console.print_table(
            [(e.name,) for e in self._enum_cls.select()], [_("Possible Values")]
        )

    def _do_add(self, console, name):
        enum = self._enum_cls()
        enum.name = name
        enum.insert()

    def _do_change(self, console, name, newname):
        enum = self._enum_cls.fetch(name)
        enum.name = newname
        enum.update()

    def _do_remove(self, console, value):
        self._enum_cls.fetch(value).delete()

    def _do_order(self, console, name, up_down):
        if up_down not in ("up", "down"):
            raise AdminCommandError(
                _("Invalid up/down value: %(value)s", value=up_down)
            )
        direction = -1 if up_down == "up" else 1
        enum1 = self._enum_cls.fetch(name)
        enum1.value = int(float(enum1.value) + direction)
        for enum2 in self._enum_cls.select():
            if int(float(enum2.value)) == enum1.value:
                enum2.value = int(float(enum2.value) - direction)
                break
        else:
            return
        with transaction.atomic():
            enum1.update()
            enum2.update()


class PriorityAdminPanel(AbstractEnumAdminPanel):
    _type = "priority"
    _enum_cls = model.Priority
    _label = model.Priority.label


class ResolutionAdminPanel(AbstractEnumAdminPanel):
    _type = "resolution"
    _enum_cls = model.Resolution
    _label = model.Resolution.label


class SeverityAdminPanel(AbstractEnumAdminPanel):
    _type = "severity"
    _enum_cls = model.Severity
    _label = model.Severity.label


class TicketTypeAdminPanel(AbstractEnumAdminPanel):
    _type = "type"
    _enum_cls = model.Type
    _label = model.Type.label

    _command_type = "ticket_type"
    _command_help = {
        "list": "Show possible %s",
        "add": "Add a %s",
        "change": "Change a %s",
        "remove": "Remove a %s",
        "order": "Move a %s up or down in the list",
    }


class TicketAdmin(Component):
    """trac-admin command provider for ticket administration."""

    # Admin commands

    def get_admin_commands(self):
        yield ("ticket remove", "<ticket#>", "Remove ticket", None, self._do_remove)
        yield (
            "ticket remove_comment",
            "<ticket#> <comment#>",
            "Remove ticket comment",
            None,
            self._do_remove_comment,
        )

    def _do_remove(self, console, number):
        number = as_int(number, None)
        if number is None:
            raise AdminCommandError(_("<ticket#> must be a number"))
        with transaction.atomic():
            model.Ticket.fetch(number).delete()
        console.printout(
            _("Ticket #%(num)s and all associated data removed.", num=number)
        )

    def _do_remove_comment(self, console, ticket_number, comment_number):
        ticket_number = as_int(ticket_number, None)
        if ticket_number is None:
            raise AdminCommandError(_("<ticket#> must be a number"))
        comment_number = as_int(comment_number, None)
        if comment_number is None:
            raise AdminCommandError(_("<comment#> must be a number"))
        with transaction.atomic():
            ticket = model.Ticket.fetch(ticket_number)
            change = ticket.get_change(comment_number)
            if not change:
                raise AdminCommandError(
                    _("Comment %(num)s not found", num=comment_number)
                )
            ticket.delete_change(comment_number)
        console.printout(
            _(
                "The ticket comment %(num)s on ticket #%(id)s has been deleted.",
                num=comment_number,
                id=ticket_number,
            )
        )


# -- the commands of tracjo-admin


class TicketAdminCommand(SubcommandCommand):
    """A ``tracjo-admin`` command made of the subcommands that a component
    declares in Trac's form, with its ``get_admin_commands`` method (Trac's
    ``IAdminCommandProvider``)::

        class Command(TicketAdminCommand):
            help = "Manage the components of the ticket system."
            provider = ComponentAdminPanel

    Each argument of a subcommand, ``<name>`` or ``[owner]`` in Trac's
    syntax, is a positional argument of the subcommand, optional if it is
    within brackets. The function carrying out the subcommand is called
    with the command (where it writes its output) and the arguments given.

    ``tracjo-admin help <command>`` prints the documentation of the
    subcommands as ``trac-admin help <command>`` does.
    """

    #: The component class declaring the subcommands.
    provider = None

    def get_admin_commands(self):
        """The subcommands, as ``(command, args, doc, complete, execute)``
        tuples."""
        return list(self.provider().get_admin_commands())

    def _subcommands(self):
        """The subcommands by name: ``{"add": (...)}``."""
        return {entry[0].split(" ", 1)[1]: entry for entry in self.get_admin_commands()}

    def add_subcommands(self, subparsers):
        for name, (_cmd, args, doc, _complete, _execute) in self._subcommands().items():
            paragraphs = split_help_text(doc)
            parser = subparsers.add_parser(
                name, help=paragraphs[0], description="\n\n".join(paragraphs)
            )
            for index, arg in enumerate(args.split()):
                optional = arg.startswith("[")
                parser.add_argument(
                    f"arg{index}",
                    metavar=arg.strip("[]"),
                    nargs="?" if optional else None,
                )

    def handle(self, *args, subcommand, **options):
        if not registry.is_enabled(self.provider):
            raise AdminCommandError(
                _(
                    "Command %(command)s is not available: the component "
                    "%(component)s is disabled.",
                    command=subcommand,
                    component=self.provider.__name__,
                )
            )
        _cmd, cmd_args, _doc, _complete, execute = self._subcommands()[subcommand]
        values = [options.get(f"arg{index}") for index in range(len(cmd_args.split()))]
        while values and values[-1] is None:
            values.pop()  # the optional arguments that were not given
        try:
            return execute(self, *values)
        except AdminCommandError:
            raise
        except TracError as e:
            raise AdminCommandError(str(e)) from e

    # -- help and completion, as trac-admin has them

    def get_command_help(self, *args):
        """Return the ``(command, args, doc)`` tuples of the subcommands
        whose name starts with `args`, sorted (Trac's
        ``AdminCommandManager.get_command_help``)."""
        commands = []
        for cmd in self.get_admin_commands():
            parts = cmd[0].split()
            if parts[1 : len(args) + 1] == list(args):
                commands.append(cmd[:3])
        commands.sort()
        return commands

    def print_help(self, prog_name, subcommand, *args):
        """Print the documentation of the subcommands, as ``trac-admin help
        <command> [subcommand]`` does: ``tracjo-admin help component``."""
        buffer = io.StringIO()
        print_doc(self.get_command_help(*args), buffer)
        self.stdout.write(buffer.getvalue(), ending="")

    def complete_command(self, args, cmd_only=False):
        """Return the completions of the last of `args`, the words typed
        so far, the name of the command first (Trac's
        ``AdminCommandManager.complete_command``):
        ``complete_command(["component", "chown", ""])``."""
        comp = []
        for cmd in self.get_admin_commands():
            parts = cmd[0].split()
            plen = min(len(parts), len(args) - 1)
            if args[:plen] != parts[:plen]:  # Prefix doesn't match
                continue
            elif len(args) <= len(parts):  # Command name
                comp.append(parts[len(args) - 1])
            elif not cmd_only:  # Arguments
                if cmd[3] is None:
                    return []
                return cmd[3](args[len(parts) :]) or []
        return comp


def split_help_text(text):
    """Split the documentation of a command into paragraphs, with their
    white space normalized."""
    paragraphs = re.split(r"(?m)(?:^[ \t]*\n)+", text)
    return [re.sub(r"(?m)\s+", " ", each.strip()) for each in paragraphs]


def print_doc(docs, stream, short=False, long=False):
    """Print the documentation of commands, ``(command, args, doc)``
    tuples, as ``trac-admin`` prints it."""
    docs = [doc for doc in docs if doc[2]]
    if not docs:
        return
    if short:
        max_len = max(len(doc[0]) for doc in docs)
        for cmd, _args, doc in docs:
            paragraphs = split_help_text(doc)
            console_print(stream, f"{cmd.ljust(max_len)}  {paragraphs[0]}")
    else:
        for cmd, args, doc in docs:
            paragraphs = split_help_text(doc)
            console_print(stream, f"{cmd} {args}\n")
            console_print(stream, f"    {paragraphs[0]}\n")
            if (long or len(docs) == 1) and len(paragraphs) > 1:
                for paragraph in paragraphs[1:]:
                    console_print(
                        stream,
                        textwrap.fill(
                            paragraph,
                            79,
                            initial_indent="    ",
                            subsequent_indent="    ",
                        )
                        + "\n",
                    )
