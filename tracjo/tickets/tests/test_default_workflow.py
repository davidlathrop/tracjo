"""The configurable ticket workflow (``trac/ticket/tests/default_workflow.py``)."""

from types import SimpleNamespace

import pytest
from django.urls import resolve

from tracjo.core.components import Component, registry
from tracjo.core.config import ConfigurationError, config
from tracjo.perm.api import IPermissionPolicy, IPermissionRequestor, PermissionSystem
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.default_workflow import ConfigurableTicketWorkflow
from tracjo.tickets.models import Component as TicketComponent
from tracjo.tickets.models import Ticket
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import to_utimestamp
from tracjo.web.testing import MockPerm, MockRequest

pytestmark = pytest.mark.django_db


def _reload_workflow(ctlr):
    ctlr.actions = ctlr.get_all_actions()


@pytest.fixture
def batch_modify_permission():
    """Define ``TICKET_BATCH_MODIFY``, which Trac's tests get from the batch
    modification module (``BatchModifyModule``, chunk 7)."""

    class BatchModifyPermissions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return [
                "TICKET_BATCH_MODIFY",
                ("TICKET_BATCH_MODIFY", ["TICKET_MODIFY"]),
                ("TICKET_ADMIN", ["TICKET_BATCH_MODIFY"]),
            ]

    registry.enable_component(BatchModifyPermissions)


# -- ConfigurableTicketWorkflowTestCase


@pytest.fixture
def ctlr():
    config.set("ticket-workflow", "change_owner", "new -> new")
    config.set("ticket-workflow", "change_owner.operations", "set_owner")
    return TicketSystem().action_controllers[0]


def _add_component(name="test", owner="owner1"):
    component = TicketComponent()
    component.name = name
    component.owner = owner
    component.insert()


def _process_request(req):
    """Have the ticket pages handle `req`, and return the response (Trac's
    ``TicketModule(env).process_request(req)``)."""
    match = resolve(req.path_info)
    return match.func(req, *match.args, **match.kwargs)


def _assert_redirected(response):
    """The change was made and the user redirected to the ticket (Trac's
    ``RequestDone``)."""
    assert response.status_code in (302, 303)


needs_ticket_pages = pytest.mark.xfail(
    strict=True,
    reason="needs the ticket pages (TicketModule, chunk 6): nothing handles "
    "/newticket and /ticket/<id> yet",
)


def test_get_all_actions_custom_attribute(ctlr):
    """Custom attribute in ticket-workflow."""
    section = config["ticket-workflow"]
    section.set("resolve.set_milestone", "reject")
    all_actions = ctlr.get_all_actions()

    resolve_action = None
    for name, attrs in all_actions.items():
        if name == "resolve":
            resolve_action = attrs

    assert resolve_action is not None
    assert "set_milestone" in list(resolve_action)
    assert resolve_action["set_milestone"] == "reject"


@needs_ticket_pages
def test_owner_from_component(ctlr):
    """Verify that the owner of a new ticket is set to the owner
    of the component.
    """
    _add_component("component3", "cowner3")

    req = MockRequest(
        path_info="/newticket",
        method="POST",
        args={
            "field_reporter": "reporter1",
            "field_summary": "the summary",
            "field_component": "component3",
        },
    )
    req.perm = MockPerm()
    _assert_redirected(_process_request(req))
    ticket = Ticket.fetch(1)

    assert ticket["component"] == "component3"
    assert ticket["owner"] == "cowner3"


@needs_ticket_pages
def test_component_change(ctlr):
    """New ticket owner is updated when the component is changed."""
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")

    ticket = insert_ticket(
        reporter="reporter1",
        summary="the summary",
        component="component3",
        owner="cowner3",
        status="new",
    )

    req = MockRequest(
        path_info=f"/ticket/{ticket.id}",
        method="POST",
        args={
            "id": ticket.id,
            "field_component": "component4",
            "submit": True,
            "action": "leave",
            "view_time": str(to_utimestamp(ticket["changetime"])),
        },
    )
    req.perm = MockPerm()
    _assert_redirected(_process_request(req))
    ticket = Ticket.fetch(ticket.id)

    assert ticket["component"] == "component4"
    assert ticket["owner"] == "cowner4"


