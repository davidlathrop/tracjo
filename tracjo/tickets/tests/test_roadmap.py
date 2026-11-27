"""The roadmap and the milestones (``trac/ticket/tests/roadmap.py``).

The tests after ``test_resource_link_ticket_context_milestone_no_view_perm``
have no counterpart in Trac's.
"""

import io
import re
from datetime import timedelta

import pytest
from django.http import HttpResponseRedirect
from django.urls import resolve

from tracjo.attachments.models import Attachment
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.core.resource import (
    Resource,
    ResourceNotFound,
    get_resource_description,
    render_resource_link,
    resource_exists,
)
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.models import Milestone, Ticket
from tracjo.tickets.roadmap import (
    DefaultTicketGroupStatsProvider,
    MilestoneModule,
    RoadmapModule,
    TicketGroupStats,
    get_num_tickets_for_milestone,
    get_tickets_for_all_milestones,
    get_tickets_for_milestone,
    group_milestones,
    grouped_stats_data,
    milestone_stats_data,
)
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest

from .helpers import db_query

pytestmark = pytest.mark.django_db


def notices(req):
    return [str(notice) for notice in req.chrome["notices"]]


def process_request(req):
    """Serve `req` with the view of its URL, as Trac's tests call
    ``match_request`` and ``process_request`` of the handler."""
    match = resolve(req.path_info)
    return match.func(req, *match.args, **match.kwargs)


# -- TicketGroupStatsTestCase


@pytest.fixture
def stats():
    return TicketGroupStats("title", "units")


def test_init(stats):
    assert stats.title == "title", "title incorrect"
    assert stats.unit == "units", "unit incorrect"
    assert stats.count == 0, "count not zero"
    assert len(stats.intervals) == 0, "intervals not empty"


def test_add_iterval(stats):
    stats.add_interval("intTitle", 3, {"k1": "v1"}, "css", 0)
    stats.refresh_calcs()
    assert stats.count == 3, "count not incremented"
    interval = stats.intervals[0]
    assert interval["title"] == "intTitle", "title incorrect"
    assert interval["count"] == 3, "count incorrect"
    assert interval["qry_args"] == {"k1": "v1"}, "query args incorrect"
    assert interval["css_class"] == "css", "css class incorrect"
    assert interval["percent"] == 100, "percent incorrect"
    stats.add_interval("intTitle", 3, {"k1": "v1"}, "css", 0)
    stats.refresh_calcs()
    assert interval["percent"] == 50, "percent not being updated"


def test_add_interval_no_prog(stats):
    stats.add_interval("intTitle", 3, {"k1": "v1"}, "css", 0)
    stats.add_interval("intTitle", 5, {"k1": "v1"}, "css", 0)
    stats.refresh_calcs()
    assert stats.done_count == 0, "count added for no prog"
    assert stats.done_percent == 0, "percent incremented"


def test_add_interval_prog(stats):
    stats.add_interval("intTitle", 3, {"k1": "v1"}, "css", 0)
    stats.add_interval("intTitle", 1, {"k1": "v1"}, "css", 1)
    stats.refresh_calcs()
    assert stats.count == 4, "count not incremented"
    assert stats.done_count == 1, "count not added to prog"
    assert stats.done_percent == 25, "done percent not incr"


def test_add_interval_fudging(stats):
    stats.add_interval("intTitle", 3, {"k1": "v1"}, "css", 0)
    stats.add_interval("intTitle", 5, {"k1": "v1"}, "css", 1)
    stats.refresh_calcs()
    assert stats.count == 8, "count not incremented"
    assert stats.done_count == 5, "count not added to prog"
    assert stats.done_percent == 62, "done percnt not fudged downward"
    assert stats.intervals[1]["percent"] == 62, "interval percent not fudged downward"
    assert stats.intervals[0]["percent"] == 38, "interval percent not fudged upward"


# -- DefaultTicketGroupStatsProviderTestCase


@pytest.fixture
def provider_stats(default_data):
    for name in ("Test", "Test2"):
        milestone = Milestone()
        milestone.name = name
        milestone.insert()

    tkt1 = insert_ticket(summary="Foo", milestone="Test", owner="foman", status="new")
    tkt2 = insert_ticket(
        summary="Bar", milestone="Test", status="closed", owner="barman"
    )
    tkt3 = insert_ticket(
        summary="Sum", milestone="Test", owner="suman", status="reopened"
    )
    return DefaultTicketGroupStatsProvider().get_ticket_group_stats(
        [tkt1.id, tkt2.id, tkt3.id]
    )


