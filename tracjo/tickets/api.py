"""Ticket API (ported from ``trac.ticket.api``).

The interfaces through which components take part in the ticket workflow
and validate ticket changes, and `TicketSystem`, which knows the fields of
tickets and renders the links to them.

Trac's ``ITicketChangeListener`` and ``IMilestoneChangeListener`` are
replaced by the signals of `tracjo.tickets.signals`.
"""

import contextlib
import copy
import re
from abc import abstractmethod
from datetime import datetime

from django.utils import translation

from tracjo.core.cache import cached
from tracjo.core.components import Component, Interface
from tracjo.core.config import (
    BoolOption,
    ConfigSection,
    IntOption,
    ListOption,
    Option,
    OrderedExtensionsOption,
)
from tracjo.core.exceptions import TracError
from tracjo.core.resource import IResourceManager
from tracjo.perm.api import IPermissionRequestor, PermissionCache, PermissionSystem
from tracjo.utils import Ranges, as_bool, as_int, lazy
from tracjo.utils.datefmt import format_date_or_datetime, parse_date, user_time
from tracjo.utils.html import tag
from tracjo.utils.text import shorten_line, to_unicode
from tracjo.utils.translation import N_, _, gettext
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.parser import WikiParser

__all__ = [
    "ITicketActionController",
    "ITicketManipulator",
    "TicketFieldList",
    "TicketSystem",
    "translation_deactivated",
]


class TicketFieldList(list):
    """Improved ticket field list, allowing access by name."""

    __slots__ = ["_map"]

    def __init__(self, *args):
        super().__init__(*args)
        self._map = {value["name"]: value for value in self}

    def append(self, value):
        super().append(value)
        self._map[value["name"]] = value

    def by_name(self, name, default=None):
        return self._map.get(name, default)

    def __copy__(self):
        return TicketFieldList(self)

    def __deepcopy__(self, memo):
        return TicketFieldList(copy.deepcopy(value, memo) for value in self)

    def __contains__(self, name):
        return name in self._map


class ITicketActionController(Interface):
    """Extension point interface for components willing to participate
    in the ticket workflow.

    This is mainly about controlling the changes to the ticket ''status'',
    though not restricted to it.
    """

    @abstractmethod
    def get_ticket_actions(self, req, ticket):
        """Return an iterable of `(weight, action)` tuples corresponding to
        the actions that are contributed by this component. The list is
        dependent on the current state of the ticket and the actual request
        parameter.

        `action` is a key used to identify that particular action.
        (note that 'history' and 'diff' are reserved and should not be used
        by plugins)

        The actions will be presented on the page in descending order of the
        integer weight. The first action in the list is used as the default
        action.

        When in doubt, use a weight of 0.
        """

    @abstractmethod
    def get_all_status(self):
        """Returns an iterable of all the possible values for the ''status''
        field this action controller knows about.

        This will be used to populate the query options and the like.
        It is assumed that the terminal status of a ticket is 'closed'.
        """

    @abstractmethod
    def render_ticket_action_control(self, req, ticket, action):
        """Return a tuple in the form of `(label, control, hint)`

        `label` is a short text that will be used when listing the action,
        `control` is the markup for the action control and `hint` should
        explain what will happen if this action is taken.

        This method will only be called if the controller claimed to handle
        the given `action` in the call to `get_ticket_actions`.

        Note that the radio button for the action has an `id` of
        `"action_%s" % action`.  Any `id`s used in `control` need to be made
        unique.  The method used in the default ITicketActionController is to
        use `"action_%s_something" % action`.
        """

    @abstractmethod
    def get_ticket_changes(self, req, ticket, action):
        """Return a dictionary of ticket field changes.

        This method must not have any side-effects because it will also
        be called in preview mode (`req.args['preview']` will be set, then).
        See `apply_action_side_effects` for that. If the latter indeed triggers
        some side-effects, it is advised to emit a warning
        (`tracjo.web.chrome.add_warning(req, reason)`) when this method is
        called in preview mode.

        This method will only be called if the controller claimed to handle
        the given `action` in the call to `get_ticket_actions`.
        """

    def apply_action_side_effects(self, req, ticket, action):
        """Perform side effects once all changes have been made to the ticket.

        Multiple controllers might be involved, so the apply side-effects
        offers a chance to trigger a side-effect based on the given `action`
        after the new state of the ticket has been saved.

        This method will only be called if the controller claimed to handle
        the given `action` in the call to `get_ticket_actions`.
        """