@needs_ticket_pages
def test_component_change_and_owner_change(ctlr):
    """New ticket owner is not updated if owner is explicitly
    changed.
    """
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")

    ticket = insert_ticket(
        reporter="reporter1",
        summary="the summary",
        component="component3",
        status="new",
    )

    req = MockRequest(
        path_info=f"/ticket/{ticket.id}",
        method="POST",
        args={
            "id": ticket.id,
            "field_component": "component4",
            "submit": True,
            "action": "change_owner",
            "action_change_owner_reassign_owner": "owner1",
            "view_time": str(to_utimestamp(ticket["changetime"])),
        },
    )
    req.perm = MockPerm()
    _assert_redirected(_process_request(req))
    ticket = Ticket.fetch(ticket.id)

    assert ticket["component"] == "component4"
    assert ticket["owner"] == "owner1"


@needs_ticket_pages
def test_old_owner_not_old_component_owner(ctlr):
    """New ticket owner is not updated if old owner is not the owner
    of the old component.
    """
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")

    ticket = insert_ticket(
        reporter="reporter1",
        summary="the summary",
        component="component3",
        owner="owner1",
        status="new",
    )

    req = MockRequest(
        path_info=f"/ticket/{ticket.id}",
        method="POST",
        args={
            "id": ticket.id,
            "field_component": "component4",
            "submit": True,
            "action": "leave",
            "view_time": str(to_utimestamp(ticket["changetime"])),
        },
    )
    req.perm = MockPerm()
    _assert_redirected(_process_request(req))
    ticket = Ticket.fetch(ticket.id)

    assert ticket["component"] == "component4"
    assert ticket["owner"] == "owner1"


@needs_ticket_pages
def test_new_component_has_no_owner(ctlr):
    """Ticket is not disowned when the component is changed to a
    component with no owner.
    """
    _add_component("component3", "cowner3")
    _add_component("component4", "")

    ticket = insert_ticket(
        reporter="reporter1",
        summary="the summary",
        component="component3",
        owner="cowner3",
        status="new",
    )

    req = MockRequest(
        path_info=f"/ticket/{ticket.id}",
        method="POST",
        args={
            "id": ticket.id,
            "field_component": "component4",
            "submit": True,
            "action": "leave",
            "view_time": str(to_utimestamp(ticket["changetime"])),
        },
    )
    req.perm = MockPerm()
    _assert_redirected(_process_request(req))
    ticket = Ticket.fetch(ticket.id)

    assert ticket["component"] == "component4"
    assert ticket["owner"] == "cowner3"


def _test_get_allowed_owners(insert_users):
    ticket = insert_ticket(summary="Ticket 1")
    insert_users(
        [
            ("user1", None, None, 1),
            ("user2", None, None, 1),
            ("user3", None, None, 1),
        ]
    )
    ps = PermissionSystem()
    for user in ("user1", "user3"):
        ps.grant_permission(user, "TICKET_MODIFY")
    config.set("ticket", "restrict_owner", True)
    return ticket


def test_get_allowed_owners_returns_set_owner_list(ctlr, insert_users):
    """Users specified in `set_owner` for the action are returned."""
    req = None
    action = {"set_owner": ["user4", "user5"]}
    ticket = _test_get_allowed_owners(insert_users)
    assert ctlr.get_allowed_owners(req, ticket, action) == ["user4", "user5"]


def test_get_allowed_owners_returns_user_with_ticket_modify(ctlr, insert_users):
    """Users with TICKET_MODIFY are are returned if `set_owner` is
    not specified for the action.
    """
    req = None
    action = {}
    ticket = _test_get_allowed_owners(insert_users)
    assert ctlr.get_allowed_owners(req, ticket, action) == ["user1", "user3"]


