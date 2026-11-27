import io

from django.core.management.base import BaseCommand

from tracjo.core.importer import TracImporter, TracImportError
from tracjo.core.management.base import AdminCommandError
from tracjo.utils.text import print_table


class Command(BaseCommand):
    help = (
        "Import a Trac 1.6 environment into this Tracjo environment, which must "
        "be new ('initenv --no-default-data'): the database tables, the "
        "authenticated sessions as user accounts, trac.ini, the attachments "
        "and the site files."
    )

    def add_arguments(self, parser):
        parser.add_argument("trac_env", help="Path of the Trac environment")
        parser.add_argument(
            "--htpasswd",
            metavar="FILE",
            help="Apache htpasswd file of the users' passwords, kept so that "
            "they log in with their passwords",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be imported, without changing anything",
        )

    def handle(self, trac_env, htpasswd=None, dry_run=False, **options):
        progress = self.stdout.write if options["verbosity"] > 1 else None
        importer = TracImporter(
            trac_env, htpasswd=htpasswd, dry_run=dry_run, progress=progress
        )
        try:
            report = importer.run()
        except TracImportError as e:
            raise AdminCommandError(str(e)) from e
        self.write_report(report)

    def write_report(self, report):
        out = self.stdout
        version = report.database_version
        out.write(f"Trac environment: {report.env_path}")
        out.write(f"Database: {report.database} (Trac database version {version})")

        rows = [(table, count) for table, count in report.tables.items()]
        rows.append(("total", sum(report.tables.values())))
        buffer = io.StringIO()
        print_table(rows, ("Table", "Rows"), out=buffer)
        out.write("")
        out.write(buffer.getvalue().strip("\n"))

        for title, lines, style in (
            ("Users", report.users, None),
            ("Configuration", report.configuration, None),
            ("Files", report.files, None),
            ("Not imported", report.not_imported, None),
            ("Warnings", report.warnings, self.style.WARNING),
        ):
            if not lines:
                continue
            out.write("")
            out.write(f"{title}:", style_func=style)
            for line in lines:
                # Lines starting with spaces detail the line above them.
                out.write(("  " if line.startswith("  ") else "  - ") + line)

        out.write("")
        if report.dry_run:
            out.write(
                "Dry run: nothing was imported (the changes to the database were "
                "rolled back and no file was copied).",
                style_func=self.style.WARNING,
            )
        else:
            out.write("Import done.", style_func=self.style.SUCCESS)
        if report.next_steps:
            out.write("")
            out.write("Next steps:")
            for line in report.next_steps:
                out.write(f"  - {line}")