class ITicketManipulator(Interface):
    """Miscellaneous manipulation of ticket workflow features."""

    def prepare_ticket(self, req, ticket, fields, actions):
        """Not currently called, but should be provided for future
        compatibility."""

    @abstractmethod
    def validate_ticket(self, req, ticket):
        """Validate ticket properties when creating or modifying.

        Must return a list of `(field, message)` tuples, one for each problem
        detected. `field` can be `None` to indicate an overall problem with the
        ticket. Therefore, a return value of `[]` means everything is OK."""

    def validate_comment(self, req, comment):
        """Validate ticket comment when appending or editing.

        Must return a list of messages, one for each problem detected.
        The return value `[]` indicates no problems.
        """
        return []


class TicketSystem(
    Component,
    IPermissionRequestor,
    IWikiSyntaxProvider,
    IResourceManager,
    ITicketManipulator,
):
    realm = "ticket"

    ticket_custom_section = ConfigSection(
        "ticket-custom",
        """In this section, you can define additional fields for tickets. See
        TracTicketsCustomFields for more details.""",
    )

    action_controllers = OrderedExtensionsOption(
        "ticket",
        "workflow",
        ITicketActionController,
        default="ConfigurableTicketWorkflow",
        include_missing=False,
        doc="""Ordered list of workflow controllers to use for ticket actions.
            """,
    )

    restrict_owner = BoolOption(
        "ticket",
        "restrict_owner",
        "false",
        """Make the owner field of tickets use a drop-down menu.
        Be sure to understand the performance implications before activating
        this option. See
        [TracTickets#Assign-toasDrop-DownList Assign-to as Drop-Down List].

        Please note that e-mail addresses are '''not''' obfuscated in the
        resulting drop-down menu, so this option should not be used if
        e-mail addresses must remain protected.
        """,
    )

    default_version = Option(
        "ticket",
        "default_version",
        "",
        """Default version for newly created tickets.""",
    )

    default_type = Option(
        "ticket",
        "default_type",
        "defect",
        """Default type for newly created tickets.""",
    )

    default_priority = Option(
        "ticket",
        "default_priority",
        "major",
        """Default priority for newly created tickets.""",
    )

    default_milestone = Option(
        "ticket",
        "default_milestone",
        "",
        """Default milestone for newly created tickets.""",
    )

    default_component = Option(
        "ticket",
        "default_component",
        "",
        """Default component for newly created tickets.""",
    )

    default_severity = Option(
        "ticket",
        "default_severity",
        "",
        """Default severity for newly created tickets.""",
    )

    default_summary = Option(
        "ticket",
        "default_summary",
        "",
        """Default summary (title) for newly created tickets.""",
    )

    default_description = Option(
        "ticket",
        "default_description",
        "",
        """Default description for newly created tickets.""",
    )

    default_keywords = Option(
        "ticket",
        "default_keywords",
        "",
        """Default keywords for newly created tickets.""",
    )

    default_owner = Option(
        "ticket",
        "default_owner",
        "< default >",
        """Default owner for newly created tickets. The component owner
        is used when set to the value `< default >`.
        """,
    )

    default_cc = Option(
        "ticket",
        "default_cc",
        "",
        """Default cc: list for newly created tickets.""",
    )

    default_resolution = Option(
        "ticket",
        "default_resolution",
        "fixed",
        """Default resolution for resolving (closing) tickets.""",
    )

    allowed_empty_fields = ListOption(
        "ticket",
        "allowed_empty_fields",
        "milestone, version",
        doc="""Comma-separated list of `select` fields that can have
        an empty value. (//since 1.1.2//)""",
    )

    max_comment_size = IntOption(
        "ticket",
        "max_comment_size",
        262144,
        """Maximum allowed comment size in characters.""",
    )

    max_description_size = IntOption(
        "ticket",
        "max_description_size",
        262144,
        """Maximum allowed description size in characters.""",
    )

    max_summary_size = IntOption(
        "ticket",
        "max_summary_size",
        262144,
        """Maximum allowed summary size in characters. (//since 1.0.2//)""",
    )

    def __init__(self):
        # The fields, with the database values they were built from: see
        # `fields`.
        self._fields = None

    # Public API

    def get_available_actions(self, req, ticket):
        """Returns a sorted list of available actions"""
        # The list should not have duplicates.
        actions = {}
        for controller in self.action_controllers:
            weighted_actions = controller.get_ticket_actions(req, ticket) or []
            for weight, action in weighted_actions:
                if action in actions:
                    actions[action] = max(actions[action], weight)
                else:
                    actions[action] = weight
        all_weighted_actions = [(weight, action) for action, weight in actions.items()]
        return [x[1] for x in sorted(all_weighted_actions, reverse=True)]

    def get_all_status(self):
        """Returns a sorted list of all the states all of the action
        controllers know about."""
        valid_states = set()
        for controller in self.action_controllers:
            valid_states.update(controller.get_all_status() or [])
        return sorted(valid_states)

    def get_ticket_field_labels(self):
        """Produce a (name,label) mapping from `get_ticket_fields`."""
        labels = {f["name"]: f["label"] for f in self.get_ticket_fields()}
        labels["attachment"] = _("Attachment")
        return labels

    def get_ticket_fields(self):
        """Returns list of fields available for tickets.

        Each field is a dict with at least the 'name', 'label' (localized)
        and 'type' keys.
        It may in addition contain the 'custom' key, the 'optional' and the
        'options' keys. When present 'custom' and 'optional' are always `True`.
        """
        fields = copy.deepcopy(self.fields)
        for f in fields:
            if not f.get("custom"):
                f["label"] = gettext(f["label"])
        return fields

    def reset_ticket_fields(self):
        """Invalidate ticket field cache."""
        del self.fields

    @cached
    def _select_options(self):
        """The values offered by the standard select fields that list rows
        of the database, as a dictionary indexed by field name."""
        # Invalidated whenever a row of these models is saved or deleted
        # (see `tracjo.tickets.apps`), whichever way the change is made.
        from . import models as model

        selects = (
            ("type", model.Type),
            ("priority", model.Priority),
            ("milestone", model.Milestone),
            ("component", model.Component),
            ("version", model.Version),
            ("severity", model.Severity),
            ("resolution", model.Resolution),
        )
        return {name: [val.name for val in cls.select()] for name, cls in selects}

    @property
    def fields(self):
        """Return the list of fields available for tickets."""
        # The fields derive from the database (`_select_options`, cached
        # and shared between processes) and from the configuration, which
        # this component instance does not outlive: the list is built once
        # per instance and again whenever the cached options are reloaded.
        options = self._select_options
        fields = self._fields
        if fields is None or fields[0] is not options:
            fields = self._fields = (options, self._get_fields(options))
        return fields[1]

    @fields.deleter
    def fields(self):
        del self._select_options
        self._fields = None

    def _get_fields(self, select_options):
        fields = TicketFieldList()

        # Basic text fields
        fields.append({"name": "summary", "type": "text", "label": N_("Summary")})
        fields.append({"name": "reporter", "type": "text", "label": N_("Reporter")})

        # Owner field, by default text but can be changed dynamically
        # into a drop-down depending on configuration (restrict_owner=true)
        fields.append({"name": "owner", "type": "text", "label": N_("Owner")})

        # Description
        fields.append(
            {
                "name": "description",
                "type": "textarea",
                "format": "wiki",
                "label": N_("Description"),
            }
        )

        # Default select and radio fields
        selects = [
            ("type", N_("Type")),
            ("status", N_("Status")),
            ("priority", N_("Priority")),
            ("milestone", N_("Milestone")),
            ("component", N_("Component")),
            ("version", N_("Version")),
            ("severity", N_("Severity")),
            ("resolution", N_("Resolution")),
        ]
        for name, label in selects:
            if name == "status":
                options = self.get_all_status()
            else:
                options = list(select_options[name])
            if not options:
                # Fields without possible values are treated as if they didn't
                # exist
                continue
            field = {
                "name": name,
                "type": "select",
                "label": label,
                "value": getattr(self, "default_" + name, ""),
                "options": options,
            }
            if name in ("status", "resolution"):
                field["type"] = "radio"
                field["optional"] = True
            elif name in self.allowed_empty_fields:
                field["optional"] = True
            fields.append(field)

        # Advanced text fields
        fields.append(
            {
                "name": "keywords",
                "type": "text",
                "format": "list",
                "label": N_("Keywords"),
            }
        )
        fields.append(
            {"name": "cc", "type": "text", "format": "list", "label": N_("Cc")}
        )

        # Date/time fields
        fields.append(
            {
                "name": "time",
                "type": "time",
                "format": "relative",
                "label": N_("Created"),
            }
        )
        fields.append(
            {
                "name": "changetime",
                "type": "time",
                "format": "relative",
                "label": N_("Modified"),
            }
        )

        for field in self.custom_fields:
            if field["name"] in fields:
                self.log.warning('Duplicate field name "%s" (ignoring)', field["name"])
                continue
            fields.append(field)

        return fields

    reserved_field_names = [
        "report",
        "order",
        "desc",
        "group",
        "groupdesc",
        "col",
        "row",
        "format",
        "max",
        "page",
        "verbose",
        "comment",
        "or",
        "id",
        "time",
        "changetime",
        "owner",
        "reporter",
        "cc",
        "summary",
        "description",
        "keywords",
    ]

    def get_custom_fields(self):
        return copy.deepcopy(self.custom_fields)

    @lazy
    def custom_fields(self):
        """Return the list of custom ticket fields available for tickets."""
        # Read from the configuration only: the list lives as long as this
        # component instance, which is dropped when the configuration
        # changes.
        fields = TicketFieldList()
        config = self.ticket_custom_section
        for name in [option for option, value in config.options() if "." not in option]:
            field = {
                "name": name,
                "custom": True,
                "type": config.get(name),
                "order": config.getint(name + ".order", 0),
                "label": config.get(name + ".label")
                or name.replace("_", " ").strip().capitalize(),
                "value": config.get(name + ".value", ""),
            }

            def _get_ticketlink_query(field=field, name=name):
                field["ticketlink_query"] = config.get(name + ".ticketlink_query", None)

            if field["type"] == "select" or field["type"] == "radio":
                field["options"] = config.getlist(name + ".options", sep="|")
                if not field["options"]:
                    continue
                if "" in field["options"] or field["name"] in self.allowed_empty_fields:
                    field["optional"] = True
                    if "" in field["options"]:
                        field["options"].remove("")
                _get_ticketlink_query()
            elif field["type"] == "checkbox":
                field["value"] = "1" if as_bool(field["value"]) else "0"
                _get_ticketlink_query()
            elif field["type"] == "text":
                field["format"] = config.get(name + ".format", "plain")
                field["max_size"] = config.getint(name + ".max_size", 0)
                if field["format"] in ("reference", "list"):
                    _get_ticketlink_query()
            elif field["type"] == "textarea":
                field["format"] = config.get(name + ".format", "plain")
                field["max_size"] = config.getint(name + ".max_size", 0)
                field["height"] = config.getint(name + ".rows")
            elif field["type"] == "time":
                field["format"] = config.get(name + ".format", "datetime")

            if field["name"] in self.reserved_field_names:
                self.log.warning(
                    'Field name "%s" is a reserved name (ignoring)', field["name"]
                )
                continue
            if not re.match("^[a-zA-Z][a-zA-Z0-9_]+$", field["name"]):
                self.log.warning(
                    'Invalid name for custom field: "%s" (ignoring)', field["name"]
                )
                continue

            fields.append(field)

        fields.sort(key=lambda f: (f["order"], f["name"]))
        return fields

    def get_field_synonyms(self):
        """Return a mapping from field name synonyms to field names.
        The synonyms are supposed to be more intuitive for custom queries."""
        # i18n TODO - translated keys
        return {"created": "time", "modified": "changetime"}

    def eventually_restrict_owner(self, field, ticket=None):
        """Restrict given owner field to be a list of users having
        the TICKET_MODIFY permission (for the given ticket)
        """
        if self.restrict_owner:
            field["type"] = "select"
            field["options"] = self.get_allowed_owners(ticket)
            field["optional"] = True

    def get_allowed_owners(self, ticket=None):
        """Returns a list of permitted ticket owners (those possessing the
        TICKET_MODIFY permission). Returns `None` if the option `[ticket]`
        `restrict_owner` is `False`.

        If `ticket` is not `None`, fine-grained permission checks are used
        to determine the allowed owners for the specified resource.
        """
        if self.restrict_owner:
            allowed_owners = []
            for user in PermissionSystem().get_users_with_permission("TICKET_MODIFY"):
                if not ticket or "TICKET_MODIFY" in PermissionCache(
                    user, ticket.resource
                ):
                    allowed_owners.append(user)
            allowed_owners.sort()
            return allowed_owners

    # ITicketManipulator methods

    def prepare_ticket(self, req, ticket, fields, actions):
        pass

    def validate_ticket(self, req, ticket):
        # Validate select fields for known values.
        for field in ticket.fields:
            if "options" not in field:
                continue
            name = field["name"]
            if name == "status":
                continue
            if name in ticket and name in ticket._old:
                value = ticket[name]
                if value:
                    if value not in field["options"]:
                        yield name, _('"%(value)s" is not a valid value', value=value)
                elif not field.get("optional", False):
                    yield name, _("field cannot be empty")

        # Validate description length.
        if len(ticket["description"] or "") > self.max_description_size:
            yield (
                "description",
                _(
                    "Must be less than or equal to %(num)s characters",
                    num=self.max_description_size,
                ),
            )

        # Validate summary length.
        if not ticket["summary"]:
            yield "summary", _("Tickets must contain a summary.")
        elif len(ticket["summary"] or "") > self.max_summary_size:
            yield (
                "summary",
                _(
                    "Must be less than or equal to %(num)s characters",
                    num=self.max_summary_size,
                ),
            )

        # Validate custom field length.
        for field in ticket.custom_fields:
            field_attrs = ticket.fields.by_name(field)
            max_size = field_attrs.get("max_size", 0)
            if 0 < max_size < len(ticket[field] or ""):
                label = field_attrs.get("label")
                yield (
                    label or field,
                    _("Must be less than or equal to %(num)s characters", num=max_size),
                )

        # Validate time field content.
        for field in ticket.time_fields:
            value = ticket[field]
            if (
                field in ticket.custom_fields
                and field in ticket._old
                and not isinstance(value, datetime)
            ):
                field_attrs = ticket.fields.by_name(field)
                format = field_attrs.get("format")
                try:
                    ticket[field] = (
                        self._parse_time_value(req, value, format, ticket._old[field])
                        if value
                        else None
                    )
                except TracError as e:
                    # Degrade TracError to warning.
                    ticket[field] = value
                    label = field_attrs.get("label")
                    yield label or field, to_unicode(e)

    @staticmethod
    def _parse_time_value(req, value, format, old):
        """Return the `datetime` a user entered for a time field.

        The value of a time field is edited as text, in the format the
        field is displayed with, which is less precise than what is
        stored: Django's date formats have no seconds and a ``date`` field
        shows no time. Text that is what the stored value `old` is
        displayed as therefore stands for that value, not for a change.
        """
        if isinstance(old, datetime) and value == user_time(
            req, format_date_or_datetime, format, old
        ):
            return old
        return user_time(req, parse_date, value, hint=format)

    def validate_comment(self, req, comment):
        # Validate comment length
        if len(comment or "") > self.max_comment_size:
            yield _(
                "Must be less than or equal to %(num)s characters",
                num=self.max_comment_size,
            )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return [
            "TICKET_APPEND",
            "TICKET_CREATE",
            "TICKET_CHGPROP",
            "TICKET_VIEW",
            "TICKET_EDIT_CC",
            "TICKET_EDIT_DESCRIPTION",
            "TICKET_EDIT_COMMENT",
            ("TICKET_MODIFY", ["TICKET_APPEND", "TICKET_CHGPROP"]),
            (
                "TICKET_ADMIN",
                [
                    "TICKET_CREATE",
                    "TICKET_MODIFY",
                    "TICKET_VIEW",
                    "TICKET_EDIT_CC",
                    "TICKET_EDIT_DESCRIPTION",
                    "TICKET_EDIT_COMMENT",
                ],
            ),
        ]

    # IWikiSyntaxProvider methods

    def get_link_resolvers(self):
        return [
            ("bug", self._format_link),
            ("issue", self._format_link),
            ("ticket", self._format_link),
            ("comment", self._format_comment_link),
        ]

    def get_wiki_syntax(self):
        yield (
            # matches #... but not &#... (HTML entity)
            r"!?(?<!&)#"
            # optional intertrac shorthand #T... + digits
            rf"(?P<it_ticket>{WikiParser.INTERTRAC_SCHEME}){Ranges.RE_STR}",
            lambda x, y, z: self._format_link(x, "ticket", y[1:], y, z),
        )

    def _format_link(self, formatter, ns, target, label, fullmatch=None):
        intertrac = formatter.shorthand_intertrac_helper(ns, target, label, fullmatch)
        if intertrac:
            return intertrac
        try:
            link, params, fragment = formatter.split_link(target)
            r = Ranges(link)
            if len(r) == 1:
                num = r.a
                ticket = formatter.resource(self.realm, num)
                from .models import Ticket

                if Ticket.id_is_valid(num) and "TICKET_VIEW" in formatter.perm(ticket):
                    # TODO: attempt to retrieve ticket view directly,
                    #       something like: t = Ticket.view(num)
                    row = (
                        Ticket.objects.filter(pk=num)
                        .values_list("type", "summary", "status", "resolution")
                        .first()
                    )
                    if row:
                        type, summary, status, resolution = row
                        description = self.format_summary(
                            summary, status, resolution, type
                        )
                        title = f"#{num}: {description}"
                        href = formatter.href.ticket(num) + params + fragment
                        return tag.a(
                            label, title=title, href=href, class_=f"{status} ticket"
                        )
            else:
                ranges = str(r)
                if params:
                    params = "&" + params[1:]
                label_wrap = label.replace(",", ",\u200b")
                ranges_wrap = ranges.replace(",", ", ")
                return tag.a(
                    label_wrap,
                    title=_("Tickets %(ranges)s", ranges=ranges_wrap),
                    href=formatter.href.query(id=ranges) + params,
                )
        except ValueError:
            pass
        return tag.a(label, class_="missing ticket")

    def _format_comment_link(self, formatter, ns, target, label):
        resource = None
        if ":" in target:
            elts = target.split(":")
            if len(elts) == 3:
                cnum, realm, id = elts
                if cnum != "description" and cnum and not cnum[0].isdigit():
                    realm, id, cnum = elts  # support old comment: style
                id = as_int(id, None)
                if realm in ("bug", "issue"):
                    realm = "ticket"
                resource = formatter.resource(realm, id)
        else:
            resource = formatter.resource
            cnum = target

        if (
            resource
            and resource.id
            and resource.realm == self.realm
            and cnum
            and (cnum.isdigit() or cnum == "description")
        ):
            href = title = class_ = None
            if self.resource_exists(resource):
                from .models import Ticket

                ticket = Ticket.fetch(resource.id)
                if cnum != "description" and not ticket.get_change(cnum):
                    title = _("ticket comment does not exist")
                    class_ = "missing ticket"
                elif "TICKET_VIEW" in formatter.perm(resource):
                    href = formatter.href.ticket(resource.id) + f"#comment:{cnum}"
                    if resource.id != formatter.resource.id:
                        summary = self.format_summary(
                            ticket["summary"],
                            ticket["status"],
                            ticket["resolution"],
                            ticket["type"],
                        )
                        if cnum == "description":
                            title = _(
                                "Description for #%(id)s: %(summary)s",
                                id=resource.id,
                                summary=summary,
                            )
                        else:
                            title = _(
                                "Comment %(cnum)s for #%(id)s: %(summary)s",
                                cnum=cnum,
                                id=resource.id,
                                summary=summary,
                            )
                        class_ = ticket["status"] + " ticket"
                    else:
                        title = (
                            _("Description")
                            if cnum == "description"
                            else _("Comment %(cnum)s", cnum=cnum)
                        )
                        class_ = "ticket"
                else:
                    title = _("no permission to view ticket")
                    class_ = "forbidden ticket"
            else:
                title = _("ticket does not exist")
                class_ = "missing ticket"
            return tag.a(label, class_=class_, href=href, title=title)
        return label

    # IResourceManager methods

    def get_resource_realms(self):
        yield self.realm

    def get_resource_description(self, resource, format=None, context=None, **kwargs):
        if format == "compact":
            return f"#{resource.id}"
        elif format == "summary":
            from .models import Ticket

            ticket = Ticket.fetch(resource.id)
            args = [ticket[f] for f in ("summary", "status", "resolution", "type")]
            return self.format_summary(*args)
        return _("Ticket #%(shortname)s", shortname=resource.id)

    def format_summary(self, summary, status=None, resolution=None, type=None):
        summary = shorten_line(summary)
        if type:
            summary = type + ": " + summary
        if status:
            if status == "closed" and resolution:
                status += ": " + resolution
            return f"{summary} ({status})"
        else:
            return summary

    def resource_exists(self, resource):
        """Return whether the ticket exists, with at least as many changes
        as the version of the resource if it has one."""
        from .models import Ticket, TicketChange

        try:
            id_ = int(resource.id)
        except TypeError, ValueError:
            return False
        if Ticket.objects.filter(pk=id_).exists():
            if resource.version is None:
                return True
            revcount = (
                TicketChange.objects.filter(ticket_id=id_)
                .values("time")
                .distinct()
                .count()
            )
            return revcount >= resource.version
        else:
            return False


@contextlib.contextmanager
def translation_deactivated(ticket=None):
    """Run a block of code without translations, with the untranslated
    field labels on `ticket` if one is given."""
    with translation.override(None):
        if ticket is not None:
            translated_fields = ticket.fields
            ticket.fields = TicketSystem().get_ticket_fields()
        try:
            yield
        finally:
            if ticket is not None:
                ticket.fields = translated_fields
