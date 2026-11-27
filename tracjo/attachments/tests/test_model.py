"""The attachment model (``AttachmentTestCase`` of
``trac/tests/attachment.py``)."""

import io
import os
from datetime import datetime

import pytest
from django.db import IntegrityError, transaction

from tracjo.attachments import signals
from tracjo.attachments.api import get_attachments_dir
from tracjo.attachments.models import Attachment
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import (
    IResourceManager,
    Resource,
    ResourceNotFound,
    resource_exists,
)
from tracjo.perm.api import IPermissionPolicy, PermissionCache
from tracjo.utils.datefmt import from_utimestamp, utc
from tracjo.wiki.models import WikiPage

from .helpers import attach, select

pytestmark = pytest.mark.django_db

hashes = {
    "42": "92cfceb39d57d914ed8b14d0e37643de0797ae56",
    "Foo.Mp3": "95797b6eb253337ff2c54e0881e2b747ec394f51",
    "SomePage": "d7e80bae461ca8568e794792f5520b603f540e06",
    "Teh bar.jpg": "ed9102c4aa099e92baf1073f824d21c5e4be5944",
    "Teh foo.txt": "ab97ba98d98fcf72b92e33a66b07077010171f70",
    "bar.7z": "6c9600ad4d59ac864e6f0d2030c1fc76b4b406cb",
    "bar.jpg": "ae0faa593abf2b6f8871f6f32fe5b28d1c6572be",
    "foo.$$$": "eefc6aa745dbe129e8067a4a57637883edd83a8a",
    "foo.2.txt": "a8fcfcc2ef4e400ee09ae53c1aabd7f5a5fda0c7",
    "foo.txt": "9206ac42b532ef8e983470c251f4e1a365fd636c",
    "bar.aäc": "70d0e3b813fdc756602d82748719a3ceb85cbf29",
    "ÜberSicht": "a16c6837f6d3d2cc3addd68976db1c55deb694c8",
}

DATETIME = datetime(2001, 1, 1, 1, 1, 1, 0, utc)


