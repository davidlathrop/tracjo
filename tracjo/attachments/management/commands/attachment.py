import os
import shutil

from tracjo.admin.api import PrefixList, console_datetime_format, get_dir_list
from tracjo.attachments.models import Attachment
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.core.resource import ResourceSystem
from tracjo.utils import normalize_filename
from tracjo.utils.datefmt import format_datetime
from tracjo.utils.text import exception_to_unicode, path_to_unicode, pretty_size
from tracjo.utils.translation import _

RESOURCE_HELP = "The resource is identified by its realm and identifier."


class Command(SubcommandCommand):
    """The ``attachment`` commands of ``trac-admin`` (Trac's
    ``AttachmentAdmin``)."""

    help = "Manage the attachments of resources (wiki pages, tickets...)."

    def add_subcommands(self, subparsers):
        list_ = subparsers.add_parser(
            "list", help="List attachments of a resource", description=RESOURCE_HELP
        )
        list_.add_argument("resource", metavar="realm:id")

        add = subparsers.add_parser(
            "add",
            help="Attach a file to a resource",
            description=(
                RESOURCE_HELP + " The attachment will be named according to "
                "the base name of the file."
            ),
        )
        add.add_argument("resource", metavar="realm:id")
        add.add_argument("path")
        add.add_argument("author", nargs="?", default="trac")
        add.add_argument("description", nargs="?", default="")

        remove = subparsers.add_parser(
            "remove",
            help="Remove an attachment from a resource",
            description=RESOURCE_HELP,
        )
        remove.add_argument("resource", metavar="realm:id")
        remove.add_argument("name")

        move = subparsers.add_parser(
            "move",
            help="Rename or move an attachment to another resource",
            description=RESOURCE_HELP,
        )
        move.add_argument("resource", metavar="realm:id")
        move.add_argument("name")
        move.add_argument("new_resource", metavar="new_realm:new_id")
        move.add_argument("new_name")

        export = subparsers.add_parser(
            "export",
            help="Export an attachment from a resource to file or stdout",
            description=(
                RESOURCE_HELP + " If no destination is specified, the "
                "attachment is output to stdout."
            ),
        )
        export.add_argument("resource", metavar="realm:id")
        export.add_argument("name")
        export.add_argument("destination", nargs="?")

    # -- helpers

    @staticmethod
    def split_resource(resource):
        result = resource.split(":", 1)
        if len(result) != 2:
            raise AdminCommandError(
                _("Invalid resource identifier '%(id)s'", id=resource)
            )
        return result

    # -- completion (Trac's AttachmentAdmin)

    @staticmethod
    def get_realm_list():
        return PrefixList(
            each + ":"
            for each in ResourceSystem().get_known_realms()
            if each != "attachment"
        )

    def get_attachment_list(self, resource):
        realm, id_ = self.split_resource(resource)
        return [a.filename for a in Attachment.select(realm, id_)]

    def complete_list(self, args):
        if len(args) == 1:
            return self.get_realm_list()

    def complete_add(self, args):
        if len(args) == 1:
            return self.get_realm_list()
        elif len(args) == 2:
            return get_dir_list(args[1])

    def complete_remove(self, args):
        if len(args) == 1:
            return self.get_realm_list()
        elif len(args) == 2:
            return self.get_attachment_list(args[0])

    def complete_move(self, args):
        if len(args) in (1, 3):
            return self.get_realm_list()
        elif len(args) in (2, 4):
            return self.get_attachment_list(args[0])

    def complete_export(self, args):
        if len(args) < 3:
            return self.complete_remove(args)
        elif len(args) == 3:
            return get_dir_list(args[2])

    # -- subcommands

    def do_list(self, resource, **options):
        realm, id_ = self.split_resource(resource)
        self.print_table(
            [
                (
                    a.filename,
                    pretty_size(a.size),
                    a.author,
                    format_datetime(a.date, console_datetime_format),
                    a.description,
                )
                for a in Attachment.select(realm, id_)
            ],
            [_("Name"), _("Size"), _("Author"), _("Date"), _("Description")],
        )

    def do_add(self, resource, path, author="trac", description="", **options):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment.fetch(realm, id_)
        attachment.author = author
        attachment.description = description
        filename = normalize_filename(os.path.basename(path))
        try:
            with open(path, "rb") as f:
                attachment.insert(filename, f, os.path.getsize(path))
        except OSError as e:
            raise AdminCommandError(exception_to_unicode(e)) from e

    def do_remove(self, resource, name, **options):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment.fetch(realm, id_, name)
        attachment.delete()

    def do_move(self, resource, name, new_resource, new_name, **options):
        old_realm, old_id = self.split_resource(resource)
        new_realm, new_id = self.split_resource(new_resource)
        attachment = Attachment.fetch(old_realm, old_id, name)
        attachment.move(new_realm, new_id, new_name)

    def do_export(self, resource, name, destination=None, **options):
        realm, id_ = self.split_resource(resource)
        attachment = Attachment.fetch(realm, id_, name)
        if destination is not None:
            if os.path.isdir(destination):
                destination = os.path.join(destination, name)
            if os.path.isfile(destination):
                raise AdminCommandError(
                    _("File '%(name)s' exists", name=path_to_unicode(destination))
                )
        with attachment.open() as input:
            if destination is not None:
                try:
                    with open(destination, "wb") as output:
                        shutil.copyfileobj(input, output)
                except OSError as e:
                    raise AdminCommandError(exception_to_unicode(e)) from e
            else:
                self._write_binary(input)

    def _write_binary(self, input):
        """Copy a binary file to the standard output: as it is if the
        output takes bytes, as text otherwise."""
        self.stdout.flush()
        output = getattr(self.stdout, "buffer", None)
        if output is not None:
            shutil.copyfileobj(input, output)
            output.flush()
        else:
            self.stdout.write(input.read().decode("utf-8", "replace"), ending="")
