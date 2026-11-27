"""The scenarios of ``trac/ticket/tests/functional/default_workflow.py``:
the controls of the workflow actions on the ticket page, played with
Django's test client through the browser of `web_ui_helpers`.

The environment is that of Trac's functional tests (see
`setup_functional_environment`); each scenario starts from a new one, so
the configuration changes that Trac's scenarios undo in ``tearDown`` or
``finally`` are not undone here.
"""

import pytest
from django.test import Client

from tracjo.accounts.api import get_known_users
from tracjo.perm.api import PermissionSystem

from .web_ui_helpers import (
    Browser,
    FunctionalTester,
    set_config,
    setup_functional_environment,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def environment(basic_workflow, settings, tmp_path):
    """A new environment, as Trac's functional tests create it."""
    setup_functional_environment(settings, tmp_path)


@pytest.fixture
def tester():
    """The tester, with its browser logged in as ``admin``."""
    tester = FunctionalTester(Browser(Client(enforce_csrf_checks=True)))
    tester.login("admin")
    return tester


@pytest.fixture
def tc(tester):
    """The browser."""
    return tester.tc


# -- SetOwnerOperation


@pytest.fixture
def set_owner_operation():
    set_config("ticket-workflow", "reassign.operations", "set_owner")
    set_config("ticket", "restrict_owner", False)


def test_set_owner_operation_default(tester, tc, set_owner_operation):
    """When using the workflow operation `set_owner`, the assign-to field
    will default to the currently requesting username.
    """
    ticket_id = tester.create_ticket("SetOwnerOperation", info={"owner": "lammy"})
    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')
    tc.find(
        '<input id="action_reassign_reassign_owner" '
        'name="action_reassign_reassign_owner" type="text" '
        'value="admin" />'
    )


def test_set_owner_operation_restrict_owner_not_known_user(
    tester, tc, set_owner_operation
):
    """When using the workflow operation `set_owner` with
    restrict_owner=true, the assign-to dropdown menu will not contain the
    requesting user, if the requesting user is not a known user.
    """
    ticket_id = tester.create_ticket("SetOwnerOperation", info={"owner": "lammy"})
    set_config("ticket", "restrict_owner", True)
    tester.logout()
    PermissionSystem().grant_permission("anonymous", "TICKET_ADMIN")

    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')
    tc.notfind('<option selected="selected" value="anonymous">anonymous</option>')


def test_set_owner_operation_set_owner(tester, tc, set_owner_operation):
    """When using the workflow operation `set_owner` with
    a specific list of available owners, the assign-to field
    will only contain that list of owners.  The requesting user
    will not be added to the list, and the current ticket owner
    will not be added to the list.
    """
    ticket_id = tester.create_ticket("SetOwnerOperation", info={"owner": "lammy"})
    set_config("ticket-workflow", "reassign.set_owner", "alice,bill")

    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')

    tc.notfind(
        '<input type="text" name="action_reassign_reassign_owner" '
        'value="admin" id="action_reassign_reassign_owner" />'
    )
    tc.notfind('<option selected="selected" value="admin">admin</option>')
    tc.notfind('<option value="admin">admin</option>')

    tc.notfind(
        '<input type="text" name="action_reassign_reassign_owner" '
        'value="lammy" id="action_reassign_reassign_owner" />'
    )
    tc.notfind('<option selected="selected" value="lammy">lammy</option>')
    tc.notfind('<option value="lammy">lammy</option>')


def test_set_owner_operation_set_owner_one_choice(tester, tc, set_owner_operation):
    """When using the workflow operation `set_owner` with
    a specific single-element list of available owners, the assign-to field
    will not give the end user any choices at all.
    """
    ticket_id = tester.create_ticket("SetOwnerOperation", info={"owner": "lammy"})
    set_config("ticket-workflow", "reassign.set_owner", "alice")

    tester.go_to_ticket(ticket_id)

    tc.notfind('<select name="action_reassign_reassign_owner"')
    tc.find(
        '<input id="action_reassign_reassign_owner" '
        'name="action_reassign_reassign_owner" type="hidden" '
        'value="alice" />'
    )
    tc.find(
        "The owner will be changed from "
        '<span class="trac-author">lammy</span> to '
        '<span class="trac-author">alice</span>'
    )

    tc.notfind(
        '<input id="action_reassign_reassign_owner" '
        'name="action_reassign_reassign_owner" type="text" '
        'value="admin" />'
    )
    tc.notfind('<option selected="selected" value="admin">admin</option>')
    tc.notfind('<option value="admin">admin</option>')

    tc.notfind(
        '<input id="action_reassign_reassign_owner"'
        'name="action_reassign_reassign_owner" type="text" '
        'value="lammy" />'
    )
    tc.notfind('<option selected="selected" value="lammy">lammy</option>')
    tc.notfind('<option value="lammy">lammy</option>')


# -- MaySetOwnerOperationRestrictOwnerFalse


@pytest.fixture
def may_set_owner_operation():
    """Test cases for may_set_owner operation with
    `[ticket] restrict_owner = False`
    https://trac.edgewall.org/ticket/10018
    """
    set_config("ticket-workflow", "reassign.operations", "may_set_owner")
    set_config("ticket", "restrict_owner", False)


def test_may_set_owner_operation_default(tester, tc, may_set_owner_operation):
    """The assign-to field will default to the ticket's current owner."""
    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationRestrictOwnerFalse", info={"owner": "lammy"}
    )
    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')
    tc.find(
        '<input id="action_reassign_reassign_owner"'
        ' name="action_reassign_reassign_owner" type="text"'
        ' value="lammy" />'
    )


