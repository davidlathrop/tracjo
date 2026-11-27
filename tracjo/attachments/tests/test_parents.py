"""The attachments follow their parent resource: they are deleted with it
and reparented when it is renamed.

In Trac the wiki pages, the tickets and the milestones see to it; here the
attachment app does it on their signals. This is the attachment half of
``test_rename_page`` and of the deletion tests of
``trac/wiki/tests/model.py``, and of ``test_delete_milestone_with_attachment``
and ``test_rename_milestone`` of ``trac/ticket/tests/model.py``.
"""

import io
import os
from types import SimpleNamespace

import pytest

from tracjo.attachments.models import Attachment
from tracjo.core.components import Component, registry
from tracjo.core.exceptions import TracError
from tracjo.core.resource import IResourceManager, ResourceNotFound
from tracjo.tickets import signals as ticket_signals
from tracjo.tickets.models import Milestone, Ticket
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import from_utimestamp
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.models import WikiPage

from .helpers import attach, select

pytestmark = pytest.mark.django_db


def insert(*rows):
    """Insert rows of the wiki table, as Trac's tests do with SQL."""
    for name, version, time, author, text, comment, readonly in rows:
        WikiPage.objects.create(
            name=name,
            version=version,
            time=from_utimestamp(time),
            author=author,
            text=text,
            comment=comment,
            readonly=readonly,
        )


def put_in_the_way(realm, parent_id, filename):
    """Create the file that an attachment of that name would have, as if
    another attachment had it, so that no attachment can be moved there."""
    target = Attachment.fetch(realm, parent_id)
    target.filename = filename
    os.makedirs(os.path.dirname(target.path))
    with open(target.path, "wb"):
        pass


@pytest.fixture
def milestone_realm():
    """The realm of the milestones, in which every milestone exists."""

    class MilestoneRealmStub(Component, IResourceManager):
        def get_resource_realms(self):
            yield "milestone"

        def resource_exists(self, resource):
            return True

    registry.enable_component(MilestoneRealmStub)


# -- wiki pages


def test_rename_page():
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    attachment = attach("wiki", "TestPage", "foo.txt", b"content", t=1)
    old_path = attachment.path

    page = WikiPage.fetch("TestPage")
    page.rename("PageRenamed")
    assert page.name == "PageRenamed"

    attachments = Attachment.select("wiki", "PageRenamed")
    renamed = next(attachments)
    assert renamed.filename == "foo.txt"
    with pytest.raises(StopIteration):
        next(attachments)
    assert select("wiki", "TestPage") == []
    # the file went along, and the directory of the old page is gone
    assert not os.path.exists(os.path.dirname(old_path))
    with renamed.open() as fd:
        assert fd.read() == b"content"

    Attachment.delete_all("wiki", "PageRenamed")
    assert select("wiki", "PageRenamed") == []


def test_rename_page_fails_with_its_attachments():
    """The page keeps its name if its attachments cannot follow."""
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    attachment = attach("wiki", "TestPage", "foo.txt")
    put_in_the_way("wiki", "PageRenamed", "foo.txt")

    page = WikiPage.fetch("TestPage")
    with pytest.raises(Exception, match="as it already exists"):
        page.rename("PageRenamed")

    assert page.name == "TestPage"
    assert WikiSystem().has_page("TestPage")
    assert not WikiSystem().has_page("PageRenamed")
    assert select("wiki", "TestPage") == [attachment]
    assert os.path.exists(attachment.path)


