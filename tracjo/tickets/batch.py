"""Ticket batch modification (ported from ``trac.ticket.batch``).

`BatchModifyModule` adds the batch modification form under the results of
the custom query, for users with ``TICKET_BATCH_MODIFY``, and serves
``/batchmodify``, which changes the selected tickets together: the same
field values, the same comment and the same workflow action, after the
validation of every ticket, then one notification for the whole change.

The view is `batchmodify`, which hands the request to
`BatchModifyModule.process_request` as Trac's request dispatcher does.
"""

import importlib
import importlib.util
import re

from django.db import transaction
from django.shortcuts import redirect

from tracjo.core.components import Component, ExtensionPoint
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils import to_list
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.utils.html import tag
from tracjo.utils.text import exception_to_unicode, to_unicode
from tracjo.utils.translation import _, tag_
from tracjo.web.api import HTTPBadRequest, IRequestFilter, IRequestHandler, handled_by
from tracjo.web.chrome import Chrome, add_script_data, add_warning

from .api import ITicketManipulator, TicketSystem
from .models import Ticket

__all__ = ["BatchModifyModule", "batchmodify"]


class BatchModifyModule(
    Component, IPermissionRequestor, IRequestFilter, IRequestHandler
):
    """Ticket batch modification module.

    This component allows multiple tickets to be modified in one request from
    the custom query page. For users with the TICKET_BATCH_MODIFY permission
    it will add a [TracBatchModify batch modify] section underneath custom
    query results. Users can choose which tickets and fields they wish to
    modify.
    """

    is_valid_default_handler = False
    ticket_manipulators = ExtensionPoint(ITicketManipulator)

    list_separator_re = re.compile(r"[;\s,]+")
    list_connector_string = ", "

    # IRequestHandler methods

    def process_request(self, req):
        """Serve ``/batchmodify``: change the selected tickets, then
        redirect to the query the request comes from."""
        if req.method != "POST":
            raise HTTPBadRequest(_("Invalid request arguments."))
        req.perm.require("TICKET_BATCH_MODIFY")

        comment = req.args.get("batchmod_value_comment", "")
        action = req.args.get("action")

        # Get new ticket values from POST request.
        new_values = {}
        non_modifiable = (
            "id",
            "resolution",
            "status",
            "owner",
            "time",
            "changetime",
            "summary",
            "description",
        ) + (("reporter",) if "TICKET_ADMIN" not in req.perm else ())
        for field in TicketSystem().get_ticket_fields():
            name = field["name"]
            if name not in non_modifiable and field["type"] != "textarea":
                arg_name = "batchmod_value_" + name
                if arg_name in req.args:
                    new_values[name] = req.args.get(arg_name)

        selected_tickets = to_list(req.args.get("selected_tickets", ""))
        self._save_ticket_changes(req, selected_tickets, new_values, comment, action)

        # Always redirect back to the query page we came from
        return redirect(req.args.get("query_href") or req.href.query())

    # IRequestFilter methods

    def pre_process_request(self, req, handler):
        return handler

    def post_process_request(self, req, template, data, metadata=None):
        if (
            req.path_info == "/query"
            and data is not None
            and "TICKET_BATCH_MODIFY" in req.perm("ticket")
        ):
            self.add_template_data(req, data, data["tickets"])
            chrome = Chrome()
            chrome.add_auto_preview(req)
            chrome.add_wiki_toolbars(req)
        return template, data, metadata

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return [
            "TICKET_BATCH_MODIFY",
            ("TICKET_BATCH_MODIFY", ["TICKET_MODIFY"]),
            ("TICKET_ADMIN", ["TICKET_BATCH_MODIFY"]),
        ]

    def add_template_data(self, req, data, tickets):
        data["batch_modify"] = True
        data["query_href"] = req.prefs.get("query_href") or req.href.query()
        data["action_controls"] = self._get_action_controls(req, tickets)
        batch_list_modes = [
            {"name": _("add"), "value": "+"},
            {"name": _("remove"), "value": "-"},
            {"name": _("add / remove"), "value": "+-"},
            {"name": _("set to"), "value": "="},
        ]
        add_script_data(
            req,
            batch_list_modes=batch_list_modes,
            batch_list_properties=self._get_list_fields(),
        )

    def _get_list_fields(self):
        return [
            f["name"]
            for f in TicketSystem().get_ticket_fields()
            if f["type"] == "text" and f.get("format") == "list"
        ]

    def _get_action_controls(self, req, ticket_data):
        tickets = [Ticket.fetch(t["id"]) for t in ticket_data]
        action_weights = {}
        action_tickets = {}
        for t in tickets:
            for ctrl in TicketSystem().action_controllers:
                for weight, action in ctrl.get_ticket_actions(req, t) or []:
                    if action in action_weights:
                        action_weights[action] = max(action_weights[action], weight)
                        action_tickets[action].append(t)
                    else:
                        action_weights[action] = weight
                        action_tickets[action] = [t]

        sorted_actions = [
            a
            for a, w in sorted(
                action_weights.items(),
                key=lambda item: (item[1], item[0]),
                reverse=True,
            )
        ]

        action_controls = []
        for action in sorted_actions:
            first_label = None
            hints = []
            widgets = []
            ticket = action_tickets[action][0]
            for controller in self._get_action_controllers(req, ticket, action):
                label, widget, hint = controller.render_ticket_action_control(
                    req, ticket, action
                )
                if not first_label:
                    first_label = label
                widgets.append(widget)
                hints.append(hint)
            action_controls.append((action, first_label, tag(widgets), hints))
        return action_controls

    def _get_action_controllers(self, req, ticket, action):
        """Generator yielding the controllers handling the given `action`"""
        for controller in TicketSystem().action_controllers:
            actions = [a for w, a in controller.get_ticket_actions(req, ticket) or []]
            if action in actions:
                yield controller

    def _get_updated_ticket_values(self, req, ticket, new_values):
        list_fields = self._get_list_fields()
        _values = new_values.copy()
        for field in list_fields:
            mode = req.args.get("batchmod_mode_" + field)
            if mode:
                old = ticket[field] if field in ticket else ""  # noqa: SIM401
                new = req.args.get("batchmod_primary_" + field, "")
                new2 = req.args.get("batchmod_secondary_" + field, "")
                _values[field] = self._change_list(old, new, new2, mode)
        return _values

    def _save_ticket_changes(self, req, selected_tickets, new_values, comment, action):
        """Save changes to tickets."""
        valid = True
        for manipulator in self.ticket_manipulators:
            if hasattr(manipulator, "validate_comment"):
                for message in manipulator.validate_comment(req, comment):
                    valid = False
                    add_warning(
                        req,
                        tag_(
                            "The ticket comment is invalid: %(message)s",
                            message=message,
                        ),
                    )

        tickets = []
        for id_ in selected_tickets:
            t = Ticket.fetch(id_)
            values = self._get_updated_ticket_values(req, t, new_values)
            for ctlr in self._get_action_controllers(req, t, action):
                values.update(ctlr.get_ticket_changes(req, t, action))
            t.populate(values)
            for manipulator in self.ticket_manipulators:
                for field, message in manipulator.validate_ticket(req, t):
                    valid = False
                    if field:
                        add_warning(
                            req,
                            tag_(
                                "The ticket field %(field)s is invalid: %(message)s",
                                field=tag.strong(field),
                                message=message,
                            ),
                        )
                    else:
                        add_warning(req, message)
            tickets.append(t)

        if not valid:
            return

        when = datetime_now(utc)
        with transaction.atomic():
            for t in tickets:
                t.save_changes(req.authname, comment, when=when)
                for ctlr in self._get_action_controllers(req, t, action):
                    ctlr.apply_action_side_effects(req, t, action)

        self._notify(req, selected_tickets, when, comment, new_values, action)

    def _notify(self, req, selected_tickets, when, comment, new_values, action):
        """Send the notification of the batch change, as Trac does with a
        ``BatchTicketChangeEvent``.

        The notification system (``tracjo.notification.api.
        NotificationSystem`` and ``tracjo.tickets.notification.
        BatchTicketChangeEvent``) is used when it is there.
        """
        notification_api = _import_optional("tracjo.notification.api")
        notification = _import_optional(f"{__package__}.notification")
        notification_system = getattr(notification_api, "NotificationSystem", None)
        event_class = getattr(notification, "BatchTicketChangeEvent", None)
        if notification_system is None or event_class is None:
            return
        event = event_class(
            selected_tickets, when, req.authname, comment, new_values, action
        )
        try:
            notification_system().notify(event)
        except Exception as e:
            self.log.error(
                "Failure sending notification on ticket batchchange: %s",
                exception_to_unicode(e),
            )
            add_warning(
                req,
                tag_(
                    "The changes have been saved, but an error occurred while "
                    "sending notifications: %(message)s",
                    message=to_unicode(e),
                ),
            )

    def _change_list(self, old_list, new_list, new_list2, mode):
        separator = self.list_separator_re.pattern
        changed_list = to_list(old_list, separator)
        new_list = to_list(new_list, separator)
        new_list2 = to_list(new_list2, separator)

        if mode == "=":
            changed_list = new_list
        elif mode == "+":
            for entry in new_list:
                if entry not in changed_list:
                    changed_list.append(entry)
        elif mode == "-":
            for entry in new_list:
                while entry in changed_list:
                    changed_list.remove(entry)
        elif mode == "+-":
            for entry in new_list:
                if entry not in changed_list:
                    changed_list.append(entry)
            for entry in new_list2:
                while entry in changed_list:
                    changed_list.remove(entry)
        return self.list_connector_string.join(changed_list)


def _import_optional(module_name):
    """Import a module that may not be there yet, or return `None`."""
    if importlib.util.find_spec(module_name) is None:
        return None
    return importlib.import_module(module_name)


@handled_by(BatchModifyModule)
def batchmodify(request):
    """``/batchmodify``."""
    return BatchModifyModule().process_request(request)