@pytest.fixture(autouse=True)
def env(ticket_realm):
    """What ``AttachmentTestCase.setUp`` prepares: two wiki pages, the
    tickets 42 and 43, and an attachment of the latter."""

    class TicketOnlyViewsTicket(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if action.startswith("TICKET_"):
                return resource.realm == "ticket"
            else:
                return None

    registry.enable_component(TicketOnlyViewsTicket)
    config.set(
        "trac", "permission_policies", "TicketOnlyViewsTicket, LegacyAttachmentPolicy"
    )
    config.set("attachment", "max_size", 512)

    WikiPage.objects.create(name="WikiStart", version=1)
    WikiPage.objects.create(name="SomePage", version=1)
    Attachment.objects.create(
        parent_realm="ticket",
        parent_id="43",
        filename="foo.txt",
        size=8,
        date=DATETIME,
        description="A comment",
        author="joe",
    )


@pytest.fixture
def listener():
    """Records the signals sent: the attachment change listener of
    Trac's tests."""

    class Listener:
        def __init__(self):
            self.added = []
            self.deleted = []
            self.moved = []

        def attachment_added(self, sender, attachment, **kwargs):
            self.added.append(attachment)

        def attachment_deleted(self, sender, attachment, **kwargs):
            self.deleted.append(attachment)

        def attachment_moved(
            self,
            sender,
            attachment,
            old_parent_realm,
            old_parent_id,
            old_filename,
            **kwargs,
        ):
            self.moved.append(
                (attachment, old_parent_realm, old_parent_id, old_filename)
            )

    listener = Listener()
    signals.attachment_added.connect(listener.attachment_added)
    signals.attachment_deleted.connect(listener.attachment_deleted)
    signals.attachment_moved.connect(listener.attachment_moved)
    yield listener
    signals.attachment_added.disconnect(listener.attachment_added)
    signals.attachment_deleted.disconnect(listener.attachment_deleted)
    signals.attachment_moved.disconnect(listener.attachment_moved)


def path_of(realm, parent_id, hashed_filename):
    return os.path.join(
        get_attachments_dir(),
        realm,
        hashes[parent_id][0:3],
        hashes[parent_id],
        hashed_filename,
    )


def test_new_attachment():
    attachment = Attachment.fetch("ticket", 42)
    assert attachment.filename is None
    assert attachment.description is None
    assert attachment.size is None
    assert attachment.date is None
    assert attachment.author is None
    assert repr(attachment) == "<Attachment None>"
    assert not attachment.exists


def test_existing_attachment():
    attachment = Attachment.fetch("ticket", 43, "foo.txt")
    assert attachment.filename == "foo.txt"
    assert attachment.description == "A comment"
    assert attachment.size == 8
    assert attachment.date == DATETIME
    assert attachment.author == "joe"
    assert repr(attachment) == "<Attachment 'foo.txt'>"
    assert attachment.exists


def test_existing_attachment_from_resource():
    resource = Resource("ticket", 43).child("attachment", "foo.txt")
    attachment = Attachment.fetch(resource)
    assert attachment.filename == "foo.txt"
    assert attachment.description == "A comment"
    assert attachment.size == 8
    assert attachment.date == DATETIME
    assert attachment.author == "joe"
    assert repr(attachment) == "<Attachment 'foo.txt'>"


def test_get_path():
    attachment = Attachment.fetch("ticket", 42)
    attachment.filename = "foo.txt"
    assert attachment.path == path_of("ticket", "42", hashes["foo.txt"] + ".txt")
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.filename = "bar.jpg"
    assert attachment.path == path_of("wiki", "SomePage", hashes["bar.jpg"] + ".jpg")


def test_path_extension():
    attachment = Attachment.fetch("ticket", 42)
    attachment.filename = "Foo.Mp3"
    assert attachment.path == path_of("ticket", "42", hashes["Foo.Mp3"] + ".Mp3")
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.filename = "bar.7z"
    assert attachment.path == path_of("wiki", "SomePage", hashes["bar.7z"] + ".7z")
    attachment = Attachment.fetch("ticket", 42)
    attachment.filename = "foo.$$$"
    assert attachment.path == path_of("ticket", "42", hashes["foo.$$$"])
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.filename = "bar.aäc"
    assert attachment.path == path_of("wiki", "SomePage", hashes["bar.aäc"])


def test_get_path_encoded():
    attachment = Attachment.fetch("ticket", 42)
    attachment.filename = "Teh foo.txt"
    assert attachment.path == path_of("ticket", "42", hashes["Teh foo.txt"] + ".txt")
    attachment = Attachment.fetch("wiki", "ÜberSicht")
    attachment.filename = "Teh bar.jpg"
    assert attachment.path == path_of(
        "wiki", "ÜberSicht", hashes["Teh bar.jpg"] + ".jpg"
    )


def test_select_empty():
    with pytest.raises(StopIteration):
        next(Attachment.select("ticket", 42))
    with pytest.raises(StopIteration):
        next(Attachment.select("wiki", "SomePage"))


def test_insert():
    attachment = Attachment.fetch("ticket", 42)
    attachment.insert("foo.txt", io.BytesIO(), 0, 1)
    attachment = Attachment.fetch("ticket", 42)
    attachment.insert("bar.jpg", io.BytesIO(), 0, 2)

    attachments = Attachment.select("ticket", 42)
    assert next(attachments).filename == "foo.txt"
    assert next(attachments).filename == "bar.jpg"
    with pytest.raises(StopIteration):
        next(attachments)


def test_insert_unique():
    attachment = Attachment.fetch("ticket", 42)
    attachment.insert("foo.txt", io.BytesIO(), 0)
    assert attachment.filename == "foo.txt"
    attachment = Attachment.fetch("ticket", 42)
    attachment.insert("foo.txt", io.BytesIO(), 0)
    assert attachment.filename == "foo.2.txt"
    assert attachment.path == path_of("ticket", "42", hashes["foo.2.txt"] + ".txt")
    assert os.path.exists(attachment.path)


def test_insert_outside_attachments_dir():
    attachment = Attachment.fetch("../../../../../sth/private", 42)
    with pytest.raises(TracError):
        attachment.insert("foo.txt", io.BytesIO(), 0)


def test_delete():
    attachment1 = Attachment.fetch("wiki", "SomePage")
    attachment1.insert("foo.txt", io.BytesIO(), 0)
    attachment2 = Attachment.fetch("wiki", "SomePage")
    attachment2.insert("bar.jpg", io.BytesIO(), 0)

    assert len(select("wiki", "SomePage")) == 2

    attachment1.delete()
    attachment2.delete()

    assert not os.path.exists(attachment1.path)
    assert not os.path.exists(attachment2.path)

    assert len(select("wiki", "SomePage")) == 0


def test_delete_file_gone():
    """
    Verify that deleting an attachment works even if the referenced file
    doesn't exist for some reason.
    """
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    os.unlink(attachment.path)

    attachment.delete()


def test_rename():
    """Rename an attachment."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    original_path = attachment.path
    assert os.path.exists(original_path)
    assert len(select("wiki", "SomePage")) == 1

    attachment.move(new_filename="bar.txt")

    assert len(select("wiki", "SomePage")) == 1
    assert attachment.parent_realm == "wiki"
    assert attachment.parent_id == "SomePage"
    assert attachment.filename == "bar.txt"
    assert not os.path.exists(original_path)
    assert os.path.exists(attachment.path)


def test_move_nonexistent_attachment_raises():
    """TracError is raised when moving a non-existent attachment."""
    attachment = Attachment.fetch("wiki", "SomePage")

    with pytest.raises(TracError) as cm:
        attachment.move(
            attachment.parent_realm, attachment.parent_id, attachment.filename
        )
    assert str(cm.value) == "Cannot rename non-existent attachment"


def test_move_attachment_not_modified_raises():
    """TracError is raised when attachment not modified on move."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)

    with pytest.raises(TracError) as cm:
        attachment.move(
            attachment.parent_realm, attachment.parent_id, attachment.filename
        )
    assert str(cm.value) == "Attachment not modified"


def test_move_attachment_to_nonexistent_resource_raises():
    """TracError is raised moving an attachment to nonexistent resource"""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)

    with pytest.raises(TracError) as cm:
        attachment.move("wiki", "NonExistentPage")
    assert str(cm.value) == "NonExistentPage doesn't exist, can't move attachment"


