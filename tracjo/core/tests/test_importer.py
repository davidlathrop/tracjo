"""Tests of ``tracjo-admin import_trac`` (`tracjo.core.importer`).

The Trac environment imported is ``data/trac-env``, made with Trac 1.6 by
``data/make_trac_env.py``; its database is kept as an SQL dump, loaded into
SQLite by the `trac_env` fixture, so that the tests do not need Trac.
``data/htpasswd`` holds the passwords of its users: joe (``joepass``,
written by Trac's ``contrib/htpasswd.py``), admin (``adminpw``, DES crypt),
alice (``alicepass``, ``{SHA}``), erin (bcrypt), dave (SHA-512 crypt, no
Trac session) and an htdigest line. carol's password (``carolpw``) is a
session attribute, as TracAccountManager keeps them.
"""

import hashlib
import importlib.util
import io
import shutil
import sqlite3
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError

from tracjo.accounts.hashers import HTPASSWD_HASHERS
from tracjo.accounts.models import User, UserPreference
from tracjo.attachments.api import get_attachments_dir
from tracjo.attachments.models import Attachment
from tracjo.conf.env import create_env_dir
from tracjo.core.config import config
from tracjo.core.importer import (
    IMPORT_KEY,
    TRAC_MODULES,
    TracImporter,
    map_component_rule,
    mask_url,
    source_database_settings,
)
from tracjo.core.models import ConfigOption, System
from tracjo.core.signals import environment_created
from tracjo.notification.models import Subscription, Watch
from tracjo.perm.models import PermissionRule
from tracjo.tickets.models import (
    Component,
    Enum,
    Milestone,
    Report,
    Ticket,
    TicketChange,
    TicketCustom,
    Version,
)
from tracjo.utils.datefmt import to_utimestamp
from tracjo.versioncontrol.models import NodeChange, RepositoryAttribute, Revision
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parent / "data"
HTPASSWD = DATA / "htpasswd"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@pytest.fixture
def trac_env(tmp_path):
    """A copy of the Trac environment of the tests, with its database."""
    path = tmp_path / "trac-env"
    shutil.copytree(DATA / "trac-env", path)
    script = (path / "db" / "trac.sql").read_text(encoding="utf-8")
    cnx = sqlite3.connect(path / "db" / "trac.db")
    try:
        cnx.executescript(script)
    finally:
        cnx.close()
    return path


@pytest.fixture
def tracjo_env(tmp_path, settings):
    """The directory of the Tracjo environment imported into."""
    path = tmp_path / "tracjo-env"
    create_env_dir(path)
    settings.TRACJO_ENV_DIR = path
    settings.MEDIA_ROOT = path / "files"
    return path


def trac_sql(env, sql, params=()):
    cnx = sqlite3.connect(env / "db" / "trac.db")
    try:
        with cnx:
            return cnx.execute(sql, params).fetchall()
    finally:
        cnx.close()


def run(*args):
    out = io.StringIO()
    call_command("import_trac", *map(str, args), stdout=out)
    return out.getvalue()


@pytest.fixture
def output(trac_env, tracjo_env):
    """The output of the import of the environment, with its passwords."""
    return run(trac_env, "--htpasswd", HTPASSWD)


# -- refusals


def test_not_a_trac_environment(tmp_path, tracjo_env):
    with pytest.raises(CommandError, match="is not a Trac environment"):
        run(tmp_path)
    with pytest.raises(CommandError, match="is not a directory"):
        run(tmp_path / "nowhere")


@pytest.mark.parametrize(
    ("version", "message"),
    [
        ("44", r"at version 44, that of Trac 1\.6 is 45.*trac-admin .* upgrade"),
        ("12", r"at version 12.*Upgrade the environment with Trac 1\.6 first"),
        ("46", r"only Trac 1\.6 databases \(version 45\) can be imported"),
    ],
)
def test_refuses_other_database_versions(trac_env, tracjo_env, version, message):
    trac_sql(
        trac_env, "UPDATE system SET value=? WHERE name='database_version'", (version,)
    )
    with pytest.raises(CommandError, match=f"(?s){message}"):
        run(trac_env)
    assert not Ticket.objects.exists()


def test_refuses_a_database_without_system_table(trac_env, tracjo_env):
    trac_sql(trac_env, "DROP TABLE system")
    with pytest.raises(CommandError, match="is not a Trac database"):
        run(trac_env)


def test_refuses_a_missing_database(trac_env, tracjo_env):
    (trac_env / "db" / "trac.db").unlink()
    with pytest.raises(CommandError, match=r"The Trac database .*trac\.db does not"):
        run(trac_env)


def test_refuses_a_database_holding_data(trac_env, tracjo_env):
    Component.objects.create(name="mine")
    Ticket.objects.create(summary="A ticket")
    with pytest.raises(CommandError) as excinfo:
        run(trac_env)
    message = str(excinfo.value)
    assert "holds data already: component (1), ticket (1)" in message
    assert "tracjo-admin initenv --no-default-data" in message
    assert "To start over, delete the Tracjo database" in message
    assert Ticket.objects.count() == 1
    assert not WikiPage.objects.exists()


def test_refuses_a_second_import(output, trac_env):
    with pytest.raises(CommandError, match=r"(?s)already imported .*To start over"):
        run(trac_env)


def test_refuses_an_unreadable_htpasswd_file(trac_env, tracjo_env, tmp_path):
    with pytest.raises(CommandError, match="Cannot read"):
        run(trac_env, "--htpasswd", tmp_path / "missing")


def test_replaces_the_default_wiki_pages(trac_env, tracjo_env):
    """``initenv --no-default-data`` installs the default wiki pages, as
    Trac's does, and the default workflow: the Trac ones replace them."""
    environment_created.send(sender=None, default_data=False)
    assert WikiPage.objects.filter(name="TracGuide").exists()
    assert config.has_option("ticket-workflow", "reopen", defaults=False)

    output = run(trac_env)

    assert "Tracjo's default wiki pages" in output
    assert sorted(WikiPage.objects.values_list("name", flat=True).distinct()) == [
        "Notes",
        "Notes/Sub",
        "ReadOnlyPage",
        "SandBox",
        "WikiStart",
    ]
    assert not config.has_option("ticket-workflow", "reopen", defaults=False)
    assert config.get("ticket-workflow", "resolve") == (
        "new,assigned,accepted,reopened -> closed"
    )


