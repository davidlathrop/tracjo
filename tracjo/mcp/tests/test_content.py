"""The tools and the resources other than those about tickets."""

import base64
from datetime import datetime

import pytest

from tracjo.attachments.models import Attachment
from tracjo.core.components import registry
from tracjo.mcp.resources import attachment_uri, changeset_uri, resource_uri
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.models import Milestone, Report, Ticket
from tracjo.tickets.report import insert_default_reports
from tracjo.utils.datefmt import utc
from tracjo.wiki.models import WikiPage

from .helpers import ToolError, connect, set_config

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(20)).decode()


def save_page(name, text, author="bob", readonly=0):
    page = WikiPage.fetch(name)
    page.text = text
    page.readonly = readonly
    page.save_changes(author, "a comment")
    return page


def read(mcp, uri):
    (content,) = mcp.call("resources/read", uri=uri)["contents"]
    assert content["uri"] == uri
    return content


# -- wiki


def test_write_and_edit_page(joe):
    result = joe.tool("write_wiki_page", name="Dev/Setup", text="one\ntwo\ntwo\n")
    assert result == {
        "name": "Dev/Setup",
        "version": 1,
        "url": "http://testserver/wiki/Dev/Setup",
    }
    joe.tool(
        "edit_wiki_page", name="Dev/Setup", old_text="one", new_text="1", comment="c"
    )
    page = joe.tool("get_wiki_page", name="Dev/Setup")
    assert (page["version"], page["text"]) == (2, "1\ntwo\ntwo\n")
    assert (page["author"], page["comment"]) == ("joe", "c")
    assert joe.tool("get_wiki_page", name="Dev/Setup", version=1)["text"][:3] == "one"
    versions = joe.tool("get_wiki_page_history", name="Dev/Setup")["versions"]
    assert [version["version"] for version in versions] == [2, 1]
    diff = joe.tool("diff_wiki_page", name="Dev/Setup")["diff"]
    assert "-one\n+1\n" in diff
    for arguments, message in (
        ({"old_text": "two"}, "2 times"),
        ({"old_text": "three"}, "not in the page"),
        ({"old_text": "1", "name": "Nope"}, "no page 'Nope'"),
    ):
        with pytest.raises(ToolError, match=message):
            joe.tool(
                "edit_wiki_page",
                **{"name": "Dev/Setup", "new_text": "x", **arguments},
            )


def test_edit_page_saved_by_a_browser(joe):
    save_page("Page", "one\r\ntwo\r\n")
    joe.tool("edit_wiki_page", name="Page", old_text="one\ntwo", new_text="1\n2")
    assert WikiPage.fetch("Page").text == "1\n2\n"


def test_page_conflicts(joe):
    save_page("Page", "one")
    joe.tool("write_wiki_page", name="Page", text="two", version=1)
    with pytest.raises(ToolError, match="now at version 2, not 1"):
        joe.tool("write_wiki_page", name="Page", text="three", version=1)
    with pytest.raises(ToolError, match="now at version 2, not 0"):
        joe.tool("write_wiki_page", name="Page", text="three", version=0)
    with pytest.raises(ToolError, match="not modified"):
        joe.tool("write_wiki_page", name="Page", text="two")
    with pytest.raises(ToolError, match="Invalid Wiki page name"):
        joe.tool("write_wiki_page", name="a/../b", text="x")


def test_readonly_page(client, joe):
    save_page("Locked", "one", readonly=1)
    for tool, arguments in (
        ("write_wiki_page", {"text": "x"}),
        ("write_wiki_page", {"text": "x", "readonly": False}),
        ("edit_wiki_page", {"old_text": "one", "new_text": "x"}),
    ):
        with pytest.raises(ToolError, match="WIKI_MODIFY"):
            joe.tool(tool, name="Locked", **arguments)
    admin = connect(client, "admin", "WIKI_ADMIN")
    admin.tool("edit_wiki_page", name="Locked", old_text="one", new_text="two")
    assert admin.tool("get_wiki_page", name="Locked")["readonly"]
    admin.tool("write_wiki_page", name="Locked", text="two", readonly=False)
    assert not admin.tool("get_wiki_page", name="Locked")["readonly"]