def test_move_attachment_to_existing_path_raises():
    """TracError is raised if target already exists"""
    attachment1 = Attachment.fetch("wiki", "SomePage")
    attachment1.insert("foo.txt", io.BytesIO(), 0)
    attachment2 = Attachment.fetch("wiki", "SomePage")
    attachment2.insert("bar.txt", io.BytesIO(), 0)

    with pytest.raises(TracError) as cm:
        attachment1.move(new_filename=attachment2.filename)
    assert str(cm.value) == (
        'Cannot move attachment "foo.txt" to "wiki:SomePage: '
        'bar.txt" as it already exists'
    )


def test_attachment_change_listeners_called(listener):
    """The move method calls attachment change listeners"""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    attachment.move(new_realm="ticket", new_id=42)
    attachment.delete()

    assert listener.added == [attachment]
    assert listener.deleted == [attachment]
    assert listener.moved == [(attachment, "wiki", "SomePage", "foo.txt")]


def test_attachment_reparented_not_called_on_rename(listener):
    # Trac's listeners may have an `attachment_reparented` method, which
    # is called when the parent changes. With the one signal there is,
    # the arguments tell: here the parent is still the same.
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    attachment.move(new_filename="bar.txt")

    assert len(listener.moved) == 1
    attachment, old_parent_realm, old_parent_id, old_filename = listener.moved[0]
    assert (old_parent_realm, old_parent_id) == (
        attachment.parent_realm,
        attachment.parent_id,
    )
    assert (old_filename, attachment.filename) == ("foo.txt", "bar.txt")


def test_reparent():
    """Change the parent realm and parent id of an attachment"""
    attachment1 = Attachment.fetch("wiki", "SomePage")
    attachment1.insert("foo.txt", io.BytesIO(), 0)
    path1 = attachment1.path
    attachment2 = Attachment.fetch("wiki", "SomePage")
    attachment2.insert("bar.jpg", io.BytesIO(), 0)

    assert len(select("wiki", "SomePage")) == 2
    assert len(select("ticket", 42)) == 0
    assert os.path.exists(path1) and os.path.exists(attachment2.path)

    attachment1.move("ticket", 42)
    assert attachment1.parent_realm == "ticket"
    assert attachment1.resource.parent.realm == "ticket"
    assert attachment1.parent_id == "42"
    assert attachment1.resource.parent.id == "42"

    assert len(select("wiki", "SomePage")) == 1
    assert len(select("ticket", 42)) == 1
    assert not os.path.exists(path1)
    assert os.path.exists(attachment1.path)
    assert os.path.exists(attachment2.path)


