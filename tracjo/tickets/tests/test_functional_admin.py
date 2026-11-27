"""The scenarios of ``trac/ticket/tests/functional/admin.py``, which drive a
browser through the administration panels of the ticket system, played
with Django's test client (see `roadmap_helpers`), and the regressions of
these panels in ``functional/main.py`` (``RegressionTestTicket6912a`` and
``6912b``).

The environment is that of Trac's functional tests: the ticket data and
the permissions of a new environment, Trac's default permission policies
(less ``DefaultTicketPolicy`` while the ticket pages, which it comes with,
are not there), and ``admin``, who has ``TRAC_ADMIN``, logged in.

Deviations from Trac's scenarios:

- Tickets are created and resolved with the models; the checks of the
  ticket pages come where Trac's scenarios make them, and the scenarios
  that make them are strict expected failures until the ticket pages
  exist (`needs_ticket_pages`).
- Dates are written in the format of Django's English locale, which
  `format_datetime` gives for ``locale="en"`` (Trac's tests use Babel's
  English format).
- Django writes ``"`` as ``&quot;`` in HTML, where Trac writes ``&#34;``.
- The checks of authorization use a permission policy defined by the test
  in place of ``AuthzPolicy`` (``tracopt.perm.authz_policy`` is not ported
  yet), with the same rules.
- ``TestAdminVersionDetailTime`` clears the date field and closes the date
  picker with the keyboard, which a browser without JavaScript need not do.
- ``TestAdminPriorityRenumber`` reads the order numbers from the priority
  panel, which it loads first, where Trac's reads them from whatever page
  the previous scenario left the browser on.

``TestAdminPriorityDuplicates`` is not ported: Trac's suite doesn't run it,
and it looks for ``Priority <name> already exists``, which is not Trac's
message (``Priority value "<name>" already exists``).
"""

import re
from datetime import timedelta

import pytest

from tracjo.core.components import Component, registry
from tracjo.perm.api import IPermissionPolicy
from tracjo.tickets.models import Milestone, Priority, Ticket
from tracjo.utils.datefmt import (
    datetime_now,
    format_date,
    format_datetime,
    localtz,
    utc,
)

from .roadmap_helpers import (
    INTERNAL_ERROR,
    add_component,
    add_milestone,
    add_priority,
    add_resolution,
    add_severity,
    add_ticket_type,
    add_version,
    close_ticket,
    create_component,
    create_milestone,
    create_priority,
    create_resolution,
    create_severity,
    create_ticket,
    create_type,
    create_version,
    go_to_admin,
    go_to_front,
    go_to_milestone,
    go_to_newticket,
    go_to_roadmap,
    go_to_ticket,
    grant_perm,
    login,
    logout,
    make_browser,
    needs_ticket_pages,
    needs_ticket_pages_and_query_module,
    permission_policies,
    random_unique_camel,
    remove_config,
    require_query_module,
    revoke_perm,
    set_config,
)

pytestmark = pytest.mark.django_db

#: Trac's tests format dates in English (``locale_en``).
LOCALE_EN = "en"


@pytest.fixture(autouse=True)
def environment(settings, tmp_path, default_data):
    """A new environment, as Trac's functional tests create it."""
    settings.MEDIA_ROOT = tmp_path / "files"
    set_config("trac", "permission_policies", permission_policies())
    grant_perm("admin", "TRAC_ADMIN")


@pytest.fixture
def tc():
    """The browser, logged in as ``admin``."""
    browser = make_browser()
    login(browser, "admin")
    return browser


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
    set_config(
        "trac", "permission_policies", "ResourcePolicy, " + permission_policies()
    )
    return rules


def check_authorization(tc, resource_policy, href, perms, h2_text):
    """Check permissions required to access an administration panel
    (``AuthorizationTestCaseSetup.test_authorization``).

    :param href: the relative href of the administration panel
    :param perms: list or tuple of permissions required to access
                  the administration panel
    :param h2_text: the body of the h2 heading on the administration
                    panel"""
    go_to_front(tc)
    logout(tc)
    login(tc, "user")
    if isinstance(perms, str):
        perms = (perms,)

    h2 = (
        r"<h2>[ \t\n]*%s[ \t\n]*"
        r'( <span class="trac-count">\(\d+\)</span>)?[ \t\n]*</h2>'
    )
    realm, _sep, id_ = href.strip("/").partition("/")
    try:
        for perm in perms:
            try:
                tc.go(href)
                tc.find("No administration panels available")
                grant_perm("user", perm)
                tc.go(href)
                tc.find(h2 % h2_text)
            finally:
                revoke_perm("user", perm)
            try:
                tc.go(href)
                tc.find("No administration panels available")
                resource_policy[(realm, id_)] = {"user": perm}
                tc.go(href)
                tc.find(h2 % h2_text)
            finally:
                resource_policy.clear()
    finally:
        go_to_front(tc)
        logout(tc)
        login(tc, "admin")