def test_an_edited_default_page_is_data(trac_env, tracjo_env):
    environment_created.send(sender=None, default_data=False)
    page = WikiPage.fetch("WikiStart")
    page.text = "Ours"
    page.save_changes("joe", "")
    with pytest.raises(CommandError, match=r"holds data already: wiki \(1\)"):
        run(trac_env)


# -- dry run and failures


def test_dry_run(trac_env, tracjo_env):
    output = run(trac_env, "--htpasswd", HTPASSWD, "--dry-run")

    assert "ticket               2" in output
    assert "would be copied" in output
    assert "Dry run: nothing was imported" in output
    assert "Next steps" not in output
    for model in (Ticket, TicketChange, WikiPage, Report, User, UserPreference):
        assert not model.objects.exists()
    assert not ConfigOption.objects.filter(section="ticket-custom").exists()
    assert config.get("project", "name") == "My Project"
    assert not System.objects.filter(name=IMPORT_KEY).exists()
    assert not (tracjo_env / "files" / "attachments").exists()
    assert not (tracjo_env / "htdocs" / "style.css").exists()
    assert not (tracjo_env / "conf" / "authz.conf").exists()
    # It can be followed by the import itself.
    assert "Import done." in run(trac_env)
    assert Ticket.objects.count() == 2


def test_failure_rolls_back(trac_env, tracjo_env, monkeypatch):
    def fail(self):
        raise DatabaseError("disk full")

    monkeypatch.setattr(TracImporter, "_import_configuration", fail)
    with pytest.raises(CommandError, match="nothing was imported: disk full"):
        run(trac_env)
    assert not Ticket.objects.exists()
    assert not User.objects.exists()
    assert not (tracjo_env / "files" / "attachments").exists()


def test_the_trac_database_is_only_read(trac_env, tracjo_env):
    db = trac_env / "db" / "trac.db"
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    run(trac_env)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest
    assert not (trac_env / "db" / "trac.db-wal").exists()
    assert trac_sql(trac_env, "PRAGMA journal_mode") == [("delete",)]


# -- source database


def test_database_settings_of_sqlite(tmp_path):
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "my trac.db").touch()
    settings = source_database_settings("sqlite:db/my trac.db", tmp_path)
    assert settings["ENGINE"] == "django.db.backends.sqlite3"
    assert settings["NAME"] == f"file:{tmp_path}/db/my%20trac.db?mode=ro"
    assert settings["OPTIONS"] == {}
    absolute = source_database_settings(f"sqlite:{tmp_path}/db/my trac.db", "/x")
    assert absolute["NAME"] == settings["NAME"]


def test_database_settings_of_postgresql():
    settings = source_database_settings(
        "postgres://trac:s%40cret@db.example.org:5433/trac?schema=myproj", "/env"
    )
    assert settings["ENGINE"] == "django.db.backends.postgresql"
    assert (settings["NAME"], settings["USER"], settings["PASSWORD"]) == (
        "trac",
        "trac",
        "s@cret",
    )
    assert (settings["HOST"], settings["PORT"]) == ("db.example.org", "5433")
    assert settings["OPTIONS"]["options"] == (
        "-c search_path=myproj -c default_transaction_read_only=on"
    )
    assert settings["AUTOCOMMIT"] is True  # completed as Django does


def test_database_settings_of_mysql():
    settings = source_database_settings("mysql://trac:pw@localhost/trac", "/env")
    assert settings["ENGINE"] == "django.db.backends.mysql"
    assert settings["OPTIONS"]["init_command"] == "SET SESSION TRANSACTION READ ONLY"
    assert settings["OPTIONS"]["charset"] == "utf8mb4"


def test_database_settings_errors(tmp_path):
    with pytest.raises(Exception, match="Unsupported database type"):
        source_database_settings("oracle://x/y", tmp_path)


def test_database_option_inherited(trac_env, tracjo_env):
    """``[trac] database`` is looked up in the files of ``[inherit] file``
    too, which are listed, not imported."""
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8")
    text = text.replace("database = sqlite:db/trac.db\n", "")
    text = text.replace("[inherit]\n", "[inherit]\nfile = ../shared.ini\n")
    ini.write_text(text, encoding="utf-8")
    (trac_env / "shared.ini").write_text(
        "[trac]\ndatabase = sqlite:db/other.db\n\n[project]\nfooter = Shared\n",
        encoding="utf-8",
    )
    (trac_env / "db" / "trac.db").rename(trac_env / "db" / "other.db")

    output = run(trac_env)

    assert "Database: sqlite:db/other.db" in output
    assert f"inherits from {trac_env / 'shared.ini'}: list these files in " in output
    assert "TRACJO_CONFIG_FILES" in output
    assert "[inherit] file = ../shared.ini  ->  TRACJO_CONFIG_FILES" in output
    assert not ConfigOption.objects.filter(section="inherit").exists()
    assert not ConfigOption.objects.filter(name="footer").exists()
    assert Ticket.objects.count() == 2


# -- tables


def test_row_counts(output):
    for table, rows in (
        ("permission", 21),
        ("enum", 13),
        ("component", 2),
        ("milestone", 4),
        ("version", 2),
        ("ticket", 2),
        ("ticket_custom", 5),
        ("ticket_change", 10),
        ("report", 8),
        ("wiki", 8),
        ("attachment", 3),
        ("repository", 9),
        ("revision", 2),
        ("node_change", 3),
        ("notify_subscription", 2),
        ("notify_watch", 1),
    ):
        assert f"\n{table.ljust(19)}  {rows}\n" in output
    assert "\ntotal                95\n" in output
    assert PermissionRule.objects.count() == 21
    assert Enum._base_manager.count() == 13
    assert Version.objects.count() == 2
    assert TicketCustom.objects.count() == 5
    assert TicketChange.objects.count() == 10
    assert WikiPage.objects.count() == 8
    assert Attachment.objects.count() == 3


def test_tickets_keep_their_ids_and_values(output):
    assert list(Ticket.objects.order_by("id").values_list("id", flat=True)) == [1, 3]
    ticket = Ticket.objects.get(id=1)
    assert to_utimestamp(ticket.time) == 1704110400123456
    assert to_utimestamp(ticket.changetime) == 1704196800654321
    assert (ticket.summary, ticket.owner, ticket.reporter) == (
        "First ticket",
        "alice",
        "joe",
    )
    assert ticket.description == "Line one\nLine two"
    # NULL and empty strings are kept apart.
    assert ticket.keywords == ""
    assert ticket.cc is None
    assert Ticket.objects.get(id=3).keywords is None
    assert dict(ticket.custom_values.values_list("name", "value")) == {
        "due_date": "001705752000000000",
        "estimate": "3",
        "reviewed": "1",
    }
    change = TicketChange.objects.get(ticket_id=3, field="_comment0")
    assert (change.oldvalue, change.newvalue) == ("Taking it.", "1704542400000000")
    assert to_utimestamp(change.time) == 1704369600000000


