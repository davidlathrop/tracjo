import pytest

from tracjo.core.components import registry
from tracjo.core.resource import ResourceNotFound
from tracjo.mcp.tools.tickets import TicketDeleter
from tracjo.notification.testing import Outbox, parse_smtp_message
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.api import ITicketManipulator
from tracjo.tickets.models import Milestone, Ticket
from tracjo.tickets.report import insert_default_reports

from .helpers import ToolError, connect, set_config


def new_ticket(**values):
    ticket = Ticket()
    ticket.populate({"summary": "Broken", "reporter": "bob", "status": "new", **values})
    for name in ("status", "resolution"):
        if name in values or name == "status":
            ticket[name] = values.get(name, "new")
    ticket.insert()
    return ticket


# -- creating


def test_create(joe):
    result = joe.tool(
        "create_ticket",
        summary="It breaks",
        description="When I ''click''.",
        fields={"type": "enhancement", "component": "component1", "keywords": "ui"},
    )
    assert result["url"] == f"http://testserver/ticket/{result['id']}"
    ticket = Ticket.fetch(result["id"])
    assert ticket["reporter"] == "joe"
    assert ticket["status"] == result["status"] == "new"
    assert ticket["summary"] == "It breaks"
    assert ticket["description"] == "When I ''click''."
    assert ticket["type"] == "enhancement"
    assert ticket["owner"] == "somebody"  # the owner of the component
    assert ticket["priority"] == "major"  # the default


def test_create_assigned(joe):
    result = joe.tool("create_ticket", summary="x", owner="bob")
    assert (result["status"], result["owner"]) == ("assigned", "bob")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"fields": {"priority": "nope"}}, '"nope" is not a valid value'),
        ({"fields": {"colour": "red"}}, "There is no field 'colour'"),
        ({"fields": {"status": "closed"}}, "The status is set by workflow actions"),
        ({"fields": {"time": "now"}}, "There is no field 'time'"),
        ({"action": "resolve"}, "The action 'resolve' is not available"),
    ],
)
def test_create_errors(joe, arguments, message):
    with pytest.raises(ToolError, match=message):
        joe.tool("create_ticket", summary="x", **arguments)
    assert not Ticket.objects.exists()


def test_create_without_permission(client, joe):
    PermissionSystem().revoke_permission("authenticated", "TICKET_CREATE")
    assert "create_ticket" not in joe.tool_names()
    error = joe.error("tools/call", name="create_ticket", arguments={"summary": "x"})
    assert error["code"] == -32602


def test_custom_fields(joe):
    set_config("ticket-custom", "approved", "checkbox")
    set_config("ticket-custom", "deadline", "time")
    set_config("ticket-custom", "deadline.format", "date")
    fields = {"approved": True, "deadline": "2026-05-31"}
    number = joe.tool("create_ticket", summary="x", fields=fields)["id"]
    fields = joe.tool("get_ticket", ticket=number)["fields"]
    assert fields["approved"] is True
    assert fields["deadline"] == "2026-05-31T00:00:00Z"
    joe.tool("update_ticket", ticket=number, fields={"approved": False, "deadline": ""})
    assert "deadline" not in joe.tool("get_ticket", ticket=number)["fields"]
    with pytest.raises(ToolError, match="Deadline is invalid"):
        joe.tool("update_ticket", ticket=number, fields={"deadline": "someday"})


def test_plugin_rules_apply(joe):
    from tracjo.core.components import Component

    class NoShouting(Component, ITicketManipulator):
        def validate_ticket(self, req, ticket):
            if ticket["summary"].isupper():
                yield "summary", "Do not shout."

    registry.enable_component(NoShouting)
    with pytest.raises(ToolError, match=r"summary is invalid: Do not shout\."):
        joe.tool("create_ticket", summary="HELP")


def test_notification(joe):
    set_config("notification", "smtp_enabled", "true")
    set_config("notification", "smtp_always_cc", "team@example.org")
    number = joe.tool("create_ticket", summary="x")["id"]
    joe.tool("update_ticket", ticket=number, comment="A comment")
    created, changed = map(parse_smtp_message, Outbox().get_messages())
    assert f"#{number}" in created[0]["Subject"]
    assert "A comment" in changed[1]


# -- changing