def test_may_set_owner_operation_default_no_owner(tester, tc, may_set_owner_operation):
    """The assign-to field will default to a blank field if the ticket
    currently has no owner.
    """
    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationRestrictOwnerFalse", info={"owner": ""}
    )
    tester.go_to_ticket(ticket_id)
    tc.find("The ticket will remain with no owner.")
    tc.find(
        r"The owner will be changed from "
        r'<span class="trac-author-none">\(none\)</span>'
    )
    tc.find(
        '<input id="action_reassign_reassign_owner"'
        ' name="action_reassign_reassign_owner" type="text" />'
    )


def test_may_set_owner_operation_default_restrict_owner(
    tester, tc, may_set_owner_operation
):
    """The assign-to field will default to the ticket's current owner
    even if the current owner is not otherwise known to the Trac
    environment."""
    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationRestrictOwnerFalse", info={"owner": "lammy"}
    )
    set_config("ticket", "restrict_owner", True)
    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')
    tc.find('<option selected="selected" value="lammy">lammy</option>')

    known_usernames = [u[0] for u in get_known_users()]
    assert "lammy" not in known_usernames


def test_may_set_owner_operation_set_owner(tester, tc, may_set_owner_operation):
    """When using the workflow operation `may_set_owner` with
    a specific list of available owners, the assign-to field
    will only contain that list of owners.  The requesting user
    will not be added to the list.  But the current ticket owner
    will be added to the list, and will be the default choice.
    """
    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationRestrictOwnerFalse", info={"owner": "lammy"}
    )
    set_config("ticket-workflow", "reassign.set_owner", "alice,bill")

    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')

    tc.notfind(
        '<input type="text" name="action_reassign_reassign_owner" '
        'value="admin" id="action_reassign_reassign_owner" />'
    )
    tc.find('<option selected="selected" value="lammy">lammy</option>')
    tc.find('<option value="alice">alice</option>')
    tc.find('<option value="bill">bill</option>')

    tc.notfind(
        '<input type="text" name="action_reassign_reassign_owner" '
        'value="admin" id="action_reassign_reassign_owner" />'
    )
    tc.notfind('<option selected="selected" value="admin">admin</option>')
    tc.notfind('<option value="admin">admin</option>')