def test_ticket_changes_keep_the_order_trac_saved_them_in(output):
    # Trac saved the status before the owner (not in alphabetical order),
    # and the edit of the comment (_comment0) last; the timeline lists the
    # fields of a change in the order they were saved.
    changes = TicketChange.objects.filter(ticket_id=3).order_by("id")
    assert [(to_utimestamp(c.time), c.field) for c in changes] == [
        (1704369600000000, "status"),
        (1704369600000000, "owner"),
        (1704369600000000, "comment"),
        (1704456000000000, "status"),
        (1704456000000000, "resolution"),
        (1704456000000000, "comment"),
        (1704369600000000, "_comment0"),
    ]


def test_rows_of_deleted_tickets_are_kept(output):
    assert TicketChange.objects.filter(ticket_id=99).count() == 1
    assert TicketCustom.objects.get(ticket_id=99).value == "5"
    assert not Ticket.objects.filter(id=99).exists()


def test_new_tickets_and_reports_follow_the_imported_ids(output):
    assert Ticket.objects.create(summary="New").id == 4
    assert sorted(Report.objects.values_list("id", flat=True)) == [
        1,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
    ]
    assert Report.objects.get(id=9).title == "My open tickets"
    assert Report.objects.create(title="New").id == 10


def test_wiki_pages(output):
    versions = WikiPage.objects.filter(name="Notes").order_by("version")
    assert [(p.version, p.author, p.comment) for p in versions] == [
        (1, "alice", ""),
        (2, "joe", "Second"),
        (3, "alice", None),
    ]
    assert WikiPage.fetch("Notes").text == "Third version: Ünïcödé.\n"
    assert WikiPage.fetch("ReadOnlyPage").readonly == 1
    assert to_utimestamp(WikiPage.fetch("Notes", 1).time) == 1704801600000000


def test_milestones_and_versions(output):
    milestone = Milestone.objects.get(name="milestone1")
    assert to_utimestamp(milestone.due) == 1706184000000000
    assert milestone.completed is None
    assert milestone.description == "The first milestone"
    # NULL and empty strings are kept apart (the model reads both as "").
    descriptions = dict(Milestone.objects.values_list("name", "description"))
    assert descriptions["milestone3"] is None
    assert descriptions["milestone2"] == ""
    assert Version.objects.get(name="1.0").time is None


def test_repositories_and_their_cache(output):
    attributes = dict(
        RepositoryAttribute.objects.filter(id=1).values_list("name", "value")
    )
    assert attributes["name"] == "myrepo"
    assert attributes["type"] == "git"
    assert attributes["youngest_rev"].startswith("9a7b3c5e")
    assert RepositoryAttribute.objects.get(id=2, name="dir").value is None
    assert Revision.objects.get(rev__startswith="4f2c").message == "Initial import"
    assert list(NodeChange.objects.order_by("id").values_list("id", "path")) == [
        (1, "README"),
        (2, "src"),
        (3, "README"),
    ]


def test_subscriptions_of_anonymous_sessions_are_left_out(output):
    assert list(Subscription.objects.values_list("id", "sid", "adverb")) == [
        (1, "joe", "always"),
        (2, "joe", "never"),
    ]
    assert list(Watch.objects.values_list("sid", "realm", "target")) == [
        ("joe", "ticket", "1")
    ]
    assert "notify_subscription: 1 row of anonymous sessions" in output
    assert "notify_watch: 1 row of anonymous sessions" in output


def test_other_tables_are_listed(output):
    assert "Table tags (1 row): not a Trac table (a plugin's?)." in output
    assert "Table auth_cookie: logins; users log in again." in output
    assert "Table cache: cache generations, rebuilt by Tracjo." in output
    assert "Rows of the system table written by plugins: tags_version = 1." in output


def test_permissions_work(output):
    from tracjo.perm.api import PermissionSystem

    perm = PermissionSystem()
    assert "TICKET_MODIFY" in perm.get_user_permissions("joe")
    assert "TRAC_ADMIN" in perm.get_user_permissions("admin")
    assert "TICKET_VIEW" in perm.get_user_permissions("anonymous")


def test_import_is_recorded(output, trac_env):
    assert System.objects.get(name=IMPORT_KEY).value.startswith(f"{trac_env} on ")


def test_tables_are_copied_in_batches(trac_env, tracjo_env, monkeypatch):
    monkeypatch.setattr("tracjo.core.importer.BATCH_SIZE", 2)
    output = run(trac_env, "--htpasswd", HTPASSWD)
    assert TicketChange.objects.count() == 10
    assert WikiPage.objects.count() == 8
    assert User.objects.count() == 6
    assert "\ntotal                95\n" in output


def test_odd_values(trac_env, tracjo_env):
    """SQLite takes anything in any column: what Tracjo's columns cannot
    hold is imported as NULL, or as an empty value where NULL is refused."""
    trac_sql(trac_env, "UPDATE ticket SET time='yesterday' WHERE id=3")
    trac_sql(trac_env, "UPDATE ticket SET changetime=1e20 WHERE id=1")
    trac_sql(trac_env, "UPDATE ticket SET priority=3 WHERE id=1")
    trac_sql(
        trac_env,
        "INSERT INTO ticket_change VALUES (3, '1704628800000000', 'x', NULL, '', '')",
    )
    trac_sql(trac_env, "ALTER TABLE wiki ADD COLUMN tags text")

    output = run(trac_env)

    assert Ticket.objects.get(id=3).time is None
    assert Ticket.objects.get(id=1).changetime is None
    assert Ticket.objects.get(id=1).priority == "3"
    change = TicketChange.objects.get(author="x")
    assert change.field == ""
    assert to_utimestamp(change.time) == 1704628800000000
    assert "ticket: 2 values of numeric columns that are not numbers" in output
    assert "ticket_change: 1 NULL value in columns that Tracjo does not" in output
    assert "Columns of the wiki table that Tracjo does not have, not imported: " in (
        output
    )


def test_progress_is_shown_with_verbosity_2(trac_env, tracjo_env):
    out = io.StringIO()
    call_command("import_trac", str(trac_env), stdout=out, verbosity=2)
    assert "Copying ticket_change\n" in out.getvalue()
    assert "Creating the user accounts\n" in out.getvalue()