def test_workflow(joe):
    number = new_ticket().id
    actions = joe.tool("get_ticket", ticket=number)["actions"]
    actions = {action["action"]: action for action in actions}
    assert list(actions) == ["leave", "resolve", "reassign", "accept"]
    assert actions["resolve"]["resolution"]["default"] == "fixed"
    assert "wontfix" in actions["resolve"]["resolution"]["options"]
    assert actions["reassign"]["owner"] == {"default": "joe"}

    result = joe.tool("update_ticket", ticket=number, action="accept", comment="Mine")
    assert (result["status"], result["owner"]) == ("accepted", "joe")
    result = joe.tool("update_ticket", ticket=number, action="reassign", owner="bob")
    assert (result["status"], result["owner"]) == ("assigned", "bob")
    result = joe.tool(
        "update_ticket", ticket=number, action="resolve", resolution="invalid"
    )
    assert (result["status"], result["resolution"]) == ("closed", "invalid")
    result = joe.tool("update_ticket", ticket=number, action="reopen")
    assert (result["status"], result["resolution"]) == ("reopened", "")
    # What the form selects is sent when the argument is omitted.
    result = joe.tool("update_ticket", ticket=number, action="resolve")
    assert result["resolution"] == "fixed"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"action": "reopen"}, "available actions are: leave, resolve, reassign"),
        ({"action": "accept", "owner": "bob"}, "does not set the owner.*reassign"),
        ({"owner": "bob"}, "'leave' does not set the owner.*reassign"),
        ({"action": "resolve", "resolution": "no"}, "'no' is not a valid resolution"),
        ({}, "already like that"),
        ({"fields": {"priority": "major"}}, "already like that"),
        ({"fields": {"summary": ""}}, "must contain a summary"),
        ({"comment": "x", "revision": "1"}, "has been modified since"),
        ({"comment": "x", "fields": {"reporter": "joe"}}, "ticket reporter"),
    ],
)
def test_update_errors(joe, arguments, message):
    number = new_ticket(priority="major").id
    with pytest.raises(ToolError, match=message):
        joe.tool("update_ticket", ticket=number, **arguments)
    ticket = Ticket.fetch(number)
    assert ticket["status"] == "new"
    assert not ticket.get_changelog()


def test_comments(client, joe):
    number = new_ticket().id
    joe.tool("update_ticket", ticket=number, comment="First")
    bob = connect(client, "bob")
    bob.tool(
        "update_ticket",
        ticket=number,
        comment="Second",
        reply_to=1,
        fields={"keywords": "a"},
    )
    first, second = joe.tool("get_ticket", ticket=number)["changes"]
    assert (first["comment_number"], first["author"]) == (1, "joe")
    assert first["comment"] == "First"
    assert (second["comment_number"], second["reply_to"]) == (2, "1")
    assert second["fields"] == {"keywords": {"old": "", "new": "a"}}

    joe.tool("edit_ticket_comment", ticket=number, comment_number=1, comment="1st")
    assert joe.tool("get_ticket", ticket=number)["changes"][0]["comment"] == "1st"
    with pytest.raises(ToolError, match="TICKET_EDIT_COMMENT"):
        joe.tool("edit_ticket_comment", ticket=number, comment_number=2, comment="x")
    with pytest.raises(ToolError, match="Comment 9 not found"):
        joe.tool("edit_ticket_comment", ticket=number, comment_number=9, comment="x")


def test_revision(joe):
    number = new_ticket().id
    revision = joe.tool("get_ticket", ticket=number)["revision"]
    result = joe.tool("update_ticket", ticket=number, comment="x", revision=revision)
    assert result["revision"] != revision
    with pytest.raises(ToolError, match="modified since"):
        joe.tool("update_ticket", ticket=number, comment="y", revision=revision)


def test_cc(client, joe):
    """Like the page, let users add and remove themselves only."""
    number = new_ticket(cc="bob").id
    joe.tool("update_ticket", ticket=number, fields={"cc": "bob, joe"})
    assert Ticket.fetch(number)["cc"] == "bob, joe"
    for cc in ("joe", "bob, joe, jim", ""):
        with pytest.raises(ToolError, match="TICKET_EDIT_CC"):
            joe.tool("update_ticket", ticket=number, fields={"cc": cc})
    admin = connect(client, "admin", "TICKET_ADMIN")
    admin.tool("update_ticket", ticket=number, fields={"cc": "jim"})
    assert Ticket.fetch(number)["cc"] == "jim"


def test_milestones_that_users_cannot_see(joe):
    PermissionSystem().revoke_permission("anonymous", "MILESTONE_VIEW")
    number = new_ticket().id
    with pytest.raises(ToolError, match="TICKET_CHG_MILESTONE"):
        joe.tool("update_ticket", ticket=number, fields={"milestone": "milestone1"})
    fields = joe.tool("get_project_info")["ticket_fields"]
    assert next(f for f in fields if f["name"] == "milestone")["options"] == []


def test_hidden_addresses(client, joe):
    number = new_ticket(reporter="jim@example.org", cc="ann@example.org, joe").id
    joe_sees = joe.tool("get_ticket", ticket=number)["fields"]
    assert joe_sees["reporter"] == "jim@…"
    assert joe_sees["cc"] == "ann@…, joe"
    rows = joe.tool("query_tickets", query="status=new&col=id|reporter|cc")["tickets"]
    assert (rows[0]["reporter"], rows[0]["cc"]) == ("jim@…", "ann@…, joe")
    # Saving what was read would lose the addresses.
    with pytest.raises(ToolError, match="hidden e-mail addresses"):
        joe.tool("update_ticket", ticket=number, fields={"cc": "ann@…"})
    bob = connect(client, "bob", "EMAIL_VIEW")
    fields = bob.tool("get_ticket", ticket=number)["fields"]
    assert fields["cc"] == "ann@example.org, joe"