def test_stats(provider_stats):
    assert provider_stats.title == "ticket status", "title incorrect"
    assert provider_stats.unit == "tickets", "unit incorrect"
    assert len(provider_stats.intervals) == 2, "more than 2 intervals"


def test_closed_interval(provider_stats):
    closed = provider_stats.intervals[0]
    assert closed["title"] == "closed", "closed title incorrect"
    assert closed["css_class"] == "closed", "closed class incorrect"
    assert closed["overall_completion"], (
        "closed should contribute to overall completion"
    )
    assert closed["qry_args"] == {"status": ["closed"], "group": ["resolution"]}, (
        "qry_args incorrect"
    )
    assert closed["count"] == 1, "closed count incorrect"
    assert closed["percent"] == 33, "closed percent incorrect"


def test_open_interval(provider_stats):
    open = provider_stats.intervals[1]
    assert open["title"] == "active", "open title incorrect"
    assert open["css_class"] == "open", "open class incorrect"
    assert not open["overall_completion"], (
        "open shouldn't contribute to overall completion"
    )
    assert sorted(open["qry_args"]["status"]) == [
        "accepted",
        "assigned",
        "new",
        "reopened",
    ]
    assert sorted(open["qry_args"]) == ["status"]
    assert open["count"] == 2, "open count incorrect"
    assert open["percent"] == 67, "open percent incorrect"


# -- MilestoneModuleTestCase

TERMS = ["MilestoneAlpha", "MilestoneBeta", "MilestoneGamma"]
LOREM_IPSUM = """\
Lorem ipsum dolor sit amet, consectetur adipisicing elit, sed do eiusmod \
tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim \
veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea \
commodo consequat. Duis aute irure dolor in reprehenderit in voluptate \
velit esse cillum dolore eu fugiat nulla pariatur. Excepteur sint occaecat \
cupidatat non proident, sunt in culpa qui officia deserunt mollit anim id \
est laborum."""


@pytest.fixture
def mmodule(default_data):
    for term in [*TERMS, " ".join(TERMS)]:
        m = Milestone()
        m.name = term
        m.due = datetime_now(utc)
        m.description = LOREM_IPSUM
        m.insert()
    return MilestoneModule()


def test_invalid_post_request_raises_exception(mmodule):
    req = MockRequest(method="POST", args={"id": "milestone1"})

    with pytest.raises(HTTPBadRequest):
        MilestoneModule().process_request(req)


def test_milestone_redirects_to_roadmap(mmodule):
    """The path /milestone redirects to /roadmap."""

    def test_milestone_redirect(authname="anonymous"):
        req = MockRequest(path_info="/milestone", authname=authname)
        response = process_request(req)
        assert isinstance(response, HttpResponseRedirect)
        assert response.url == "/roadmap"
        assert response.status_code == 302
        return req

    # Redirects for user with MILESTONE_VIEW
    req = test_milestone_redirect()
    assert "MILESTONE_VIEW" in req.perm

    # Redirects for user without MILESTONE_VIEW
    perm_sys = PermissionSystem()
    perm_sys.revoke_permission("anonymous", "MILESTONE_VIEW")
    req = test_milestone_redirect("user1")
    assert "MILESTONE_VIEW" not in req.perm


def test_get_search_filters(mmodule):
    req = MockRequest()
    filters = list(mmodule.get_search_filters(req))
    assert len(filters) == 1
    assert len(filters[0]) == 2
    assert filters[0][0] == "milestone"
    assert filters[0][1] == "Milestones"


def test_get_search_results_milestone_not_in_filters(mmodule):
    req = MockRequest()
    results = mmodule.get_search_results(req, TERMS, [])
    assert list(results) == []