# -- users


def test_users_from_authenticated_sessions(output):
    assert sorted(User.objects.values_list("username", flat=True)) == [
        "Bob Smith",
        "admin",
        "alice",
        "carol",
        "erin",
        "joe",
    ]
    joe = User.objects.get(username="joe")
    assert (joe.name, joe.email, joe.is_active, joe.is_staff) == (
        "Joe Bloggs",
        "joe@example.org",
        True,
        False,
    )
    assert joe.last_login.timestamp() == 1704110400
    assert dict(joe.preferences.values_list("name", "value")) == {
        "language": "fr",
        "tz": "Europe/Paris",
        "wiki_editor_height": "30",
    }
    assert User.objects.get(username="Bob Smith").last_login is None
    assert "6 accounts created from the authenticated sessions, with 5 " in output
    assert "2 anonymous sessions not imported" in output
    assert "User names that Tracjo's forms would refuse" in output


def test_preferences_are_those_of_trac(output):
    from tracjo.accounts.prefs import UserPreferences

    prefs = UserPreferences("alice")
    assert prefs["name"] == "Alice Liddell"
    assert prefs["dateinfo"] == "absolute"
    assert prefs.last_visit == 1704196800


def test_password_attribute_is_not_a_preference(output):
    carol = User.objects.get(username="carol")
    assert not carol.preferences.exists()
    assert carol.password == "htpasswd_md5$$apr1$Pt4q9Jw2$2WVPk59rEyCTb3G5D5ZiY/"


def test_passwords_from_htpasswd(output, settings):
    settings.PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher",
        *HTPASSWD_HASHERS,
    ]
    for username, password in (
        ("joe", "joepass"),
        ("admin", "adminpw"),
        ("alice", "alicepass"),
        ("carol", "carolpw"),
    ):
        user = User.objects.get(username=username)
        assert user.check_password(password), username
    assert User.objects.get(username="joe").password.startswith("md5$")  # upgraded
    if importlib.util.find_spec("bcrypt") is None:
        assert not User.objects.get(username="erin").has_usable_password()
        assert "bcrypt hashes need the bcrypt package" in output
    assert not User.objects.filter(username="dave").exists()
    assert "1 user of the htpasswd file never logged in" in output
    assert "line 8 (frank) looks like an htdigest entry" in output


def test_without_htpasswd_passwords_are_unusable(trac_env, tracjo_env):
    output = run(trac_env)
    assert not User.objects.get(username="joe").has_usable_password()
    # A password kept in the session is used anyway.
    assert User.objects.get(username="carol").has_usable_password()
    assert "1 account got their password from the password attribute" in output


def test_bcrypt_hashes_with_the_library(trac_env, tracjo_env, monkeypatch):
    from tracjo.accounts.hashers import HtpasswdBCryptPasswordHasher

    monkeypatch.setattr(HtpasswdBCryptPasswordHasher, "is_available", lambda: True)
    output = run(trac_env, "--htpasswd", HTPASSWD)
    assert User.objects.get(username="erin").password == (
        "htpasswd_bcrypt$$2y$05$.013xRRAMw9oIJs8l13ZyeEkCBrNdvPZL65pAVThFnAHUo0RfB7K."
    )
    assert "bcrypt hashes need" not in output


def test_ignore_auth_case(trac_env, tracjo_env, tmp_path, settings):
    settings.PASSWORD_HASHERS = HTPASSWD_HASHERS
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8")
    text = text.replace("ignore_auth_case = disabled", "ignore_auth_case = enabled")
    ini.write_text(text, encoding="utf-8")
    htpasswd = tmp_path / "htpasswd"
    htpasswd.write_text("JOE:$apr1$HP$JJwSmkVP5vxr2WfFuPG79.\n", encoding="utf-8")
    run(trac_env, "--htpasswd", htpasswd)
    assert User.objects.get(username="joe").check_password("joepass")


def test_existing_accounts_are_completed(trac_env, tracjo_env):
    joe = User.objects.create_user("joe", password="mine")
    joe.preferences.create(name="tz", value="UTC")

    output = run(trac_env, "--htpasswd", HTPASSWD)

    joe.refresh_from_db()
    assert joe.check_password("mine")
    assert joe.name == "Joe Bloggs"
    assert dict(joe.preferences.values_list("name", "value")) == {
        "language": "fr",
        "tz": "UTC",
        "wiki_editor_height": "30",
    }
    assert "1 account existed already and were completed: joe." in output


# -- configuration


def test_configuration(output):
    stored = {(row.section, row.name): row.value for row in ConfigOption.objects.all()}
    assert stored["project", "name"] == "Imported Project"
    assert stored["ticket-custom", "estimate.label"] == "Estimate"
    assert stored["timeline", "default_daysback"] == "14"
    assert stored["authz_policy", "authz_file"] == "authz.conf"
    # The options of plugins are kept.
    assert stored["mytracplugin", "colour"] == "blue"
    # Values equal to Tracjo's defaults are not stored.
    assert ("ticket", "default_priority") not in stored
    assert ("notification", "smtp_server") not in stored
    assert config.get("ticket", "default_priority") == "major"
    assert "options imported from" in output
    assert "equal to Tracjo's defaults were not stored" in output
    assert "Sections that no Tracjo component reads, imported as they are: " in output
    assert "[mytracplugin]." in output


def test_options_that_are_settings_are_not_imported(output):
    assert not ConfigOption.objects.filter(section="trac", name="database").exists()
    assert not ConfigOption.objects.filter(name="secure_cookies").exists()
    assert not ConfigOption.objects.filter(name="auth_cookie_lifetime").exists()
    assert not ConfigOption.objects.filter(section="inherit").exists()
    assert "[trac] database = sqlite:db/trac.db  ->  DATABASES" in output
    assert "[trac] secure_cookies = enabled  ->  SESSION_COOKIE_SECURE" in output
    assert "[trac] auth_cookie_lifetime = 3600  ->  SESSION_COOKIE_AGE" in output


def test_database_password_is_masked(trac_env, tracjo_env):
    url = "postgres://trac:secret@localhost/trac"
    assert mask_url(url) == "postgres://trac:***@localhost/trac"
    assert mask_url("sqlite:db/trac.db") == "sqlite:db/trac.db"
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8").replace("sqlite:db/trac.db", url)
    ini.write_text(text, encoding="utf-8")
    with pytest.raises(CommandError) as excinfo:  # no PostgreSQL here
        run(trac_env)
    message = str(excinfo.value)
    assert "Cannot open the Trac database postgres://trac:***@localhost/trac" in (
        message
    )
    assert "secret" not in message


