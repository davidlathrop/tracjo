"""Generate the Trac 1.6 environment that ``test_importer.py`` imports.

Run it with Trac 1.6, for example with the Python of the reference
instance (``scripts/reference-trac.sh``), from the root of the repository::

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=../Trac-1.6 \\
        .reference/venv/bin/python tracjo/core/tests/data/make_trac_env.py

It replaces ``trac-env/`` next to this file with a small environment holding
a little of everything the importer copies. The SQLite database is not kept
as such but dumped as SQL to ``trac-env/db/trac.sql``, which the tests load
into a new database: the tests need neither Trac nor a binary file.
"""

import sys

sys.dont_write_bytecode = True  # never write into the Trac source tree

import io  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from trac.attachment import Attachment  # noqa: E402
from trac.env import Environment  # noqa: E402
from trac.perm import PermissionSystem  # noqa: E402
from trac.ticket.model import Milestone, Ticket  # noqa: E402
from trac.util.datefmt import to_utimestamp, utc  # noqa: E402
from trac.wiki.model import WikiPage  # noqa: E402

OUT = Path(__file__).resolve().parent / "trac-env"
KEPT_DEFAULT_PAGES = {"WikiStart", "SandBox"}

AUTHZ_CONF = """\
[wiki:PrivatePage@*]
joe = WIKI_VIEW
* =
"""
SITE_HEAD = """\
<link rel="stylesheet" type="text/css"
      href="${href.chrome('site/style.css')}" />
"""
PLUGIN = '''\
"""A single-file plugin, which the importer lists but does not import."""
'''
# A 1x1 transparent PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def at(day, micro=0):
    """A fixed point in time, so that the generated data is stable."""
    return datetime(2024, 1, day, 12, 0, 0, micro, utc)


def ts(day, micro=0):
    return to_utimestamp(at(day, micro))


def attach(env, realm, parent_id, filename, data, day, author, description):
    attachment = Attachment(env, realm, parent_id)
    attachment.author = author
    attachment.description = description
    attachment.insert(filename, io.BytesIO(data), len(data), at(day))


def configure(env):
    config = env.config
    config.set("project", "descr", "An environment for the tests of the importer")
    config.set("ticket-custom", "estimate", "text")
    config.set("ticket-custom", "estimate.label", "Estimate")
    config.set("ticket-custom", "due_date", "time")
    config.set("ticket-custom", "due_date.format", "date")
    config.set("ticket-custom", "reviewed", "checkbox")
    for name in ("reopen", "reopen.operations", "reopen.permissions"):
        config.remove("ticket-workflow", name)
    config.set("authz_policy", "authz_file", "authz.conf")
    config.set("trac", "secure_cookies", "enabled")
    config.set("trac", "auth_cookie_lifetime", "3600")
    config.set("mytracplugin", "colour", "blue")
    config.set("timeline", "default_daysback", "14")
    config.save()


def add_wiki_pages(env):
    with env.db_query as db:
        names = [name for (name,) in db("SELECT DISTINCT name FROM wiki")]
    for name in names:
        if name not in KEPT_DEFAULT_PAGES:
            WikiPage(env, name).delete()

    page = WikiPage(env, "WikiStart")
    page.text = "= Welcome =\n\nSee the [wiki:Notes notes].\n"
    page.save("joe", "Our own start page", at(8))

    texts = ("First version.\n", "Second version.\n", "Third version: Ünïcödé.\n")
    for version, (text, author, comment) in enumerate(
        zip(texts, ("alice", "joe", "alice"), ("", "Second", None), strict=True), 1
    ):
        page = WikiPage(env, "Notes")
        page.text = text
        page.save(author, comment, at(8 + version))
    attach(env, "wiki", "Notes", "notes.txt", b"Some notes\n", 12, "alice", "Notes")

    page = WikiPage(env, "Notes/Sub")
    page.text = "A sub-page.\n"
    page.save("joe", "", at(12))

    page = WikiPage(env, "ReadOnlyPage")
    page.text = "Nobody edits this page.\n"
    page.readonly = 1
    page.save("admin", "Locked", at(13))


