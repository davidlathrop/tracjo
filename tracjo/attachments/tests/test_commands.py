"""The ``attachment`` command (``TracAdminTestCase`` of
``trac/tests/attachment.py``, with the expected output of
``trac/tests/attachment-console-tests.txt``).

Where ``trac-admin`` prints an error and returns 2, the command raises a
`CommandError` with the same message, without the name of the exception
class (``ResourceNotFound: ...``) that ``trac-admin`` puts before it.
"""

import io
import os
import re
from datetime import datetime

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.admin.api import console_datetime_format
from tracjo.attachments.models import Attachment
from tracjo.tickets.models import Ticket
from tracjo.utils.datefmt import format_datetime, utc
from tracjo.wiki.models import WikiPage

from .helpers import attach, select

pytestmark = pytest.mark.django_db

DATETIME = datetime(2001, 1, 1, 1, 1, 1, 0, utc)

STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)


@pytest.fixture(autouse=True)
def env():
    """What ``TracAdminTestCase.setUp`` prepares: two wiki pages, the
    tickets 42 and 43, and an attachment of the latter."""
    WikiPage.objects.create(name="WikiStart", version=1)
    WikiPage.objects.create(name="SomePage", version=1)
    Ticket.objects.create(id=42)
    Ticket.objects.create(id=43)
    Attachment.objects.create(
        parent_realm="ticket",
        parent_id="43",
        filename="foo.txt",
        size=8,
        date=DATETIME,
        description="A comment",
        author="joe",
    )


def execute(*args):
    """Run ``attachment <args>`` and return its output, without the spaces
    at the end of the lines (as ``TracAdminTestCaseBase.execute`` does)."""
    out = io.StringIO()
    call_command("attachment", *args, stdout=out)
    return STRIP_TRAILING_SPACE.sub("", out.getvalue())


def console_date(attachment):
    return format_datetime(attachment.date, console_datetime_format)


def test_attachment_list():
    """Attachment list command."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    output = execute("list", "wiki:SomePage")
    assert output == (
        "\n"
        "Name     Size     Author  Date                 Description\n"
        "----------------------------------------------------------\n"
        f"foo.txt  0 bytes          {console_date(attachment)}\n"
        "\n"
    )


def test_attachment_list_empty():
    """Attachment list command with no output."""
    output = execute("list", "wiki:WikiStart")
    assert output == (
        "\n"
        "Name  Size  Author  Date  Description\n"
        "-------------------------------------\n"
        "\n"
    )


def test_attachment_add_nonexistent_resource():
    """Error raised when adding an attachment to a non-existent resource."""
    with pytest.raises(CommandError) as cm:
        execute("add", "wiki:NonExistentPage", __file__)
    assert str(cm.value) == "NonExistentPage doesn't exist, can't create attachment"
    assert select("wiki", "NonExistentPage") == []


def test_attachment_rename():
    """Rename attachment."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)

    output = execute("move", "wiki:SomePage", "foo.txt", "wiki:SomePage", "bar.txt")
    assert output == ""
    output = execute("list", "wiki:SomePage")
    assert output == (
        "\n"
        "Name     Size     Author  Date                 Description\n"
        "----------------------------------------------------------\n"
        f"bar.txt  0 bytes          {console_date(attachment)}\n"
        "\n"
    )


def test_attachment_reparent():
    """Reparent attachment to another resource."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)

    output = execute("move", "wiki:SomePage", "foo.txt", "wiki:WikiStart", "foo.txt")
    assert output == ""
    execute("list", "wiki:SomePage")
    output = execute("list", "wiki:WikiStart")
    assert output == (
        "\n"
        "Name     Size     Author  Date                 Description\n"
        "----------------------------------------------------------\n"
        f"foo.txt  0 bytes          {console_date(attachment)}\n"
        "\n"
    )


def test_attachment_move_nonexistent_resource():
    """Error raised when reparenting attachment to another resource."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)

    with pytest.raises(CommandError) as cm:
        execute("move", "wiki:SomePage", "foo.txt", "wiki:NonExistentPage", "foo.txt")
    assert str(cm.value) == "NonExistentPage doesn't exist, can't move attachment"
    assert [a.filename for a in select("wiki", "SomePage")] == ["foo.txt"]


# -- what Trac's tests leave out


def test_attachment_list_columns():
    attach(
        "ticket",
        42,
        "notes.txt",
        b"x" * 2000,
        t=DATETIME,
        author="joe",
        description="The notes",
    )
    output = execute("list", "ticket:42")
    date = format_datetime(DATETIME, console_datetime_format)
    assert output == (
        "\n"
        "Name       Size    Author  Date                 Description\n"
        "-----------------------------------------------------------\n"
        f"notes.txt  2.0 KB  joe     {date}  The notes\n"
        "\n"
    )


