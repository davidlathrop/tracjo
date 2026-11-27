"""The administration of the environment (ported from ``trac.env``,
``EnvironmentAdmin``, and from the backup methods of Trac's database
connectors).

The commands ``hotcopy``, ``upgrade``, ``deploy`` and ``convert_db`` of
``tracjo-admin`` are built on these functions:

- `get_migration_plan` and `needs_upgrade` tell whether the database schema
  is up to date, which is what Trac's ``Environment.needs_upgrade`` checks;
- `backup_database` writes a backup of the database as Trac's connectors
  do: with the SQLite backup API, ``pg_dump`` or ``mysqldump``.
"""

import os
import sqlite3
import subprocess
import time
from pathlib import Path

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connections

import tracjo
from tracjo.core.components import Component
from tracjo.core.config import Option
from tracjo.core.exceptions import TracError
from tracjo.utils.text import exception_to_unicode, to_unicode
from tracjo.utils.translation import _

__all__ = [
    "EnvironmentAdmin",
    "backup_database",
    "backup_file_name",
    "database_scheme",
    "get_migration_plan",
    "is_initialized",
    "needs_upgrade",
    "sqlite_database_path",
]

#: The connection string schemes of Trac, by Django database vendor: Trac
#: names its backup files after them.
SCHEMES = {"sqlite": "sqlite", "postgresql": "postgres", "mysql": "mysql"}


class EnvironmentAdmin(Component):
    """Declares the options of the database backups (in Trac, they belong
    to ``DatabaseManager`` and to the PostgreSQL and MySQL connectors)."""

    required = True

    backup_dir = Option(
        "trac",
        "backup_dir",
        "db",
        """Database backup location""",
    )

    pg_dump_path = Option(
        "trac",
        "pg_dump_path",
        "pg_dump",
        """Location of pg_dump for Postgres database backups""",
    )

    mysqldump_path = Option(
        "trac",
        "mysqldump_path",
        "mysqldump",
        """Location of mysqldump for MySQL database backups""",
    )


# -- the database schema


def get_migration_plan(using=DEFAULT_DB_ALIAS):
    """Return the migrations that have not been applied to the database,
    as `MigrationExecutor.migration_plan` lists them."""
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connections[using])
    return executor.migration_plan(executor.loader.graph.leaf_nodes())


def needs_upgrade(using=DEFAULT_DB_ALIAS):
    """Return whether the database schema needs to be upgraded."""
    return bool(get_migration_plan(using))


def is_initialized(using=DEFAULT_DB_ALIAS):
    """Return whether migrations have ever been applied to the database:
    false before ``initenv``."""
    from django.db.migrations.recorder import MigrationRecorder

    recorder = MigrationRecorder(connections[using])
    return recorder.has_table() and bool(recorder.applied_migrations())


# -- database backups


def database_scheme(using=DEFAULT_DB_ALIAS):
    """Return the scheme of the database's connection string in Trac's
    terms: ``sqlite``, ``postgres`` or ``mysql``."""
    vendor = connections[using].vendor
    return SCHEMES.get(vendor, vendor)


def sqlite_database_path(using=DEFAULT_DB_ALIAS):
    """Return the absolute path of the SQLite database file, or `None` if
    the database is not an SQLite file (another backend, or an in-memory
    database)."""
    connection = connections[using]
    if connection.vendor != "sqlite" or connection.is_in_memory_db():
        return None
    return Path(connection.settings_dict["NAME"]).resolve()


def backup_file_name(using=DEFAULT_DB_ALIAS):
    """Return the default name of a backup of the database, as Trac names
    the backups it makes before an upgrade: ``<scheme>.<version>.<time>
    .bak``, the version being Tracjo's."""
    return f"{database_scheme(using)}.{tracjo.__version__}.{int(time.time())}.bak"


def default_backup_dir():
    """Return the ``[trac] backup_dir`` directory, made absolute."""
    backup_dir = Path(EnvironmentAdmin().backup_dir)
    if not backup_dir.is_absolute():
        backup_dir = Path(settings.TRACJO_ENV_DIR) / backup_dir
    return backup_dir


