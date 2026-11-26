"""Wiki pages (ported from ``trac.wiki.model``)."""

import logging

from django.db import models, transaction

from tracjo.core.exceptions import TracError
from tracjo.core.fields import UTimestampField
from tracjo.core.resource import Resource
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.utils.translation import _

from . import signals
from .api import WikiSystem, validate_page_name

__all__ = ["WikiPage", "invalidate_caches"]

log = logging.getLogger(__name__)


class WikiPage(models.Model):
    """A version of a wiki page: one row of Trac's ``wiki`` table.

    A page is worked on through `fetch`, which returns its latest (or the
    requested) version, or a new page if there is none yet::

        page = WikiPage.fetch("SandBox")
        page.exists                 # False if there's no such page
        page.text = "Play here."
        page.save_changes("joe", "initial content")

    `save_changes`, `remove`, `rename` and `edit_comment` are the
    operations of Trac's model on the page as a whole. Django's `save()`
    and `delete()` keep their meaning and concern this one row.
    """

    name = models.CharField(max_length=255)
    version = models.IntegerField()
    time = UTimestampField(null=True)
    # Trac's columns are nullable, and SQL written for Trac relies on it.
    author = models.TextField(null=True, blank=True)  # noqa: DJ001
    text = models.TextField(null=True, blank=True)  # noqa: DJ001
    comment = models.TextField(null=True, blank=True)  # noqa: DJ001
    readonly = models.IntegerField(null=True, default=0)

    class Meta:
        db_table = "wiki"
        constraints = [
            models.UniqueConstraint(fields=["name", "version"], name="wiki_unique")
        ]
        indexes = [models.Index(fields=["time"], name="wiki_time_idx")]
        verbose_name = "wiki page version"

    realm = WikiSystem.realm

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # `resource.version` is None when no version was asked for and the
        # object represents the most recent version of the page, which the
        # web interface relies on to tell the two apart. `version` is
        # always the version of the page.
        self._resource_version = None
        # A page that has not been stored has neither text nor flag yet.
        self.old_text = ""
        self.old_readonly = 0

    def __str__(self):
        return f"{self.name}@{self.version}"

    def __repr__(self):
        if self.name is None:
            name = self.name
        else:
            name = f"{self.name}@{self.version}"
        return f"<{type(self).__name__} {name!r}>"

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        page = super().from_db(db, field_names, values, **kwargs)
        page._remember()
        return page

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember()

    def _remember(self):
        """Keep the stored text and read-only flag, which tell
        `save_changes` what has changed."""
        loaded = self.__dict__  # leaves deferred fields alone
        if "readonly" in loaded:
            self.readonly = int(self.readonly) if self.readonly else 0
        self.old_text = loaded.get("text")
        self.old_readonly = loaded.get("readonly", 0)

    @classmethod
    def fetch(cls, name=None, version=None):
        """Return an existing page, or a new page object.

        :param name: the page name or a `Resource` object.
        :param version: the page version. The value takes precedence over the
                        `Resource` version when both are specified.

        If the page or that version of it does not exist, the object
        returned has `exists` false and its `version` is 0.
        """
        if version:
            try:
                version = int(version)
            except ValueError:
                version = None

        if isinstance(name, Resource):
            resource = name
            name = resource.id
            if version is None and resource.version is not None:
                try:
                    version = int(resource.version)
                except ValueError:
                    version = None

        page = cls(name=name)
        page._resource_version = version
        page._fetch(name, version)
        page.old_text = page.text
        page.old_readonly = page.readonly
        return page

    def _fetch(self, name, version=None):
        """Load the given or else the latest version of the page `name`
        into this object."""
        row = None
        if name:
            rows = type(self).objects.filter(name=name)
            if version is not None:
                row = rows.filter(version=int(version)).first()
            else:
                row = rows.order_by("-version").first()
        if row is not None:
            self.pk = row.pk
            self._state.adding = False
            self._state.db = row._state.db
            self.version = int(row.version)
            self.author = row.author
            self.time = row.time
            self.text = row.text
            self.comment = row.comment
            self.readonly = row.readonly
        else:
            self.pk = None
            self._state.adding = True
            self.version = 0
            self.text = self.comment = self.author = ""
            self.time = None
            self.readonly = 0

    @property
    def resource(self):
        return Resource(self.realm, self.name, self._resource_version)

    @property
    def exists(self):
        return (self.version or 0) > 0

    def remove(self, version=None):
        """Delete one or all versions of a page (Trac's ``delete``)."""
        if not self.exists:
            raise TracError(_("Cannot delete non-existent page"))

        rows = type(self).objects.filter(name=self.name)
        with transaction.atomic():
            # Deleting through the queryset sends `post_delete` for each
            # row, which is what invalidates the caches.
            if version is None:
                # Delete a wiki page completely
                rows.delete()
                log.info("Deleted page %s", self.name)
            else:
                # Delete only a specific page version
                rows.filter(version=version).delete()
                log.info("Deleted version %d of page %s", version, self.name)

            if version is None or version == self.version:
                self._fetch(self.name, None)

            # Let change listeners know about the deletion
            if not self.exists:
                # Trac deletes the attachments of the page here. The
                # attachment app does it on this signal, which is therefore
                # sent inside the transaction.
                signals.wiki_page_deleted.send(sender=type(self), page=self)
            else:
                signals.wiki_page_version_deleted.send(sender=type(self), page=self)

    def save_changes(self, author, comment, t=None, replace=False):
        """Save a new version of a page (Trac's ``save``).

        If only the `readonly` flag has changed, no version is added. With
        `replace`, the text of the current version is replaced.
        """
        if not validate_page_name(self.name):
            raise TracError(_("Invalid Wiki page name '%(name)s'", name=self.name))

        new_text = self.text != self.old_text
        if not new_text and self.readonly == self.old_readonly:
            raise TracError(_("Page not modified"))
        t = t or datetime_now(utc)

        rows = type(self).objects.filter(name=self.name)
        with transaction.atomic():
            if new_text:
                if replace and self.version != 0:
                    rows.filter(version=self.version).update(text=self.text)
                    invalidate_caches(self.name)
                else:
                    self.pk = None
                    self._state.adding = True
                    self.version += 1
                    self.author = author
                    self.comment = comment
                    self.time = t
                    self.save(force_insert=True)
            else:
                rows.update(readonly=self.readonly)

        self.author = author
        self.comment = comment
        self.time = t

        # As in Trac, a failing listener doesn't make the change fail.
        if self.version == 1:
            signals.wiki_page_added.send_robust(sender=type(self), page=self)
        else:
            signals.wiki_page_changed.send_robust(
                sender=type(self),
                page=self,
                version=self.version,
                t=t,
                comment=comment,
                author=author,
            )

        self.old_readonly = self.readonly
        self.old_text = self.text

    def rename(self, new_name):
        """Rename wiki page in-place, keeping the history intact.
        Renaming a page this way will eventually leave dangling references
        to the old page - which literally doesn't exist anymore.
        """
        if not self.exists:
            raise TracError(_("Cannot rename non-existent page"))

        if not new_name:
            raise TracError(_("A new name is mandatory for a rename."))

        if self.name == new_name:
            raise TracError(_("Page name is unchanged."))

        if not validate_page_name(new_name):
            raise TracError(_("Invalid Wiki page name '%(name)s'", name=new_name))
        old_name = self.name

        with transaction.atomic():
            new_page = type(self).fetch(new_name)
            if new_page.exists:
                raise TracError(_("The page '%(name)s' already exists.", name=new_name))

            type(self).objects.filter(name=old_name).update(name=new_name)
            invalidate_caches(old_name, new_name, names_changed=True)

            # Trac reparents the attachments of the page here. The
            # attachment app does it on this signal, which is therefore
            # sent inside the transaction.
            self.name = new_name
            try:
                signals.wiki_page_renamed.send(
                    sender=type(self), page=self, old_name=old_name
                )
            except Exception:
                self.name = old_name  # the renaming is rolled back
                raise

        log.info("Renamed page %s to %s", old_name, new_name)

    def edit_comment(self, new_comment):
        """Edit comment of wiki page version in-place."""
        if not self.exists:
            raise TracError(_("Cannot edit comment of non-existent page"))

        old_comment = self.comment

        type(self).objects.filter(name=self.name, version=self.version).update(
            comment=new_comment
        )

        self.comment = new_comment
        log.info(
            "Changed comment on page %s version %s to %s",
            self.name,
            self.version,
            new_comment,
        )

        signals.wiki_page_comment_modified.send(
            sender=type(self), page=self, old_comment=old_comment
        )

    def get_history(self):
        """Retrieve the edit history of a wiki page.

        :return: a tuple containing the `version`, `datetime`, `author`
                 and `comment`.
        """
        yield from (
            type(self)
            .objects.filter(name=self.name, version__lte=self.version)
            .order_by("-version")
            .values_list("version", "time", "author", "comment")
        )


def invalidate_caches(*names, names_changed=False):
    """Invalidate what is cached from the rows of the pages `names`.

    Rows saved or deleted one by one do it by themselves (see
    `tracjo.wiki.apps`); this is for what changes rows without sending
    model signals, such as `QuerySet.update` and `bulk_create`.

    :param names_changed: whether the set of page names may have changed
    """
    from .interwiki import InterWikiMap

    if names_changed:
        WikiSystem().invalidate()
    if InterWikiMap._page_name in names:
        InterWikiMap().invalidate()