def test_options_of_trac_only_are_not_imported(trac_env, tracjo_env):
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8").replace("timeout = 20", "timeout = 60")
    ini.write_text(text, encoding="utf-8")
    output = run(trac_env)
    assert (
        "Options of Trac that Tracjo has no use for, not imported: [sqlite] "
        "extensions, [trac] auto_reload, [trac] backup_dir, [trac] debug_sql, "
        "[trac] timeout = 60."
    ) in output
    assert not ConfigOption.objects.filter(name="timeout").exists()
    assert not ConfigOption.objects.filter(section="sqlite").exists()


def test_component_rules(output):
    rules = dict(
        ConfigOption.objects.filter(section="components").values_list("name", "value")
    )
    assert rules == {
        "mytracplugin.*": "enabled",
        "tracjo.accounts.api.loginmodule": "enabled",
        "tracjo.contrib.perm.authz_policy.*": "enabled",
        "tracjo.contrib.ticket.deleter.*": "enabled",
        "tracjo.contrib.versioncontrol.git.*": "enabled",
    }
    assert (
        "tracopt.versioncontrol.git.* -> tracjo.contrib.versioncontrol.git.* = enabled"
    ) in output
    assert "trac.web.auth.loginmodule -> tracjo.accounts.api.LoginModule" in output
    assert "trac.db.mysql_backend.* = disabled: no counterpart in Tracjo" in output
    assert "mytracplugin.* = enabled: not Trac's (a plugin?), kept" in output


def test_component_rules_enable_components(output):
    from tracjo.contrib.versioncontrol.git.git_fs import GitConnector
    from tracjo.core.components import registry

    assert registry.is_enabled(GitConnector)


@pytest.mark.parametrize(
    ("initial", "expected"),
    [("45", None), ("21", None), ("20", "no"), (None, "no")],
)
def test_preserve_newlines(trac_env, tracjo_env, initial, expected):
    if initial is None:
        trac_sql(trac_env, "DELETE FROM system WHERE name='initial_database_version'")
    else:
        trac_sql(
            trac_env,
            "UPDATE system SET value=? WHERE name='initial_database_version'",
            (initial,),
        )
    output = run(trac_env)
    stored = ConfigOption.objects.filter(section="ticket", name="preserve_newlines")
    assert stored.values_list("value", flat=True).first() == expected
    assert ("preserve_newlines set to 'no'" in output) is (expected is not None)


def test_preserve_newlines_set_explicitly(trac_env, tracjo_env):
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8")
    ini.write_text(
        text.replace("preserve_newlines = default", "preserve_newlines = yes"),
        encoding="utf-8",
    )
    trac_sql(
        trac_env, "UPDATE system SET value='20' WHERE name='initial_database_version'"
    )
    run(trac_env)
    assert config.get("ticket", "preserve_newlines") == "yes"


def test_options_naming_missing_components_are_reported(trac_env, tracjo_env):
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8").replace(
        "permission_policies = DefaultWikiPolicy,",
        "permission_policies = TagsPolicy, DefaultWikiPolicy,",
    )
    ini.write_text(text, encoding="utf-8")
    output = run(trac_env)
    assert "[trac] permission_policies: Cannot find an implementation" in output
    assert "TagsPolicy" in output


# -- component names


@pytest.mark.parametrize("target", sorted(filter(None, TRAC_MODULES.values())))
def test_module_table_targets_exist(target):
    assert importlib.util.find_spec(target) is not None