def check_enum_default(tc, enum, name):
    """``AdminEnumDefaultTestCaseSetup.test_default``."""
    url = f"/admin/ticket/{enum}"
    tc.go(url)
    tc.find(name)
    tc.submit("apply", "enumtable", default=name)
    tc.assert_url(url)
    tc.find(f'radio.*checked="checked" value="{name}"')
    # Test the "Clear default" button
    tc.go(url)
    tc.submit("clear", formname="enumtable")
    tc.assert_url(url, regexp=False)
    tc.notfind(INTERNAL_ERROR)
    tc.find(f'<input type="radio" name="default" value="{name}"/>')
    tc.notfind('type="radio" name="default" checked="checked" value=".+"')


# -- components


def test_admin_component(tc):
    """Admin create component"""
    create_component(tc)


def test_admin_component_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Components
    panel."""
    check_authorization(
        tc,
        resource_policy,
        "/admin/ticket/components",
        "TICKET_ADMIN",
        "Manage Components",
    )


def test_admin_component_duplicates(tc):
    """Admin create duplicate component"""
    name = add_component()
    tc.go("/admin/ticket/components")
    tc.submit(formname="addcomponent", name=name)
    tc.notfind(INTERNAL_ERROR)
    tc.find("Component .* already exists")


def test_admin_component_removal(tc):
    """Admin remove component"""
    name = add_component()
    tc.go("/admin/ticket/components")
    tc.submit("remove", "component_table", sel=name)
    tc.notfind(name)


def test_admin_component_non_removal(tc):
    """Admin remove no selected component"""
    tc.go("/admin/ticket/components")
    tc.submit("remove", formname="component_table")
    tc.find("No component selected")


@needs_ticket_pages
def test_admin_component_default(tc):
    """Admin set default component"""
    name = add_component()
    tc.go("/admin/ticket/components")
    tc.submit("apply", "component_table", default=name)
    tc.find(f'type="radio" name="default" checked="checked" value="{name}"')
    go_to_newticket(tc)
    tc.find(f'<option selected="selected" value="{name}">{name}</option>')
    # Test the "Clear default" button
    set_config("ticket", "allowed_empty_fields", "component")
    tc.go("/admin/ticket/components")
    tc.submit("clear", formname="component_table")
    tc.notfind('type="radio" name="default" checked="checked" value=".+"')
    go_to_ticket(tc, create_ticket())
    tc.find(
        r'<th class="missing" id="h_component">\s*Component:\s*</th>'
        r'\s*<td headers="h_component">\s*</td>'
    )
    remove_config("ticket", "allowed_empty_fields")


def test_admin_component_detail(tc):
    """Admin component detail"""
    name = add_component()
    tc.go("/admin/ticket/components")
    tc.follow(name)
    desc = "Some component description"
    tc.submit("cancel", "edit", description=desc)
    tc.assert_url("/admin/ticket/components", regexp=False)
    tc.follow(name)
    tc.notfind(desc)


def test_admin_component_none_defined(tc):
    """The table should be hidden and help text shown when there are no
    components defined (#11103)."""
    from tracjo.tickets import models

    components = list(models.Component.select())
    go_to_admin(tc)
    tc.follow(r"\bComponents\b")

    try:
        form = tc.form("component_table")
        form.set("sel", [comp.name for comp in components])
        form.submit("remove")
        tc.notfind('<table class="listing" id="complist">')
        tc.find(
            "As long as you don't add any items to the list, this "
            "field[ \t\n]*will remain completely hidden from the "
            "user interface."
        )
    finally:
        for comp in components:
            add_component(comp.name, comp.owner)


# The regressions of the component panel in ``functional/main.py``.


def test_regression_ticket6912a(tc):
    """Test for regression of https://trac.edgewall.org/ticket/6912 a"""
    create_component(tc, name="RegressionTestTicket6912a", owner="")


def test_regression_ticket6912b(tc):
    """Test for regression of https://trac.edgewall.org/ticket/6912 b"""
    create_component(tc, name="RegressionTestTicket6912b", owner="admin")
    tc.follow("RegressionTestTicket6912b")
    tc.submit("save", "edit", owner="")
    tc.find(
        'RegressionTestTicket6912b</a>[ \n]*</td>[ \n]*<td class="owner"></td>', re.S
    )


# -- milestones


def test_admin_milestone(tc):
    """Admin create milestone"""
    name = create_milestone(tc)

    # Make sure it's on the roadmap.
    tc.follow(r"\bRoadmap\b")
    tc.assert_url("/roadmap", regexp=False)
    tc.find(f"Milestone:.*{name}")
    tc.follow(rf"\b{name}\b")
    tc.assert_url(f"/milestone/{name}", regexp=False)
    tc.find("No date set")


def test_admin_milestone_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Milestone
    panel."""
    check_authorization(
        tc,
        resource_policy,
        "/admin/ticket/milestones",
        "TICKET_ADMIN",
        "Manage Milestones",
    )

    # Test for regression of https://trac.edgewall.org/ticket/11618
    name = add_milestone()
    try:
        grant_perm("user", "TICKET_ADMIN")
        go_to_front(tc)
        logout(tc)
        login(tc, "user")
        tc.go(f"/admin/ticket/milestones/{name}")
        tc.notfind("No administration panels available")
        tc.find(' readonly="readonly"')
        tc.notfind(' readonly="True"')
    finally:
        revoke_perm("user", "TICKET_ADMIN")
        go_to_front(tc)
        logout(tc)
        login(tc, "admin")


def test_admin_milestone_space(tc):
    """Admin create milestone with a space"""
    create_milestone(tc, "Milestone 1")


def test_admin_milestone_duplicates(tc):
    """Admin create duplicate milestone"""
    name = add_milestone()
    tc.go("/admin/ticket/milestones")
    tc.submit(formname="addmilestone", name=name)
    tc.notfind(INTERNAL_ERROR)
    tc.find(f'Milestone "{name}" already exists, please choose another name.')
    tc.notfind("%s")


def test_admin_milestone_listing(tc):
    """Admin milestone listing."""
    name1 = add_milestone()
    create_ticket(info={"milestone": name1})
    name2 = add_milestone()

    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    tc.find(rf'<a href="/admin/ticket/milestones/{name1}">{name1}</a>')
    m1_query_link = rf'<a href="/query\?group=status&amp;milestone={name1}">1</a>'
    tc.find(m1_query_link)
    tc.find(rf'<a href="/admin/ticket/milestones/{name2}">{name2}</a>')
    tc.notfind(rf'<a href="/query\?group=status&amp;milestone={name2}">0</a>')

    apply_submit = '<input type="submit" name="apply" value="Apply changes" />'
    clear_submit = (
        '<input type="submit"[ \t\n]+title="Clear default '
        'ticket milestone and default retargeting milestone"'
        '[ \t\n]+name="clear" value="Clear defaults" />'
    )
    tc.find(apply_submit)
    tc.find(clear_submit)
    tc.find(f'<input type="radio" name="ticket_default" value="{name1}"/>')
    tc.find(f'<input type="radio" name="retarget_default" value="{name1}"/>')

    # TICKET_ADMIN is required to change the ticket default and retarget
    # default configuration options. TICKET_VIEW is required for the
    # milestone tickets query link to be present.
    try:
        grant_perm("user", "MILESTONE_ADMIN")
        revoke_perm("anonymous", "TICKET_VIEW")
        go_to_front(tc)
        logout(tc)
        login(tc, "user")
        tc.go(milestone_url)
        tc.notfind(apply_submit)
        tc.notfind(clear_submit)
        tc.find(
            '<input type="radio" name="ticket_default" '
            f'disabled="disabled" value="{name1}"/>'
        )
        tc.find(
            '<input type="radio" name="retarget_default" '
            f'disabled="disabled" value="{name1}"/>'
        )
        tc.notfind(m1_query_link)
    finally:
        revoke_perm("user", "MILESTONE_ADMIN")
        grant_perm("anonymous", "TICKET_VIEW")
        logout(tc)
        login(tc, "admin")


def test_admin_milestone_detail(tc):
    """Admin modify milestone details"""
    name = add_milestone()

    milestone_url = "/admin/ticket/milestones"

    def go_to_milestone_detail():
        tc.go(milestone_url)
        tc.follow(name)
        tc.assert_url(milestone_url + "/" + name, regexp=False)

    # Modify the details of the milestone
    go_to_milestone_detail()
    tc.submit("save", "edit", due=True, description="Some description.")
    tc.assert_url(milestone_url, regexp=False)

    # Milestone is not closed
    go_to_roadmap(tc)
    tc.find(name)

    # Cancel more modifications and modification are not saved
    go_to_milestone_detail()
    tc.submit("cancel", "edit", description="~~Some other description.~~")
    tc.assert_url(milestone_url, regexp=False)
    go_to_roadmap(tc)
    tc.find("Some description.")
    tc.follow(name)
    tc.find("Some description.")

    # Milestone is readonly when user doesn't have MILESTONE_MODIFY
    logout(tc)
    grant_perm("user", "TICKET_ADMIN")
    login(tc, "user")
    go_to_milestone_detail()
    try:
        tc.find(r'<input[^>]+id="name"[^>]+readonly="readonly"')
        tc.find(r'<input[^>]+id="due"[^>]+disabled="disabled"')
        tc.find(r'<input[^>]+id="duedate"[^>]+readonly="readonly"')
        tc.find(r'<input[^>]+id="completed"[^>]+disabled="disabled"')
        tc.find(r'<input[^>]+id="completeddate"[^>]+readonly="readonly"')
        tc.find(r'<textarea[^>]+id="description"[^>]+readonly="readonly"')
        tc.find(r'<input[^>]+name="save"[^>]+disabled="disabled"')
        tc.submit("cancel", "edit")
        tc.assert_url(milestone_url, regexp=False)
    finally:
        logout(tc)
        revoke_perm("user", "TICKET_ADMIN")
        login(tc, "admin")


def test_admin_milestone_due(tc):
    """Admin milestone duedate"""
    duedate = datetime_now(tz=utc)
    duedate_string = format_datetime(duedate, tzinfo=utc, locale=LOCALE_EN)
    create_milestone(tc, due=duedate_string)
    tc.find(duedate_string)


def test_admin_milestone_detail_due(tc):
    """Admin modify milestone duedate on detail page"""
    name = add_milestone()

    # Modify the details of the milestone
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    tc.follow(name)
    tc.assert_url(milestone_url + "/" + name, regexp=False)
    duedate = datetime_now(tz=utc)
    duedate_string = format_datetime(duedate, tzinfo=utc, locale=LOCALE_EN)
    tc.submit("save", "edit", due=True, duedate=duedate_string)
    tc.assert_url(milestone_url, regexp=False)
    tc.find(name + "(<[^>]*>|\\s)*" + re.escape(duedate_string), re.S)


@needs_ticket_pages
def test_admin_milestone_detail_rename(tc):
    """Admin rename milestone"""
    name1 = add_milestone()
    name2 = random_unique_camel()
    tid = create_ticket(info={"milestone": name1})
    milestone_url = "/admin/ticket/milestones"

    tc.go(milestone_url)
    tc.follow(name1)
    tc.assert_url(milestone_url + "/" + name1, regexp=False)
    tc.submit("save", "edit", name=name2)

    tc.find(r"Your changes have been saved\.")
    tc.find(rf"\b{name2}\b")
    tc.notfind(rf"\b{name1}\b")
    # What the ticket page shows, in the models.
    ticket = Ticket.fetch(tid)
    assert ticket["milestone"] == name2
    assert ticket.get_change(cnum=1)["fields"]["comment"]["new"] == "Milestone renamed"
    go_to_ticket(tc, tid)
    tc.find(
        f'<a class="milestone" href="/milestone/{name2}" '
        f'title="No date set">{name2}</a>'
    )
    tc.find(
        '<th class="trac-field-milestone">Milestone:</th>[ \t\n]+'
        f'<td>[ \t\n]+<span class="trac-field-old">{name1}</span>'
        "[ \t\n]+→[ \t\n]+"
        f'<span class="trac-field-new">{name2}</span>[ \t\n]+</td>'
    )
    tc.find("Milestone renamed")


def test_admin_milestone_completed(tc):
    """Admin milestone completed"""
    name = add_milestone()
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    tc.follow(name)
    tc.assert_url(milestone_url + "/" + name, regexp=False)
    tc.submit("save", "edit", completed=True)
    tc.assert_url(milestone_url, regexp=False)
    assert Milestone.fetch(name).is_completed


def test_admin_milestone_completed_future(tc):
    """Admin milestone completed in the future"""
    name = add_milestone()
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    tc.follow(name)
    tc.assert_url(milestone_url + "/" + name, regexp=False)
    cdate = datetime_now(tz=utc) + timedelta(days=2)
    cdate_string = format_date(cdate, tzinfo=localtz, locale=LOCALE_EN)
    tc.submit("save", "edit", completed=True, completeddate=cdate_string)
    tc.find("Completion date may not be in the future")
    # And make sure it wasn't marked as completed.
    go_to_roadmap(tc)
    tc.find(name)


@needs_ticket_pages
def test_admin_milestone_completed_retarget(tc):
    """Admin milestone completed and verify that tickets are retargeted
    to the selected milestone"""
    name = add_milestone()
    tid1 = create_ticket(info={"milestone": name})
    close_ticket(tid1, "fixed")

    # Check that hint is shown when there are no open tickets to retarget
    milestone_url = "/admin/ticket/milestones/" + name
    tc.go(milestone_url)
    tc.find("There are no open tickets associated with this milestone.")

    retarget_to = add_milestone()

    # Check that open tickets retargeted, closed not retargeted
    tid2 = create_ticket(info={"milestone": name})
    tc.go(milestone_url)
    completed = format_datetime(
        datetime_now(tz=utc) - timedelta(hours=1), tzinfo=localtz, locale=LOCALE_EN
    )
    tc.submit(
        "save", "edit", completed=True, completeddate=completed, target=retarget_to
    )

    tc.assert_url("/admin/ticket/milestones")
    tc.find(
        f'The open tickets associated with milestone "{name}" '
        f'have been retargeted to milestone "{retarget_to}".'
    )
    tc.find("Completed")
    # What the ticket pages show, in the models.
    assert Ticket.fetch(tid1)["milestone"] == name
    assert Ticket.fetch(tid2)["milestone"] == retarget_to

    # Closed ticket will not be retargeted.
    go_to_ticket(tc, tid1)
    tc.find(
        f'<a class="closed milestone" href="/milestone/{name}" '
        f'title="Completed .+ ago (.+)">{name}</a>'
    )
    tc.notfind(f"changed from <em>{name}</em> to <em>{retarget_to}</em>")
    tc.notfind("Ticket retargeted after milestone closed")
    # Open ticket will be retargeted.
    go_to_ticket(tc, tid2)
    tc.find(
        f'<a class="milestone" href="/milestone/{retarget_to}" '
        f'title="No date set">{retarget_to}</a>'
    )
    tc.find(
        f'<span class="trac-field-old">{name}</span>'
        "[ \n]+→[ \n]+"
        f'<span class="trac-field-new">{retarget_to}</span>'
    )
    tc.find("Ticket retargeted after milestone closed")


@needs_ticket_pages
def test_admin_milestone_remove(tc):
    """Admin remove milestone"""
    name = add_milestone()
    tid = create_ticket(info={"milestone": name})
    milestone_url = "/admin/ticket/milestones"

    tc.go(milestone_url)
    tc.submit("remove", "milestone_table", sel=name)

    tc.assert_url(milestone_url, regexp=False)
    tc.notfind(name)
    # What the ticket page shows, in the models.
    ticket = Ticket.fetch(tid)
    assert ticket["milestone"] == ""
    assert ticket.get_change(cnum=1)["fields"]["comment"]["new"] == "Milestone deleted"
    go_to_ticket(tc, tid)
    tc.find('<th class="missing" id="h_milestone">[ \t\n]*Milestone:[ \t\n]*</th>')
    tc.find(
        '<th class="trac-field-milestone">Milestone:</th>[ \t\n]+'
        "<td>[ \t\n]+"
        f'<span class="trac-field-deleted">{name}</span>'
        "[ \t\n]+</td>"
    )
    tc.find("Milestone deleted")


def test_admin_milestone_remove_multi(tc):
    """Admin remove multiple milestones"""
    name = []
    count = 3
    for _i in range(count):
        name.append(add_milestone())
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    for i in range(count):
        tc.find(name[i])
    form = tc.form("milestone_table")
    form.set("sel", name)
    form.submit("remove")
    tc.assert_url(milestone_url, regexp=False)
    for i in range(count):
        tc.notfind(name[i])


def test_admin_milestone_non_removal(tc):
    """Admin remove no selected milestone"""
    tc.go("/admin/ticket/milestones")
    tc.submit("remove", formname="milestone_table")
    tc.find("No milestone selected")


@needs_ticket_pages
def test_admin_milestone_defaults(tc):
    """Admin set default ticket milestone, default retarget milestone
    and clear defaults."""

    def clear_defaults():
        # Test the "Clear default" button
        tc.go(milestone_url)
        tc.submit("clear", formname="milestone_table")
        tc.notfind('type="radio" name="ticket_default" checked="checked" value=".+"')
        tc.notfind('type="radio" name="retarget_default" checked="checked value=".+""')
        go_to_ticket(tc, tid)
        tc.find(
            '<th class="missing" id="h_milestone">[ \t\n]+'
            "Milestone:[ \t\n]+</th>[ \t\n]+"
            '(?!<td headers="h_milestone">)'
        )
        go_to_milestone(tc, mid2)
        tc.submit(formname="deletemilestone")
        tc.notfind(f'<option selected="selected" value="{mid1}">{mid1}</option>')

    milestone_url = "/admin/ticket/milestones"
    tid = create_ticket()
    mid1 = add_milestone()
    mid2 = add_milestone()
    create_ticket(info={"milestone": mid2})

    # Set default ticket milestone
    tc.go(milestone_url)
    tc.submit("apply", "milestone_table", ticket_default=mid1)
    tc.find(f'type="radio" name="ticket_default" checked="checked" value="{mid1}"')
    tc.notfind('type="radio" name="retarget_default" checked="checked" value=".+"')
    # verify it is the default on the newticket page.
    go_to_newticket(tc)
    tc.find(f'<option selected="selected" value="{mid1}">{mid1}</option>')
    clear_defaults()

    # Set default retarget to milestone
    tc.go(milestone_url)
    tc.submit("apply", "milestone_table", retarget_default=mid1)
    tc.find(f'type="radio" name="retarget_default" checked="checked" value="{mid1}"')
    tc.notfind('type="radio" name="ticket_default" checked="checked" value=".+"')
    # verify it is the default on the confirm delete page.
    go_to_milestone(tc, mid2)
    tc.submit(formname="deletemilestone")
    tc.find(f'<option selected="selected" value="{mid1}">{mid1}</option>')
    clear_defaults()

    # Set both
    tc.go(milestone_url)
    tc.submit("apply", "milestone_table", ticket_default=mid1, retarget_default=mid1)
    tc.find(f'type="radio" name="ticket_default" checked="checked" value="{mid1}"')
    tc.find(f'type="radio" name="retarget_default" checked="checked" value="{mid1}"')
    # verify it is the default on the newticket page.
    go_to_newticket(tc)
    tc.find(f'<option selected="selected" value="{mid1}">{mid1}</option>')
    # verify it is the default on the confirm delete page.
    go_to_milestone(tc, mid2)
    tc.submit(formname="deletemilestone")
    tc.find(f'<option selected="selected" value="{mid1}">{mid1}</option>')
    clear_defaults()

    # Set neither
    tc.go(milestone_url)
    tc.submit("apply", formname="milestone_table")
    tc.notfind('type="radio" name="retarget_default" checked="checked" value=".+"')
    tc.notfind('type="radio" name="ticket_default" checked="checked" value=".+"')
    # verify no default on the newticket page.
    go_to_newticket(tc)
    tc.find(
        '<th class="missing" id="h_milestone">[ \t\n]+'
        "Milestone:[ \t\n]+</th>[ \t\n]+"
        '(?!<td headers="h_milestone">)'
    )
    # verify none selected on the confirm delete page.
    go_to_milestone(tc, mid2)
    tc.submit(formname="deletemilestone")
    tc.notfind(f'<option selected="selected" value="{mid1}">{mid1}</option>')


# -- priorities


def test_admin_priority(tc):
    """Admin create priority"""
    create_priority(tc)


def test_admin_priority_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Priority
    panel."""
    check_authorization(
        tc,
        resource_policy,
        "/admin/ticket/priority",
        "TICKET_ADMIN",
        "Manage Priorities",
    )


def test_admin_priority_modify(tc):
    """Admin modify priority"""
    name = add_priority()
    tc.go("/admin/ticket/priority")
    tc.find(name)
    tc.follow(name)
    tc.submit("save", "edit", name=name * 2)
    priority_url = "/admin/ticket/priority"
    tc.assert_url(priority_url, regexp=False)
    tc.find(name * 2)


def test_admin_priority_remove(tc):
    """Admin remove priority"""
    name = add_priority()
    tc.go("/admin/ticket/priority")
    tc.find(name)
    tc.submit("remove", "enumtable", sel=name)
    priority_url = "/admin/ticket/priority"
    tc.assert_url(priority_url, regexp=False)
    tc.notfind(name)


def test_admin_priority_remove_multi(tc):
    """Admin remove multiple priorities"""
    name = []
    count = 3
    for _i in range(count):
        name.append(add_priority())
    tc.go("/admin/ticket/priority")
    for i in range(count):
        tc.find(name[i])
    form = tc.form("enumtable")
    form.set("sel", name)
    form.submit("remove")
    priority_url = "/admin/ticket/priority"
    tc.assert_url(priority_url, regexp=False)
    for i in range(count):
        tc.notfind(name[i])


def test_admin_priority_non_removal(tc):
    """Admin remove no selected priority"""
    add_priority()
    tc.go("/admin/ticket/priority")
    tc.submit("remove", formname="enumtable")
    tc.find("No priority selected")


def test_admin_priority_default(tc):
    """Admin default priority"""
    name = add_priority()
    check_enum_default(tc, "priority", name)


def test_admin_priority_detail(tc):
    """Admin modify priority details"""
    name1 = add_priority()
    tc.go("/admin/ticket/priority")

    # Modify the details of the priority
    tc.follow(name1)
    priority_url = "/admin/ticket/priority"
    tc.assert_url(priority_url + "/" + name1, regexp=False)
    name2 = random_unique_camel()
    tc.submit("save", "edit", name=name2)
    tc.assert_url(priority_url, regexp=False)

    # Cancel more modifications
    tc.go(priority_url)
    tc.follow(name2)
    name3 = random_unique_camel()
    tc.submit("cancel", "edit", name=name3)
    tc.assert_url(priority_url, regexp=False)

    # Verify that only the correct modifications show up
    tc.notfind(name1)
    tc.find(name2)
    tc.notfind(name3)


def test_admin_priority_renumber(tc):
    """Admin renumber priorities"""
    tc.go("/admin/ticket/priority")
    values_re = re.compile(r'<select name="value_([0-9]+)">', re.M)
    max_priority = max(int(x) for x in values_re.findall(tc.html))

    name = "RenumberPriority"
    add_priority(name + "1")
    add_priority(name + "2")
    tc.go("/admin/ticket/priority")
    tc.find(name + "1")
    tc.find(name + "2")
    form = tc.form("enumtable")
    form.set(f"value_{max_priority + 1}", str(max_priority + 2))
    form.set(f"value_{max_priority + 2}", str(max_priority + 1))
    form.submit("apply")
    priority_url = "/admin/ticket/priority"
    tc.assert_url(priority_url, regexp=False)
    # Verify that their order has changed.
    tc.find(name + "2.*" + name + "1", re.S)
    assert [p.name for p in Priority.select()][-2:] == [name + "2", name + "1"]


def test_admin_priority_renumber_dup(tc):
    """Admin badly renumber priorities"""
    # Make the first priority the 2nd priority, and leave the 2nd priority
    # as the 2nd priority.
    priority_url = "/admin/ticket/priority"
    tc.go(priority_url)
    tc.submit("apply", "enumtable", value_1="2")
    tc.assert_url(priority_url, regexp=False)
    tc.find("Order numbers must be unique")


# -- resolutions


def test_admin_resolution(tc):
    """Admin create resolution"""
    create_resolution(tc)


def test_admin_resolution_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Resolutions
    panel."""
    check_authorization(
        tc,
        resource_policy,
        "/admin/ticket/resolution",
        "TICKET_ADMIN",
        "Manage Resolutions",
    )


def test_admin_resolution_duplicates(tc):
    """Admin create duplicate resolution"""
    name = add_resolution()
    tc.go("/admin/ticket/resolution")
    tc.submit(formname="addenum", name=name)
    tc.find(re.escape(f"Resolution value &quot;{name}&quot; already exists"))


def test_admin_resolution_default(tc):
    """Admin default resolution"""
    name = add_resolution()
    check_enum_default(tc, "resolution", name)


# -- severities


def test_admin_severity(tc):
    """Admin create severity"""
    create_severity(tc)


def test_admin_severity_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Severities
    panel."""
    check_authorization(
        tc,
        resource_policy,
        "/admin/ticket/severity",
        "TICKET_ADMIN",
        "Manage Severities",
    )


def test_admin_severity_duplicates(tc):
    """Admin create duplicate severity"""
    name = add_severity()
    tc.go("/admin/ticket/severity")
    tc.submit(formname="addenum", name=name)
    tc.find(re.escape(f"Severity value &quot;{name}&quot; already exists"))


def test_admin_severity_default(tc):
    """Admin default severity"""
    name = add_severity()
    check_enum_default(tc, "severity", name)


# -- ticket types


def test_admin_type(tc):
    """Admin create type"""
    create_type(tc)


def test_admin_type_authorization(tc, resource_policy):
    """Check permissions required to access the Ticket Types
    panel."""
    check_authorization(
        tc, resource_policy, "/admin/ticket/type", "TICKET_ADMIN", "Manage Ticket Types"
    )


def test_admin_type_duplicates(tc):
    """Admin create duplicate type"""
    name = add_ticket_type()
    tc.go("/admin/ticket/type")
    tc.submit(formname="addenum", name=name)
    tc.find(re.escape(f"Type value &quot;{name}&quot; already exists"))


def test_admin_type_default(tc):
    """Admin default type"""
    name = add_ticket_type()
    check_enum_default(tc, "type", name)


# -- versions


def test_admin_version(tc):
    """Admin create version"""
    create_version(tc)
    create_version(tc, releasetime="")


def test_admin_version_authorization(tc, resource_policy):
    """Check permissions required to access the Versions panel."""
    check_authorization(
        tc, resource_policy, "/admin/ticket/versions", "TICKET_ADMIN", "Manage Versions"
    )


def test_admin_version_duplicates(tc):
    """Admin create duplicate version"""
    name = add_version()
    tc.go("/admin/ticket/versions")
    tc.submit(formname="addversion", name=name)
    tc.notfind(INTERNAL_ERROR)
    tc.find(re.escape(f"Version &quot;{name}&quot; already exists."))


def test_admin_version_detail(tc):
    """Admin version details"""
    name = add_version()
    tc.go("/admin/ticket/versions")
    tc.follow(name)

    desc = "Some version description."
    tc.submit("save", "edit", description=desc)
    tc.assert_url("/admin/ticket/versions", regexp=False)
    tc.follow(name)
    tc.find(desc)


def test_admin_version_detail_time(tc):
    """Admin version detail set time"""
    name = add_version()
    tc.go("/admin/ticket/versions")
    tc.follow(name)

    # Clear value (Trac's scenario then closes the datepicker).
    tc.submit("save", "edit", time="")
    version_admin = "/admin/ticket/versions"
    tc.assert_url(version_admin, regexp=False)
    tc.find(name + f'(<[^>]*>|\\s)*<[^>]* name="default" value="{name}"', re.S)

    # Empty time value is not automatically populated.
    tc.follow(name)
    tc.find('<input type="text" id="releaseddate"[^>]*value=""')
    tc.submit("save", formname="edit")
    tc.assert_url(version_admin, regexp=False)
    tc.find(name + f'(<[^>]*>|\\s)*<[^>]* name="default" value="{name}"', re.S)


def test_admin_version_detail_cancel(tc):
    """Admin version details"""
    name = add_version()
    tc.go("/admin/ticket/versions")
    tc.follow(name)

    desc = "Some other version description."
    tc.submit("cancel", "edit", description=desc)
    tc.assert_url("/admin/ticket/versions", regexp=False)
    tc.follow(name)
    tc.notfind(desc)


def test_admin_version_remove(tc):
    """Admin remove version"""
    name = add_version()
    tc.go("/admin/ticket/versions")

    tc.find(name)
    tc.submit("remove", "version_table", sel=name)
    tc.assert_url("/admin/ticket/versions", regexp=False)
    tc.notfind(name)


def test_admin_version_remove_multi(tc):
    """Admin remove multiple versions"""
    name = []
    count = 3
    for _i in range(count):
        name.append(add_version())
    tc.go("/admin/ticket/versions")
    for i in range(count):
        tc.find(name[i])
    form = tc.form("version_table")
    form.set("sel", name)
    form.submit("remove")
    tc.assert_url("/admin/ticket/versions", regexp=False)
    for i in range(count):
        tc.notfind(name[i])


def test_admin_version_non_removal(tc):
    """Admin remove no selected version"""
    tc.go("/admin/ticket/versions")
    tc.submit("remove", formname="version_table")
    tc.find("No version selected")


@needs_ticket_pages
def test_admin_version_default(tc):
    """Admin set default version"""
    name = create_version(tc)
    tc.submit("apply", "version_table", default=name)
    tc.find(f'type="radio" name="default" checked="checked" value="{name}"')
    # verify it is the default on the newticket page.
    go_to_newticket(tc)
    tc.find(f'<option selected="selected" value="{name}">{name}</option>')
    # Test the "Clear default" button
    tc.go("/admin/ticket/versions")
    tc.submit("clear", formname="version_table")
    tc.notfind('type="radio" name="default" checked="checked" value=".+"')
    go_to_ticket(tc, create_ticket())
    tc.find(
        '<th class="missing" id="h_version">[ \t\n]+'
        "Version:[ \t\n]+</th>[ \t\n]+"
        '(?!<td headers="h_version">)'
    )


@needs_ticket_pages_and_query_module
def test_ticket_default_values(tc):
    """Test for regression of https://trac.edgewall.org/ticket/10772"""

    def find_prop(field, value=None):
        if value and field == "type":
            tc.find(
                r'<span class="trac-type">\s*'
                r'<a href="/query\?status=!closed&amp;'
                rf'type={value}">\s*{value}\s*</a>\s*</span>'
            )
        elif value and field == "milestone":
            tc.find(
                r'<td headers="h_milestone">\s*'
                rf'<a class="milestone" href="/milestone/{value}" '
                rf'title=".+">\s*{value}\s*</a>\s*</td>'
            )
        elif value:
            if field in ("component", "priority"):
                tc.find(
                    rf'<td headers="h_{field}">\s*'
                    rf'<a href="/query\?{field}={value}&amp;'
                    rf'status=!closed">\s*{value}\s*</a>\s*</td>'
                )
            elif field == "version":
                tc.find(
                    rf'<td headers="h_{field}">\s*'
                    r'<a href="/query\?status=!closed&amp;'
                    rf'{field}={value}">\s*{value}\s*</a>\s*</td>'
                )
            else:
                raise AssertionError(f"Invalid field: {field!r}")
        else:
            tc.find(rf'<td headers="h_{field}">\s*</td>')

    set_config(
        "ticket", "allowed_empty_fields", "component, milestone, priority, version"
    )

    try:
        go_to_admin(tc, "Components")
        tc.submit("clear", formname="component_table")
        go_to_admin(tc, "Milestones")
        tc.submit("clear", formname="milestone_table")
        go_to_admin(tc, "Versions")
        tc.submit("clear", formname="version_table")
        go_to_admin(tc, "Priorities")
        tc.submit("apply", "enumtable", default="major")

        go_to_ticket(tc, create_ticket("ticket summary"))

        find_prop("component")
        find_prop("milestone")
        # The values of the fields are links to queries.
        require_query_module()
        find_prop("priority", "major")
        find_prop("version")

        set_config("ticket", "allowed_empty_fields", "")
        go_to_admin(tc, "Components")
        tc.submit("apply", "component_table", default="component2")
        go_to_admin(tc, "Milestones")
        tc.submit("apply", "milestone_table", ticket_default="milestone2")
        go_to_admin(tc, "Priorities")
        tc.submit("apply", "enumtable", default="minor")
        go_to_admin(tc, "Versions")
        tc.submit("apply", "version_table", default="2.0")
        go_to_admin(tc, "Ticket Types")
        tc.submit("apply", "enumtable", default="task")

        go_to_ticket(tc, create_ticket("ticket summary"))

        find_prop("component", "component2")
        find_prop("milestone", "milestone2")
        find_prop("priority", "minor")
        find_prop("version", "2.0")
        find_prop("type", "task")
    finally:
        remove_config("ticket", "allowed_empty_fields")