def test_delete_page():
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    insert(("OtherPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    attachment = attach("wiki", "TestPage", "foo.txt")
    attach("wiki", "TestPage", "bar.jpg")
    other = attach("wiki", "OtherPage", "foo.txt")

    page = WikiPage.fetch("TestPage")
    page.remove()

    assert not page.exists
    assert select("wiki", "TestPage") == []
    assert not os.path.exists(os.path.dirname(attachment.path))
    assert select("wiki", "OtherPage") == [other]
    assert os.path.exists(other.path)


def test_delete_page_version():
    """The attachments stay as long as a version of the page does."""
    insert(
        ("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0),
        ("TestPage", 2, 43, "kate", "Bla", "Changing", 0),
    )
    attachment = attach("wiki", "TestPage", "foo.txt")

    page = WikiPage.fetch("TestPage")
    page.remove(version=2)

    assert page.exists
    assert select("wiki", "TestPage") == [attachment]
    assert os.path.exists(attachment.path)


def test_delete_page_last_version():
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    attachment = attach("wiki", "TestPage", "foo.txt")

    page = WikiPage.fetch("TestPage")
    page.remove(version=1)

    assert not page.exists
    assert select("wiki", "TestPage") == []
    assert not os.path.exists(attachment.path)


# -- tickets and milestones
#
# What their models send when they are deleted or renamed. The signals
# are sent here as `tracjo.tickets.signals` documents them, which keeps
# these tests apart from the rest of the ticket system.


def test_ticket_deleted(ticket_realm):
    attachment = attach("ticket", 42, "foo.txt")
    other = attach("ticket", 43, "foo.txt")

    ticket = SimpleNamespace(realm="ticket", id=42)
    ticket_signals.ticket_deleted.send(sender=type(ticket), ticket=ticket)

    assert select("ticket", 42) == []
    assert not os.path.exists(attachment.path)
    assert select("ticket", 43) == [other]


def test_milestone_deleted(milestone_realm):
    attachment = attach("milestone", "milestone1", "foo.txt")
    other = attach("milestone", "milestone2", "foo.txt")

    milestone = SimpleNamespace(realm="milestone", name="milestone1")
    ticket_signals.milestone_deleted.send(sender=type(milestone), milestone=milestone)

    assert select("milestone", "milestone1") == []
    assert not os.path.exists(attachment.path)
    assert select("milestone", "milestone2") == [other]


def test_milestone_renamed(milestone_realm):
    attach("milestone", "milestone1", "foo.txt", b"content")

    milestone = SimpleNamespace(realm="milestone", name="Release 1")
    ticket_signals.milestone_changed.send(
        sender=type(milestone), milestone=milestone, old_values={"name": "milestone1"}
    )

    assert select("milestone", "milestone1") == []
    (attachment,) = select("milestone", "Release 1")
    with attachment.open() as fd:
        assert fd.read() == b"content"


def test_milestone_changed_without_renaming(milestone_realm):
    attachment = attach("milestone", "milestone1", "foo.txt")

    milestone = SimpleNamespace(realm="milestone", name="milestone1")
    ticket_signals.milestone_changed.send(
        sender=type(milestone),
        milestone=milestone,
        old_values={"description": "", "due": None},
    )

    assert select("milestone", "milestone1") == [attachment]
    assert os.path.exists(attachment.path)


def test_milestone_without_attachments_renamed():
    """Nothing is asked of the realm when there is nothing to move."""
    milestone = SimpleNamespace(realm="no-such-realm", name="Release 1")
    ticket_signals.milestone_changed.send(
        sender=type(milestone), milestone=milestone, old_values={"name": "milestone1"}
    )


# -- the same with the models of the ticket system
#
# ``test_delete_milestone_with_attachment`` and the attachment half of
# ``test_rename_milestone`` of ``trac/ticket/tests/model.py``. The
# milestones have no resource manager yet (the roadmap module, which is
# Trac's, isn't ported): `milestone_realm` stands in for it.


def test_delete_ticket_with_attachments():
    ticket = insert_ticket()
    other = insert_ticket()
    attachment = attach("ticket", ticket.id, "foo.txt")
    attach("ticket", ticket.id, "bar.jpg")
    kept = attach("ticket", other.id, "foo.txt")

    Ticket.fetch(ticket.id).delete()

    assert not Ticket.objects.filter(id=ticket.id).exists()
    assert select("ticket", ticket.id) == []
    assert not os.path.exists(os.path.dirname(attachment.path))
    assert select("ticket", other.id) == [kept]
    assert os.path.exists(kept.path)


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a file system that refuses the deletion",
)
def test_delete_ticket_fails_with_its_attachments():
    """The ticket stays if its attachments cannot be deleted."""
    ticket = insert_ticket()
    attachment = attach("ticket", ticket.id, "foo.txt")
    directory = os.path.dirname(attachment.path)
    os.chmod(directory, 0o500)  # the file cannot be removed
    try:
        with pytest.raises(TracError, match="Could not delete attachment"):
            Ticket.fetch(ticket.id).delete()
    finally:
        os.chmod(directory, 0o700)

    assert Ticket.objects.filter(id=ticket.id).exists()
    assert select("ticket", ticket.id) == [attachment]
    assert os.path.exists(attachment.path)


def test_delete_milestone_with_attachment(milestone_realm):
    milestone = Milestone()
    milestone.name = "MilestoneWithAttachment"
    milestone.insert()

    attachment = Attachment.fetch("milestone", milestone.name)
    attachment.insert("foo.txt", io.BytesIO(), 0, 1)

    milestone.delete()
    assert not milestone.exists

    attachments = Attachment.select("milestone", milestone.name)
    with pytest.raises(StopIteration):
        next(attachments)
    assert not os.path.exists(attachment.path)


def test_rename_milestone(milestone_realm):
    milestone = Milestone()
    milestone.name = "OldName"
    milestone.insert()

    attachment = Attachment.fetch("milestone", "OldName")
    attachment.insert("foo.txt", io.BytesIO(b"content"), 7, 1)

    milestone = Milestone.fetch("OldName")
    milestone.name = "NewName"
    milestone.update()

    attachments = Attachment.select("milestone", "OldName")
    with pytest.raises(StopIteration):
        next(attachments)
    attachments = Attachment.select("milestone", "NewName")
    renamed = next(attachments)
    assert renamed.filename == "foo.txt"
    with pytest.raises(StopIteration):
        next(attachments)
    with renamed.open() as fd:
        assert fd.read() == b"content"


def test_update_milestone_without_renaming(milestone_realm):
    milestone = Milestone()
    milestone.name = "Release 1"
    milestone.insert()
    attachment = attach("milestone", "Release 1", "foo.txt")

    milestone = Milestone.fetch("Release 1")
    milestone.description = "The first one"
    milestone.update()

    assert select("milestone", "Release 1") == [attachment]
    assert os.path.exists(attachment.path)


def test_rename_milestone_fails_with_its_attachments(milestone_realm):
    """The milestone keeps its name if its attachments cannot follow."""
    milestone = Milestone()
    milestone.name = "OldName"
    milestone.insert()
    attachment = attach("milestone", "OldName", "foo.txt")
    put_in_the_way("milestone", "NewName", "foo.txt")

    milestone = Milestone.fetch("OldName")
    milestone.name = "NewName"
    with pytest.raises(TracError, match="as it already exists"):
        milestone.update()

    assert Milestone.fetch("OldName").name == "OldName"
    with pytest.raises(ResourceNotFound):
        Milestone.fetch("NewName")
    assert select("milestone", "OldName") == [attachment]
    assert os.path.exists(attachment.path)