def test_status_change_with_operation(ctlr):
    """Status change with operation."""
    ticket = Ticket()
    ticket["new"] = "status1"
    ticket["owner"] = "user1"
    ticket.insert()
    req = MockRequest(path_info="/ticket", authname="user2", method="POST")

    label, control, hints = ctlr.render_ticket_action_control(req, ticket, "accept")

    assert label == "accept"
    assert str(control) == ""
    assert str(hints) == (
        'The owner will be <span class="trac-author-user">'
        "user2</span>. The status will be 'accepted'."
    )


def test_status_change_with_no_operation(ctlr):
    """Existing ticket status change with no operation."""
    config.set("ticket-workflow", "change_status", "status1 -> status2")
    _reload_workflow(ctlr)
    ticket = Ticket()
    ticket["status"] = "status1"
    ticket.insert()
    req = MockRequest(path_info="/ticket", method="POST")
    req.perm = MockPerm()

    label, control, hints = ctlr.render_ticket_action_control(
        req, ticket, "change_status"
    )

    assert label == "change status"
    assert str(control) == ""
    assert str(hints) == "Next status will be 'status2'."


def test_new_ticket_status_change_with_no_operation(ctlr):
    """New ticket status change with no operation."""
    config.set("ticket-workflow", "change_status", "<none> -> status1")
    _reload_workflow(ctlr)
    ticket = Ticket()
    req = MockRequest(path_info="/newticket", method="POST")
    req.perm = MockPerm()

    label, control, hints = ctlr.render_ticket_action_control(
        req, ticket, "change_status"
    )

    assert label == "change status"
    assert str(control) == ""
    assert str(hints) == "The status will be 'status1'."


def test_operation_with_no_status_change(ctlr):
    """Operation with no status change."""
    config.set("ticket-workflow", "change_owner", "closed -> closed")
    config.set("ticket-workflow", "change_owner.operations", "set_owner")

    _reload_workflow(ctlr)
    ticket = Ticket()
    ticket["status"] = "closed"
    ticket["owner"] = "user2"
    ticket.insert()
    req = MockRequest(path_info="/ticket", method="POST", authname="user1")

    label, control, hints = ctlr.render_ticket_action_control(
        req, ticket, "change_owner"
    )

    assert label == "change owner"
    assert str(control) == (
        'to <input id="action_change_owner_reassign_owner" '
        'name="action_change_owner_reassign_owner" type="text" '
        'value="user1" />'
    )
    assert str(hints) == (
        'The owner will be changed from <span class="trac-author">'
        "user2</span> to the specified user."
    )


def test_transition_to_star(ctlr):
    """Action not rendered by CTW for transition to *

    AdvancedTicketWorkflow uses the behavior for the triage operation
    (see #12823)
    """
    config.set("ticket-workflow", "create_and_triage", "<none> -> *")
    config.set("ticket-workflow", "create_and_triage.operations", "triage")
    _reload_workflow(ctlr)
    ticket = Ticket()
    req = MockRequest(path_info="/newticket", method="POST")
    req.perm = MockPerm()

    actions = ctlr.get_ticket_actions(req, ticket)

    # create_and_triage not in actions
    assert set(actions) == {(1, "create"), (0, "create_and_assign")}


def test_transition_to_star_with_leave_operation(ctlr):
    """Action is rendered by CTW for transition to * with leave_status"""
    config.set("ticket-workflow", "change_owner", "assigned,closed -> *")
    config.set("ticket-workflow", "change_owner.operations", "leave_status,set_owner")
    _reload_workflow(ctlr)
    status = ["assigned", "closed"]
    for s in status:
        ticket = Ticket()
        ticket["status"] = s
        ticket["owner"] = "user2"
        ticket.insert()
        req = MockRequest(path_info="/ticket", method="POST", authname="user1")

        label, control, hints = ctlr.render_ticket_action_control(
            req, ticket, "change_owner"
        )
        assert label == "change owner"
        assert str(control) == (
            'to <input id="action_change_owner_reassign_owner" '
            'name="action_change_owner_reassign_owner" type="text" '
            'value="user1" />'
        )
        assert str(hints) == (
            'The owner will be changed from <span class="trac-author">'
            "user2</span> to the specified user."
        )