def test_ticket_not_viewable(joe):
    number = new_ticket().id
    PermissionSystem().revoke_permission("anonymous", "TICKET_VIEW")
    names = joe.tool_names()
    assert "get_ticket" not in names
    assert "query_tickets" not in names
    with pytest.raises(ToolError, match="TICKET_VIEW"):
        joe.tool("update_ticket", ticket=number, comment="x")
    assert joe.error("resources/read", uri=f"trac://ticket/{number}")
    assert "ticket_fields" not in joe.tool("get_project_info")


# -- finding


def test_query(joe):
    first = new_ticket(priority="minor", keywords="a").id
    second = new_ticket(priority="blocker", owner="joe").id
    new_ticket(status="closed", resolution="fixed")
    result = joe.tool("query_tickets")
    assert [ticket["id"] for ticket in result["tickets"]] == [second, first]
    assert result["total"] == 2
    assert result["tickets"][0]["url"] == f"http://testserver/ticket/{second}"
    assert result["tickets"][0]["time"].endswith("Z")

    def ids(query, **arguments):
        result = joe.tool("query_tickets", query=query, **arguments)
        return [ticket["id"] for ticket in result["tickets"]]

    assert ids("owner=$USER") == [second]
    assert ids("keywords~=a&or&owner=joe&order=id") == [first, second]
    assert ids("order=id", page_size=1, page=2) == [second]
    assert ids("order=id&max=0", page_size=2) == [first, second, second + 1]
    with pytest.raises(ToolError, match="separated by"):
        joe.tool("query_tickets", query="nonsense")
    for size in (1, 50):
        with pytest.raises(ToolError, match="beyond the number of pages"):
            joe.tool("query_tickets", page=9, page_size=size)


def test_query_permissions(joe):
    """Fine-grained policies apply to each ticket."""
    from tracjo.core.components import Component
    from tracjo.perm.api import IPermissionPolicy

    insert_default_reports()
    hidden = new_ticket(summary="Secret").id
    shown = new_ticket().id

    class HidePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource and resource.realm == "ticket" and resource.id:
                return False if int(resource.id) == hidden else None

    registry.enable_component(HidePolicy)
    set_config(
        "trac",
        "permission_policies",
        "HidePolicy, DefaultTicketPolicy, DefaultPermissionPolicy",
    )
    result = joe.tool("query_tickets")
    assert [ticket["id"] for ticket in result["tickets"]] == [shown]
    rows = joe.tool("run_report", report=1)["rows"]
    assert [row["ticket"] for row in rows] == [str(shown)]
    with pytest.raises(ToolError, match="TICKET_VIEW"):
        joe.tool("get_ticket", ticket=hidden)
    results = joe.tool("search", query="Secret")["results"]
    assert results == []


# -- several tickets


def test_batch(client, joe):
    assert "batch_update_tickets" not in joe.tool_names()
    admin = connect(client, "admin", "TICKET_ADMIN")
    numbers = [new_ticket().id, new_ticket(milestone="milestone1").id]
    result = admin.tool(
        "batch_update_tickets",
        tickets=numbers,
        comment="Moved",
        fields={"milestone": "milestone1"},
        action="resolve",
        resolution="wontfix",
    )
    assert result == {"changed": numbers}
    for number in numbers:
        ticket = Ticket.fetch(number)
        assert ticket["milestone"] == "milestone1"
        assert (ticket["status"], ticket["resolution"]) == ("closed", "wontfix")
        assert ticket.get_change(1)["fields"]["comment"]["new"] == "Moved"
    errors = [
        ({"fields": {"milestone": "milestone1"}}, "already like that"),
        ({"fields": {"priority": "x"}}, "not a valid value"),
        ({"fields": {"summary": "x"}}, "cannot be changed for several"),
        ({"action": "accept"}, "'accept' is not available"),
    ]
    for arguments, message in errors:
        with pytest.raises(ToolError, match=message):
            admin.tool("batch_update_tickets", tickets=numbers, **arguments)
    with pytest.raises(ToolError, match="does not exist"):
        admin.tool("batch_update_tickets", tickets=[99], comment="x")


# -- deleting


def test_delete_needs_the_optional_component(admin):
    assert "delete_ticket" not in admin.tool_names()
    registry.enable_component(TicketDeleter)
    assert "delete_ticket" in admin.tool_names()