def test_rename_and_delete_page(client, joe):
    save_page("Old", "x")
    assert not joe.tool_names() & {"rename_wiki_page", "delete_wiki_page"}
    admin = connect(client, "admin", "WIKI_ADMIN")
    admin.tool("rename_wiki_page", name="Old", new_name="New")
    assert WikiPage.fetch("New").text == "x"
    assert "New" in WikiPage.fetch("Old").text
    with pytest.raises(ToolError, match="already exists"):
        admin.tool("rename_wiki_page", name="Old", new_name="New")
    admin.tool("rename_wiki_page", name="Old", new_name="Other", leave_redirect=False)
    assert not WikiPage.fetch("Old").exists
    save_page("New", "y")
    admin.tool("delete_wiki_page", name="New", version=2)
    assert WikiPage.fetch("New").text == "x"
    admin.tool("delete_wiki_page", name="New")
    assert not WikiPage.fetch("New").exists


def test_list_pages(joe):
    for name in ("B", "A", "Sub/Page", "TracGuide"):
        save_page(name, "x")

    def names(**arguments):
        result = joe.tool("list_wiki_pages", **arguments)
        assert result["total"] == len(result["pages"])
        return [page["name"] for page in result["pages"]]

    assert names() == ["A", "B", "Sub/Page"]
    assert names(prefix="Sub/") == ["Sub/Page"]
    assert names(include_guide=True) == ["A", "B", "Sub/Page", "TracGuide"]
    assert names(prefix="Trac") == ["TracGuide"]


# -- attachments


def test_attachments(client, joe):
    save_page("Page", "x")
    joe.tool(
        "add_attachment",
        realm="wiki",
        parent="Page",
        filename="notes.txt",
        content="héllo",
        description="Notes",
    )
    result = joe.tool(
        "add_attachment",
        realm="wiki",
        parent="Page",
        filename="notes.txt",
        content="again",
    )
    assert result["filename"] == "notes.2.txt"
    (first, _second) = joe.tool("get_wiki_page", name="Page")["attachments"]
    assert (first["filename"], first["size"]) == ("notes.txt", 6)
    assert (first["author"], first["description"]) == ("joe", "Notes")
    result = joe.tool(
        "get_attachment", realm="wiki", parent="Page", filename="notes.txt"
    )
    assert (result["text"], result["mimetype"]) == ("héllo", "text/plain")
    joe.tool(
        "add_attachment",
        realm="wiki",
        parent="Page",
        filename="notes.txt",
        content="new",
        replace=True,
    )
    uri = attachment_uri("wiki", "Page", "notes.txt")
    assert uri == "trac://attachment/wiki/Page/notes.txt"
    assert read(joe, uri)["text"] == "new"

    arguments = {"realm": "wiki", "parent": "Page", "filename": "notes.txt"}
    bob = connect(client, "bob")
    with pytest.raises(ToolError, match="ATTACHMENT_DELETE"):
        bob.tool("delete_attachment", **arguments)
    with pytest.raises(ToolError, match="replace"):
        bob.tool("add_attachment", **arguments, content="x", replace=True)
    assert Attachment.fetch("wiki", "Page", "notes.txt").author == "joe"
    joe.tool("delete_attachment", **arguments)
    with pytest.raises(ToolError, match="does not exist"):
        joe.tool("get_attachment", **arguments)


