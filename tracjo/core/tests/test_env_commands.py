"""The environment commands of ``tracjo-admin``: ``deploy``, ``hotcopy``,
``upgrade`` and ``convert_db`` (Trac's ``EnvironmentAdmin``, whose
``deploy`` cases are ``TracAdminDeployTestCase`` of ``trac/tests/env.py``).

The tests run in-process against the test database (in memory), and in
child processes against environments with an SQLite database file, made
by ``tracjo-admin initenv`` once (`template_env`) and copied for each test.
PostgreSQL and MySQL are not available here: only the command lines given
to ``pg_dump`` and ``mysqldump`` are checked.
"""

import io
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.conf.database import parse_database_url
from tracjo.core import env as env_module
from tracjo.core.config import config
from tracjo.core.convert import get_replace_cast, models_to_copy
from tracjo.core.exceptions import TracError
from tracjo.core.management.commands.convert_db import _same_database
from tracjo.utils.datefmt import to_utimestamp
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

ROOT = Path(__file__).resolve().parents[3]


def run(*args, **kwargs):
    out = io.StringIO()
    err = io.StringIO()
    call_command(*args, stdout=out, stderr=err, **kwargs)
    return out.getvalue(), err.getvalue()


@pytest.fixture
def env_dir(tmp_path, settings):
    """An environment directory with a few files, made the current one."""
    path = tmp_path / "env"
    for name in ("conf", "db", "files/attachments/wiki", "htdocs", "log"):
        (path / name).mkdir(parents=True)
    (path / "VERSION").write_text("Tracjo Environment Version 1\n")
    (path / "conf" / "secret_key").write_text("secret\n")
    (path / "files" / "attachments" / "wiki" / "file.txt").write_text("data")
    (path / "log" / "tracjo.log").write_text("log\n")
    settings.TRACJO_ENV_DIR = path
    return path


# -- deploy (Trac's TracAdminDeployTestCase)


def test_deploy(tmp_path):
    target = tmp_path / "www"
    out, _err = run("deploy", str(target))
    assert out.startswith("Copying resources from:\n")
    assert "  tracjo.web\n" in out
    assert "static files copied to" in out
    assert "Creating scripts.\n" in out
    assert "Tracjo does not support CGI and FastCGI" in out
    assert "gunicorn --pythonpath" in out
    assert "TRACJO_SERVE_STATIC = False" in out
    assert (target / "htdocs" / "common" / "js" / "trac.js").is_file()
    assert (target / "htdocs" / "common" / "css" / "trac.css").is_file()
    assert not (target / "cgi-bin" / "trac.cgi").exists()
    for name in ("tracjo_wsgi.py", "tracjo_asgi.py"):
        content = (target / "cgi-bin" / name).read_text()
        assert (
            f'os.environ["TRACJO_ENV_DIR"] = {os.fspath(settings.TRACJO_ENV_DIR)!r}'
            in content
        )
        assert f"= {settings.SETTINGS_MODULE!r}" in content
        compile(content, name, "exec")