def test_get_search_results_matches_all_terms(mmodule):
    req = MockRequest()
    milestone = Milestone.fetch(" ".join(TERMS))
    results = list(mmodule.get_search_results(req, TERMS, ["milestone"]))
    assert len(results) == 1
    assert len(results[0]) == 5
    assert results[0][0] == "/milestone/" + milestone.name.replace(" ", "%20")
    assert results[0][1] == "Milestone " + milestone.name
    assert results[0][2] == milestone.due
    assert results[0][3] == ""
    shorten_desc = """\
Lorem ipsum dolor sit amet, consectetur adipisicing elit, sed do eiusmod \
tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, \
quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo \
consequat. Duis a ..."""
    assert results[0][4] == shorten_desc


def test_default_group_by_default(mmodule):
    """Default `default_group_by` is `component`."""
    req = MockRequest(args={"id": "milestone1"})

    data = mmodule.process_request(req).context_data

    assert "grouped_by" in data
    assert data["grouped_by"] == "component"


def test_default_group_by(mmodule):
    """Option `default_group_by` is set in configuration."""
    config.set("milestone", "default_group_by", "priority")
    req = MockRequest(args={"id": "milestone1"})

    data = mmodule.process_request(req).context_data

    assert "grouped_by" in data
    assert data["grouped_by"] == "priority"


def test_get_search_results_matches_ignorecase(mmodule):
    req = MockRequest()

    def search(terms):
        return list(mmodule.get_search_results(req, terms, ["milestone"]))

    results = search(TERMS)
    assert search([t.lower() for t in TERMS]) == results
    assert search([t.upper() for t in TERMS]) == results


# -- MilestoneModulePermissionsTestCase


def grant_perm(username, *actions):
    permsys = PermissionSystem()
    for action in actions:
        permsys.grant_permission(username, action)


def test_milestone_notfound_with_milestone_create():
    grant_perm("anonymous", "MILESTONE_VIEW")
    grant_perm("anonymous", "MILESTONE_CREATE")

    req = MockRequest(path_info="/milestone/milestone5")
    res = process_request(req)

    assert res.template_name == "milestone_edit.html"
    assert res.context_data["milestone"].name == "milestone5"
    assert notices(req)[0] == (
        "Milestone milestone5 does not exist. You can create it here."
    )


def test_milestone_notfound_without_milestone_create():
    grant_perm("anonymous", "MILESTONE_VIEW")

    req = MockRequest(authname="anonymous", path_info="/milestone/milestone5")

    with pytest.raises(ResourceNotFound):
        process_request(req)


# -- RoadmapTestCase


@pytest.fixture
def roadmap_tickets():
    config.set("ticket-custom", "project", "text")
    values = [
        ("Summary", "new", "milestone1", "joe"),
        ("Summary", "new", "milestone2", "joe"),
        ("Summary", "new", "", "joe"),
        ("Summary", "new", None, "john"),
        ("Summary", "new", "milestone1", "john"),
        ("Summary", "new", "milestone2", "blah"),
        ("Summary", "new", "", "blah"),
        ("Summary", "new", None, "blah"),
        ("Summary", "new", "milestone1", "blah"),
        ("Summary", "new", "milestone2", "blah"),
    ]
    custom_values = [
        (1, "foo"),
        (2, "foo"),
        (3, "foo"),
        (4, "foo"),
        (5, "foo"),
        (6, "bar"),
        (7, "bar"),
        (8, "baz"),
        (9, "baz"),
        (10, "baz"),
    ]
    for value in values:
        db_query(
            "INSERT INTO ticket (summary,status,milestone,owner) VALUES (%s,%s,%s,%s)",
            value,
        )
    for value in custom_values:
        db_query(
            "INSERT INTO ticket_custom (ticket,name,value) VALUES (%s,'project',%s)",
            value,
        )


def insert_milestone(name, due=None):
    milestone = Milestone()
    milestone.name = name
    milestone.due = due
    milestone.insert()
    return milestone


def test_get_tickets_for_all_milestones(roadmap_tickets):
    tickets = get_tickets_for_all_milestones(field="owner")
    milestone1 = [
        {"id": 9, "status": "new", "owner": "blah"},
        {"id": 1, "status": "new", "owner": "joe"},
        {"id": 5, "status": "new", "owner": "john"},
    ]
    milestone2 = [
        {"id": 6, "status": "new", "owner": "blah"},
        {"id": 10, "status": "new", "owner": "blah"},
        {"id": 2, "status": "new", "owner": "joe"},
    ]
    assert tickets["milestone1"] == milestone1
    assert get_tickets_for_milestone(milestone="milestone1", field="owner") == (
        milestone1
    )
    assert tickets["milestone2"] == milestone2
    assert get_tickets_for_milestone(milestone="milestone2", field="owner") == (
        milestone2
    )
    assert sorted(tickets) == ["milestone1", "milestone2"]