def test_leave_operation(ctlr):
    ticket = Ticket()
    ticket["status"] = "assigned"
    ticket["owner"] = "user2"
    ticket.insert()
    req = MockRequest(path_info="/ticket", method="POST", authname="user1")

    label, control, hints = ctlr.render_ticket_action_control(req, ticket, "leave")

    assert label == "leave"
    assert str(control) == "as assigned"
    assert str(hints) == (
        'The owner will remain <span class="trac-author">user2</span>.'
    )


def test_get_actions_by_operation_for_req(ctlr):
    """Request with no permission checking."""
    req = MockRequest(path_info="/ticket/1")
    req.perm = MockPerm()
    ticket = insert_ticket(status="new")
    actions = ctlr.get_actions_by_operation_for_req(req, ticket, "set_owner")
    assert sorted(actions) == [(0, "change_owner"), (0, "reassign")]


def test_get_actions_by_operation_for_req_with_ticket_modify(ctlr):
    """User without TICKET_MODIFY won't have reassign action."""
    req = MockRequest(authname="user1", path_info="/ticket/1")
    ticket = insert_ticket(status="new")
    actions = ctlr.get_actions_by_operation_for_req(req, ticket, "set_owner")
    assert sorted(actions) == [(0, "change_owner")]


def test_get_actions_by_operation_for_req_without_ticket_modify(ctlr):
    """User with TICKET_MODIFY will have reassign action."""
    PermissionSystem().grant_permission("user1", "TICKET_MODIFY")
    req = MockRequest(authname="user1", path_info="/ticket/1")
    ticket = insert_ticket(status="new")
    actions = ctlr.get_actions_by_operation_for_req(req, ticket, "set_owner")
    assert sorted(actions) == [(0, "change_owner"), (0, "reassign")]


# -- not in Trac's tests: what the tests of the ticket pages above check,
# at the level of the workflow controller


def _controller_req(**kwargs):
    req = MockRequest(method="POST", **kwargs)
    req.perm = MockPerm()
    return req


def test_get_ticket_changes_owner_from_component(ctlr):
    """A new ticket gets the owner of its component, through the default
    owner ``< default >``."""
    _add_component("component3", "cowner3")
    ticket = Ticket()
    ticket.populate(
        {"reporter": "reporter1", "summary": "the summary", "component": "component3"}
    )
    assert ticket["owner"] == "< default >"

    changes = ctlr.get_ticket_changes(_controller_req(), ticket, "create")

    assert changes == {"status": "new", "owner": "cowner3"}


def test_get_ticket_changes_component_change(ctlr):
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")
    ticket = insert_ticket(component="component3", owner="cowner3", status="new")
    ticket["component"] = "component4"

    changes = ctlr.get_ticket_changes(_controller_req(), ticket, "leave")

    assert changes == {"owner": "cowner4"}


def test_get_ticket_changes_component_change_and_owner_change(ctlr):
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")
    ticket = insert_ticket(component="component3", status="new")
    ticket["component"] = "component4"
    req = _controller_req(args={"action_change_owner_reassign_owner": "owner1"})

    changes = ctlr.get_ticket_changes(req, ticket, "change_owner")

    assert changes == {"status": "new", "owner": "owner1"}


def test_get_ticket_changes_old_owner_not_old_component_owner(ctlr):
    _add_component("component3", "cowner3")
    _add_component("component4", "cowner4")
    ticket = insert_ticket(component="component3", owner="owner1", status="new")
    ticket["component"] = "component4"

    changes = ctlr.get_ticket_changes(_controller_req(), ticket, "leave")

    assert changes == {}


def test_get_ticket_changes_new_component_has_no_owner(ctlr):
    _add_component("component3", "cowner3")
    _add_component("component4", "")
    ticket = insert_ticket(component="component3", owner="cowner3", status="new")
    ticket["component"] = "component4"

    changes = ctlr.get_ticket_changes(_controller_req(), ticket, "leave")

    assert changes == {}


# -- ResetActionTestCase