def test_binary_attachments(joe):
    number = joe.tool("create_ticket", summary="x")["id"]
    where = {"realm": "ticket", "parent": str(number)}
    for filename in ("a.png", "b.bin"):
        joe.tool(
            "add_attachment",
            **where,
            filename=filename,
            content=PNG,
            encoding="base64",
        )
    result = joe.call(
        "tools/call", name="get_attachment", arguments={**where, "filename": "a.png"}
    )
    assert result["content"][1] == {
        "type": "image",
        "data": PNG,
        "mimeType": "image/png",
    }
    result = joe.call(
        "tools/call", name="get_attachment", arguments={**where, "filename": "b.bin"}
    )
    uri = f"trac://attachment/ticket/{number}/b.bin"
    assert result["content"][1]["resource"]["blob"] == PNG
    assert result["content"][1]["resource"]["uri"] == uri
    assert read(joe, uri)["blob"] == PNG
    for arguments, message in (
        ({"content": "!", "encoding": "base64"}, "not valid base 64"),
        ({"content": ""}, "empty file"),
        ({"content": "x" * 300_000}, "Maximum attachment size"),
        ({"content": "x", "parent": "99"}, "doesn't exist"),
    ):
        with pytest.raises(ToolError, match=message):
            joe.tool("add_attachment", **{**where, "filename": "c", **arguments})


# -- roadmap


def test_milestones(client, joe):
    assert not joe.tool_names() & {"create_milestone", "delete_milestone"}
    admin = connect(client, "admin", "MILESTONE_ADMIN", "TICKET_ADMIN")
    result = admin.tool(
        "create_milestone", name="1.0", description="First", due="2026-05-31"
    )
    assert result["due"] == "2026-05-31T00:00:00Z"
    with pytest.raises(ToolError, match="already exists"):
        admin.tool("create_milestone", name=" 1.0 ", description="Other")
    assert Milestone.fetch("1.0").description == "First"

    open_, closed = (
        admin.tool("create_ticket", summary="x", fields={"milestone": "1.0"})["id"]
        for _ in range(2)
    )
    admin.tool("update_ticket", ticket=closed, action="resolve")
    milestone = joe.tool("get_milestone", name="1.0")
    assert milestone["ticket_numbers"] == [open_, closed]
    assert milestone["tickets"] == {
        "total": 2,
        "done_percent": 50,
        "groups": {"closed": 1, "active": 1},
    }
    # What is not given is left as it is.
    result = admin.tool("update_milestone", name="1.0", new_name="1.1")
    assert (result["name"], result["description"]) == ("1.1", "First")
    assert result["due"] == "2026-05-31T00:00:00Z"
    assert Ticket.fetch(open_)["milestone"] == "1.1"

    result = admin.tool(
        "update_milestone",
        name="1.1",
        completed="2026-06-01",
        due="",
        retarget_open_tickets=True,
        retarget_to="milestone1",
    )
    assert (result["completed"], result["due"]) == ("2026-06-01T00:00:00Z", None)
    assert Ticket.fetch(open_)["milestone"] == "milestone1"
    assert Ticket.fetch(closed)["milestone"] == "1.1"
    names = [m["name"] for m in joe.tool("list_milestones")["milestones"]]
    assert "1.1" not in names
    milestones = joe.tool("list_milestones", include_completed=True)["milestones"]
    assert "1.1" in [m["name"] for m in milestones]
    assert admin.tool("update_milestone", name="1.1", completed="")["completed"] is None
    with pytest.raises(ToolError, match="may not be in the future"):
        admin.tool("update_milestone", name="1.1", completed="2199-01-01")

    admin.tool("delete_milestone", name="1.1", retarget_to="milestone2")
    assert Ticket.fetch(closed)["milestone"] == "milestone2"
    with pytest.raises(ToolError, match=r"1\.1 does not exist"):
        joe.tool("get_milestone", name="1.1")


def test_milestone_keeps_its_dates(client):
    """The dates go through the text fields of a form."""
    user = connect(client, "admin", "MILESTONE_ADMIN")
    from tracjo.accounts.prefs import UserPreferences

    prefs = UserPreferences("admin")
    prefs["tz"] = "Asia/Tokyo"
    prefs["language"] = "fr"
    prefs.save()
    due = datetime(2026, 5, 31, 18, 30, tzinfo=utc)
    Milestone(name="m", due=due).insert()
    user.tool("update_milestone", name="m", description="x")
    assert Milestone.fetch("m").due == due