def test_reparent_all_to_unknown_realm():
    """TracError is raised when reparenting an attachment unknown realm"""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("bar.txt", io.BytesIO(), 0)

    with pytest.raises(TracError) as cm:
        Attachment.reparent_all("wiki", "SomePage", "unknown_realm", "UnknownId")
    assert str(cm.value) == "unknown_realm doesn't exist, can't move attachment"


def test_reparent_all():
    """Change the parent realm and parent id of multiple attachments."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(), 0)
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("bar.txt", io.BytesIO(), 0)
    assert len(select("wiki", "SomePage")) == 2
    assert len(select("wiki", "WikiStart")) == 0

    Attachment.reparent_all("wiki", "SomePage", "wiki", "WikiStart")

    assert len(select("wiki", "SomePage")) == 0
    assert len(select("wiki", "WikiStart")) == 2


def test_legacy_permission_on_parent():
    """Ensure that legacy action tests are done on parent.  As
    `ATTACHMENT_VIEW` maps to `TICKET_VIEW`, the `TICKET_VIEW` is tested
    against the ticket's resource."""
    perm = PermissionCache()
    attachment = Attachment.fetch("ticket", 42)
    assert "ATTACHMENT_VIEW" in perm(attachment.resource)


def test_resource_exists():
    att = Attachment.fetch("wiki", "WikiStart")
    att.insert("file.txt", io.BytesIO(), 1)
    assert resource_exists(att.resource)


# -- what Trac's tests leave out


def test_fetch_of_missing_attachment():
    with pytest.raises(ResourceNotFound) as cm:
        Attachment.fetch("ticket", 42, "missing.txt")
    assert str(cm.value) == "Attachment 'ticket:42: missing.txt' does not exist."
    assert cm.value.title == "Invalid Attachment"
    with pytest.raises(ResourceNotFound):
        Attachment.fetch(Resource("ticket", 42).child("attachment", "missing.txt"))
    # an attachment resource without parent names no attachment
    with pytest.raises(ResourceNotFound):
        Attachment.fetch(Resource("attachment", "foo.txt"))


def test_attributes():
    attachment = Attachment.fetch("ticket", 43, "foo.txt")
    assert attachment.title == str(attachment) == "ticket:43: foo.txt"
    assert attachment.parent_resource == Resource("ticket", "43")
    assert attachment.resource == Resource("ticket", "43").child(
        "attachment", "foo.txt"
    )
    assert attachment.resource.realm == Attachment.realm == "attachment"


def test_row_without_size_and_time():
    # As Trac reads such a row (of an old or imported database).
    Attachment.objects.create(parent_realm="ticket", parent_id="42", filename="a.txt")
    attachment = Attachment.fetch("ticket", 42, "a.txt")
    assert attachment.size == 0
    assert attachment.date == from_utimestamp(0)
    assert select("ticket", 42) == [attachment]


def test_insert_stores_the_content_and_the_record(listener):
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.author = "joe"
    attachment.description = "The notes"
    attachment.insert("notes.txt", io.BytesIO(b"some notes"), 10, DATETIME)

    assert attachment.exists
    with attachment.open() as fd:
        assert fd.read() == b"some notes"
    row = Attachment.objects.get(parent_realm="wiki", parent_id="SomePage")
    assert (row.filename, row.size, row.date) == ("notes.txt", 10, DATETIME)
    assert (row.author, row.description) == ("joe", "The notes")
    assert row == attachment
    assert listener.added == [attachment]


def test_insert_into_nonexistent_resource(listener):
    attachment = Attachment.fetch("wiki", "NonExistentPage")
    with pytest.raises(ResourceNotFound) as cm:
        attachment.insert("foo.txt", io.BytesIO(), 0)
    assert str(cm.value) == "NonExistentPage doesn't exist, can't create attachment"
    assert not os.path.exists(get_attachments_dir())
    assert listener.added == []


def test_insert_with_invalid_path():
    """A parent which would have its attachments outside of the
    attachments directory is refused, even if it exists."""

    class AnythingExists(Component, IResourceManager):
        def get_resource_realms(self):
            yield "../../../../../sth/private"
            yield "../attachments-of-others"

        def resource_exists(self, resource):
            return True

    registry.enable_component(AnythingExists)
    for realm in ("../../../../../sth/private", "../attachments-of-others"):
        attachment = Attachment.fetch(realm, 42)
        with pytest.raises(TracError) as cm:
            attachment.insert("foo.txt", io.BytesIO(), 0)
        assert str(cm.value) == (
            f'Cannot create attachment "foo.txt" as {realm}:42 is invalid'
        )
        assert not isinstance(cm.value, ResourceNotFound)
    assert not Attachment.objects.exclude(parent_realm="ticket").exists()