def backup_database(dest=None, using=DEFAULT_DB_ALIAS):
    """Write a backup of the database and return the path of the file
    written (Trac's ``DatabaseManager.backup``).

    Without `dest`, the backup goes to the ``[trac] backup_dir`` directory,
    named by `backup_file_name`. SQLite databases are copied with the
    SQLite backup API, which gives a consistent copy even while the
    database is in use; PostgreSQL databases are dumped by ``pg_dump``
    (``[trac] pg_dump_path``) to a gzipped SQL file, whose name is `dest`
    followed by ``.gz``; MySQL databases by ``mysqldump`` (``[trac]
    mysqldump_path``). Failures raise `TracError`.
    """
    if not dest:
        dest = default_backup_dir() / backup_file_name(using)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    connection = connections[using]
    if connection.vendor == "sqlite":
        written = _backup_sqlite(using, dest)
    elif connection.vendor == "postgresql":
        written = _backup_postgresql(connection.settings_dict, dest)
    elif connection.vendor == "mysql":
        written = _backup_mysql(connection.settings_dict, dest)
    else:
        raise TracError(
            _(
                "Backups of %(vendor)s databases are not supported",
                vendor=connection.vendor,
            )
        )
    if not os.path.exists(written):
        raise TracError(_("No destination file created"))
    return written


def _backup_sqlite(using, dest):
    path = sqlite_database_path(using)
    target = sqlite3.connect(dest)
    try:
        if path is None:
            # An in-memory database, which only its own connection sees,
            # maybe in the middle of a transaction, in which the backup API
            # would wait forever: copy it through an SQL dump.
            connection = connections[using]
            connection.ensure_connection()
            target.executescript("\n".join(connection.connection.iterdump()))
        else:
            # A connection of its own, so that the backup does not wait
            # for the transaction that the connection of Django may hold
            # (`hotcopy` locks the database while it copies the files).
            source = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
            try:
                source.backup(target)
            finally:
                source.close()
    except sqlite3.Error as e:
        raise TracError(
            _("Backup of the database failed: %(msg)s", msg=exception_to_unicode(e))
        ) from e
    finally:
        target.close()
    return dest


def _postgresql_schema(settings_dict):
    """Return the schema in the search path that the connection string set
    (``?schema=``), or ``public``."""
    options = settings_dict.get("OPTIONS", {}).get("options", "")
    for word in options.split():
        if word.startswith("search_path="):
            return word.partition("=")[2].split(",")[0] or "public"
    return "public"


def _backup_postgresql(settings_dict, dest):
    pg_dump = EnvironmentAdmin().pg_dump_path
    args = [pg_dump, "-C", "--inserts", "-x", "-Z", "8"]
    if settings_dict.get("USER"):
        args.extend(["-U", settings_dict["USER"]])
    host = settings_dict.get("HOST")
    if host:
        args.extend(["-h", host])
        if "/" not in host:
            args.extend(["-p", str(settings_dict.get("PORT") or "5432")])
    # Need quote for -n (--schema) option
    args.extend(["-n", f'"{_postgresql_schema(settings_dict)}"'])
    dest = f"{dest}.gz"
    args.extend(["-f", dest, settings_dict["NAME"]])
    environ = os.environ.copy()
    if settings_dict.get("PASSWORD"):
        environ["PGPASSWORD"] = str(settings_dict["PASSWORD"])
    _run_dump(pg_dump, args, environ, lambda msg: _("pg_dump failed: %(msg)s", msg=msg))
    return dest


def _backup_mysql(settings_dict, dest):
    mysqldump = EnvironmentAdmin().mysqldump_path
    args = [mysqldump, "--no-defaults"]
    host = settings_dict.get("HOST")
    if host and host.startswith("/"):
        args.extend(["--protocol=socket", "--socket=" + host])
    elif host:
        args.extend(["-h", host])
    if settings_dict.get("PORT"):
        args.extend(["-P", str(settings_dict["PORT"])])
    if settings_dict.get("USER"):
        args.extend(["-u", settings_dict["USER"]])
    options = settings_dict.get("OPTIONS", {})
    if options.get("read_default_file"):  # Must be first
        args.insert(1, "--defaults-file=" + options["read_default_file"])
    if options.get("compress"):
        args.append("--compress")
    args.extend(["-r", str(dest), settings_dict["NAME"]])
    environ = os.environ.copy()
    if settings_dict.get("PASSWORD"):
        environ["MYSQL_PWD"] = str(settings_dict["PASSWORD"])
    _run_dump(
        mysqldump, args, environ, lambda msg: _("mysqldump failed: %(msg)s", msg=msg)
    )
    return dest


def _run_dump(path, args, environ, failed):
    try:
        proc = subprocess.run(
            args, env=environ, stderr=subprocess.PIPE, check=False, close_fds=True
        )
    except OSError as e:
        raise TracError(
            _(
                "Unable to run %(path)s: %(msg)s",
                path=path,
                msg=exception_to_unicode(e),
            )
        ) from e
    if proc.returncode != 0:
        raise TracError(failed(to_unicode(proc.stderr.strip())))
