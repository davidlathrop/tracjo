"""The ``convert_db`` command (Trac's ``EnvironmentAdmin._do_convert_db``,
in-place conversion).

The schema of the new database is created by the migrations, then the rows
of every model are copied to it (`tracjo.core.convert.copy_tables`). Trac
then points ``[trac] database`` to the new database; Tracjo's database is
given by ``TRACJO_DATABASE``, which the command cannot change: it says to
change it.
"""

import os
import sys
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, connections

from tracjo.conf.database import parse_database_url
from tracjo.core.convert import copy_tables
from tracjo.core.env import needs_upgrade
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommand, AdminCommandError, CommandFailed
from tracjo.utils.translation import _

#: The database alias of the new database while it is being filled.
ALIAS = "tracjo_convert_db"


def _same_database(a, b):
    if a["ENGINE"] != b["ENGINE"]:
        return False
    if a["ENGINE"].endswith("sqlite3"):
        if ":memory:" in (a["NAME"], b["NAME"]):
            return a["NAME"] == b["NAME"]
        return Path(a["NAME"]).resolve() == Path(b["NAME"]).resolve()
    return all(
        str(a.get(key) or "") == str(b.get(key) or "")
        for key in ("NAME", "HOST", "PORT")
    )


class Command(AdminCommand):
    syntax = "<dburi>"
    doc = """Convert database

    Copies the data of the database of the environment to the database
    specified in <dburi>, a connection string as TRACJO_DATABASE takes
    (relative SQLite paths are relative to the environment directory).
    The new database must be empty, which for an SQLite database means
    the file should not exist: its schema is created first. The data in
    the existing database is left unmodified. Set TRACJO_DATABASE to
    <dburi> afterwards to use the new database.

    Be sure to create a backup (see `hotcopy`) before converting the
    database.
    """

    def add_arguments(self, parser):
        parser.add_argument(
            "dburi", help="Connection string of the new database", metavar="dburi"
        )

    def handle(self, dburi, **options):
        try:
            new = parse_database_url(dburi, settings.TRACJO_ENV_DIR)
        except ImproperlyConfigured as e:
            raise AdminCommandError(str(e)) from e
        current = connections[DEFAULT_DB_ALIAS].settings_dict
        if _same_database(current, new):
            self.printerr(
                f"Source database and destination database are the same: {dburi}"
            )
            raise CommandFailed(_("Same database"))
        if needs_upgrade():
            raise AdminCommandError(
                _("The database needs to be upgraded first: run tracjo-admin upgrade.")
            )
        if new["ENGINE"].endswith("sqlite3") and new["NAME"] != ":memory:":
            path = Path(new["NAME"])
            if path.exists():
                raise TracError(
                    _("Database already exists at %(path)s", path=os.fspath(path))
                )
            path.parent.mkdir(parents=True, exist_ok=True)

        connections.settings[ALIAS] = connections.configure_settings(
            {DEFAULT_DB_ALIAS: settings.DATABASES[DEFAULT_DB_ALIAS], ALIAS: new}
        )[ALIAS]
        try:
            self._check_empty()
            call_command(
                "migrate",
                database=ALIAS,
                interactive=False,
                verbosity=max(options["verbosity"] - 1, 0),
                stdout=self.stdout._out,
                stderr=self.stderr._out,
            )
            copy_tables(
                DEFAULT_DB_ALIAS,
                ALIAS,
                self.stdout._out,
                progress=sys.stdout.isatty() and sys.stderr.isatty(),
            )
        finally:
            connections[ALIAS].close()
            del connections[ALIAS]
            del connections.settings[ALIAS]

        self.printout(
            _(
                "\nThe data has been copied. Set TRACJO_DATABASE to the new "
                "connection string to use the new database."
            )
        )

    def _check_empty(self):
        tables = connections[ALIAS].introspection.table_names()
        if tables:
            raise AdminCommandError(
                _(
                    "The new database is not empty: it has %(count)s tables.",
                    count=len(tables),
                )
            )