def test_failed_insert_leaves_no_file():
    """When the record cannot be written, the file is not kept: it would
    take the name from the next attachment of that name."""
    attachment = Attachment.fetch("wiki", "SomePage")
    attachment.insert("foo.txt", io.BytesIO(b"1"), 1)
    os.unlink(attachment.path)  # the record is there without its file

    second = Attachment.fetch("wiki", "SomePage")
    with pytest.raises(IntegrityError), transaction.atomic():
        second.insert("foo.txt", io.BytesIO(b"2"), 1)
    assert not os.path.exists(attachment.path)
    assert second.filename is None
    assert not second.exists
    assert len(select("wiki", "SomePage")) == 1


def test_open_of_missing_file():
    attachment = Attachment.fetch("ticket", 43, "foo.txt")  # a record only
    with pytest.raises(ResourceNotFound) as cm:
        attachment.open()
    assert str(cm.value) == "Attachment 'foo.txt' not found"


def test_delete_as_django_does(listener):
    attachment = attach("wiki", "SomePage", "foo.txt")
    path = attachment.path

    assert attachment.delete() == (1, {"attachments.Attachment": 1})

    assert not attachment.exists
    assert attachment.filename == "foo.txt"  # still tells what it was
    assert not os.path.exists(path)
    assert listener.deleted == [attachment]


def test_delete_all():
    attachment1 = attach("wiki", "SomePage", "foo.txt")
    attachment2 = attach("wiki", "SomePage", "bar.jpg")
    other = attach("wiki", "WikiStart", "foo.txt")
    attachment_dir = os.path.dirname(attachment1.path)
    assert os.path.dirname(attachment2.path) == attachment_dir

    Attachment.delete_all("wiki", "SomePage")

    assert select("wiki", "SomePage") == []
    assert not os.path.exists(attachment_dir)
    assert select("wiki", "WikiStart") == [other]
    assert os.path.exists(other.path)
    # nothing to do, nothing done
    Attachment.delete_all("wiki", "SomePage")


def test_reparent_all_moves_the_files(listener):
    attachment = attach("wiki", "SomePage", "foo.txt", b"foo")
    attach("wiki", "SomePage", "bar.txt", b"bar")
    old_dir = os.path.dirname(attachment.path)

    Attachment.reparent_all("wiki", "SomePage", "ticket", 42)

    assert not os.path.exists(old_dir)
    assert sorted(a.filename for a in select("ticket", 42)) == ["bar.txt", "foo.txt"]
    with Attachment.fetch("ticket", 42, "foo.txt").open() as fd:
        assert fd.read() == b"foo"
    assert sorted(moved[1:] for moved in listener.moved) == [
        ("wiki", "SomePage", "bar.txt"),
        ("wiki", "SomePage", "foo.txt"),
    ]


def test_move_to_existing_record_raises():
    """The target is also taken when there's only its record left."""
    attachment1 = attach("wiki", "SomePage", "foo.txt")
    attachment2 = attach("wiki", "SomePage", "bar.txt")
    os.unlink(attachment2.path)

    with pytest.raises(TracError) as cm:
        attachment1.move(new_filename="bar.txt")
    assert str(cm.value) == (
        'Cannot move attachment "foo.txt" to "wiki:SomePage: '
        'bar.txt" as it already exists'
    )
    assert attachment1.filename == "foo.txt"
    assert os.path.exists(attachment1.path)


def test_failing_listeners_are_ignored():
    def fail(sender, **kwargs):
        raise RuntimeError("listener failure")

    all_signals = (
        signals.attachment_added,
        signals.attachment_moved,
        signals.attachment_deleted,
    )
    for signal in all_signals:
        signal.connect(fail)
    try:
        attachment = attach("wiki", "SomePage", "foo.txt")
        attachment.move(new_filename="bar.txt")
        assert [a.filename for a in select("wiki", "SomePage")] == ["bar.txt"]
        attachment.delete()
    finally:
        for signal in all_signals:
            signal.disconnect(fail)
    assert select("wiki", "SomePage") == []
