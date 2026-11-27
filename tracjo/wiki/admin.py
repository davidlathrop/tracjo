"""Administration of the wiki pages (ported from ``trac.wiki.admin``).

`WikiAdmin` exports pages to files and imports them, which is what the
``wiki`` command of ``tracjo-admin`` does (see
`tracjo.wiki.management.commands.wiki`), and installs the default pages
when the environment is created.
"""

import os
import sys
from pathlib import Path

from django.db import transaction

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommandError
from tracjo.utils import lazy, read_file
from tracjo.utils.text import (
    console_print,
    path_to_unicode,
    to_unicode,
    unicode_unquote,
)
from tracjo.utils.translation import _

from .api import WikiSystem
from .models import WikiPage

__all__ = ["WikiAdmin"]


class WikiAdmin(Component):
    """Wiki administration: export and import of pages, default pages."""

    @lazy
    def default_pages_dir(self):
        return str(Path(__file__).resolve().parent / "default-pages")

    def get_wiki_list(self, prefix=None):
        return sorted(WikiSystem().get_pages(prefix))

    def export_page(self, page, filename, out=None):
        """Write the text of a page to a file, or to `out` (the standard
        output by default) if no file is given."""
        wikipage = WikiPage.fetch(page)
        if wikipage.exists:
            if not filename:
                console_print(out or sys.stdout, wikipage.text)
            else:
                if os.path.isfile(filename):
                    raise AdminCommandError(
                        _("File '%(name)s' exists", name=path_to_unicode(filename))
                    )
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(wikipage.text)
        else:
            raise AdminCommandError(_("Page '%(page)s' not found", page=page))

    def import_page(self, filename, title, create_only=(), replace=False):
        """Make the content of a file, or of the standard input if no file
        is given, the text of the page `title`.

        :param create_only: names of the pages to leave alone if they exist
        :param replace: replace the text of the latest version of the page
                        instead of adding a version
        :return: whether the page was changed
        """
        if filename:
            if not os.path.isfile(filename):
                raise AdminCommandError(
                    _("'%(name)s' is not a file", name=path_to_unicode(filename))
                )
            data = read_file(filename, "rb")
        else:
            data = sys.stdin.read()
        data = to_unicode(data, "utf-8")
        name = unicode_unquote(title)

        page = WikiPage.fetch(name)
        if page.exists:
            if name in create_only:
                self.log.info("%s already exists", name)
                return False
            if data == page.text:
                self.log.info("%s is already up to date", name)
                return False

        page.text = data
        try:
            page.save_changes("trac", None, replace=replace)
        except TracError as e:
            raise AdminCommandError(str(e)) from e

        self.log.info("%s imported from %s", name, path_to_unicode(filename))
        return True

    def load_pages(self, dir, ignore=(), create_only=(), replace=False):
        """Import the files of a directory, each as the page of its name.

        :return: the names of the pages that were changed
        """
        loaded = []
        with transaction.atomic():
            for page in sorted(os.listdir(dir)):
                if page in ignore:
                    continue
                filename = os.path.join(dir, page)
                if os.path.isfile(filename):
                    page = unicode_unquote(page)
                    if self.import_page(filename, page, create_only, replace):
                        loaded.append(page)
        return loaded

    # Environment setup

    def environment_created(self):
        """Add default wiki pages when environment is created."""
        self.log.info("Installing default wiki pages")
        with transaction.atomic():
            for name in self.load_pages(self.default_pages_dir):
                if name not in ("InterMapTxt", "SandBox", "WikiStart"):
                    page = WikiPage.fetch(name)
                    page.readonly = 1
                    page.save_changes(None, None)