def test_get_tickets_for_all_milestones_custom_field(roadmap_tickets):
    tickets = get_tickets_for_all_milestones(field="project")
    milestone1 = [
        {"id": 9, "status": "new", "project": "baz"},
        {"id": 1, "status": "new", "project": "foo"},
        {"id": 5, "status": "new", "project": "foo"},
    ]
    milestone2 = [
        {"id": 6, "status": "new", "project": "bar"},
        {"id": 10, "status": "new", "project": "baz"},
        {"id": 2, "status": "new", "project": "foo"},
    ]
    assert tickets["milestone1"] == milestone1
    assert get_tickets_for_milestone(milestone="milestone1", field="project") == (
        milestone1
    )
    assert tickets["milestone2"] == milestone2
    assert get_tickets_for_milestone(milestone="milestone2", field="project") == (
        milestone2
    )
    assert sorted(tickets) == ["milestone1", "milestone2"]


def test_export_ical_from_roadmap(roadmap_tickets):
    """Trac's request is for ``http://example.org/trac.cgi``; Django's
    test requests are for ``testserver``."""
    insert_milestone("milestone1", datetime_now(utc))
    insert_milestone("milestone2")
    rm = RoadmapModule()
    req = MockRequest(
        path_info="/trac.cgi/roadmap", args={"format": "ics"}, script_name="/trac.cgi"
    )
    req.perm = MockPerm()  # what Trac's MockRequest has without a user

    assert resolve("/roadmap").func.handler is RoadmapModule
    response = rm.process_request(req)

    assert response.status_code == 200
    assert response["Content-Type"] == "text/calendar;charset=utf-8"
    assert int(response["Content-Length"]) == len(response.content)
    assert re.fullmatch(
        b"""\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Edgewall Software//NONSGML Trac [.\\w]+//EN
METHOD:PUBLISH
X-WR-CALNAME:My Project - Roadmap
X-WR-CALDESC:My example project
X-WR-TIMEZONE:UTC
BEGIN:VEVENT
UID:</trac.cgi/milestone/milestone1@testserver/trac.cgi>
DTSTAMP:\\w+
DTSTART;VALUE=DATE:\\w+
SUMMARY:Milestone milestone1
URL:http://testserver/trac.cgi/milestone/milestone1
END:VEVENT
END:VCALENDAR
""".replace(b"\n", b"\r\n"),
        response.content,
    )


# -- ResourceTestCase


def test_resource_link_ticket_context_milestone_exists():
    """Resource link in ticket context for viewable milestone."""
    milestone = Milestone()
    milestone.name = "milestone1"
    milestone.insert()
    req = MockRequest(path_info="/ticket/1")
    req.perm = MockPerm()
    resource = Resource("milestone", "milestone1")
    context = web_context(req)
    link = render_resource_link(context, resource, format="compact")
    assert str(link) == (
        '<a class="milestone" href="/milestone/'
        'milestone1" title="No date set">milestone1</a>'
    )


def test_resource_link_ticket_context_milestone_missing():
    """Resource link in ticket context for non-existent milestone."""
    req = MockRequest(path_info="/ticket/1", authname="user1")
    resource = Resource("milestone", "milestone1")
    context = web_context(req)
    link = render_resource_link(context, resource, format="compact")
    assert str(link) == '<a class="milestone missing">milestone1</a>'


def test_resource_link_ticket_context_milestone_no_view_perm():
    """Resource link in ticket context with no milestone view permission."""
    milestone = Milestone()
    milestone.name = "milestone1"
    milestone.insert()
    req = MockRequest(path_info="/ticket/1", authname="user1")
    resource = Resource("milestone", "milestone1")
    context = web_context(req)
    link = render_resource_link(context, resource, format="compact")
    assert str(link) == '<a class="milestone">milestone1</a>'


# -- the doctest of ``MilestoneModule.resource_exists``


