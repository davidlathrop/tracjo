"""Attachments (ported from the ``Attachment`` class of ``trac.attachment``)."""

import hashlib
import logging
import os
import re
import shutil
from contextlib import suppress
from datetime import datetime

from django.db import models, transaction

from tracjo.core.exceptions import TracError
from tracjo.core.fields import UTimestampField
from tracjo.core.resource import (
    Resource,
    ResourceNotFound,
    ResourceSystem,
    get_resource_name,
    resource_exists,
)
from tracjo.utils.datefmt import datetime_now, from_utimestamp, to_datetime, utc
from tracjo.utils.text import exception_to_unicode
from tracjo.utils.translation import _

from . import signals
from .api import ATTACHMENT_REALM, get_attachments_dir

__all__ = ["Attachment"]

log = logging.getLogger(__name__)


class Attachment(models.Model):
    """A file attached to a resource: one row of Trac's ``attachment``
    table, and the file itself in the attachments directory.

    An attachment is worked on through `fetch`, which takes the place of
    the constructor of Trac's class::

        attachment = Attachment.fetch("wiki", "SandBox", "notes.txt")
        attachment.open()           # the content, as a binary file

        attachment = Attachment.fetch("wiki", "SandBox")    # a new one
        attachment.author = "joe"
        attachment.description = "Notes of the meeting"
        attachment.insert("notes.txt", fileobj, size)

    The files are kept where Trac keeps them, so that the ``files``
    directory of a Trac environment can be taken over as it is: in
    ``<MEDIA_ROOT>/attachments/<realm>/<h[:3]>/<h>/<f><ext>``, where ``h``
    is the SHA-1 of the parent id and ``f`` that of the file name.

    `insert`, `delete`, `move`, `delete_all` and `reparent_all` change
    the database and the files together. They are the only way to do so:
    deleting or updating rows through a queryset leaves the files alone.
    The file system takes no part in the transactions of the database: if
    a transaction is rolled back after one of these operations, the
    change made to the files stays.
    """

    # The column `id` is not the key of the table but the id of the parent
    # resource, which leaves no room for Django's usual surrogate key.
    uid = models.BigAutoField(primary_key=True)
    parent_realm = models.CharField(max_length=255, db_column="type")
    parent_id = models.CharField(max_length=255, db_column="id")
    filename = models.CharField(max_length=255)
    size = models.IntegerField(null=True)
    date = UTimestampField(null=True, db_column="time")
    # Trac's columns are nullable, and SQL written for Trac relies on it.
    description = models.TextField(null=True, blank=True)  # noqa: DJ001
    author = models.TextField(null=True, blank=True)  # noqa: DJ001

    class Meta:
        db_table = "attachment"
        constraints = [
            models.UniqueConstraint(
                fields=["parent_realm", "parent_id", "filename"],
                name="attachment_unique",
            )
        ]
        verbose_name = "attachment"

    realm = ATTACHMENT_REALM

    def __str__(self):
        return self.title

    def __repr__(self):
        return f"<{type(self).__name__} {self.filename!r}>"

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        attachment = super().from_db(db, field_names, values, **kwargs)
        # As Trac reads the rows: a size or a time which is not set is 0.
        loaded = attachment.__dict__  # leaves deferred fields alone
        if "size" in loaded:
            attachment.size = int(attachment.size) if attachment.size else 0
        if "date" in loaded and attachment.date is None:
            attachment.date = from_utimestamp(0)
        return attachment

    @classmethod
    def fetch(cls, parent_realm_or_attachment_resource, parent_id=None, filename=None):
        """Return an existing attachment, or a new attachment object.

        :param parent_realm_or_attachment_resource: the realm of the
            parent resource, or the `Resource` of the attachment, which
            then says it all
        :param parent_id: the id of the parent resource
        :param filename: the name of the attachment

        Without a file name, the result is a new attachment of that
        parent, of which `filename`, `description`, `size`, `date` and
        `author` are `None`: it is there to be given a description and an
        author, then stored with `insert`.

        :raises ResourceNotFound: if a file name is given and the parent
            has no such attachment
        """
        if isinstance(parent_realm_or_attachment_resource, Resource):
            resource = parent_realm_or_attachment_resource
            parent = resource.parent
            if parent is None:
                raise ResourceNotFound(
                    _("Unparented attachment %(id)s", id=resource.id),
                    _("Invalid Attachment"),
                )
            parent_realm = parent.realm
            parent_id = str(parent.id)
            filename = resource.id
        else:
            parent_realm = parent_realm_or_attachment_resource
            parent_id = str(parent_id)

        if filename:
            attachment = cls.objects.filter(
                parent_realm=parent_realm, parent_id=parent_id, filename=filename
            ).first()
            if attachment is None:
                attachment = cls(
                    parent_realm=parent_realm, parent_id=parent_id, filename=filename
                )
                raise ResourceNotFound(
                    _("Attachment '%(title)s' does not exist.", title=attachment.title),
                    _("Invalid Attachment"),
                )
            return attachment
        return cls(
            parent_realm=parent_realm,
            parent_id=parent_id,
            filename=None,
            description=None,
            size=None,
            date=None,
            author=None,
        )

    @property
    def resource(self):
        return self.parent_resource.child(self.realm, self.filename)

    @property
    def parent_resource(self):
        """The resource the file is attached to."""
        return Resource(self.parent_realm, self.parent_id)

    @property
    def exists(self):
        """Whether the attachment is stored."""
        return self.pk is not None

    # _get_path() and _get_hashed_filename() are class methods so that they
    # can be used to convert the attachments of a Trac environment.

    @classmethod
    def _get_path(cls, attachments_dir, parent_realm, parent_id, filename):
        """Get the path of an attachment.

        WARNING: This is the layout of the ``files/attachments`` directory
        of Trac since its database version 28. Changing it would orphan
        the files of existing environments.
        """
        path = os.path.join(attachments_dir, parent_realm)
        hash = hashlib.sha1(parent_id.encode("utf-8")).hexdigest()
        path = os.path.join(path, hash[0:3], hash)
        if filename:
            path = os.path.join(path, cls._get_hashed_filename(filename))
        return os.path.normpath(path)

    _extension_re = re.compile(r"\.[A-Za-z0-9]+\Z")

    @classmethod
    def _get_hashed_filename(cls, filename):
        """Get the hashed filename corresponding to the given filename.

        WARNING: See `_get_path`.
        """
        hash = hashlib.sha1(filename.encode("utf-8")).hexdigest()
        match = cls._extension_re.search(filename)
        return hash + match.group(0) if match else hash

    @property
    def path(self):
        """The path of the file, or without a file name the path of the
        directory holding the attachments of the parent."""
        return self._get_path(
            get_attachments_dir(), self.parent_realm, self.parent_id, self.filename
        )

    @property
    def title(self):
        return f"{self.parent_realm}:{self.parent_id}: {self.filename}"

    def _rows(self):
        """The row of this attachment, by its key in Trac's table."""
        return type(self).objects.filter(
            parent_realm=self.parent_realm,
            parent_id=self.parent_id,
            filename=self.filename,
        )

    def delete(self, using=None, keep_parents=False):
        """Delete the attachment, both the record in the database and
        the file itself.

        This is the ``delete`` of Trac's class and of Django's at once:
        the arguments, which Trac's doesn't have, and the return value
        are those of `django.db.models.Model.delete`.
        """
        assert self.filename, "Cannot delete non-existent attachment"

        rows = self._rows()
        if using is not None:
            rows = rows.using(using)
        with transaction.atomic(using=using):
            deleted = rows.delete()
            path = self.path
            if os.path.isfile(path):
                try:
                    os.unlink(path)
                except OSError as e:
                    log.error(
                        "Failed to delete attachment file %s: %s",
                        path,
                        exception_to_unicode(e, traceback=True),
                    )
                    raise TracError(_("Could not delete attachment")) from e
        self.pk = None
        self._state.adding = True

        log.info("Attachment removed: %s", self.title)

        signals.attachment_deleted.send_robust(sender=type(self), attachment=self)
        return deleted

    def move(self, new_realm=None, new_id=None, new_filename=None):
        """Move the attachment, changing one or more of its parent realm,
        parent id and filename.

        The new parent resource must exist.
        """
        self._move(new_realm, new_id, new_filename, new_parent_must_exist=True)

    def insert(self, filename, fileobj, size, t=None):
        """Create a new Attachment record and save the file content.

        If the parent already has an attachment of that name, a number is
        added to the name (``notes.2.txt``): see `filename` afterwards.

        :param filename: the name of the attachment
        :param fileobj: a binary file-like object, of which the content
            is copied
        :param size: the size of the content, in bytes
        :param t: the `datetime` of the attachment; now by default
        """
        self.size = int(size) if size else 0
        self.filename = None
        if t is None:
            t = datetime_now(utc)
        elif not isinstance(t, datetime):  # Compatibility with 0.11
            t = to_datetime(t, utc)
        self.date = t

        parent_resource = self.parent_resource
        if not resource_exists(parent_resource):
            raise ResourceNotFound(
                _(
                    "%(parent)s doesn't exist, can't create attachment",
                    parent=get_resource_name(parent_resource),
                )
            )

        if not self._is_valid_path(self.path):
            raise TracError(
                _(
                    'Cannot create attachment "%(att)s" as %(realm)s:%(id)s is invalid',
                    att=filename,
                    realm=self.parent_realm,
                    id=self.parent_id,
                )
            )

        dir = self.path
        os.makedirs(dir, exist_ok=True)
        filename, targetfile = self._create_unique_file(dir, filename)
        try:
            with targetfile, transaction.atomic():
                self.pk = None
                self._state.adding = True
                self.filename = filename
                self.save(force_insert=True)
                shutil.copyfileobj(fileobj, targetfile)
        except BaseException:
            # Nothing is stored. Trac leaves the file behind, which later
            # takes the name from an attachment that really has it.
            self.pk = None
            self._state.adding = True
            self.filename = None
            with suppress(OSError):
                os.unlink(os.path.join(dir, self._get_hashed_filename(filename)))
            raise

        log.info("New attachment: %s by %s", self.title, self.author)

        signals.attachment_added.send_robust(sender=type(self), attachment=self)

    @classmethod
    def select(cls, parent_realm, parent_id):
        """Iterator yielding all `Attachment` instances attached to
        resource identified by `parent_realm` and `parent_id`, the oldest
        first.
        """
        yield from cls.objects.filter(
            parent_realm=parent_realm, parent_id=str(parent_id)
        ).order_by("date", "filename")

    @classmethod
    def delete_all(cls, parent_realm, parent_id):
        """Delete all attachments of a given resource."""
        attachment_dir = None
        with transaction.atomic():
            for attachment in cls.select(parent_realm, parent_id):
                attachment_dir = os.path.dirname(attachment.path)
                attachment.delete()
        if attachment_dir:
            cls._remove_dir(attachment_dir)

    @classmethod
    def reparent_all(cls, parent_realm, parent_id, new_realm, new_id):
        """Reparent all attachments of a given resource to another resource."""
        attachment_dir = None
        with transaction.atomic():
            for attachment in list(cls.select(parent_realm, parent_id)):
                attachment_dir = os.path.dirname(attachment.path)
                attachment._move(new_realm, new_id)
        if attachment_dir:
            cls._remove_dir(attachment_dir)

    @staticmethod
    def _remove_dir(attachment_dir):
        """Remove the directory which held the attachments of a resource
        and is expected to be empty."""
        try:
            os.rmdir(attachment_dir)
        except OSError as e:
            log.error(
                "Can't delete attachment directory %s: %s",
                attachment_dir,
                exception_to_unicode(e, traceback=True),
            )

    def open(self):
        """Return the content of the attachment as a binary file object,
        for the caller to close.

        :raises ResourceNotFound: if the file is not there
        """
        path = self.path
        log.debug("Trying to open attachment at %s", path)
        try:
            fd = open(path, "rb")  # noqa: SIM115
        except OSError:
            raise ResourceNotFound(
                _("Attachment '%(filename)s' not found", filename=self.filename)
            ) from None
        return fd

    def _move(
        self,
        new_realm=None,
        new_id=None,
        new_filename=None,
        new_parent_must_exist=False,
    ):
        """Move the attachment, changing one or more of its parent realm,
        parent id and filename.
        """
        if not self.filename:
            raise TracError(_("Cannot rename non-existent attachment"))

        if new_realm is None:
            new_realm = self.parent_realm
        new_id = self.parent_id if new_id is None else str(new_id)
        if new_filename is None:
            new_filename = self.filename
        if (new_realm, new_id, new_filename) == (
            self.parent_realm,
            self.parent_id,
            self.filename,
        ):
            raise TracError(_("Attachment not modified"))

        new_path = self._get_path(
            get_attachments_dir(), new_realm, new_id, new_filename
        )
        new_title = f"{new_realm}:{new_id}: {new_filename}"

        if new_parent_must_exist:
            new_parent_resource = Resource(new_realm, new_id)
            if not resource_exists(new_parent_resource):
                raise ResourceNotFound(
                    _(
                        "%(target)s doesn't exist, can't move attachment",
                        target=get_resource_name(new_parent_resource),
                    )
                )
        elif new_realm not in ResourceSystem().get_known_realms():
            raise ResourceNotFound(
                _("%(target)s doesn't exist, can't move attachment", target=new_realm)
            )

        if not self._is_valid_path(new_path):
            raise TracError(
                _(
                    'Cannot move attachment "%(att)s" as "%(title)s" is invalid',
                    att=self.filename,
                    title=new_title,
                )
            )

        # Trac looks at the file only, and fails on the key of the table
        # when the record is there without its file.
        new_rows = type(self).objects.filter(
            parent_realm=new_realm, parent_id=new_id, filename=new_filename
        )
        if os.path.exists(new_path) or new_rows.exists():
            raise TracError(
                _(
                    'Cannot move attachment "%(att)s" to "%(title)s" '
                    "as it already exists",
                    att=self.filename,
                    title=new_title,
                )
            )

        with transaction.atomic():
            self._rows().update(
                parent_realm=new_realm, parent_id=new_id, filename=new_filename
            )
            dirname = os.path.dirname(new_path)
            if not os.path.exists(dirname):
                os.makedirs(dirname)
            path = self.path
            if os.path.isfile(path):
                try:
                    os.rename(path, new_path)
                except OSError as e:
                    log.error(
                        "Failed to move attachment file %s: %s",
                        path,
                        exception_to_unicode(e, traceback=True),
                    )
                    raise TracError(
                        _('Could not move attachment "%(title)s"', title=self.title)
                    ) from e

        old_realm = self.parent_realm
        old_id = self.parent_id
        old_filename = self.filename
        self.parent_realm = new_realm
        self.parent_id = new_id
        self.filename = new_filename
        log.info("Attachment moved: %s", self.title)

        signals.attachment_moved.send_robust(
            sender=type(self),
            attachment=self,
            old_parent_realm=old_realm,
            old_parent_id=old_id,
            old_filename=old_filename,
        )

    def _create_unique_file(self, dir, filename):
        parts = os.path.splitext(filename)
        flags = os.O_CREAT + os.O_WRONLY + os.O_EXCL
        if hasattr(os, "O_BINARY"):
            flags += os.O_BINARY
        idx = 1
        while True:
            path = os.path.join(dir, self._get_hashed_filename(filename))
            try:
                return filename, os.fdopen(os.open(path, flags, 0o666), "wb")
            except FileExistsError:
                idx += 1
                # A sanity check
                if idx > 100:
                    raise Exception("Failed to create unique name: " + path) from None
                filename = f"{parts[0]}.{idx}{parts[1]}"

    def _is_valid_path(self, path):
        """Return True if the path to the attachment is inside the
        environment attachments directory.
        """
        attachments_dir = get_attachments_dir()
        return path == attachments_dir or path.startswith(attachments_dir + os.sep)