# -- reports


def test_reports(joe):
    insert_default_reports()
    joe.tool("create_ticket", summary="Find me")
    reports = joe.tool("list_reports")["reports"]
    assert reports[0] == {"id": 1, "title": "Active Tickets"}
    result = joe.tool("run_report", report=1)
    (row,) = result["rows"]
    assert result["total"] == 1
    assert (row["summary"], row["status"]) == ("Find me", "new")
    assert row["created"].endswith("Z")
    assert "color" not in row
    (row,) = joe.tool("run_report", report=7)["rows"]
    assert row["group"] == "Reported"

    with pytest.raises(ToolError, match=r"\{99\} does not exist"):
        joe.tool("run_report", report=99)
    PermissionSystem().revoke_permission("anonymous", "REPORT_SQL_VIEW")
    assert "query" not in joe.tool("run_report", report=1)["report"]


def test_report_variables_and_saved_queries(joe):
    number = joe.tool("create_ticket", summary="x", fields={"keywords": "k"})["id"]
    sql = "SELECT id, summary FROM ticket WHERE keywords = $WORD"
    reports = [
        Report(title="SQL", query=sql),
        Report(title="Query", query="query:keywords=k&col=id|summary"),
        Report(title="URL", query="?keywords=k\n&\ncol=id&col=summary"),
        Report(title="Bad", query="SELECT nope FROM nowhere"),
    ]
    for report in reports:
        report.insert()
    sql, query, url, bad = (report.id for report in reports)
    assert joe.tool("run_report", report=sql)["rows"] == []
    rows = joe.tool("run_report", report=sql, variables={"WORD": "k"})["rows"]
    assert rows == [{"id": str(number), "summary": "x"}]
    with pytest.raises(ToolError, match="capitals"):
        joe.tool("run_report", report=sql, variables={"page": "2"})
    for report in (query, url):
        result = joe.tool("run_report", report=report)
        assert [ticket["id"] for ticket in result["tickets"]] == [number]
    with pytest.raises(ToolError, match="Report execution failed"):
        joe.tool("run_report", report=bad)


# -- the site


def test_project_info(joe):
    set_config("project", "name", "Café")
    info = joe.tool("get_project_info")
    assert (info["name"], info["user"]) == ("Café", "joe")
    assert info["url"] == "http://testserver"
    fields = {field["name"]: field for field in info["ticket_fields"]}
    assert "status" not in fields
    assert fields["priority"]["default"] == "major"
    assert "milestone1" in fields["milestone"]["options"]
    assert "closed" in info["ticket_statuses"]
    assert "fixed" in info["ticket_resolutions"]
    assert info["repositories"] == []


def test_search(joe):
    save_page("Page", "the quick brown fox & <b>co</b>")
    joe.tool("create_ticket", summary="A quick <fix>")
    results = joe.tool("search", query="quick")["results"]
    assert {result["url"] for result in results} == {
        "http://testserver/ticket/1",
        "http://testserver/wiki/Page",
    }
    (result,) = joe.tool("search", query='"quick brown"')["results"]
    assert result["excerpt"] == "the quick brown fox & <b>co</b>"
    (result,) = joe.tool("search", query="quick", filters=["ticket"])["results"]
    assert "A quick <fix>" in result["title"]
    with pytest.raises(ToolError, match="too short"):
        joe.tool("search", query="a")
    with pytest.raises(ToolError, match=r"Unknown filters: x\. The filters are: "):
        joe.tool("search", query="quick", filters=["x"])


