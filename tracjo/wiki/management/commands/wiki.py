import io
import os

from django.db import transaction
from django.db.models import Max

from tracjo.admin.api import console_datetime_format, get_dir_list
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.utils.datefmt import format_datetime
from tracjo.utils.text import path_to_unicode, unicode_quote
from tracjo.utils.translation import _
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.models import WikiPage


class Command(SubcommandCommand):
    help = "Manage wiki pages."

    def add_subcommands(self, subparsers):
        subparsers.add_parser("list", help="List wiki pages")

        rename = subparsers.add_parser("rename", help="Rename wiki page")
        rename.add_argument("page")
        rename.add_argument("new_name")

        remove = subparsers.add_parser(
            "remove",
            help="Remove wiki page",
            description=(
                "A name ending with a * removes all wiki pages starting "
                "with that prefix."
            ),
        )
        remove.add_argument("page")

        export = subparsers.add_parser(
            "export", help="Export wiki page to file or stdout"
        )
        export.add_argument("page")
        export.add_argument("file", nargs="?")

        import_ = subparsers.add_parser(
            "import", help="Import wiki page from file or stdin"
        )
        import_.add_argument("page")
        import_.add_argument("file", nargs="?")

        dump = subparsers.add_parser(
            "dump",
            help="Export wiki pages to files named by title",
            description=(
                "Individual wiki page names can be specified after the "
                "directory. A name ending with a * means that all wiki pages "
                "starting with that prefix should be dumped. If no name is "
                "specified, all wiki pages are dumped."
            ),
        )
        dump.add_argument("directory")
        dump.add_argument("pages", nargs="*", metavar="page")

        load = subparsers.add_parser(
            "load",
            help="Import wiki pages from files",
            description=(
                "If a given path is a file, it is imported as a page with the "
                "name of the file. If a path is a directory, all files in "
                "that directory are imported."
            ),
        )
        load.add_argument("paths", nargs="+", metavar="path")

        replace = subparsers.add_parser(
            "replace",
            help="Replace content of wiki pages from files (DANGEROUS!)",
            description=(
                "This command replaces the content of the last version of one "
                "or more wiki pages with new content. The previous content is "
                "lost, and no new entry is created in the page history. The "
                "metadata of the page (time, author) is not changed either. "
                "If a given path is a file, it is imported as a page with the "
                "name of the file. If a path is a directory, all files in "
                "that directory are imported. WARNING: This operation results "
                "in the loss of the previous content and cannot be undone. It "
                "may be advisable to backup the current content using "
                '"wiki dump" beforehand.'
            ),
        )
        replace.add_argument("paths", nargs="+", metavar="path")

        subparsers.add_parser(
            "upgrade", help="Upgrade default wiki pages to current version"
        )

    # -- completion (Trac's WikiAdmin)

    def complete_rename(self, args):
        if len(args) == 1:
            return WikiAdmin().get_wiki_list()

    complete_remove = complete_rename

    def complete_export(self, args):
        if len(args) == 1:
            return WikiAdmin().get_wiki_list()
        elif len(args) == 2:
            return get_dir_list(args[-1])

    complete_import = complete_export

    def complete_dump(self, args):
        if len(args) == 1:
            return get_dir_list(args[-1], dirs_only=True)
        elif len(args) >= 2:
            return WikiAdmin().get_wiki_list()

    def complete_load(self, args):
        if len(args) >= 1:
            return get_dir_list(args[-1])

    complete_replace = complete_load

    # -- subcommands

    def do_list(self, **options):
        pages = (
            WikiPage.objects.values("name")
            .annotate(edits=Max("version"), modified=Max("time"))
            .order_by("name")
        )
        self.print_table(
            [
                (
                    page["name"],
                    int(page["edits"]),
                    format_datetime(page["modified"], console_datetime_format),
                )
                for page in pages
            ],
            [_("Title"), _("Edits"), _("Modified")],
        )

    def do_rename(self, page, new_name, **options):
        WikiPage.fetch(page).rename(new_name)
        self.printout(
            _(" '%(name1)s' renamed to '%(name2)s'", name1=page, name2=new_name)
        )

    def do_remove(self, page, **options):
        name = page
        with transaction.atomic():
            if name.endswith("*"):
                pages = WikiAdmin().get_wiki_list(name.rstrip("*") or None)
                for p in pages:
                    WikiPage.fetch(p).remove()
                self.print_table(((p,) for p in pages), [_("Deleted pages")])
            else:
                WikiPage.fetch(name).remove()
                self.printout(_(" '%(page)s' deleted", page=name))

    def do_export(self, page, file=None, **options):
        self._export_page(page, file)
        if file:
            self.printout(f" '{page}' => '{file}'")

    def do_import(self, page, file=None, **options):
        self._import(file, page)

    def do_dump(self, directory, pages=(), **options):
        names = pages or ["*"]
        pages = WikiAdmin().get_wiki_list()
        if not os.path.isdir(directory):
            if not os.path.exists(directory):
                os.mkdir(directory)
            else:
                raise AdminCommandError(
                    _("'%(name)s' is not a directory", name=path_to_unicode(directory))
                )
        for p in pages:
            if any(
                p == name or (name.endswith("*") and p.startswith(name[:-1]))
                for name in names
            ):
                dst = os.path.join(directory, unicode_quote(p, ""))
                self.printout(f" '{p}' => '{dst}'")
                self._export_page(p, dst)

    def do_load(self, paths, **options):
        self._load_or_replace(paths, replace=False)

    def do_replace(self, paths, **options):
        self._load_or_replace(paths, replace=True)

    def do_upgrade(self, **options):
        admin = WikiAdmin()
        names = admin.load_pages(
            admin.default_pages_dir,
            ignore=["WikiStart", "SandBox"],
            create_only=["InterMapTxt"],
        )
        self.printout(_("Upgrade done: %(count)s pages upgraded.", count=len(names)))

    # -- helpers

    def _export_page(self, page, filename):
        buffer = io.StringIO()
        WikiAdmin().export_page(page, filename, out=buffer)
        self.stdout.write(buffer.getvalue(), ending="")

    def _import(self, filename, title, replace=False):
        if WikiAdmin().import_page(filename, title, replace=replace):
            self.printout(f" '{path_to_unicode(filename)}' => '{title}'")
        else:
            self.printout(_(" '%(title)s' is already up to date", title=title))

    def _load_or_replace(self, paths, replace):
        with transaction.atomic():
            for path in paths:
                if os.path.isdir(path):
                    for page in sorted(os.listdir(path)):
                        filename = os.path.join(path, page)
                        if os.path.isfile(filename):
                            self._import(filename, page, replace)
                else:
                    page = os.path.basename(path)
                    self._import(path, page, replace)