#: Every component of Trac 1.6 and tracopt, and what its name maps to:
#: a Tracjo component, or `None` when Tracjo has no such component.
TRAC_COMPONENTS = [
    ("trac.about.AboutModule", "tracjo.web.about.AboutModule"),
    ("trac.admin.api.AdminCommandManager", None),
    (
        "trac.admin.console.TracAdminHelpMacro",
        "tracjo.admin.console.TracAdminHelpMacro",
    ),
    ("trac.admin.web_ui.AdminModule", "tracjo.admin.web_ui.AdminModule"),
    ("trac.admin.web_ui.BasicsAdminPanel", "tracjo.admin.web_ui.BasicsAdminPanel"),
    ("trac.admin.web_ui.LoggingAdminPanel", "tracjo.admin.web_ui.LoggingAdminPanel"),
    (
        "trac.admin.web_ui.PermissionAdminPanel",
        "tracjo.admin.web_ui.PermissionAdminPanel",
    ),
    ("trac.admin.web_ui.PluginAdminPanel", "tracjo.admin.web_ui.PluginAdminPanel"),
    ("trac.attachment.AttachmentAdmin", None),
    ("trac.attachment.AttachmentModule", "tracjo.attachments.web_ui.AttachmentModule"),
    (
        "trac.attachment.LegacyAttachmentPolicy",
        "tracjo.attachments.api.LegacyAttachmentPolicy",
    ),
    ("trac.cache.CacheManager", None),
    ("trac.config.ConfigurationAdmin", None),
    ("trac.db.api.DatabaseManager", None),
    ("trac.db.mysql_backend.MySQLConnector", None),
    ("trac.db.sqlite_backend.SQLiteConnector", None),
    ("trac.env.Environment", None),
    ("trac.env.EnvironmentAdmin", None),
    ("trac.mimeview.api.ImageRenderer", "tracjo.mimeview.api.ImageRenderer"),
    (
        "trac.mimeview.api.LineNumberAnnotator",
        "tracjo.mimeview.api.LineNumberAnnotator",
    ),
    ("trac.mimeview.api.Mimeview", "tracjo.mimeview.api.Mimeview"),
    ("trac.mimeview.api.PlainTextRenderer", "tracjo.mimeview.api.PlainTextRenderer"),
    ("trac.mimeview.api.WikiTextRenderer", "tracjo.mimeview.api.WikiTextRenderer"),
    ("trac.mimeview.patch.PatchRenderer", "tracjo.mimeview.patch.PatchRenderer"),
    (
        "trac.mimeview.pygments.PygmentsRenderer",
        "tracjo.mimeview.pygments.PygmentsRenderer",
    ),
    (
        "trac.mimeview.rst.ReStructuredTextRenderer",
        "tracjo.mimeview.rst.ReStructuredTextRenderer",
    ),
    ("trac.mimeview.txtl.TextileRenderer", "tracjo.mimeview.txtl.TextileRenderer"),
    (
        "trac.notification.api.NotificationSystem",
        "tracjo.notification.api.NotificationSystem",
    ),
    (
        "trac.notification.mail.AlwaysEmailSubscriber",
        "tracjo.notification.mail.AlwaysEmailSubscriber",
    ),
    (
        "trac.notification.mail.EmailDistributor",
        "tracjo.notification.mail.EmailDistributor",
    ),
    (
        "trac.notification.mail.FromAuthorEmailDecorator",
        "tracjo.notification.mail.FromAuthorEmailDecorator",
    ),
    (
        "trac.notification.mail.SendmailEmailSender",
        "tracjo.notification.mail.SendmailEmailSender",
    ),
    (
        "trac.notification.mail.SessionEmailResolver",
        "tracjo.notification.mail.SessionEmailResolver",
    ),
    (
        "trac.notification.mail.SmtpEmailSender",
        "tracjo.notification.mail.SmtpEmailSender",
    ),
    (
        "trac.notification.prefs.NotificationPreferences",
        "tracjo.notification.prefs.NotificationPreferences",
    ),
    (
        "trac.notification.prefs.SubscriberListMacro",
        "tracjo.notification.prefs.SubscriberListMacro",
    ),
    (
        "trac.perm.DefaultPermissionGroupProvider",
        "tracjo.perm.api.DefaultPermissionGroupProvider",
    ),
    ("trac.perm.DefaultPermissionPolicy", "tracjo.perm.api.DefaultPermissionPolicy"),
    ("trac.perm.DefaultPermissionStore", "tracjo.perm.api.DefaultPermissionStore"),
    ("trac.perm.PermissionAdmin", None),
    ("trac.perm.PermissionSystem", "tracjo.perm.api.PermissionSystem"),
    (
        "trac.prefs.web_ui.AdvancedPreferencePanel",
        "tracjo.prefs.web_ui.AdvancedPreferencePanel",
    ),
    (
        "trac.prefs.web_ui.GeneralPreferencePanel",
        "tracjo.prefs.web_ui.GeneralPreferencePanel",
    ),
    (
        "trac.prefs.web_ui.LocalizationPreferencePanel",
        "tracjo.prefs.web_ui.LocalizationPreferencePanel",
    ),
    ("trac.prefs.web_ui.PreferencesModule", "tracjo.prefs.web_ui.PreferencesModule"),
    (
        "trac.prefs.web_ui.UserInterfacePreferencePanel",
        "tracjo.prefs.web_ui.UserInterfacePreferencePanel",
    ),
    ("trac.resource.ResourceSystem", "tracjo.core.resource.ResourceSystem"),
    ("trac.search.web_ui.SearchModule", "tracjo.search.web_ui.SearchModule"),
    (
        "trac.ticket.admin.ComponentAdminPanel",
        "tracjo.tickets.admin.ComponentAdminPanel",
    ),
    (
        "trac.ticket.admin.MilestoneAdminPanel",
        "tracjo.tickets.admin.MilestoneAdminPanel",
    ),
    ("trac.ticket.admin.PriorityAdminPanel", "tracjo.tickets.admin.PriorityAdminPanel"),
    (
        "trac.ticket.admin.ResolutionAdminPanel",
        "tracjo.tickets.admin.ResolutionAdminPanel",
    ),
    ("trac.ticket.admin.SeverityAdminPanel", "tracjo.tickets.admin.SeverityAdminPanel"),
    ("trac.ticket.admin.TicketAdmin", "tracjo.tickets.admin.TicketAdmin"),
    (
        "trac.ticket.admin.TicketTypeAdminPanel",
        "tracjo.tickets.admin.TicketTypeAdminPanel",
    ),
    ("trac.ticket.admin.VersionAdminPanel", "tracjo.tickets.admin.VersionAdminPanel"),
    ("trac.ticket.api.TicketSystem", "tracjo.tickets.api.TicketSystem"),
    ("trac.ticket.batch.BatchModifyModule", "tracjo.tickets.batch.BatchModifyModule"),
    (
        "trac.ticket.default_workflow.ConfigurableTicketWorkflow",
        "tracjo.tickets.default_workflow.ConfigurableTicketWorkflow",
    ),
    (
        "trac.ticket.default_workflow.WorkflowMacro",
        "tracjo.tickets.default_workflow.WorkflowMacro",
    ),
    ("trac.ticket.model.MilestoneCache", "tracjo.tickets.models.MilestoneCache"),
    (
        "trac.ticket.notification.CarbonCopySubscriber",
        "tracjo.tickets.notification.CarbonCopySubscriber",
    ),
    (
        "trac.ticket.notification.NewTicketSubscriber",
        "tracjo.tickets.notification.NewTicketSubscriber",
    ),
    (
        "trac.ticket.notification.TicketAttachmentNotifier",
        "tracjo.tickets.notification.TicketAttachmentNotifier",
    ),
    (
        "trac.ticket.notification.TicketFormatter",
        "tracjo.tickets.notification.TicketFormatter",
    ),
    (
        "trac.ticket.notification.TicketNotificationSystem",
        "tracjo.tickets.notification.TicketNotificationSystem",
    ),
    (
        "trac.ticket.notification.TicketOwnerSubscriber",
        "tracjo.tickets.notification.TicketOwnerSubscriber",
    ),
    (
        "trac.ticket.notification.TicketPreviousUpdatersSubscriber",
        "tracjo.tickets.notification.TicketPreviousUpdatersSubscriber",
    ),
    (
        "trac.ticket.notification.TicketReporterSubscriber",
        "tracjo.tickets.notification.TicketReporterSubscriber",
    ),
    (
        "trac.ticket.notification.TicketUpdaterSubscriber",
        "tracjo.tickets.notification.TicketUpdaterSubscriber",
    ),
    ("trac.ticket.query.QueryModule", "tracjo.tickets.query.QueryModule"),
    ("trac.ticket.query.TicketQueryMacro", "tracjo.tickets.query.TicketQueryMacro"),
    ("trac.ticket.report.ReportModule", "tracjo.tickets.report.ReportModule"),
    (
        "trac.ticket.roadmap.DefaultTicketGroupStatsProvider",
        "tracjo.tickets.roadmap.DefaultTicketGroupStatsProvider",
    ),
    ("trac.ticket.roadmap.MilestoneModule", "tracjo.tickets.roadmap.MilestoneModule"),
    ("trac.ticket.roadmap.RoadmapModule", "tracjo.tickets.roadmap.RoadmapModule"),
    (
        "trac.ticket.web_ui.DefaultTicketPolicy",
        "tracjo.tickets.web_ui.DefaultTicketPolicy",
    ),
    ("trac.ticket.web_ui.TicketModule", "tracjo.tickets.web_ui.TicketModule"),
    ("trac.timeline.web_ui.TimelineModule", "tracjo.timeline.web_ui.TimelineModule"),
    (
        "trac.versioncontrol.admin.RepositoryAdminPanel",
        "tracjo.versioncontrol.admin.RepositoryAdminPanel",
    ),
    (
        "trac.versioncontrol.admin.VersionControlAdmin",
        "tracjo.versioncontrol.admin.VersionControlAdmin",
    ),
    (
        "trac.versioncontrol.api.DbRepositoryProvider",
        "tracjo.versioncontrol.api.DbRepositoryProvider",
    ),
    (
        "trac.versioncontrol.api.RepositoryManager",
        "tracjo.versioncontrol.api.RepositoryManager",
    ),
    (
        "trac.versioncontrol.svn_authz.AuthzSourcePolicy",
        "tracjo.versioncontrol.svn_authz.AuthzSourcePolicy",
    ),
    (
        "trac.versioncontrol.web_ui.browser.BrowserModule",
        "tracjo.versioncontrol.web_ui.browser.BrowserModule",
    ),
    (
        "trac.versioncontrol.web_ui.browser.DefaultPropertyRenderer",
        "tracjo.versioncontrol.web_ui.browser.DefaultPropertyRenderer",
    ),
    (
        "trac.versioncontrol.web_ui.browser.WikiPropertyRenderer",
        "tracjo.versioncontrol.web_ui.browser.WikiPropertyRenderer",
    ),
    (
        "trac.versioncontrol.web_ui.changeset.AnyDiffModule",
        "tracjo.versioncontrol.web_ui.changeset.AnyDiffModule",
    ),
    (
        "trac.versioncontrol.web_ui.changeset.ChangesetModule",
        "tracjo.versioncontrol.web_ui.changeset.ChangesetModule",
    ),
    (
        "trac.versioncontrol.web_ui.changeset.DefaultPropertyDiffRenderer",
        "tracjo.versioncontrol.web_ui.changeset.DefaultPropertyDiffRenderer",
    ),
    (
        "trac.versioncontrol.web_ui.log.LogModule",
        "tracjo.versioncontrol.web_ui.log.LogModule",
    ),
    ("trac.web.auth.LoginModule", "tracjo.accounts.api.LoginModule"),
    ("trac.web.chrome.Chrome", "tracjo.web.chrome.Chrome"),
    ("trac.web.main.RequestDispatcher", "tracjo.web.main.RequestDispatcher"),
    ("trac.web.session.SessionAdmin", None),
    ("trac.wiki.admin.WikiAdmin", "tracjo.wiki.admin.WikiAdmin"),
    ("trac.wiki.api.WikiSystem", "tracjo.wiki.api.WikiSystem"),
    (
        "trac.wiki.intertrac.InterTracDispatcher",
        "tracjo.wiki.intertrac.InterTracDispatcher",
    ),
    ("trac.wiki.interwiki.InterWikiMap", "tracjo.wiki.interwiki.InterWikiMap"),
    ("trac.wiki.macros.ImageMacro", "tracjo.wiki.macros.ImageMacro"),
    ("trac.wiki.macros.KnownMimeTypesMacro", "tracjo.wiki.macros.KnownMimeTypesMacro"),
    ("trac.wiki.macros.MacroListMacro", "tracjo.wiki.macros.MacroListMacro"),
    ("trac.wiki.macros.PageOutlineMacro", "tracjo.wiki.macros.PageOutlineMacro"),
    ("trac.wiki.macros.RecentChangesMacro", "tracjo.wiki.macros.RecentChangesMacro"),
    ("trac.wiki.macros.TitleIndexMacro", "tracjo.wiki.macros.TitleIndexMacro"),
    ("trac.wiki.macros.TracGuideTocMacro", "tracjo.wiki.macros.TracGuideTocMacro"),
    ("trac.wiki.macros.TracIniMacro", "tracjo.wiki.macros.TracIniMacro"),
    ("trac.wiki.parser.WikiParser", "tracjo.wiki.parser.WikiParser"),
    ("trac.wiki.web_api.WikiRenderer", "tracjo.wiki.web_api.WikiRenderer"),
    ("trac.wiki.web_ui.DefaultWikiPolicy", "tracjo.wiki.web_ui.DefaultWikiPolicy"),
    ("trac.wiki.web_ui.WikiModule", "tracjo.wiki.web_ui.WikiModule"),
    (
        "tracopt.perm.authz_policy.AuthzPolicy",
        "tracjo.contrib.perm.authz_policy.AuthzPolicy",
    ),
    (
        "tracopt.perm.config_perm_provider.ExtraPermissionsProvider",
        "tracjo.contrib.perm.config_perm_provider.ExtraPermissionsProvider",
    ),
    (
        "tracopt.ticket.clone.TicketCloneButton",
        "tracjo.contrib.ticket.clone.TicketCloneButton",
    ),
    (
        "tracopt.ticket.commit_updater.CommitTicketReferenceMacro",
        "tracjo.contrib.ticket.commit_updater.CommitTicketReferenceMacro",
    ),
    (
        "tracopt.ticket.commit_updater.CommitTicketUpdater",
        "tracjo.contrib.ticket.commit_updater.CommitTicketUpdater",
    ),
    (
        "tracopt.ticket.deleter.TicketDeleter",
        "tracjo.contrib.ticket.deleter.TicketDeleter",
    ),
    (
        "tracopt.versioncontrol.git.git_fs.CsetPropertyRenderer",
        "tracjo.contrib.versioncontrol.git.git_fs.CsetPropertyRenderer",
    ),
    (
        "tracopt.versioncontrol.git.git_fs.GitConnector",
        "tracjo.contrib.versioncontrol.git.git_fs.GitConnector",
    ),
    (
        "tracopt.versioncontrol.git.git_fs.GitwebProjectsRepositoryProvider",
        "tracjo.contrib.versioncontrol.git.git_fs.GitwebProjectsRepositoryProvider",
    ),
    (
        "tracopt.versioncontrol.svn.svn_fs.SubversionConnector",
        "tracjo.contrib.versioncontrol.svn.svn_fs.SubversionConnector",
    ),
    (
        "tracopt.versioncontrol.svn.svn_prop.SubversionMergePropertyDiffRenderer",
        "tracjo.contrib.versioncontrol.svn.svn_prop.SubversionMergePropertyDiffRenderer",
    ),
    (
        "tracopt.versioncontrol.svn.svn_prop.SubversionMergePropertyRenderer",
        "tracjo.contrib.versioncontrol.svn.svn_prop.SubversionMergePropertyRenderer",
    ),
    (
        "tracopt.versioncontrol.svn.svn_prop.SubversionPropertyRenderer",
        "tracjo.contrib.versioncontrol.svn.svn_prop.SubversionPropertyRenderer",
    ),
]