def test_resource_exists_doctest():
    import doctest

    finder = doctest.DocTestFinder()
    runner = doctest.DocTestRunner()
    globs = {"Milestone": Milestone, "MilestoneModule": MilestoneModule}
    globs["Resource"] = Resource
    for test in finder.find(MilestoneModule.resource_exists, globs=globs):
        runner.run(test)
    assert runner.summarize(verbose=False) == (0, 5)


# -- beyond Trac's tests


def test_resource_manager(default_data):
    """`MilestoneModule` manages the ``milestone`` realm."""
    assert resource_exists(Resource("milestone", "milestone1")) is True
    assert resource_exists(Resource("milestone", "nope")) is False
    resource = Resource("milestone", "milestone1")
    assert get_resource_description(resource) == "Milestone milestone1"
    assert get_resource_description(resource, "compact") == "milestone1"


@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "files"
    return settings.MEDIA_ROOT


def test_rename_milestone_with_attachments(default_data, media_root):
    """With the milestones managed by `MilestoneModule`, a milestone can
    have attachments, which follow it when it is renamed."""
    attachment = Attachment.fetch("milestone", "milestone1")
    attachment.insert("foo.txt", io.BytesIO(b"content"), 7)
    old_path = attachment.path

    milestone = Milestone.fetch("milestone1")
    milestone.name = "Release 1"
    milestone.update(author="joe")

    assert not Milestone.objects.filter(name="milestone1").exists()
    assert list(Attachment.select("milestone", "milestone1")) == []
    (renamed,) = Attachment.select("milestone", "Release 1")
    assert renamed.filename == "foo.txt"
    with renamed.open() as fd:
        assert fd.read() == b"content"
    assert not (media_root / old_path).exists()


def test_attachment_to_a_milestone_needs_the_milestone(default_data, media_root):
    attachment = Attachment.fetch("milestone", "nope")
    with pytest.raises(ResourceNotFound, match="Milestone nope doesn't exist"):
        attachment.insert("foo.txt", io.BytesIO(b"content"), 7)


def test_rename_milestone_with_attachments_in_the_web_ui(default_data, media_root):
    grant_perm("joe", "MILESTONE_ADMIN")
    insert_ticket(milestone="milestone1", summary="Ticket 1")
    attachment = Attachment.fetch("milestone", "milestone1")
    attachment.insert("foo.txt", io.BytesIO(b"content"), 7)

    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/milestone1",
        args={"action": "edit", "name": "Release 1", "description": ""},
    )
    response = process_request(req)

    assert response.url == "/milestone/Release%201"
    assert notices(req) == ["Your changes have been saved."]
    (renamed,) = Attachment.select("milestone", "Release 1")
    assert renamed.filename == "foo.txt"
    ticket = Ticket.fetch(1)
    assert ticket["milestone"] == "Release 1"
    assert ticket.get_change(cnum=1)["fields"]["comment"]["new"] == "Milestone renamed"
    assert ticket.get_change(cnum=1)["author"] == "joe"


def test_delete_milestone_with_attachments(default_data, media_root):
    grant_perm("joe", "MILESTONE_ADMIN")
    attachment = Attachment.fetch("milestone", "milestone1")
    attachment.insert("foo.txt", io.BytesIO(b"content"), 7)

    req = MockRequest(authname="joe", path_info="/milestone/milestone1")
    req.args["action"] = "delete"
    response = process_request(req)
    assert response.template_name == "milestone_delete.html"
    assert [a.filename for a in response.context_data["attachments"]] == ["foo.txt"]

    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/milestone1",
        args={"action": "delete"},
    )
    response = process_request(req)
    assert response.url == "/roadmap"
    assert notices(req) == ['The milestone "milestone1" has been deleted.']
    assert list(Attachment.select("milestone", "milestone1")) == []


def test_delete_milestone_retargets_tickets(default_data):
    grant_perm("joe", "MILESTONE_ADMIN")
    ticket = insert_ticket(milestone="milestone1")

    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/milestone1",
        args={"action": "delete", "target": "milestone2"},
    )
    process_request(req)

    assert notices(req) == [
        'The milestone "milestone1" has been deleted.',
        'The tickets associated with milestone "milestone1" have been '
        'retargeted to milestone "milestone2".',
    ]
    ticket = Ticket.fetch(ticket.id)
    assert ticket["milestone"] == "milestone2"
    change = ticket.get_change(cnum=1)
    assert change["fields"]["comment"]["new"] == (
        "Ticket retargeted after milestone deleted"
    )


