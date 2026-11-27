"""The ``upgrade`` command (Trac's ``EnvironmentAdmin._do_upgrade``).

Trac upgrades its database with the ``IEnvironmentSetupParticipant``
components; Tracjo with Django's migrations. As Trac does, the database
is backed up first (see `tracjo.core.env.backup_database`), to the
``[trac] backup_dir`` directory, unless ``--no-backup`` is given.
"""

from django.core.management import call_command

from tracjo.core.env import backup_database, needs_upgrade
from tracjo.core.management.base import AdminCommand
from tracjo.utils.text import path_to_unicode
from tracjo.utils.translation import _


class Command(AdminCommand):
    syntax = "[--no-backup]"
    doc = """Upgrade database to current version

    The database is backed up to the directory specified by [trac]
    backup_dir (the default is 'db'), unless the --no-backup
    option is specified. The shorthand alias -b can also be used
    to specify --no-backup.
    """

    def add_arguments(self, parser):
        parser.add_argument(
            "-b",
            "--no-backup",
            action="store_true",
            help="Don't back up the database before upgrading it",
        )

    def handle(self, no_backup=False, **options):
        if not needs_upgrade():
            self.printout(_("Database is up to date, no upgrade necessary."))
            return

        if not no_backup:
            try:
                backup = backup_database()
            except Exception:
                self.printerr(
                    _(
                        "The pre-upgrade backup failed.\nUse '--no-backup' to "
                        "upgrade without doing a backup.\n"
                    )
                    + "\n"
                )
                raise
            if options["verbosity"] > 1:
                self.printout(
                    _("Database backed up to %(path)s", path=path_to_unicode(backup))
                )

        try:
            call_command(
                "migrate",
                interactive=False,
                verbosity=max(options["verbosity"] - 1, 0),
                stdout=self.stdout._out,
                stderr=self.stderr._out,
            )
        except Exception:
            self.printerr(
                _("The upgrade failed. Please fix the issue and try again.\n") + "\n"
            )
            raise

        self.printout(
            _(
                "Upgrade done.\n\n"
                "You may want to upgrade the Trac documentation now by "
                "running:\n\n  tracjo-admin wiki upgrade"
            )
        )
