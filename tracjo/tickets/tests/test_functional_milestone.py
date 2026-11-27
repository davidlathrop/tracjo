"""The scenarios of the roadmap and the milestones in
``trac/ticket/tests/functional/main.py``, played with Django's test client
(see `roadmap_helpers`).

The environment and the deviations from Trac's scenarios are those of
`test_functional_admin`. Also, `logout` leaves the browser where it is,
where Trac's tester submits the logout form, which comes back to the page.

The scenarios of ``functional/main.py`` that are about the milestone field
of the ticket pages (``RegressionTestTicket10984`` and ``11996``) are with
the scenarios of the ticket pages; ``RegressionTestTicket6912a`` and
``6912b``, about the component panel, are in `test_functional_admin`.
"""

import re
from datetime import timedelta

import pytest

from tracjo.attachments.models import Attachment
from tracjo.tickets.models import Milestone, Ticket
from tracjo.utils.datefmt import datetime_now, format_datetime, localtz, utc

from .roadmap_helpers import (
    attach_file_to_milestone,
    close_ticket,
    create_milestone,
    create_ticket,
    go_to_milestone,
    go_to_roadmap,
    go_to_ticket,
    grant_perm,
    login,
    logout,
    make_browser,
    needs_query_module,
    needs_ticket_pages,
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


def find_field_deleted(tc, name, find=True):
    markup = f'<td>[ \n]+<span class="trac-field-deleted">{name}</span>[ \n]+</td>'
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


def find_field_change(tc, old_name, new_name, find=True):
    markup = (
        f'<span class="trac-field-old">{old_name}</span>'
        "[ \n]+→[ \n]+"
        f'<span class="trac-field-new">{new_name}</span>'
    )
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


@needs_ticket_pages
def test_milestone(tc):
    """Create a milestone."""
    go_to_roadmap(tc)
    tc.submit(formname="add")
    tc.assert_url("/milestone?action=new", regexp=False)
    name = random_unique_camel()
    due = format_datetime(
        datetime_now(tz=utc) + timedelta(hours=1), tzinfo=localtz, locale=LOCALE_EN
    )
    form = tc.form("edit")
    form.set("name", name)
    form.set("due", True)
    form.set("duedate", due)
    tc.notfind("Retarget associated open tickets to milestone:")
    form.submit("add")
    tc.assert_url(f"/milestone/{name}", regexp=False)
    tc.find(rf"<h1>Milestone {name}</h1>")
    tc.find(due)
    go_to_ticket(tc, create_ticket(info={"milestone": name}))
    tc.find(
        f'<a class="milestone" href="/milestone/{name}" '
        f'title="Due in .+ (.+)">{name}</a>'
    )


def test_milestone_add_attachment(tc):
    """Add attachment to a milestone. Test that the attachment
    button reads 'Attach file' when no files have been attached, and
    'Attach another file' when there are existing attachments.
    Feature added in https://trac.edgewall.org/ticket/10281."""
    name = create_milestone(tc)
    go_to_milestone(tc, name)
    tc.find("Attach file")
    filename = attach_file_to_milestone(tc, name)

    go_to_milestone(tc, name)
    tc.find("Attach another file")
    tc.find(r'Attachments[ \n]+<span class="trac-count">\(1\)</span>')
    tc.find(re.escape(filename))
    tc.find(
        r'Download all attachments as:\s+<a rel="nofollow" '
        rf'href="/zip-attachment/milestone/{name}/">.zip</a>'
    )


@needs_ticket_pages
def test_milestone_close(tc):
    """Close a milestone and verify that tickets are retargeted
    to the selected milestone"""
    name = create_milestone(tc)
    tid1 = create_ticket(info={"milestone": name})
    close_ticket(tid1, "fixed")

    # Check that hint is shown when there are no open tickets to retarget
    go_to_milestone(tc, name)
    tc.submit(formname="editmilestone")
    tc.find("There are no open tickets associated with this milestone.")

    retarget_to = create_milestone(tc)

    # Check that open tickets retargeted, closed not retargeted
    tid2 = create_ticket(info={"milestone": name})
    go_to_milestone(tc, name)
    completed = format_datetime(
        datetime_now(tz=utc) - timedelta(hours=1), tzinfo=localtz, locale=LOCALE_EN
    )
    tc.submit(formname="editmilestone")
    tc.submit(
        "save", "edit", completed=True, completeddate=completed, target=retarget_to
    )

    tc.assert_url(f"/milestone/{name}", regexp=False)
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
    find_field_change(tc, name, retarget_to)
    tc.find("Ticket retargeted after milestone closed")


@needs_ticket_pages
def test_milestone_delete(tc):
    """Delete a milestone and verify that tickets are retargeted
    to the selected milestone."""

    def submit_delete(name, retarget_to=None, tid=None, **values):
        # `values`: what Trac's scenario fills in before (``tc.formvalue``)
        tc.submit("delete", "delete-confirm", **values)
        tc.assert_url("/roadmap", regexp=False)
        tc.find(f'The milestone "{name}" has been deleted.')
        tc.notfind(f"Milestone:.*{name}")
        retarget_notice = (
            f'The tickets associated with milestone "{name}" '
            f'have been retargeted to milestone "{retarget_to}".'
        )
        if retarget_to is not None:
            tc.find(f"Milestone:.*{retarget_to}")
        if tid is not None:
            tc.find(retarget_notice)
            # What the ticket page shows, in the models.
            assert Ticket.fetch(tid)["milestone"] == (retarget_to or "")
            go_to_ticket(tc, tid)
            tc.find(
                'by <span class="trac-author-user">admin</span>,'
                r"[ \n]+<a .*>\d+ seconds? ago</a>"
            )
            if retarget_to is not None:
                tc.find(
                    f'<a class="milestone" href="/milestone/{retarget_to}" '
                    f'title="No date set">{retarget_to}</a>'
                )
                find_field_change(tc, name, retarget_to)
            else:
                tc.find(
                    '<th class="missing" id="h_milestone">[ \n]*Milestone:[ \n]*</th>'
                )
                find_field_deleted(tc, name)
            tc.find("Ticket retargeted after milestone deleted")
        else:
            tc.notfind(retarget_notice)

    # No tickets associated with milestone to be retargeted
    name = create_milestone(tc)
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.find("There are no tickets associated with this milestone.")
    submit_delete(name)

    # Don't select a milestone to retarget to
    name = create_milestone(tc)
    tid = create_ticket(info={"milestone": name})
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    submit_delete(name, tid=tid)

    # Select a milestone to retarget to
    name = create_milestone(tc)
    retarget_to = create_milestone(tc)
    tid = create_ticket(info={"milestone": name})
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    submit_delete(name, retarget_to, tid, target=retarget_to)

    # Just navigate to the page and select cancel
    name = create_milestone(tc)
    tid = create_ticket(info={"milestone": name})
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.submit("cancel", "delete-confirm")

    tc.assert_url(f"/milestone/{name}", regexp=False)
    tc.notfind(f'The milestone "{name}" has been deleted.')
    tc.notfind(
        f'The tickets associated with milestone "{name}" '
        "have been retargeted to milestone"
    )
    go_to_ticket(tc, tid)
    tc.find(
        f'<a class="milestone" href="/milestone/{name}" title="No date set">{name}</a>'
    )
    find_field_deleted(tc, name, False)
    tc.notfind("Ticket retargeted after milestone deleted<br>")

    # No attachments associated with milestone
    name = create_milestone(tc)
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.notfind("The following attachments will also be deleted:")
    tc.submit("delete", "delete-confirm")
    tc.find(f'The milestone "{name}" has been deleted.')
    tc.assert_url("/roadmap", regexp=False)

    # Attachments associated with milestone
    name = create_milestone(tc)
    filename = attach_file_to_milestone(tc, name)
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.find("The following attachments will also be deleted:")
    tc.find(filename)
    tc.submit("delete", "delete-confirm")
    tc.find(f'The milestone "{name}" has been deleted.')
    tc.assert_url("/roadmap", regexp=False)
    assert list(Attachment.select("milestone", name)) == []


@needs_ticket_pages
def test_milestone_rename(tc):
    """Rename a milestone and verify that the rename is shown in the
    change history for the associated tickets."""
    name = create_milestone(tc)
    new_name = random_unique_camel()
    tid = create_ticket(info={"milestone": name})

    go_to_milestone(tc, name)
    tc.submit(formname="editmilestone")
    tc.submit("save", "edit", name=new_name)

    tc.assert_url(f"/milestone/{new_name}", regexp=False)
    tc.find("Your changes have been saved.")
    tc.find(rf"<h1>Milestone {new_name}</h1>")
    # What the ticket page shows, in the models.
    ticket = Ticket.fetch(tid)
    assert ticket["milestone"] == new_name
    change = ticket.get_change(cnum=1)
    assert (change["author"], change["fields"]["comment"]["new"]) == (
        "admin",
        "Milestone renamed",
    )
    go_to_ticket(tc, tid)
    tc.find(
        'by <span class="trac-author-user">admin</span>,'
        r"[ \n]+<a .*>\d+ seconds? ago</a>"
    )
    tc.find(
        f'<a class="milestone" href="/milestone/{new_name}" '
        f'title="No date set">{new_name}</a>'
    )
    find_field_change(tc, name, new_name)
    tc.find("Milestone renamed")


@needs_query_module
def test_milestone_grouped_progress(tc):
    """Verify that grouped progress bar is displayed with proper
    owner/reporter and link obfuscation.
    """
    name = create_milestone(tc)
    create_ticket(info={"milestone": name, "owner": "user1@example.com"})
    go_to_milestone(tc, name)

    # Owner should not be obfuscated.
    tc.submit(formname="stats", by="owner")  # the select submits its form
    # The names of the groups and the progress bars link to queries.
    require_query_module()
    tc.find(
        '<th scope="row">[ \t\n]+'
        '<a href="[^"]+">'
        '<span class="trac-author">user1@example.com</span>'
    )
    tc.find(
        '<form id="stats" class="trac-groupprogress" [^>]+>.*'
        '<td class="open" style="width: 100%">[ \t\n]+'
        '<a href="[^"]+" title="1/1 active">',
        re.S,
    )

    # Owner should be obfuscated.
    logout(tc)
    go_to_milestone(tc, name)
    tc.submit(formname="stats", by="owner")
    tc.find('<th scope="row">[ \t\n]+<span class="trac-author">user1@…</span>')
    tc.find(
        '<form id="stats" class="trac-groupprogress" [^>]+>.*'
        '<td class="open" style="width: 100%">[ \t\n]+'
        '<a title="1/1 active">',
        re.S,
    )
    login(tc, "admin")


@needs_query_module
def test_regression_ticket5602(tc):
    """Test for regression of https://trac.edgewall.org/ticket/5602"""
    # Create a set of tickets, and assign them all to a milestone
    milestone = create_milestone(tc)
    ids = [create_ticket(info={"milestone": milestone}) for _x in range(5)]
    # Need a ticket in each state: new, assigned, accepted, closed,
    # reopened. What the actions of the ticket page do, with the models:
    # leave ids[0] as new, make ids[1] be assigned, ids[2] be accepted,
    # ids[3] be closed and ids[4] be reopened.
    for tid, values in zip(
        ids[1:],
        (
            {"status": "assigned", "owner": "admin"},
            {"status": "accepted", "owner": "admin"},
            {"status": "closed", "resolution": "fixed"},
            {"status": "reopened", "resolution": ""},
        ),
        strict=True,
    ):
        ticket = Ticket.fetch(tid)
        for field, value in values.items():
            ticket[field] = value
        ticket.save_changes("admin")
    tc.notfind("Python Traceback")

    # Go to the milestone and follow the links to the closed and active
    # tickets.
    tc.go("/roadmap")
    tc.follow(milestone)

    require_query_module()
    tc.follow("closed:")
    tc.find("Resolution:[ \n]+fixed")

    tc.go(f"/milestone/{milestone}")
    tc.follow("active:")
    tc.find("Status:[ \n]+new")
    tc.find("Status:[ \n]+assigned")
    tc.find("Status:[ \n]+accepted")
    tc.notfind("Status:[ \n]+closed")
    tc.find("Status:[ \n]+reopened")


@needs_ticket_pages
def test_regression_ticket8247(tc):
    """Test for regression of https://trac.edgewall.org/ticket/8247
    Author field of ticket comment corresponding to the milestone removal
    was always 'anonymous'."""
    name = "MilestoneRemove"
    create_milestone(tc, name)
    id = create_ticket(info={"milestone": name})
    ticket_url = f"/ticket/{id}"
    go_to_ticket(tc, id)
    tc.find(name)
    tc.go("/admin/ticket/milestones")
    tc.submit("remove", "milestone_table", sel=name)
    tc.go(ticket_url)
    find_field_deleted(tc, name)
    tc.find(
        'by <span class="trac-author-user">admin</span>,'
        r"[ \n]+<a .*>\d+ seconds? ago</a>"
    )
    tc.notfind("</a> ago by anonymous")


def test_regression_ticket8861(tc):
    """Test for regression of https://trac.edgewall.org/ticket/8816
    When creating a milestone with an already existing name, you get
    a warning. After changing the name you will find that the original
    milestone with that name is renamed instead of a new one being
    created."""
    name = "8861Milestone"
    create_milestone(tc, name)
    tc.go("/milestone?action=new")
    tc.submit("add", "edit", name=name)
    tc.find(f'Milestone "{name}" already exists')
    tc.submit("add", "edit", name=name + "__")
    tc.go("/roadmap")
    tc.find(f"Milestone: +<em>{name}</em>")
    tc.find(f"Milestone: +<em>{name}__</em>")


def test_regression_ticket10010(tc):
    """Test for regression of https://trac.edgewall.org/ticket/10010
    Allow configuring the default retargeting option when closing or
    deleting a milestone."""
    m1 = create_milestone(tc)
    m2 = create_milestone(tc)
    create_ticket(info={"milestone": m1})

    def go_to_and_find_markup(markup, find=True):
        go_to_milestone(tc, m1)
        tc.submit(formname="editmilestone")
        if find:
            tc.find(markup)
        else:
            tc.notfind(markup)
        go_to_milestone(tc, m1)
        tc.submit(formname="deletemilestone")
        if find:
            tc.find(markup)
        else:
            tc.notfind(markup)

    try:
        go_to_and_find_markup('<option selected="selected" ', False)
        set_config("milestone", "default_retarget_to", m2)
        go_to_and_find_markup(f'<option selected="selected" value="{m2}">{m2}</option>')
        set_config("milestone", "default_retarget_to", m1)
        go_to_and_find_markup('<option selected="selected" ', False)
        set_config("milestone", "default_retarget_to", "")
        go_to_and_find_markup('<option selected="selected" ', False)
    finally:
        remove_config("milestone", "default_retarget_to")


def test_regression_ticket11028(tc):
    """Test for regression of https://trac.edgewall.org/ticket/11028"""
    go_to_roadmap(tc)

    logged_out = False
    try:
        # Check that a milestone is found on the roadmap,
        # even for anonymous
        tc.find(
            '<a href="/milestone/milestone1">[ \n]*'
            "Milestone: +<em>milestone1</em>[ \n]*</a>"
        )
        logout(tc)
        logged_out = True
        tc.reload()
        tc.find(
            '<a href="/milestone/milestone1">[ \n]*'
            "Milestone: +<em>milestone1</em>[ \n]*</a>"
        )

        # Check that no milestones are found on the roadmap when
        # MILESTONE_VIEW is revoked
        revoke_perm("anonymous", "MILESTONE_VIEW")
        tc.reload()
        tc.notfind(r"Milestone: +<em>milestone\d+</em>")

        # Check that roadmap can't be viewed without ROADMAP_VIEW

        revoke_perm("anonymous", "ROADMAP_VIEW")
        tc.go("/roadmap")
        tc.find("<h1>Error: Forbidden</h1>")
    finally:
        # Restore state prior to test execution
        if logged_out:
            login(tc, "admin")
        grant_perm("anonymous", "ROADMAP_VIEW", "MILESTONE_VIEW")


# -- beyond Trac's scenarios


def test_milestone_grouped_progress_without_query_module(tc):
    """What `test_milestone_grouped_progress` checks, but the links to the
    query module: the names are obfuscated for who cannot see the e-mail
    addresses."""
    name = create_milestone(tc)
    create_ticket(info={"milestone": name, "owner": "user1@example.com"})
    go_to_milestone(tc, name)
    tc.submit(formname="stats", by="owner")
    tc.find(
        '<th scope="row">[ \t\n]+'
        '<a href="[^"]*">'
        '<span class="trac-author">user1@example.com</span>'
    )
    tc.find(
        '<form id="stats" class="trac-groupprogress" [^>]+>.*'
        '<td class="open" style="width: 100%">[ \t\n]+'
        '<a (href="[^"]+" )?title="1/1 active">',
        re.S,
    )

    logout(tc)
    go_to_milestone(tc, name)
    tc.submit(formname="stats", by="owner")
    tc.find('<th scope="row">[ \t\n]+<span class="trac-author">user1@…</span>')
    tc.find(
        '<form id="stats" class="trac-groupprogress" [^>]+>.*'
        '<td class="open" style="width: 100%">[ \t\n]+'
        '<a title="1/1 active">',
        re.S,
    )


def test_milestone_delete_without_tickets(tc):
    """The parts of `test_milestone_delete` that don't need the ticket
    pages."""
    name = create_milestone(tc)
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.find("There are no tickets associated with this milestone.")
    tc.submit("delete", "delete-confirm")
    tc.assert_url("/roadmap", regexp=False)
    tc.find(f'The milestone "{name}" has been deleted.')

    name = create_milestone(tc)
    filename = attach_file_to_milestone(tc, name)
    go_to_milestone(tc, name)
    tc.submit(formname="deletemilestone")
    tc.find("The following attachments will also be deleted:")
    tc.find(filename)
    tc.submit("delete", "delete-confirm")
    tc.find(f'The milestone "{name}" has been deleted.')
    tc.assert_url("/roadmap", regexp=False)
    assert list(Attachment.select("milestone", name)) == []


def test_rename_milestone_with_attachment(tc):
    """A milestone keeps its attachments when it is renamed."""
    name = create_milestone(tc)
    filename = attach_file_to_milestone(tc, name, data="Some content")
    new_name = random_unique_camel()

    go_to_milestone(tc, name)
    tc.submit(formname="editmilestone")
    tc.submit("save", "edit", name=new_name)

    tc.assert_url(f"/milestone/{new_name}", regexp=False)
    tc.find(re.escape(filename))
    tc.find(rf'href="/attachment/milestone/{new_name}/{filename}"')
    (attachment,) = Attachment.select("milestone", new_name)
    with attachment.open() as fd:
        assert fd.read() == b"Some content"
    assert list(Attachment.select("milestone", name)) == []


def test_roadmap_ical_link(tc):
    go_to_roadmap(tc)
    tc.find(r'href="/login\?next=%2Froadmap%3Fformat%3Dics%26user%3Dadmin"')
    logout(tc)
    tc.reload()
    tc.find(r'<a rel="nofollow" href="/roadmap\?format=ics"')


def test_milestone_completed_on_the_timeline(tc):
    name = create_milestone(tc)
    milestone = Milestone.fetch(name)
    milestone.completed = datetime_now(utc) - timedelta(minutes=5)
    milestone.update()
    tc.go("/timeline")
    tc.find(rf"Milestone <em>{name}</em> completed")