def test_complete_milestone_retargets_open_tickets(default_data):
    grant_perm("joe", "MILESTONE_ADMIN")
    open_ticket = insert_ticket(milestone="milestone1")
    closed_ticket = insert_ticket(milestone="milestone1", status="closed")
    completed = datetime_now(utc) - timedelta(hours=1)

    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/milestone1",
        args={
            "action": "edit",
            "name": "milestone1",
            "completed": "on",
            "completeddate": completed.isoformat(),
            "retarget": "on",
            "target": "milestone2",
            "comment": "Ticket retargeted after milestone closed",
        },
    )
    response = process_request(req)

    assert response.url == "/milestone/milestone1"
    assert Milestone.fetch("milestone1").is_completed
    assert Ticket.fetch(open_ticket.id)["milestone"] == "milestone2"
    assert Ticket.fetch(closed_ticket.id)["milestone"] == "milestone1"
    assert (
        Ticket.fetch(open_ticket.id).get_change(cnum=1)["fields"]["comment"]["new"]
        == "Ticket retargeted after milestone closed"
    )


def test_save_milestone_warns(default_data):
    grant_perm("joe", "MILESTONE_ADMIN")
    future = datetime_now(utc) + timedelta(days=2)
    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/milestone1",
        args={
            "action": "edit",
            "name": "milestone2",
            "completed": "on",
            "completeddate": future.isoformat(),
        },
    )
    response = process_request(req)

    assert response.template_name == "milestone_edit.html"
    assert [str(w) for w in req.chrome["warnings"]] == [
        "Completion date may not be in the future",
        'Milestone "milestone2" already exists, please choose another name.',
    ]
    assert not Milestone.fetch("milestone1").is_completed


def test_new_milestone(default_data):
    grant_perm("joe", "MILESTONE_CREATE")
    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone",
        args={"action": "edit", "name": "Release 2", "due": "on", "duedate": ""},
    )
    response = process_request(req)

    assert response.url == "/milestone/Release%202"
    assert notices(req) == ['The milestone "Release 2" has been added.']
    assert Milestone.fetch("Release 2").due is None


def test_cancel_edit(default_data):
    grant_perm("joe", "MILESTONE_ADMIN")
    for path, expected in (("/milestone/milestone1", "/milestone/milestone1"),):
        req = MockRequest(
            authname="joe", method="POST", path_info=path, args={"cancel": "Cancel"}
        )
        assert process_request(req).url == expected
    req = MockRequest(
        authname="joe",
        method="POST",
        path_info="/milestone/nope",
        args={"cancel": "Cancel"},
    )
    assert process_request(req).url == "/roadmap"


def test_roadmap_page(default_data, client):
    insert_ticket(milestone="milestone1", status="closed")
    insert_ticket(milestone="milestone1")
    milestone = Milestone.fetch("milestone2")
    milestone.completed = datetime_now(utc)
    milestone.update()

    html = client.get("/roadmap").content.decode()
    assert '<a href="/milestone/milestone1">' in html
    assert "milestone2" not in html  # completed
    assert '<td class="closed" style="width: 50%">' in html
    assert '<p class="percent">50%</p>' in html
    assert "Total number of tickets: 2" in html
    assert 'href="/roadmap?format=ics"' in html

    html = client.get("/roadmap?show=completed").content.decode()
    assert '<a href="/milestone/milestone2">' in html
    # the date links to the timeline, as Trac's timeline module has it
    assert re.search(r'Completed <a class="timeline" href="/timeline\?from=', html)
    assert 'id="showcompleted" name="show"\n' in html
    assert 'value="completed" checked="checked"/>' in html

    html = client.get("/roadmap?show=noduedate").content.decode()
    assert '<a href="/milestone/milestone1">' not in html


def test_roadmap_requires_roadmap_view(client):
    response = client.get("/roadmap")
    assert response.status_code == 403
    assert "<h1>Error: Forbidden</h1>" in response.content.decode()


def test_roadmap_navigation_item(default_data, client):
    html = client.get("/wiki").content.decode()
    assert '<a href="/roadmap">Roadmap</a>' in html