@pytest.mark.parametrize(("trac_name", "tracjo_name"), TRAC_COMPONENTS)
def test_every_trac_component_maps(trac_name, tracjo_name):
    new_name, status = map_component_rule(trac_name.lower())
    if tracjo_name is None:
        assert status in ("unknown", "dropped")
    else:
        assert status == "mapped"
        assert new_name.lower() == tracjo_name.lower()


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ("trac.ticket.report.*", ("tracjo.tickets.report.*", "mapped")),
        ("trac.wiki.*", ("tracjo.wiki.*", "mapped")),
        ("trac.wiki", ("tracjo.wiki", "mapped")),
        ("trac.*", ("tracjo.*", "mapped")),
        ("tracopt.*", ("tracjo.contrib.*", "mapped")),
        (
            "tracopt.versioncontrol.git.*",
            ("tracjo.contrib.versioncontrol.git.*", "mapped"),
        ),
        (
            "tracopt.versioncontrol.git.pygit.*",
            ("tracjo.contrib.versioncontrol.git.PyGIT.*", "mapped"),
        ),
        ("trac.attachment.*", ("tracjo.attachments.*", "mapped")),
        ("trac.web.auth.*", ("tracjo.accounts.api.*", "mapped")),
        (
            "Trac.Ticket.Roadmap.MilestoneModule",
            ("tracjo.tickets.roadmap.MilestoneModule", "mapped"),
        ),
        ("trac.db.*", (None, "dropped")),
        ("trac.db.postgres_backend.*", (None, "dropped")),
        ("trac.admin.console.*", ("tracjo.admin.console.*", "mapped")),
        ("trac.ticket.nosuchmodule", ("trac.ticket.nosuchmodule", "unknown")),
        ("tracopt.mimeview.php.*", ("tracopt.mimeview.php.*", "unknown")),
        ("tractags.*", ("tractags.*", "plugin")),
        ("tracext.git.*", ("tracext.git.*", "plugin")),
        ("tracopt_like_plugin.x", ("tracopt_like_plugin.x", "plugin")),
    ],
)
def test_component_rule_examples(rule, expected):
    assert map_component_rule(rule) == expected