def test_timeline(client, joe):
    number = joe.tool("create_ticket", summary="Tick")["id"]
    connect(client, "bob").tool("write_wiki_page", name="Page", text="x", comment="c")
    events = joe.tool("get_timeline")["events"]
    assert {event["kind"] for event in events} == {"newticket", "wiki"}
    (event,) = joe.tool("get_timeline", author="joe")["events"]
    assert event["title"] == f"Ticket #{number} (Tick) created"
    assert event["url"] == f"http://testserver/ticket/{number}"
    (event,) = joe.tool("get_timeline", filters=["wiki"])["events"]
    assert (event["author"], event["description"]) == ("bob", "c")
    result = joe.tool("get_timeline", max_events=1)
    assert (len(result["events"]), result["has_more"]) == (1, True)
    assert joe.tool("get_timeline", until="2020-01-01")["events"] == []
    with pytest.raises(ToolError, match="Unknown filters"):
        joe.tool("get_timeline", filters=["max"])
    with pytest.raises(ToolError, match="invalid date"):
        joe.tool("get_timeline", until="whenever")


# -- repositories


def test_source(joe, repository):
    first = repository.add("src/a.py", "def f():\n    return 1\n", "Add f")
    second = repository.add("src/a.py", "def f():\n    return 2\n", "Fix f")
    third = repository.add("logo.png", base64.b64decode(PNG), "Logo")
    (info,) = joe.tool("get_project_info")["repositories"]
    assert (info["path"], info["type"]) == ("", "git")

    entries = joe.tool("list_source_directory")["entries"]
    assert [(e["name"], e["kind"]) for e in entries] == [
        ("src", "dir"),
        ("logo.png", "file"),
    ]
    result = joe.tool("read_source_file", path="/src/a.py", start_line=2, max_lines=1)
    assert (result["text"], result["total_lines"]) == ("    return 2", 2)
    assert result["truncated"] is False
    result = joe.tool("read_source_file", path="src/a.py", revision=first, max_lines=1)
    assert (result["text"], result["truncated"]) == ("def f():", True)
    old = joe.tool("read_source_file", path="src/a.py", revision=first)
    assert old["text"].endswith("return 1")

    revisions = joe.tool("get_source_log", path="src")["revisions"]
    assert [revision["message"] for revision in revisions] == ["Fix f", "Add f"]
    assert revisions[0]["author"] == "admin <admin@…>"
    assert len(joe.tool("get_source_log", max_revisions=2)["revisions"]) == 2

    changeset = joe.tool("get_changeset", revision=second[:10])
    assert changeset["revision"] == second
    assert changeset["changes"] == [
        {"path": "src/a.py", "kind": "file", "change": "edit"}
    ]
    assert "-    return 1\n+    return 2\n" in changeset["diff"]
    assert "diff" not in joe.tool("get_changeset", revision=second, include_diff=False)
    diff = joe.tool("diff_source", old_revision=first, path="src/a.py")
    assert (diff["old_revision"], diff["new_revision"]) == (first, third)
    assert "+    return 2" in diff["diff"]
    assert joe.tool("diff_source", old_revision=third)["diff"] == ""

    for tool, arguments, message in (
        ("read_source_file", {"path": "src"}, "is a directory"),
        ("read_source_file", {"path": "logo.png"}, "not a text file"),
        ("read_source_file", {"path": "nope"}, "No node nope"),
        ("read_source_file", {"path": "src/a.py", "revision": "zz"}, "No changeset"),
        ("list_source_directory", {"path": "src/a.py"}, "is a file"),
        ("get_changeset", {"revision": "nope"}, "No changeset"),
    ):
        with pytest.raises(ToolError, match=message):
            joe.tool(tool, **arguments)

    assert read(joe, "trac://source")["text"] == "logo.png\nsrc/"
    content = read(joe, f"trac://source/src/a.py?rev={first}")
    assert content["text"] == "def f():\n    return 1\n"
    assert read(joe, "trac://source/logo.png")["blob"] == PNG
    assert "Fix f" in read(joe, changeset_uri(second))["text"]


def test_initial_changeset(joe, repository):
    """The page compares it with the latest revision."""
    repository.write("doc/b.txt", "b\n")
    first = repository.add("a.txt", "one\ntwo\n")
    repository.add("a.txt", "three\n")
    diff = joe.tool("get_changeset", revision=first)["diff"]
    assert "+++ a.txt\n@@ -0,0 +1,2 @@\n+one\n+two\n" in diff
    assert "+++ doc/b.txt\n@@ -0,0 +1,1 @@\n+b\n" in diff
    assert "three" not in diff
    diff = joe.tool("get_changeset", revision=first, path="doc")["diff"]
    assert diff.count("Index: ") == 1