def test_milestone_page_grouped_by(default_data, client):
    insert_ticket(milestone="milestone1", component="component1", owner="joe")
    insert_ticket(
        milestone="milestone1", component="component2", owner="jim", status="closed"
    )

    html = client.get("/milestone/milestone1").content.decode()
    assert "<h1>Milestone milestone1</h1>" in html
    assert '<option selected="selected" value="component">Component</option>' in html
    assert (
        '<a href="/query?component=component1&amp;group=status&amp;'
        'milestone=milestone1">component1</a>'
    ) in html
    assert '<p class="percent">0 / 1</p>' in html
    assert '<p class="percent">1 / 1</p>' in html
    assert '<link rel="next" href="/milestone/milestone2"' in html

    html = client.get("/milestone/milestone1?by=owner").content.decode()
    assert '<option selected="selected" value="owner">Owner</option>' in html
    assert '<span class="trac-author">jim</span>' in html
    assert '<link rel="next" href="/milestone/milestone2?by=owner"' in html


def test_milestone_stats_data_without_query_module(default_data):
    """The links of the progress bars lead to the query module, and there
    are none when it is disabled."""
    req = MockRequest()
    stat = TicketGroupStats("ticket status", "tickets")
    stat.add_interval("closed", 1, {"status": ["closed"]}, "closed", True)
    data = milestone_stats_data(req, stat, "milestone1")
    assert data["stats"] is stat
    assert data["stats_href"] == "/query?group=status&milestone=milestone1"
    assert data["interval_hrefs"] == [
        "/query?group=status&milestone=milestone1&status=closed"
    ]

    registry.disable_component("tracjo.tickets.query.QueryModule")
    data = milestone_stats_data(req, stat, "milestone1")
    assert data["stats_href"] is None
    assert data["interval_hrefs"] == [None]


def test_grouped_stats_data(default_data):
    insert_ticket(milestone="milestone1", component="component1")
    insert_ticket(milestone="milestone1", component="component1", status="closed")
    insert_ticket(milestone="milestone1", component="component2")
    tickets = get_tickets_for_milestone("milestone1", "component")
    data = grouped_stats_data(
        DefaultTicketGroupStatsProvider(),
        tickets,
        "component",
        lambda gstat, name: {"stats": gstat},
    )
    assert [(d["name"], d["stats"].count, d["percent_of_max_total"]) for d in data] == [
        ("component1", 2, 100.0),
        ("component2", 1, 50.0),
    ]


def test_group_milestones(default_data):
    milestone = Milestone.fetch("milestone2")
    milestone.due = datetime_now(utc)
    milestone.update()
    milestone = Milestone.fetch("milestone3")
    milestone.completed = datetime_now(utc)
    milestone.update()
    groups = group_milestones(Milestone.select(), True)
    assert [(label, [m.name for m in ms]) for label, ms in groups] == [
        ("Open (by due date)", ["milestone2"]),
        ("Open (no due date)", ["milestone1", "milestone4"]),
        ("Closed", ["milestone3"]),
    ]
    assert len(group_milestones(Milestone.select(), False)) == 2


def test_num_tickets_for_milestone(default_data):
    insert_ticket(milestone="milestone1")
    insert_ticket(milestone="milestone1", status="closed")
    assert get_num_tickets_for_milestone("milestone1") == 2
    assert get_num_tickets_for_milestone(Milestone.fetch("milestone1")) == 2
    assert get_num_tickets_for_milestone("milestone1", exclude_closed=True) == 1
    assert get_num_tickets_for_milestone(None) == 0


def test_timeline_events(default_data):
    milestone = Milestone.fetch("milestone1")
    milestone.completed = datetime_now(utc) - timedelta(hours=1)
    milestone.description = "Done."
    milestone.update()
    req = MockRequest()
    module = MilestoneModule()
    assert list(module.get_timeline_filters(req)) == [
        ("milestone", "Milestones completed")
    ]
    start = datetime_now(utc) - timedelta(days=1)
    stop = datetime_now(utc)
    events = list(module.get_timeline_events(req, start, stop, ["milestone"]))
    assert len(events) == 1
    kind, date, author, _data = events[0]
    assert (kind, date, author) == ("milestone", milestone.completed, "")
    context = web_context(req)
    assert module.render_timeline_event(context, "url", events[0]) == (
        "/milestone/milestone1"
    )
    assert str(module.render_timeline_event(context, "title", events[0])) == (
        "Milestone <em>milestone1</em> completed"
    )
    assert "Done." in str(
        module.render_timeline_event(context, "description", events[0])
    )