def test_deploy_scripts_create_the_application(tmp_path):
    target = tmp_path / "www"
    run("deploy", str(target))
    script = (
        "import runpy, sys\n"
        "for name in ('tracjo_wsgi.py', 'tracjo_asgi.py'):\n"
        "    ns = runpy.run_path(sys.argv[1] + '/' + name)\n"
        "    print(type(ns['application']).__name__)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(target / "cgi-bin")],
        capture_output=True,
        text=True,
        env=_child_environ(),
        cwd=str(ROOT),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "WSGIHandler\nASGIHandler\n"


def test_deploy_twice_updates(tmp_path):
    target = tmp_path / "www"
    run("deploy", str(target))
    out, _err = run("deploy", str(target))
    assert "unmodified" in out


def test_deploy_to_invalid_target_raises_error():
    source = ROOT / "tracjo" / "web" / "static"
    with pytest.raises(CommandError) as excinfo:
        run("deploy", str(source))
    assert str(excinfo.value) == (
        "Resources cannot be deployed to a target directory that is equal to "
        f"or below the source directory '{source}'.\n\nPlease choose a "
        "different target directory and try again."
    )
    assert not (source / "htdocs").exists()


# -- hotcopy


def test_hotcopy(env_dir, tmp_path):
    page = WikiPage.fetch("HotcopyPage")
    page.text = "text"
    page.save_changes("joe", "", datetime.now(UTC))
    dest = tmp_path / "backup"
    out, _err = run("hotcopy", str(dest))
    assert out == (
        f"Hotcopying {env_dir} to {dest} ...\nBacking up database ...\nHotcopy done.\n"
    )
    assert (dest / "conf" / "secret_key").read_text() == "secret\n"
    assert (dest / "files" / "attachments" / "wiki" / "file.txt").read_text() == "data"
    assert (dest / "log" / "tracjo.log").exists()
    # The test database is in memory: its copy goes to db/tracjo.db.
    with sqlite3.connect(dest / "db" / "tracjo.db") as db:
        names = {row[0] for row in db.execute("SELECT name FROM wiki")}
    assert "HotcopyPage" in names


def test_hotcopy_no_database(env_dir, tmp_path):
    dest = tmp_path / "backup"
    out, _err = run("hotcopy", str(dest), "--no-database")
    assert out == f"Hotcopying {env_dir} to {dest} ...\nHotcopy done.\n"
    assert (dest / "conf" / "secret_key").exists()
    assert list((dest / "db").iterdir()) == []


def test_hotcopy_refuses_existing_target(env_dir, tmp_path):
    dest = tmp_path / "backup"
    dest.mkdir()
    with pytest.raises(CommandError) as excinfo:
        run("hotcopy", str(dest))
    assert str(excinfo.value) == f"hotcopy can't overwrite existing '{dest}'"
    assert isinstance(excinfo.value.trac_error, TracError)


def test_hotcopy_inside_the_environment(env_dir):
    dest = env_dir / "backup"
    run("hotcopy", str(dest), "--no-database")
    assert (dest / "conf" / "secret_key").exists()
    assert not (dest / "backup").exists()


def test_hotcopy_through_the_console(env_dir, tmp_path):
    from tracjo.core.management.console import TracjoAdmin

    buffer = io.StringIO()
    admin = TracjoAdmin(stdout=buffer, stderr=buffer)
    dest = tmp_path / "backup"
    dest.mkdir()
    assert admin.onecmd(f"hotcopy {dest}") == 2
    assert (
        buffer.getvalue() == f"TracError: hotcopy can't overwrite existing '{dest}'\n"
    )


def test_postgresql_backup_command_line(monkeypatch, tmp_path):
    calls = []

    def fake_run(args, env, **kwargs):
        calls.append((args, env))
        Path(args[args.index("-f") + 1]).write_text("dump")
        return subprocess.CompletedProcess(args, 0, stderr=b"")

    monkeypatch.setattr(env_module.subprocess, "run", fake_run)
    db = parse_database_url(
        "postgres://joe:pass@db.example.org:5433/trac?schema=tracjo", tmp_path
    )
    written = env_module._backup_postgresql(db, tmp_path / "postgres-db-backup.sql")
    assert written == f"{tmp_path}/postgres-db-backup.sql.gz"
    args, environ = calls[0]
    assert args == [
        "pg_dump",
        "-C",
        "--inserts",
        "-x",
        "-Z",
        "8",
        "-U",
        "joe",
        "-h",
        "db.example.org",
        "-p",
        "5433",
        "-n",
        '"tracjo"',
        "-f",
        written,
        "trac",
    ]
    assert environ["PGPASSWORD"] == "pass"


def test_mysql_backup_command_line(monkeypatch, tmp_path):
    calls = []

    def fake_run(args, env, **kwargs):
        calls.append((args, env))
        Path(args[args.index("-r") + 1]).write_text("dump")
        return subprocess.CompletedProcess(args, 0, stderr=b"")

    monkeypatch.setattr(env_module.subprocess, "run", fake_run)
    db = parse_database_url("mysql://joe:pass@localhost:3307/trac", tmp_path)
    written = env_module._backup_mysql(db, tmp_path / "mysql-db-backup.sql")
    args, environ = calls[0]
    assert args == [
        "mysqldump",
        "--no-defaults",
        "-h",
        "localhost",
        "-P",
        "3307",
        "-u",
        "joe",
        "-r",
        str(written),
        "trac",
    ]
    assert environ["MYSQL_PWD"] == "pass"
    db = parse_database_url(
        "mysql://joe@/trac?unix_socket=/var/run/mysqld.sock", tmp_path
    )
    env_module._backup_mysql(db, tmp_path / "mysql-db-backup.sql")
    assert calls[1][0][2:4] == ["--protocol=socket", "--socket=/var/run/mysqld.sock"]


def test_backup_with_missing_dump_program(tmp_path):
    config.set("trac", "pg_dump_path", str(tmp_path / "no-pg_dump"))
    db = parse_database_url("postgres://joe@localhost/trac", tmp_path)
    with pytest.raises(TracError, match=r"^Unable to run .*no-pg_dump: "):
        env_module._backup_postgresql(db, tmp_path / "backup.sql")


def test_backup_failure_reports_the_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        env_module.subprocess,
        "run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args, 1, stderr=b"access denied\n"
        ),
    )
    db = parse_database_url("mysql://joe@localhost/trac", tmp_path)
    with pytest.raises(TracError, match=r"^mysqldump failed: access denied$"):
        env_module._backup_mysql(db, tmp_path / "backup.sql")