def test_may_set_owner_operation_set_owner_one_choice(
    tester, tc, may_set_owner_operation
):
    """When using the workflow operation `may_set_owner` with
    a specific single-element list of available owners, the assign-to field
    will become a dropdown with two options if the current owner is not
    the single specified option.  It will be a text field, and will not give
    the end user any choices at all, if and only if the current owner
    is the single specified option.
    """
    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationRestrictOwnerFalse", info={"owner": "lammy"}
    )
    set_config("ticket-workflow", "reassign.set_owner", "alice")

    tester.go_to_ticket(ticket_id)
    tc.find('The owner will be changed from <span class="trac-author">lammy</span>')

    tc.find('<select id="action_reassign_reassign_owner"')
    tc.notfind(
        '<input type="hidden" '
        'name="action_reassign_reassign_owner" '
        'value="alice" id="action_reassign_reassign_owner" />'
    )
    tc.notfind(
        "The owner will be changed from "
        '<span class="trac-author">lammy<span> to '
        '<span class="trac-author">alice</span>'
    )
    tc.find('<option selected="selected" value="lammy">lammy</option>')
    tc.find('<option value="alice">alice</option>')

    set_config("ticket-workflow", "reassign.set_owner", "lammy")

    tester.go_to_ticket(ticket_id)

    tc.notfind('<select name="action_reassign_reassign_owner"')
    tc.find(
        '<input id="action_reassign_reassign_owner" '
        'name="action_reassign_reassign_owner" '
        'type="hidden" value="lammy" />'
    )
    tc.find('The owner will remain <span class="trac-author">lammy</span>')
    tc.notfind('<option selected="selected" value="lammy">lammy</option>')


def test_may_set_owner_operation_default_restrict_owner_none(tester, tc):
    """When using the workflow operation `may_set_owner` with
    restrict_owner=true, the assign-to field will default to an empty
    option labeled (none) if the ticket currently has no owner.
    """
    set_config("ticket-workflow", "reassign.operations", "may_set_owner")

    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationDefaultRestrictOwnerNone", info={"owner": ""}
    )
    set_config("ticket", "restrict_owner", True)

    tester.go_to_ticket(ticket_id)
    tc.find("The ticket will remain with no owner.")
    tc.find(
        r"The owner will be changed from "
        r'<span class="trac-author-none">\(none\)</span>'
    )
    tc.find(r'<option selected="selected">\(none\)</option>')


def test_may_set_owner_operation_default_restrict_owner_anonymous(tester, tc):
    """When using the workflow operation `may_set_owner` with
    restrict_owner=true, the assign-to dropdown menu will contain a
    selected option "anonymous" if the ticket is owned by "anonymous".
    """
    set_config("ticket-workflow", "reassign.operations", "may_set_owner")
    set_config("ticket", "restrict_owner", False)

    ticket_id = tester.create_ticket(
        "MaySetOwnerOperationDefaultRestrictOwnerAnonymous",
        info={"owner": "anonymous"},
    )
    set_config("ticket", "restrict_owner", True)
    tester.logout()
    PermissionSystem().grant_permission("anonymous", "TICKET_ADMIN")

    tester.go_to_ticket(ticket_id)
    tc.find(
        "The owner will be changed from "
        '<span class="trac-author-anonymous">anonymous</span>'
    )
    tc.find('<option selected="selected" value="anonymous">anonymous</option>')


def test_regression_ticket11930(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/11930
    Workflow action labels are present on the ticket page.
    """
    tester.create_ticket()
    tc.find('<label for="action_leave">leave</label>[ \n\t]+as new')
    tc.find('<label for="action_resolve">resolve</label>[ \n\t]+as')
    tc.find('<label for="action_reassign">reassign</label>[ \n\t]+to')
    tc.find('<label for="action_accept">accept</label>')


def test_regression_ticket13087(tester, tc):
    """Workflow controls for transition to * not created by
    ConfigurableTicketWorkflow.
    """
    set_config("ticket-workflow", "triage", "new -> *")

    tester.create_ticket()
    tc.notfind('<label for="action_triage">triage</label>')