def test_milestone_groups_configuration(default_data):
    config.set("milestone-groups", "closed", "closed")
    config.set("milestone-groups", "closed.order", "0")
    config.set("milestone-groups", "closed.overall_completion", "true")
    config.set("milestone-groups", "new", "new")
    config.set("milestone-groups", "new.order", "1")
    config.set("milestone-groups", "new.css_class", "new")
    config.set("milestone-groups", "new.label", "new")
    config.set("milestone-groups", "active", "*")
    config.set("milestone-groups", "active.order", "2")
    config.set("milestone-groups", "active.css_class", "open")
    config.set("milestone-groups", "active.label", "in progress")
    ids = [
        insert_ticket(status="new").id,
        insert_ticket(status="closed").id,
        insert_ticket(status="accepted").id,
        insert_ticket(status="accepted").id,
    ]
    stat = DefaultTicketGroupStatsProvider().get_ticket_group_stats(ids)
    assert [(i["title"], i["count"], i["css_class"]) for i in stat.intervals] == [
        ("closed", 1, "closed"),
        ("new", 1, "new"),
        ("in progress", 2, "open"),
    ]
    assert stat.done_percent == 25


def test_two_catch_all_groups(default_data):
    config.set("milestone-groups", "one", "*")
    config.set("milestone-groups", "two", "*")
    with pytest.raises(Exception, match='both are declared to be "catch-all"'):
        DefaultTicketGroupStatsProvider().get_ticket_group_stats([])


def test_export_ical_todos(default_data):
    """The tickets of the user are to-dos of the calendar."""
    milestone = Milestone.fetch("milestone1")
    milestone.due = datetime_now(utc) + timedelta(days=3)
    milestone.description = "The first; and, the best"
    milestone.update()
    insert_ticket(
        milestone="milestone1",
        owner="joe",
        summary="Fix it",
        description="Line 1\nLine 2",
        priority="critical",
    )
    closed = insert_ticket(milestone="milestone1", owner="joe", summary="Done")
    closed["status"] = "closed"
    closed["resolution"] = "fixed"
    closed.save_changes("joe")
    insert_ticket(milestone="milestone1", owner="jim", summary="Not mine")
    req = MockRequest(args={"format": "ics", "user": "joe"})

    content = RoadmapModule().process_request(req).content.decode()

    assert "DESCRIPTION:The first\\; and\\, the best\r\n" in content
    assert content.count("BEGIN:VTODO") == 2
    assert "SUMMARY:Ticket #1: Fix it\r\n" in content
    assert "DESCRIPTION:Line 1\\nLine 2\r\n" in content
    assert "PRIORITY:3\r\n" in content
    assert "STATUS:NEEDS-ACTION\r\n" in content
    assert "STATUS:COMPLETED\r\nCOMPLETED:" in content
    assert "RELATED-TO:</milestone/milestone1@testserver>\r\n" in content
    assert "Not mine" not in content
    assert all(len(line) <= 75 for line in content.split("\r\n"))


def test_roadmap_as_default_handler(default_data, client):
    config.set("trac", "default_handler", "RoadmapModule")
    config.save()
    html = client.get("/").content.decode()
    assert "<h1>Roadmap</h1>" in html


def test_milestone_description_on_the_roadmap(default_data, client):
    milestone = Milestone.fetch("milestone1")
    milestone.description = "The '''first''' one, see milestone:milestone2."
    milestone.update()
    html = client.get("/roadmap").content.decode()
    assert "The <strong>first</strong> one, see " in html
    assert '<a class="milestone" href="/milestone/milestone2"' in html


def test_search_milestones(default_data, client):
    milestone = Milestone.fetch("milestone2")
    milestone.description = "Searchable words"
    milestone.update()
    html = client.get("/search?q=searchable&milestone=on").content.decode()
    assert 'href="/milestone/milestone2"' in html
    assert "Milestone milestone2" in html