# -- upgrade


def test_upgrade_up_to_date():
    out, _err = run("upgrade")
    assert out == "Database is up to date, no upgrade necessary.\n"


def test_upgrade_backup_failure(monkeypatch):
    monkeypatch.setattr(
        "tracjo.core.management.commands.upgrade.needs_upgrade", lambda: True
    )

    def fail(*args):
        raise TracError("disk full")

    monkeypatch.setattr("tracjo.core.management.commands.upgrade.backup_database", fail)
    out = io.StringIO()
    with pytest.raises(CommandError, match=r"^disk full$"):
        call_command("upgrade", stdout=out, stderr=out)
    assert out.getvalue() == (
        "The pre-upgrade backup failed.\nUse '--no-backup' to upgrade without "
        "doing a backup.\n\n"
    )


def test_upgrade_runs_the_migrations(monkeypatch):
    monkeypatch.setattr(
        "tracjo.core.management.commands.upgrade.needs_upgrade", lambda: True
    )
    backups = []
    monkeypatch.setattr(
        "tracjo.core.management.commands.upgrade.backup_database",
        lambda: backups.append(1) or "x.bak",
    )
    out, _err = run("upgrade", "-b")
    assert backups == []
    assert out == (
        "Upgrade done.\n\n"
        "You may want to upgrade the Trac documentation now by running:\n\n"
        "  tracjo-admin wiki upgrade\n"
    )
    run("upgrade")
    assert backups == [1]


def test_backup_database_default_location(env_dir):
    page = WikiPage.fetch("BackedUp")
    page.text = "text"
    page.save_changes("joe", "", datetime.now(UTC))
    written = env_module.backup_database()
    assert written.parent == env_dir / "db"
    assert written.name.startswith("sqlite.")
    assert written.name.endswith(".bak")
    with sqlite3.connect(written) as db:
        assert db.execute("SELECT count(*) FROM wiki WHERE name='BackedUp'").fetchone()


# -- convert_db


def test_convert_db_refuses_an_existing_sqlite_file(tmp_path):
    target = tmp_path / "exists.db"
    target.write_bytes(b"")
    with pytest.raises(CommandError, match=r"^Database already exists at "):
        run("convert_db", f"sqlite:{target}")


def test_convert_db_invalid_connection_string():
    with pytest.raises(CommandError, match="Unsupported database type: 'oracle'"):
        run("convert_db", "oracle://x/y")


def test_same_database(tmp_path):
    a = parse_database_url("sqlite:db/trac.db", tmp_path)
    b = parse_database_url(f"sqlite:{tmp_path}/db/trac.db", tmp_path)
    c = parse_database_url("sqlite:db/other.db", tmp_path)
    assert _same_database(a, b)
    assert not _same_database(a, c)
    pg1 = parse_database_url("postgres://joe@host/trac", tmp_path)
    pg2 = parse_database_url("postgres://jane:pw@host/trac", tmp_path)
    assert _same_database(pg1, pg2)
    assert not _same_database(pg1, parse_database_url("postgres://h2/trac", tmp_path))


def test_models_to_copy_in_dependency_order():
    order = [model._meta.db_table for model in models_to_copy()]
    assert order.index("django_content_type") < order.index("auth_permission")
    assert order.index("accounts_user") < order.index("accounts_userpreference")
    assert order.index("ticket") < order.index("ticket_change")
    assert order.index("auth_group") < order.index("auth_group_permissions")


def test_replace_cast_in_report_queries():
    replace = get_replace_cast("sqlite", "mysql")
    assert (
        replace("SELECT CAST(p.value AS integer), CAST(t.id AS text) FROM t")
        == "SELECT CAST(p.value AS signed), CAST(t.id AS char) FROM t"
    )
    replace = get_replace_cast("postgresql", "sqlite")
    assert replace("CAST(x AS int) || CAST(y AS bigint)") == (
        "CAST(x AS integer) || CAST(y AS integer)"
    )
    assert get_replace_cast("sqlite", "sqlite") is None