@pytest.fixture
def reset(default_data, batch_modify_permission):
    return SimpleNamespace(
        perm_sys=PermissionSystem(),
        ctlr=TicketSystem().action_controllers[0],
        req1=MockRequest(authname="user1"),
        req2=MockRequest(authname="user2"),
        ticket=insert_ticket(status="invalid"),
    )


def test_default_reset_action(reset):
    """Default reset action."""
    reset.perm_sys.grant_permission("user2", "TICKET_ADMIN")
    _reload_workflow(reset.ctlr)

    actions1 = reset.ctlr.get_ticket_actions(reset.req1, reset.ticket)
    actions2 = reset.ctlr.get_ticket_actions(reset.req2, reset.ticket)
    chgs2 = reset.ctlr.get_ticket_changes(reset.req2, reset.ticket, "_reset")

    assert len(actions1) == 1
    assert (0, "_reset") not in actions1
    assert len(actions2) == 2
    assert (0, "_reset") in actions2
    assert chgs2["status"] == "new"


def test_default_reset_action_without_new_state(reset):
    """Default reset action not available when no new state."""
    reset.perm_sys.grant_permission("user2", "TICKET_ADMIN")
    # Replace 'new' state with 'untriaged'
    config.set("ticket-workflow", "create", "<none> -> untriaged")
    config.set(
        "ticket-workflow", "accept", "untriaged,assigned,accepted,reopened -> accepted"
    )
    config.set(
        "ticket-workflow", "resolve", "untriaged,assigned,accepted,reopened -> closed"
    )
    config.set(
        "ticket-workflow",
        "reassign",
        "untriaged,assigned,accepted,reopened -> assigned",
    )
    _reload_workflow(reset.ctlr)

    actions = reset.ctlr.get_ticket_actions(reset.req2, reset.ticket)

    assert len(actions) == 1
    assert (0, "_reset") not in actions


def test_custom_reset_action(reset):
    """Custom reset action in [ticket-workflow] section."""
    section = config["ticket-workflow"]
    section.set("_reset", "-> review")
    section.set("_reset.operations", "reset_workflow")
    section.set("_reset.permissions", "TICKET_BATCH_MODIFY")
    section.set("_reset.default", 2)
    reset.perm_sys.grant_permission("user2", "TICKET_BATCH_MODIFY")
    _reload_workflow(reset.ctlr)

    actions1 = reset.ctlr.get_ticket_actions(reset.req1, reset.ticket)
    actions2 = reset.ctlr.get_ticket_actions(reset.req2, reset.ticket)
    chgs2 = reset.ctlr.get_ticket_changes(reset.req2, reset.ticket, "_reset")

    assert len(actions1) == 1
    assert (2, "_reset") not in actions1
    assert len(actions2) == 2
    assert (2, "_reset") in actions2
    assert chgs2["status"] == "review"


# -- SetOwnerAttributeTestCase


SET_OWNER_EXPECTED = (
    'to <select id="action_reassign_reassign_owner" '
    'name="action_reassign_reassign_owner"><option selected="selected" '
    'value="user1">user1</option><option value="user2">user2</option>'
    '<option value="user3">user3</option></select>'
)


@pytest.fixture
def set_owner(default_data, batch_modify_permission, insert_users):
    perm_sys = PermissionSystem()
    ctlr = TicketSystem().action_controllers[0]
    ticket = insert_ticket(status="new")
    insert_users([(user, None, None) for user in ("user1", "user2", "user3", "user4")])
    permissions = [
        ("user1", "TICKET_EDIT_CC"),
        ("user2", "TICKET_EDIT_CC"),
        ("user2", "TICKET_BATCH_MODIFY"),
        ("user3", "TICKET_ADMIN"),
        ("user4", "TICKET_VIEW"),
        ("user1", "group1"),
        ("user2", "group1"),
        ("user2", "group2"),
        ("user3", "group2"),
        ("user4", "group3"),
    ]
    for perm in permissions:
        perm_sys.grant_permission(*perm)
    req = MockRequest(authname="user1")
    return SimpleNamespace(ctlr=ctlr, ticket=ticket, req=req)