@pytest.mark.parametrize(
    ("args", "resource"),
    [
        (("list", "SomePage"), "SomePage"),
        (("add", "SomePage", __file__), "SomePage"),
        (("remove", "SomePage", "foo.txt"), "SomePage"),
        (("move", "SomePage", "foo.txt", "wiki:WikiStart", "foo.txt"), "SomePage"),
        (("move", "wiki:SomePage", "foo.txt", "WikiStart", "foo.txt"), "WikiStart"),
        (("export", "SomePage", "foo.txt"), "SomePage"),
    ],
)
def test_invalid_resource_identifier(args, resource):
    attach("wiki", "SomePage", "foo.txt")
    with pytest.raises(CommandError) as cm:
        execute(*args)
    assert str(cm.value) == f"Invalid resource identifier '{resource}'"


def test_attachment_add(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_bytes(b"some notes")

    assert execute("add", "wiki:SomePage", str(path)) == ""
    (attachment,) = select("wiki", "SomePage")
    assert attachment.filename == "notes.txt"
    assert attachment.size == 10
    assert (attachment.author, attachment.description) == ("trac", "")
    with attachment.open() as fd:
        assert fd.read() == b"some notes"

    # with an author and a description; the name is made unique
    execute("add", "wiki:SomePage", str(path), "joe", "The notes")
    attachment = Attachment.fetch("wiki", "SomePage", "notes.2.txt")
    assert (attachment.author, attachment.description) == ("joe", "The notes")


def test_attachment_add_missing_file(tmp_path):
    path = tmp_path / "missing.txt"
    with pytest.raises(CommandError) as cm:
        execute("add", "wiki:SomePage", str(path))
    assert str(cm.value) == (
        f"FileNotFoundError: [Errno 2] No such file or directory: '{path}'"
    )
    assert select("wiki", "SomePage") == []


def test_attachment_remove():
    attachment = attach("wiki", "SomePage", "foo.txt", b"foo")
    attach("wiki", "SomePage", "bar.txt", b"bar")

    assert execute("remove", "wiki:SomePage", "foo.txt") == ""
    assert [a.filename for a in select("wiki", "SomePage")] == ["bar.txt"]
    assert not os.path.exists(attachment.path)


def test_attachment_remove_nonexistent():
    with pytest.raises(CommandError) as cm:
        execute("remove", "wiki:SomePage", "foo.txt")
    assert str(cm.value) == "Attachment 'wiki:SomePage: foo.txt' does not exist."


def test_attachment_move_to_existing_name():
    attach("wiki", "SomePage", "foo.txt")
    attach("wiki", "SomePage", "bar.txt")
    with pytest.raises(CommandError) as cm:
        execute("move", "wiki:SomePage", "foo.txt", "wiki:SomePage", "bar.txt")
    assert str(cm.value) == (
        'Cannot move attachment "foo.txt" to "wiki:SomePage: bar.txt" '
        "as it already exists"
    )


def test_attachment_export_to_stdout():
    attach("wiki", "SomePage", "foo.txt", "Ünïcode\n".encode())
    assert execute("export", "wiki:SomePage", "foo.txt") == "Ünïcode\n"

    # what isn't text goes out as it is to a binary output
    attach("wiki", "SomePage", "foo.dat", b"\x00\xff\x01")
    buffer = io.BytesIO()
    out = io.TextIOWrapper(buffer, encoding="utf-8")
    call_command("attachment", "export", "wiki:SomePage", "foo.dat", stdout=out)
    assert buffer.getvalue() == b"\x00\xff\x01"


def test_attachment_export_to_file(tmp_path):
    attach("wiki", "SomePage", "foo.txt", b"foo")

    destination = tmp_path / "exported.txt"
    assert execute("export", "wiki:SomePage", "foo.txt", str(destination)) == ""
    assert destination.read_bytes() == b"foo"

    # into a directory, under the name of the attachment
    assert execute("export", "wiki:SomePage", "foo.txt", str(tmp_path)) == ""
    assert (tmp_path / "foo.txt").read_bytes() == b"foo"

    # an existing file is not overwritten
    for path, existing in (
        (destination, destination),
        (tmp_path, tmp_path / "foo.txt"),
    ):
        with pytest.raises(CommandError) as cm:
            execute("export", "wiki:SomePage", "foo.txt", str(path))
        assert str(cm.value) == f"File '{existing}' exists"
    assert destination.read_bytes() == b"foo"


def test_attachment_export_nonexistent(tmp_path):
    with pytest.raises(CommandError) as cm:
        execute("export", "wiki:SomePage", "foo.txt", str(tmp_path / "foo.txt"))
    assert str(cm.value) == "Attachment 'wiki:SomePage: foo.txt' does not exist."
    assert not (tmp_path / "foo.txt").exists()

    # a record without its file
    with pytest.raises(CommandError) as cm:
        execute("export", "ticket:43", "foo.txt", str(tmp_path / "foo.txt"))
    assert str(cm.value) == "Attachment 'foo.txt' not found"
    assert not (tmp_path / "foo.txt").exists()