# -- in child processes, with an SQLite database file


def _child_environ(**env):
    environ = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("TRACJO_") and k != "DJANGO_SETTINGS_MODULE"
    }
    environ.update(DJANGO_SETTINGS_MODULE="tracjo.conf.test_settings")
    environ.update(env)
    return environ


def admin(env_dir, *args, **env):
    """Run ``tracjo-admin`` with the production settings on `env_dir`."""
    script = (
        "import sys\nfrom tracjo.console import main\n"
        "main(['tracjo-admin', *sys.argv[1:]])\n"
    )
    environ = _child_environ(
        DJANGO_SETTINGS_MODULE="tracjo.conf.settings",
        TRACJO_ENV_DIR=str(env_dir),
        **env,
    )
    return subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        env=environ,
        cwd=str(ROOT),
        check=False,
    )


@pytest.fixture(scope="module")
def template_env(tmp_path_factory):
    path = tmp_path_factory.mktemp("template") / "env"
    proc = admin(path, "initenv", "Template")
    assert proc.returncode == 0, proc.stderr
    return path


@pytest.fixture
def file_env(template_env, tmp_path):
    path = tmp_path / "env"
    shutil.copytree(template_env, path)
    return path


def test_hotcopy_sqlite_file(file_env, tmp_path):
    assert admin(file_env, "wiki", "rename", "SandBox", "Renamed").returncode == 0
    (file_env / "db" / "tracjo.db-wal").write_bytes(b"")  # not copied
    dest = tmp_path / "backup"
    proc = admin(file_env, "hotcopy", str(dest))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"Hotcopying {file_env} to {dest} ...\nHotcopy done.\n"
    assert sorted(p.name for p in (dest / "db").iterdir()) == ["tracjo.db"]
    with sqlite3.connect(dest / "db" / "tracjo.db") as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        names = {row[0] for row in db.execute("SELECT name FROM wiki")}
    assert "Renamed" in names
    assert "SandBox" not in names
    # The copy is an environment.
    proc = admin(dest, "console", "wiki", "list")
    assert proc.returncode == 0, proc.stderr
    assert "Renamed" in proc.stdout