def test_users(set_owner):
    config.set("ticket-workflow", "reassign.set_owner", "user1, user2, user3")
    _reload_workflow(set_owner.ctlr)

    args = set_owner.req, set_owner.ticket, "reassign"
    _label, control, _hints = set_owner.ctlr.render_ticket_action_control(*args)

    assert str(control) == SET_OWNER_EXPECTED


def test_groups(set_owner):
    config.set("ticket-workflow", "reassign.set_owner", "group1, group2")
    _reload_workflow(set_owner.ctlr)

    args = set_owner.req, set_owner.ticket, "reassign"
    _label, control, _hints = set_owner.ctlr.render_ticket_action_control(*args)

    assert str(control) == SET_OWNER_EXPECTED


def test_permission(set_owner):
    config.set(
        "ticket-workflow", "reassign.set_owner", "TICKET_EDIT_CC, TICKET_BATCH_MODIFY"
    )
    _reload_workflow(set_owner.ctlr)

    args = set_owner.req, set_owner.ticket, "reassign"
    _label, control, _hints = set_owner.ctlr.render_ticket_action_control(*args)

    assert str(control) == SET_OWNER_EXPECTED


# -- SetOwnerToSelfAttributeTestCase


@pytest.fixture
def to_self(default_data, insert_users):
    ctlr = TicketSystem().action_controllers[0]
    req = MockRequest(authname="user1")
    ps = PermissionSystem()
    for user in ("user1", "user2"):
        ps.grant_permission(user, "TICKET_MODIFY")
    insert_users([("user1", "User 1", None), ("user2", "User 2", None)])
    return SimpleNamespace(ctlr=ctlr, req=req)


def _get_ticket_actions(ctlr, req, ticket):
    return [action[1] for action in ctlr.get_ticket_actions(req, ticket)]


def _insert_ticket(status, owner, resolution=None):
    ticket = Ticket()
    ticket["status"] = status
    ticket["owner"] = owner
    if resolution:
        ticket["resolution"] = resolution
    ticket.insert()
    return ticket


def test_owner_is_other(to_self):
    """Ticket owner is not auth'ed user.

    The workflow action is shown when the state will be changed by
    the action.
    """
    ticket = _insert_ticket("accepted", "user2")
    args = to_self.req, ticket, "accept"

    label, control, hints = to_self.ctlr.render_ticket_action_control(*args)
    ticket_actions = _get_ticket_actions(to_self.ctlr, *args[0:2])

    assert "accept" in ticket_actions
    assert label == "accept"
    assert str(control) == ""
    assert str(hints) == (
        "The owner will be changed from "
        '<span class="trac-author">User 2</span> to '
        '<span class="trac-author-user">User 1</span>.'
    )


def test_owner_is_self_and_state_change(to_self):
    """Ticket owner is auth'ed user with state change.

    The workflow action is shown when the state will be changed by the
    action, even when the ticket owner is the authenticated user.
    """
    ticket = _insert_ticket("new", "user1")
    args = to_self.req, ticket, "accept"

    label, control, hints = to_self.ctlr.render_ticket_action_control(*args)
    ticket_actions = _get_ticket_actions(to_self.ctlr, *args[0:2])

    assert "accept" in ticket_actions
    assert label == "accept"
    assert str(control) == ""
    assert str(hints) == (
        'The owner will remain <span class="trac-author-user">'
        "User 1</span>. Next status will be 'accepted'."
    )


def test_owner_is_self_and_no_state_change(to_self):
    """Ticket owner is the auth'ed user and no state change.

    The ticket action is not in the list of available actions
    when the state will not be changed by the action and the ticket
    owner is the authenticated user.
    """
    ticket = _insert_ticket("accepted", "user1")
    args = to_self.req, ticket, "accept"

    ticket_actions = _get_ticket_actions(to_self.ctlr, *args[0:2])

    assert "accept" not in ticket_actions


