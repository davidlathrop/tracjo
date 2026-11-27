"""The ``hotcopy`` command (Trac's ``EnvironmentAdmin._do_hotcopy``).

The environment directory is copied while the database is locked against
writes, and the database is backed up in the copy: an SQLite database with
the SQLite backup API (at the same place in the copy when it lives in the
environment directory, as it does by default, else in its ``db``
directory), a PostgreSQL database by ``pg_dump`` to
``db/postgres-db-backup.sql.gz``, a MySQL database by ``mysqldump`` to
``db/mysql-db-backup.sql``, as Trac does.
"""

import os
import shutil
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction

from tracjo.core.env import backup_database, database_scheme, sqlite_database_path
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommand, CommandFailed
from tracjo.utils import copytree, is_path_below
from tracjo.utils.text import path_to_unicode
from tracjo.utils.translation import _


class Command(AdminCommand):
    syntax = "<backupdir> [--no-database]"
    doc = """Make a hot backup copy of an environment

    The database is backed up to the 'db' directory of the
    destination, unless the --no-database option is
    specified.
    """

    def add_arguments(self, parser):
        parser.add_argument("backupdir", help="Directory to create")
        parser.add_argument(
            "--no-database",
            action="store_true",
            help="Copy the environment directory without the database",
        )

    def handle(self, backupdir, no_database=False, **options):
        env_dir = Path(settings.TRACJO_ENV_DIR).resolve()
        dest = Path(os.path.abspath(backupdir))
        if os.path.lexists(dest):
            raise TracError(
                _(
                    "hotcopy can't overwrite existing '%(dest)s'",
                    dest=path_to_unicode(backupdir),
                )
            )

        self.printout(
            _(
                "Hotcopying %(src)s to %(dst)s ...",
                src=path_to_unicode(env_dir),
                dst=path_to_unicode(backupdir),
            )
        )
        scheme = database_scheme()
        db_path = sqlite_database_path()
        # Not the copy itself, if it is made in the environment directory.
        skip = [dest, dest.resolve()]
        if db_path is not None:
            # The database is backed up below; don't copy the journal
            # (also, this would fail on Windows).
            skip.extend(
                Path(f"{db_path}{suffix}")
                for suffix in ("", "-journal", "-stmtjrnl", "-shm", "-wal")
            )

        with transaction.atomic():
            # Bogus statement to lock the database while copying files
            with connection.cursor() as cursor:
                quoted = connection.ops.quote_name("system")
                cursor.execute(f"UPDATE {quoted} SET name=NULL WHERE name IS NULL")
            try:
                copytree(env_dir, dest, symlinks=True, skip=skip)
            except shutil.Error as e:
                retval = 1
                self.printerr(
                    _("The following errors happened while copying the environment:")
                )
                for src, _dst, err in e.args[0]:
                    if src in err:
                        self.printerr(f"  {err}")
                    else:
                        self.printerr(f"  {err}: '{path_to_unicode(src)}'")
            else:
                retval = 0

            if not no_database:
                if db_path is not None and is_path_below(db_path, env_dir):
                    # Where it was, so that the copy is an environment.
                    backup = dest / db_path.relative_to(env_dir)
                else:
                    if db_path is not None:
                        name = db_path.name
                    elif scheme == "sqlite":  # an in-memory database
                        name = "tracjo.db"
                    else:
                        name = f"{scheme}-db-backup.sql"
                    backup = dest / "db" / name
                    self.printout(_("Backing up database ..."))
                backup_database(backup)

        self.printout(_("Hotcopy done."))
        if retval:
            raise CommandFailed(_("Hotcopy failed."), returncode=retval)