def test_long_diff(joe, repository, monkeypatch):
    monkeypatch.setattr("tracjo.mcp.tools.source.MAX_DIFF_SIZE", 100)
    repository.add("a.txt", "line\n" * 1000)
    rev = repository.add("a.txt", "other\n" * 1000)
    for revision in (rev, rev + "^"):
        result = joe.tool("get_changeset", revision=revision)
        assert (len(result["diff"]), result["truncated"]) == (100, True)


def test_source_permissions(joe, repository):
    rev = repository.add("a.txt", "secret\n")
    PermissionSystem().revoke_permission("anonymous", "FILE_VIEW")
    assert "read_source_file" not in joe.tool_names()
    assert joe.tool("list_source_directory")["entries"] == []
    changeset = joe.tool("get_changeset", revision=rev)
    assert (changeset["changes"], changeset["diff"]) == ([], "")
    assert (
        "FILE_VIEW" in joe.error("resources/read", uri="trac://source/a.txt")["message"]
    )
    PermissionSystem().revoke_permission("anonymous", "BROWSER_VIEW")
    assert joe.tool("get_project_info")["repositories"] == []


def test_no_repository(joe):
    with pytest.raises(ToolError, match="no such repository"):
        joe.tool("list_source_directory")


# -- resources


def test_list_resources(joe):
    save_page("Café/Menu", "x")
    save_page("TracGuide", "x")
    resources = joe.call("resources/list")["resources"]
    by_uri = {resource["uri"]: resource for resource in resources}
    assert by_uri["trac://project"]["mimeType"] == "application/json"
    page = by_uri["trac://wiki/Caf%C3%A9/Menu"]
    guide = by_uri["trac://wiki/TracGuide"]
    assert page["annotations"]["priority"] > guide["annotations"]["priority"]
    assert "trac://milestone/milestone1" in by_uri
    for uri in by_uri:
        assert read(joe, uri)
    templates = joe.call("resources/templates/list")["resourceTemplates"]
    assert "trac://wiki/{+name}" in {t["uriTemplate"] for t in templates}


def test_read_resources(joe):
    save_page("Café", "one")
    save_page("Café", "two")
    uri = resource_uri("wiki", "Café")
    assert read(joe, uri)["text"] == "two"
    assert read(joe, uri)["mimeType"] == "text/x-trac-wiki"
    assert read(joe, uri + "?version=1")["text"] == "one"
    number = joe.tool("create_ticket", summary="Hello")["id"]
    assert '"summary": "Hello"' in read(joe, f"trac://ticket/{number}")["text"]
    for uri in (
        "trac://wiki/Nope",
        "trac://wiki",
        "trac://wiki/Caf%C3%A9?version=9",
        "trac://wiki/Caf%C3%A9?version=x",
        "trac://ticket/x",
        "trac://ticket/999",
        "trac://nope/1",
        "trac://attachment/wiki",
        "trac://attachment/wiki/Caf%C3%A9/a.txt",
        "file:///etc/passwd",
        "trac://[",
        "",
    ):
        error = joe.error("resources/read", uri=uri)
        assert (error["code"], error["message"]) == (-32602, "Resource not found"), uri


def test_disabled_modules(joe):
    from tracjo.tickets.report import ReportModule
    from tracjo.wiki.web_ui import WikiModule

    registry.disable_component(WikiModule)
    registry.disable_component(ReportModule)
    names = joe.tool_names()
    assert not names & {"get_wiki_page", "run_report"}
    assert "get_ticket" in names
    uris = [r["uri"] for r in joe.call("resources/list")["resources"]]
    assert not [uri for uri in uris if uri.startswith(("trac://wiki", "trac://report"))]
    assert joe.error("resources/read", uri="trac://wiki/WikiStart")