def add_tickets(env):
    ticket = Ticket(env)
    ticket.populate(
        {
            "reporter": "joe",
            "owner": "joe",
            "summary": "First ticket",
            "description": "Line one\nLine two",
            "type": "defect",
            "component": "component1",
            "milestone": "milestone1",
            "version": "1.0",
            "priority": "major",
            "status": "new",
            "estimate": "3",
            "due_date": at(20),
            "reviewed": "1",
        }
    )
    ticket.insert(at(1, 123456))
    ticket["owner"] = "alice"
    ticket.save_changes("alice", "Looks good.", at(2, 654321))

    deleted = Ticket(env)
    deleted.populate({"reporter": "alice", "summary": "Deleted ticket"})
    deleted.insert(at(1, 200000))

    ticket = Ticket(env)
    ticket.populate(
        {
            "reporter": "admin",
            "summary": "Third ticket",
            "description": "",
            "status": "new",
            "component": "component2",
        }
    )
    ticket.insert(at(3))
    ticket["status"] = "accepted"
    ticket["owner"] = "admin"
    ticket.save_changes("admin", "Taking it.", at(4))
    ticket["status"] = "closed"
    ticket["resolution"] = "fixed"
    ticket.save_changes("admin", "Done.", at(5))
    ticket.modify_comment(at(4), "admin", "Taking it, at last.", at(6))
    attach(env, "ticket", "3", "screenshot.png", PNG, 6, "admin", "A screenshot")
    deleted.delete()  # leaves a gap in the ticket numbers

    with env.db_transaction as db:
        # NULL and empty strings are kept apart.
        db("UPDATE ticket SET keywords='' WHERE id=1")
        db("UPDATE ticket SET keywords=NULL, cc=NULL WHERE id=3")
        # Rows of a ticket that no longer exists, as old databases hold.
        db(
            "INSERT INTO ticket_change VALUES (99, %s, 'admin', 'comment', '1', "
            "'On a deleted ticket')",
            (ts(7),),
        )
        db("INSERT INTO ticket_custom VALUES (99, 'estimate', '5')")


def add_milestones_and_reports(env):
    milestone = Milestone(env, "milestone1")
    milestone.due = at(25)
    milestone.description = "The first milestone"
    milestone.update()
    attach(env, "milestone", "milestone1", "plan.txt", b"The plan\n", 13, "joe", "")
    milestone = Milestone(env, "milestone2")
    milestone.completed = at(14)
    milestone.update()

    with env.db_transaction as db:
        db("DELETE FROM report WHERE id=2")
        db(
            "INSERT INTO report (author, title, query, description) "
            "VALUES ('joe', 'My open tickets', "
            "'SELECT id AS ticket, summary FROM ticket "
            "WHERE owner=$USER AND status<>''closed''', 'Tickets I own')"
        )


def add_permissions(env):
    perm = PermissionSystem(env)
    perm.grant_permission("developer", "TICKET_MODIFY")
    perm.grant_permission("developer", "WIKI_ADMIN")
    perm.grant_permission("joe", "developer")
    perm.grant_permission("admin", "TRAC_ADMIN")
    perm.grant_permission("alice", "REPORT_ADMIN")


def add_sessions(env):
    sessions = [
        ("joe", 1, 1704110400),
        ("alice", 1, 1704196800),
        ("admin", 1, 1704283200),
        ("carol", 1, 1704369600),
        ("erin", 1, 1704456000),
        ("Bob Smith", 1, 0),
        ("8d5e6b0f1c2a3e4d5f6a7b8c", 0, 1704110400),
        ("1a2b3c4d5e6f7a8b9c0d1e2f", 0, 1704196800),
    ]
    attributes = [
        ("joe", 1, "name", "Joe Bloggs"),
        ("joe", 1, "email", "joe@example.org"),
        ("joe", 1, "tz", "Europe/Paris"),
        ("joe", 1, "language", "fr"),
        ("joe", 1, "wiki_editor_height", "30"),
        ("alice", 1, "name", "Alice Liddell"),
        ("alice", 1, "email", "alice@example.org"),
        ("alice", 1, "dateinfo", "absolute"),
        ("alice", 1, "query_href", "/query?status=!closed&owner=alice"),
        # A password kept by TracAccountManager's SessionStore.
        ("carol", 1, "password", "$apr1$Pt4q9Jw2$2WVPk59rEyCTb3G5D5ZiY/"),
        ("carol", 1, "email", "carol@example.org"),
        ("8d5e6b0f1c2a3e4d5f6a7b8c", 0, "name", "Anonymous"),
        ("8d5e6b0f1c2a3e4d5f6a7b8c", 0, "email", "anon@example.org"),
        ("1a2b3c4d5e6f7a8b9c0d1e2f", 0, "tz", "UTC"),
    ]
    with env.db_transaction as db:
        db.executemany("INSERT INTO session VALUES (%s, %s, %s)", sessions)
        db.executemany(
            "INSERT INTO session_attribute VALUES (%s, %s, %s, %s)", attributes
        )
        db(
            "INSERT INTO auth_cookie VALUES (%s, 'joe', '127.0.0.1', %s)",
            ("0123456789abcdef0123456789abcdef", 1704110400),
        )