def test_hotcopy_sqlite_file_outside_the_environment(file_env, tmp_path):
    shutil.move(file_env / "db" / "tracjo.db", tmp_path / "outside.db")
    dest = tmp_path / "backup"
    proc = admin(
        file_env, "hotcopy", str(dest), TRACJO_DATABASE=f"sqlite:{tmp_path}/outside.db"
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == (
        f"Hotcopying {file_env} to {dest} ...\nBacking up database ...\nHotcopy done.\n"
    )
    with sqlite3.connect(dest / "db" / "outside.db") as db:
        assert db.execute("SELECT count(*) FROM wiki").fetchone()[0] > 0


def test_upgrade_sqlite_file(file_env):
    proc = admin(file_env, "migrate", "tickets", "0001", "--verbosity", "0")
    assert proc.returncode == 0, proc.stderr
    proc = admin(file_env, "console", "component", "list")
    assert proc.returncode == 2
    assert proc.stderr.startswith(
        "TracError: The Tracjo environment needs to be upgraded."
    )
    proc = admin(file_env, "upgrade")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("Upgrade done.\n")
    backups = [p for p in (file_env / "db").iterdir() if p.suffix == ".bak"]
    assert len(backups) == 1
    assert backups[0].name.startswith("sqlite.")
    with sqlite3.connect(backups[0]) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
    assert "report" not in tables  # the state before the upgrade
    proc = admin(file_env, "upgrade")
    assert proc.stdout == "Database is up to date, no upgrade necessary.\n"
    assert admin(file_env, "migrate", "tickets", "0001", "-v", "0").returncode == 0
    proc = admin(file_env, "upgrade", "--no-backup")
    assert proc.returncode == 0, proc.stderr
    assert len([p for p in (file_env / "db").iterdir() if p.suffix == ".bak"]) == 1


SEED = """
import django
django.setup()
from datetime import UTC, datetime
from django.contrib.auth import get_user_model
from tracjo.tickets.models import Report
from tracjo.tickets.testing import insert_ticket
when = datetime(2024, 5, 6, 7, 8, 9, 123456, UTC)
ticket = insert_ticket(summary="Converted", when=when)
ticket["summary"] = "Changed"
ticket.save_changes("joe", "a comment", datetime(2024, 5, 7, 1, 2, 3, 654321, UTC))
Report.objects.create(id=42, title="Report 42", query="SELECT CAST(1 AS integer)")
get_user_model().objects.create(
    username="joe", last_login=datetime(2024, 1, 2, 3, 4, 5, 999999, UTC)
)
from django.contrib.sessions.models import Session
Session.objects.create(
    session_key="abcdefgh12345678",
    session_data="data",
    expire_date=datetime(2030, 1, 1, 1, 1, 1, 123456, UTC),
)
from tracjo.versioncontrol.models import RepositoryAttribute
RepositoryAttribute.objects.create(id=1, name="name", value="repo")
RepositoryAttribute.objects.create(id=1, name="dir", value="/srv/repo")
"""

NEW_ROWS = """
import django
django.setup()
from django.contrib.auth import get_user_model
from tracjo.tickets.models import Report, TicketChange
print(Report.objects.create(title="New").id)
print(get_user_model().objects.create(username="new").id)
print(TicketChange.objects.create(ticket_id=1, field="x").id)
"""


def python(env_dir, code, **env):
    environ = _child_environ(
        DJANGO_SETTINGS_MODULE="tracjo.conf.settings",
        TRACJO_ENV_DIR=str(env_dir),
        **env,
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=environ,
        cwd=str(ROOT),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_convert_db_sqlite_to_sqlite(file_env):
    python(file_env, SEED)
    proc = admin(file_env, "convert_db", "sqlite:db/converted.db")
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert out.startswith("Copying tables:\n")
    assert "  ticket_change table... 2 records.\n" in out
    assert "  report table... " in out
    assert "  wiki table... " in out
    assert out.endswith(
        "\nThe data has been copied. Set TRACJO_DATABASE to the new connection "
        "string to use the new database.\n"
    )

    # Every row of every table, as stored: the microseconds of the
    # timestamps included.
    source = sqlite3.connect(file_env / "db" / "tracjo.db")
    target = sqlite3.connect(file_env / "db" / "converted.db")
    try:
        query = (
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT IN ('django_migrations', 'sqlite_sequence')"
        )
        tables = sorted(row[0] for row in source.execute(query))
        assert tables == sorted(row[0] for row in target.execute(query))
        assert {"ticket", "ticket_change", "wiki", "report", "system"} <= set(tables)
        for table in tables:
            select = f'SELECT * FROM "{table}" ORDER BY 1, 2'
            rows = source.execute(select).fetchall()
            assert target.execute(select).fetchall() == rows, table
        times = {row[0] for row in target.execute("SELECT time FROM ticket_change")}
        assert times == {to_utimestamp(datetime(2024, 5, 7, 1, 2, 3, 654321, UTC))}
        assert target.execute("SELECT time FROM ticket").fetchone()[0] == (
            to_utimestamp(datetime(2024, 5, 6, 7, 8, 9, 123456, UTC))
        )
        assert (
            target.execute("SELECT expire_date FROM django_session")
            .fetchone()[0]
            .endswith(".123456")
        )
        assert target.execute("SELECT count(*) FROM repository").fetchone() == (2,)
        (last_login,) = target.execute(
            "SELECT last_login FROM accounts_user WHERE username='joe'"
        ).fetchone()
        assert last_login.endswith(".999999")
        max_ids = {
            table: target.execute(f'SELECT max(id) FROM "{table}"').fetchone()[0]
            for table in ("report", "accounts_user", "ticket_change")
        }
    finally:
        source.close()
        target.close()

    # The sequences continue after the copied keys.
    new_ids = python(file_env, NEW_ROWS, TRACJO_DATABASE="sqlite:db/converted.db")
    assert [int(each) for each in new_ids.split()] == [
        max_ids["report"] + 1,
        max_ids["accounts_user"] + 1,
        max_ids["ticket_change"] + 1,
    ]
    assert max_ids["report"] == 42

    proc = admin(
        file_env, "console", "wiki", "list", TRACJO_DATABASE="sqlite:db/converted.db"
    )
    assert proc.returncode == 0, proc.stderr
    assert "WikiStart" in proc.stdout


def test_convert_db_to_the_same_database(file_env):
    proc = admin(file_env, "convert_db", "sqlite:db/tracjo.db")
    assert proc.returncode == 1
    assert proc.stderr == (
        "Source database and destination database are the same: sqlite:db/tracjo.db\n"
    )