def test_owner_is_self_state_change_and_multiple_operations(to_self):
    """Ticket owner is auth'ed user, state change and multiple ops.

    The set_owner_to_self workflow hint is shown when the ticket status
    is changed by the action, even when the ticket owner is the
    authenticated user.
    """
    ticket = _insert_ticket("new", "user1")
    workflow = config["ticket-workflow"]
    workflow.set("resolve_as_owner", "* -> closed")
    workflow.set("resolve_as_owner.operations", "set_owner_to_self, set_resolution")
    workflow.set("resolve_as_owner.set_resolution", "fixed")
    _reload_workflow(to_self.ctlr)
    args = to_self.req, ticket, "resolve_as_owner"

    label, control, hints = to_self.ctlr.render_ticket_action_control(*args)
    ticket_actions = _get_ticket_actions(to_self.ctlr, *args[0:2])

    assert "resolve_as_owner" in ticket_actions
    assert label == "resolve as owner"
    assert str(control) == (
        'as fixed<input id="action_resolve_as_owner_resolve_resolution" '
        'name="action_resolve_as_owner_resolve_resolution" type="hidden" '
        'value="fixed" />'
    )
    assert str(hints) == (
        'The owner will remain <span class="trac-author-user">User 1'
        "</span>. The resolution will be set to fixed. Next status will "
        "be 'closed'."
    )


def test_owner_is_self_no_state_change_and_multiple_operations(to_self):
    """Ticket owner is auth'ed user, no state change and multiple ops.

    The set_owner_to_self workflow hint is not shown when the ticket
    state is not changed by the action and the ticket owner is the
    authenticated user.
    """
    ticket = _insert_ticket("closed", "user1", "fixed")
    workflow = config["ticket-workflow"]
    workflow.set("fix_resolution", "closed -> closed")
    workflow.set("fix_resolution.operations", "set_owner_to_self, set_resolution")
    workflow.set("fix_resolution.set_resolution", "invalid")
    _reload_workflow(to_self.ctlr)
    args = to_self.req, ticket, "fix_resolution"

    label, control, hints = to_self.ctlr.render_ticket_action_control(*args)
    ticket_actions = _get_ticket_actions(to_self.ctlr, *args[0:2])

    assert "fix_resolution" in ticket_actions
    assert label == "fix resolution"
    assert str(control) == (
        'as invalid<input id="action_fix_resolution_resolve_resolution" '
        'name="action_fix_resolution_resolve_resolution" type="hidden" '
        'value="invalid" />'
    )
    assert str(hints) == "The resolution will be set to invalid."


# -- RestrictOwnerTestCase


@pytest.fixture
def authz_rules():
    """The rules of a permission policy standing in for tracopt's
    ``AuthzPolicy`` (chunk 13), which Trac's tests read from an authz
    file: ``rules["ticket:1"] = {"user4": ["!TICKET_MODIFY"]}`` is the
    file ``[ticket:1]`` / ``user4 = !TICKET_MODIFY``. Empty, the policy
    decides nothing, as an empty authz file does."""
    rules = {}

    class AuthzPolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource is None:
                return None
            permissions = rules.get(f"{resource.realm}:{resource.id}", {}).get(username)
            if permissions is None:
                return None
            ps = PermissionSystem()
            for permission in permissions:
                deny = permission.startswith("!")
                if action in ps.expand_actions([permission.lstrip("!")]):
                    return not deny
            return None

    registry.enable_component(AuthzPolicy)
    return rules


@pytest.fixture
def restrict_owner(authz_rules, insert_users):
    config.set("trac", "permission_policies", "AuthzPolicy, DefaultPermissionPolicy")
    config.set("ticket", "restrict_owner", True)

    perm_sys = PermissionSystem()
    insert_users(
        [
            ("user1", "User C", "user1@example.org"),
            ("user2", "User A", "user2@example.org"),
            ("user3", "User D", "user3@example.org"),
            ("user4", "User B", "user4@example.org"),
        ]
    )
    perm_sys.grant_permission("user1", "TICKET_MODIFY")
    perm_sys.grant_permission("user2", "TICKET_VIEW")
    perm_sys.grant_permission("user3", "TICKET_MODIFY")
    perm_sys.grant_permission("user4", "TICKET_MODIFY")
    return SimpleNamespace(
        ctlr=TicketSystem().action_controllers[0],
        req1=MockRequest(authname="user1"),
        ticket=insert_ticket(status="new"),
    )