# -- files


def test_attachments_are_copied(output, tracjo_env):
    attachment = Attachment.fetch("ticket", 3, "screenshot.png")
    assert attachment.size == len(PNG)
    assert attachment.author == "admin"
    assert attachment.path.startswith(get_attachments_dir())
    assert Path(attachment.path).read_bytes() == PNG
    assert Path(Attachment.fetch("wiki", "Notes", "notes.txt").path).is_file()
    plan = Attachment.fetch("milestone", "milestone1", "plan.txt")
    assert Path(plan.path).read_bytes() == b"The plan\n"
    assert "3 attachment files (86 bytes) copied to" in output


def test_missing_attachment_files_are_reported(trac_env, tracjo_env):
    path = next((trac_env / "files" / "attachments" / "wiki").rglob("*.txt"))
    path.unlink()
    output = run(trac_env)
    assert "1 attachment without a file in the Trac environment: " in output
    assert "wiki:Notes:notes.txt" in output


def test_site_files(output, tracjo_env):
    assert (tracjo_env / "htdocs" / "style.css").read_text() == (
        "body { color: #333; }\n"
    )
    assert (tracjo_env / "htdocs" / "images" / "logo.png").read_bytes() == PNG
    assert "${href.chrome" in (tracjo_env / "templates/trac/site_head.html").read_text()
    assert not (tracjo_env / "templates" / "trac" / "site_head.html.sample").exists()
    assert not (tracjo_env / "templates" / "site_head.html").exists()
    assert "Trac's site templates (site_head.html) are Jinja2 templates" in output
    assert "1 site template copied to" in output
    assert "2 files of htdocs" in output


def test_configuration_files_are_copied(output, tracjo_env, trac_env):
    authz = tracjo_env / "conf" / "authz.conf"
    assert authz.read_text() == (trac_env / "conf" / "authz.conf").read_text()
    assert "authz.conf ([authz_policy] authz_file) copied to" in output
    assert config.getpath("authz_policy", "authz_file") == str(authz.resolve())


def test_absolute_configuration_paths(trac_env, tracjo_env):
    ini = trac_env / "conf" / "trac.ini"
    text = ini.read_text(encoding="utf-8").replace(
        "authz_file = authz.conf", f"authz_file = {trac_env / 'conf' / 'authz.conf'}"
    )
    ini.write_text(text, encoding="utf-8")
    output = run(trac_env)
    assert "is in the Trac environment: copy the file and change the option" in output
    assert not (tracjo_env / "conf" / "authz.conf").exists()


def test_plugins_are_listed(output):
    assert "Plugins (Trac plugins do not work with Tracjo): mytracplugin.py." in output


# -- end to end


def test_imported_site_works(output, client, settings):
    settings.PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher",
        *HTPASSWD_HASHERS,
    ]

    response = client.get("/ticket/1")
    assert response.status_code == 200
    content = response.content.decode()
    assert "First ticket" in content
    assert "Looks good." in content
    assert "Estimate" in content

    response = client.get("/wiki/Notes")
    assert response.status_code == 200
    assert "Third version: Ünïcödé." in response.content.decode()
    response = client.get("/wiki/Notes", {"version": "1"})
    assert "First version." in response.content.decode()

    response = client.get("/report/9")
    assert response.status_code == 200
    assert "My open tickets" in response.content.decode()

    response = client.get("/raw-attachment/ticket/3/screenshot.png")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == PNG

    response = client.get("/milestone/milestone1")
    assert response.status_code == 200
    assert "The first milestone" in response.content.decode()

    response = client.post("/login", {"username": "joe", "password": "wrong"})
    assert response.status_code == 200  # the form again
    response = client.post("/login", {"username": "joe", "password": "joepass"})
    assert response.status_code == 302
    response = client.get("/prefs")
    assert response.status_code == 200
    assert "Joe Bloggs" in response.content.decode()
    joe = User.objects.get(username="joe")
    assert joe.password.startswith("md5$")  # Django's hasher from now on
    assert joe.last_login.timestamp() > 1704110400