def add_repository(env):
    # The rows `DbRepositoryProvider.add_repository` and `add_alias` write,
    # written directly: Git support is not enabled while the data is made.
    repos, alias = 1, 2
    revs = ["4f2c8e1d" + "0" * 32, "9a7b3c5e" + "0" * 32]
    with env.db_transaction as db:
        db.executemany(
            "INSERT INTO repository VALUES (%s, %s, %s)",
            [
                (repos, "name", "myrepo"),
                (repos, "dir", "/var/lib/git/myrepo.git"),
                (repos, "type", "git"),
                (repos, "description", "My repository"),
                (repos, "repository_dir", "/var/lib/git/myrepo.git"),
                (repos, "youngest_rev", revs[1]),
                (alias, "name", "main"),
                (alias, "dir", None),
                (alias, "alias", "myrepo"),
            ],
        )
        db.executemany(
            "INSERT INTO revision VALUES (%s, %s, %s, %s, %s)",
            [
                (repos, revs[0], ts(15), "joe <joe@example.org>", "Initial import"),
                (repos, revs[1], ts(16), "alice", "Fix #1"),
            ],
        )
        db.executemany(
            "INSERT INTO node_change (repos, rev, path, node_type, change_type, "
            "base_path, base_rev) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (repos, revs[0], "README", "F", "A", None, None),
                (repos, revs[0], "src", "D", "A", None, None),
                (repos, revs[1], "README", "F", "E", "README", revs[0]),
            ],
        )


def add_subscriptions(env):
    now = ts(17)
    with env.db_transaction as db:
        db.executemany(
            "INSERT INTO notify_subscription (time, changetime, class, sid, "
            "authenticated, distributor, format, priority, adverb) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (now, now, "TicketOwnerSubscriber", "joe", 1, "email",
                 "text/plain", 1, "always"),
                (now, now, "TicketReporterSubscriber", "joe", 1, "email",
                 "text/html", 2, "never"),
                (now, now, "CarbonCopySubscriber", "8d5e6b0f1c2a3e4d5f6a7b8c",
                 0, "email", "text/plain", 1, "always"),
            ],
        )  # fmt: skip
        db.executemany(
            "INSERT INTO notify_watch (sid, authenticated, class, realm, target) "
            "VALUES (%s, %s, %s, %s, %s)",
            [
                ("joe", 1, "WatchSubscriber", "ticket", "1"),
                ("8d5e6b0f1c2a3e4d5f6a7b8c", 0, "WatchSubscriber", "wiki", "Notes"),
            ],
        )


def add_plugin_data(env):
    with env.db_transaction as db:
        db("CREATE TABLE tags (tagspace text, name text, tag text)")
        db("INSERT INTO tags VALUES ('wiki', 'Notes', 'documentation')")
        db("INSERT INTO system VALUES ('tags_version', '1')")


def enable_components(env):
    config = env.config
    for name, value in (
        ("tracopt.versioncontrol.git.*", "enabled"),
        ("tracopt.ticket.deleter.*", "enabled"),
        ("tracopt.perm.authz_policy.*", "enabled"),
        ("trac.web.auth.loginmodule", "enabled"),
        ("trac.db.mysql_backend.*", "disabled"),
        ("mytracplugin.*", "enabled"),
    ):
        config.set("components", name, value)
    config.save()


def add_files(path):
    (path / "conf" / "authz.conf").write_text(AUTHZ_CONF, encoding="utf-8")
    (path / "htdocs" / "style.css").write_text("body { color: #333; }\n")
    (path / "htdocs" / "images").mkdir()
    (path / "htdocs" / "images" / "logo.png").write_bytes(PNG)
    (path / "templates" / "site_head.html").write_text(SITE_HEAD, encoding="utf-8")
    (path / "plugins" / "mytracplugin.py").write_text(PLUGIN, encoding="utf-8")


def dump_database(path):
    db_path = path / "db" / "trac.db"
    cnx = sqlite3.connect(db_path)
    try:
        sql = "\n".join(cnx.iterdump()) + "\n"
    finally:
        cnx.close()
    (path / "db" / "trac.sql").write_text(sql, encoding="utf-8")
    db_path.unlink()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "trac-env"
        env = Environment(
            str(path),
            create=True,
            options=[
                ("project", "name", "Imported Project"),
                ("trac", "database", "sqlite:db/trac.db"),
            ],
        )
        configure(env)
        add_wiki_pages(env)
        add_tickets(env)
        add_milestones_and_reports(env)
        add_permissions(env)
        add_sessions(env)
        add_repository(env)
        add_subscriptions(env)
        add_plugin_data(env)
        enable_components(env)
        env.shutdown()

        add_files(path)
        dump_database(path)
        shutil.rmtree(path / "log")
        (path / "conf" / "trac.ini.sample").unlink()

        if OUT.exists():
            shutil.rmtree(OUT)
        shutil.copytree(path, OUT)
    print(f"Trac environment written to {OUT}")


if __name__ == "__main__":
    main()