def test_set_owner(restrict_owner):
    """Restricted owners list contains users with TICKET_MODIFY."""
    config.set("trac", "show_full_names", False)

    ctrl = restrict_owner.ctlr.render_ticket_action_control(
        restrict_owner.req1, restrict_owner.ticket, "reassign"
    )

    assert ctrl[0] == "reassign"
    assert 'value="user1">user1</option>' in str(ctrl[1])
    assert 'value="user2">user2</option>' not in str(ctrl[1])
    assert 'value="user3">user3</option>' in str(ctrl[1])
    assert 'value="user4">user4</option>' in str(ctrl[1])


def test_set_owner_fine_grained_permissions(restrict_owner, authz_rules):
    """Fine-grained permission checks when populating the restricted
    owners list (#10833).
    """
    config.set("trac", "show_full_names", False)
    authz_rules["ticket:1"] = {"user4": ["!TICKET_MODIFY"]}

    ctrl = restrict_owner.ctlr.render_ticket_action_control(
        restrict_owner.req1, restrict_owner.ticket, "reassign"
    )

    assert ctrl[0] == "reassign"
    assert 'value="user1">user1</option>' in str(ctrl[1])
    assert 'value="user2">user2</option>' not in str(ctrl[1])
    assert 'value="user3">user3</option>' in str(ctrl[1])
    assert 'value="user4">user4</option>' not in str(ctrl[1])


def test_set_owner_show_fullnames(restrict_owner):
    """Full names are sorted when [trac] show_full_names = True."""
    ctrl = restrict_owner.ctlr.render_ticket_action_control(
        restrict_owner.req1, restrict_owner.ticket, "reassign"
    )

    assert ctrl[0] == "reassign"
    assert str(ctrl[1]) == (
        'to <select id="action_reassign_reassign_owner"'
        ' name="action_reassign_reassign_owner">'
        '<option value="user4">User B</option>'
        '<option selected="selected" value="user1">User C</option>'
        '<option value="user3">User D</option></select>'
    )


# -- SetResolutionAttributeTestCase


@pytest.fixture
def resolution_ctlr(default_data):
    for ctlr in TicketSystem().action_controllers:
        if isinstance(ctlr, ConfigurableTicketWorkflow):
            return ctlr
    return None


def test_empty_set_resolution(resolution_ctlr):
    section = config["ticket-workflow"]
    section.set("resolve.set_resolution", "")
    _reload_workflow(resolution_ctlr)
    ticket = Ticket()
    ticket.populate({"summary": "#12882", "status": "new"})
    ticket.insert()
    req = MockRequest(path_info=f"/ticket/{ticket.id}")
    req.perm = MockPerm()
    with pytest.raises(ConfigurationError) as excinfo:
        resolution_ctlr.render_ticket_action_control(req, ticket, "resolve")
    assert "but none is defined" in str(excinfo.value)


def test_undefined_resolutions(resolution_ctlr):
    section = config["ticket-workflow"]
    ticket = Ticket()
    ticket.populate({"summary": "#12882", "status": "new"})
    ticket.insert()
    req = MockRequest(path_info=f"/ticket/{ticket.id}")
    req.perm = MockPerm()

    section.set(
        "resolve.set_resolution", "fixed,invalid,wontfix,,duplicate,worksforme,,,,,"
    )
    _reload_workflow(resolution_ctlr)
    resolution_ctlr.render_ticket_action_control(req, ticket, "resolve")

    section.set("resolve.set_resolution", "undefined,fixed")
    _reload_workflow(resolution_ctlr)
    with pytest.raises(ConfigurationError) as excinfo:
        resolution_ctlr.render_ticket_action_control(req, ticket, "resolve")
    assert "but uses undefined resolutions" in str(excinfo.value)