def test_delete(client, admin, joe):
    registry.enable_component(TicketDeleter)
    number = new_ticket().id
    joe.tool("update_ticket", ticket=number, comment="Spam", fields={"keywords": "a"})
    assert "delete_ticket" not in joe.tool_names()
    admin.tool("delete_ticket_comment", ticket=number, comment_number=1)
    assert Ticket.fetch(number)["keywords"] == ""
    with pytest.raises(ToolError, match="no comment 1"):
        admin.tool("delete_ticket_comment", ticket=number, comment_number=1)
    assert admin.tool("delete_ticket", ticket=number) == {"deleted": number}
    with pytest.raises(ResourceNotFound):
        Ticket.fetch(number)


def test_confirmation(client):
    """An application that can ask the user on behalf of the site has to."""
    registry.enable_component(TicketDeleter)
    number = new_ticket().id
    admin = connect(client, "admin", "TRAC_ADMIN", capabilities={"elicitation": {}})
    call = {"name": "delete_ticket", "arguments": {"ticket": number}}
    result = admin.call("tools/call", **call)
    assert result["resultType"] == "input_required"
    question = result["inputRequests"]["confirm"]
    assert question["method"] == "elicitation/create"
    assert f"#{number}" in question["params"]["message"]
    state = result["requestState"]
    accept = {"confirm": {"action": "accept", "content": {}}}

    # Answers are only taken for the call that asked, from the same user.
    other = new_ticket().id
    for params in (
        {"arguments": {"ticket": other}, "requestState": state},
        {"arguments": {"ticket": number}, "requestState": state + "x"},
        {"arguments": {"ticket": number}, "requestState": 1},
    ):
        params = {"name": "delete_ticket", "inputResponses": accept, **params}
        assert admin.error("tools/call", **params)["code"] == -32602
    root = connect(client, "root", "TRAC_ADMIN", capabilities={"elicitation": {}})
    params = {**call, "inputResponses": accept, "requestState": state}
    assert root.error("tools/call", **params)["code"] == -32602
    # Without the state, the question is asked again.
    result = admin.call("tools/call", **call, inputResponses=accept)
    assert result["resultType"] == "input_required"

    for action in ("decline", "cancel"):
        refuse = {"confirm": {"action": action}}
        params = {**call, "inputResponses": refuse, "requestState": state}
        result = admin.call("tools/call", **params)
        assert result["isError"]
    assert Ticket.objects.count() == 2
    result = admin.call("tools/call", **call, inputResponses=accept, requestState=state)
    assert not result["isError"]
    assert [ticket.id for ticket in Ticket.objects.all()] == [other]


def test_prompts(joe):
    number = new_ticket(milestone="milestone1").id
    prompts = joe.call("prompts/list")["prompts"]
    assert [prompt["name"] for prompt in prompts] == [
        "triage_ticket",
        "milestone_status",
        "release_notes",
        "review_changeset",
    ]
    result = joe.call(
        "prompts/get", name="triage_ticket", arguments={"ticket": f"#{number}"}
    )
    text, resource = (message["content"] for message in result["messages"])
    assert f"ticket #{number}" in text["text"]
    assert resource["resource"]["uri"] == f"trac://ticket/{number}"
    arguments = {"milestone": "milestone1", "audience": "developers"}
    result = joe.call("prompts/get", name="release_notes", arguments=arguments)
    assert "developers" in result["messages"][0]["content"]["text"]
    for params in (
        {"name": "nope"},
        {"name": "triage_ticket"},
        {"name": "triage_ticket", "arguments": {"ticket": "999"}},
        {"name": "triage_ticket", "arguments": {"ticket": 1}},
        {"name": "triage_ticket", "arguments": {"ticket": "1", "x": "y"}},
    ):
        assert joe.error("prompts/get", **params)["code"] == -32602


def test_completion(joe):
    numbers = [new_ticket().id for _ in range(12)]
    ref = {"type": "ref/prompt", "name": "triage_ticket"}

    def complete(ref, name, value):
        argument = {"name": name, "value": value}
        result = joe.call("completion/complete", ref=ref, argument=argument)
        return result["completion"]["values"]

    expected = [str(n) for n in reversed(numbers) if str(n).startswith("1")]
    assert complete(ref, "ticket", "1") == expected
    assert complete(ref, "ticket", "x") == []
    assert complete(ref, "other", "x") == []
    Milestone(name="Other").insert()
    ref = {"type": "ref/resource", "uri": "trac://milestone/{name}"}
    assert complete(ref, "name", "oth") == ["Other"]
    for ref in (
        {"type": "ref/prompt", "name": "nope"},
        {"type": "ref/resource", "uri": "trac://nope"},
        {"type": "nope"},
    ):
        argument = {"name": "x", "value": ""}
        error = joe.error("completion/complete", ref=ref, argument=argument)
        assert error["code"] == -32602
