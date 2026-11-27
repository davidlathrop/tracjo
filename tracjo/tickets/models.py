"""Tickets and what classifies them: types, priorities, components,
milestones, versions... (ported from ``trac.ticket.model``).

The models keep the interface of Trac's model classes, without the ``env``
argument. Where Trac's constructor loads an object by its key, the models
have a `fetch` class method, the constructor being Django's::

    ticket = Ticket.fetch(42)           # Trac: Ticket(env, 42)
    ticket["milestone"] = "milestone1"
    ticket.save_changes("joe", "Scheduled.")

    ticket = Ticket()                   # a new ticket
    ticket["summary"] = "It doesn't work"
    ticket.insert()

    Milestone.fetch("milestone1")       # Trac: Milestone(env, "milestone1")
    Priority.select()                   # Trac: Priority.select(env)

Django's `save()` writes the row of an object and nothing else: what Trac
does when an object is created or changed (validation, change history,
renaming in the tickets, signals) is in `insert`, `update` and
`Ticket.save_changes`. `delete()` does what Trac's ``delete`` does.

Reports (``Report``) are shown by the report module, `tracjo.tickets.report`.
"""
# ruff: noqa: DJ001 - Trac's text columns are nullable and empty values are
# stored as NULL, which SQL written for Trac relies on.

import logging
from contextlib import contextmanager

from django.db import IntegrityError, models, router, transaction
from django.db.models import Max, OuterRef, Q, Subquery
from django.db.models.functions import Cast

from tracjo.core import components as core
from tracjo.core.cache import cached
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.fields import UTimestampField
from tracjo.core.resource import Resource, ResourceExistsError, ResourceNotFound
from tracjo.utils import as_int, embedded_numbers, lazy, to_list
from tracjo.utils.datefmt import (
    datetime_now,
    from_utimestamp,
    parse_date,
    to_utimestamp,
    utc,
    utcmax,
)
from tracjo.utils.text import empty, stripws
from tracjo.utils.translation import N_, _, gettext

from . import signals
from .api import TicketSystem

__all__ = [
    "AbstractEnum",
    "Component",
    "Enum",
    "Milestone",
    "MilestoneCache",
    "Priority",
    "Report",
    "Resolution",
    "Severity",
    "Status",
    "Ticket",
    "TicketChange",
    "TicketCustom",
    "Type",
    "Version",
    "invalidate_caches",
    "simplify_whitespace",
    "sort_tickets_by_priority",
]

log = logging.getLogger(__name__)


def _fixup_cc_list(cc_value):
    """Fix up cc list separators and remove duplicates."""
    cclist = []
    for cc in to_list(cc_value, r"[;,\s]+"):
        if cc not in cclist:
            cclist.append(cc)
    return ", ".join(cclist)


def _db_str_to_datetime(value):
    if value is None:
        return None
    try:
        return from_utimestamp(int(value))
    except ValueError, OverflowError:
        pass
    try:
        return parse_date(value.strip(), utc, "datetime")
    except Exception:
        return None


def _datetime_to_db_str(dt, is_custom_field):
    if not dt:
        return None
    ts = to_utimestamp(dt)
    if is_custom_field:
        # Padding with '0' would be easy to sort in report page for a user
        fmt = "%018d" if ts >= 0 else "%+017d"
        return fmt % ts
    else:
        return ts


def _to_null(value):
    return value if value else None


def _null_to_empty(value):
    return value if value else empty


def _nulls_to_empty(obj, *names):
    """Turn the NULLs read from the text columns `names` into empty
    strings, which is what Trac's models have for them."""
    loaded = obj.__dict__  # leaves deferred fields alone
    for name in names:
        if name in loaded:
            loaded[name] = _null_to_empty(loaded[name])


@contextmanager
def _empty_as_null(obj, *names):
    """Have the empty values of the text columns `names` written as NULL,
    which is how Trac stores them, while the object keeps them as they
    are."""
    loaded = obj.__dict__
    kept = {name: loaded[name] for name in names if name in loaded}
    for name, value in kept.items():
        loaded[name] = _to_null(value)
    try:
        yield
    finally:
        loaded.update(kept)


def _saves(name, update_fields=None, **kwargs):
    """Tell whether `save` called with these keyword arguments writes the
    column `name`."""
    return update_fields is None or name in update_fields


def _insert(obj, message):
    """Insert the row of `obj`, a row of its own even if the object was
    read from another one.

    :raises ResourceExistsError: with `message`, if the key is taken
    """
    pk, adding = obj.pk, obj._state.adding
    obj.pk = None
    obj._state.adding = True
    try:
        with transaction.atomic():
            obj.save(force_insert=True)
    except IntegrityError:
        obj.pk, obj._state.adding = pk, adding
        raise ResourceExistsError(message) from None


def _update(obj, message):
    """Update the row of `obj`.

    :raises ResourceExistsError: with `message`, if the new key is taken
    """
    try:
        with transaction.atomic():
            obj.save(force_update=True)
    except IntegrityError:
        raise ResourceExistsError(message) from None


def simplify_whitespace(name):
    """Strip spaces and remove duplicate spaces within names"""
    if name:
        return " ".join(name.split())
    return name


def sort_tickets_by_priority(ids):
    """Return the ids of the existing tickets among `ids`, ordered by the
    value of their priority, the tickets without a known priority last."""
    tickets = [int(id_) for id_ in ids]
    values = dict(Priority.objects.values_list("name", "value"))

    def order(row):
        tkt_id, priority = row
        value = values.get(priority) or ""
        try:
            number = int(value)
        except ValueError:
            number = 0
        return value == "", number, tkt_id

    rows = Ticket.objects.filter(id__in=tickets).values_list("id", "priority")
    return [row[0] for row in sorted(rows, key=order)]


class Ticket(models.Model):
    """A ticket: one row of Trac's ``ticket`` table, with the values of
    its custom fields (``ticket_custom``) and its history
    (``ticket_change``).

    The fields of a ticket, standard and custom, are read and changed
    with ``ticket[name]``, which is what remembers the changes that
    `save_changes` records. The attributes of the columns (``ticket.status``)
    follow these values; assigning to them, like calling `save()`, bypasses
    the change history.

    ``ticket.version`` is the ``version`` field of the ticket. The version
    of the *resource*, which Trac keeps in that attribute, is only found in
    ``ticket.resource.version``.
    """

    type = models.TextField(null=True, blank=True)
    time = UTimestampField(null=True)
    changetime = UTimestampField(null=True)
    component = models.TextField(null=True, blank=True)
    severity = models.TextField(null=True, blank=True)
    priority = models.TextField(null=True, blank=True)
    owner = models.TextField(null=True, blank=True)
    reporter = models.TextField(null=True, blank=True)
    cc = models.TextField(null=True, blank=True)
    version = models.TextField(null=True, blank=True)
    milestone = models.TextField(null=True, blank=True)
    # Indexed, hence not a `TextField`, which MySQL cannot index.
    status = models.CharField(max_length=255, null=True, blank=True)
    resolution = models.TextField(null=True, blank=True)
    summary = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    keywords = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "ticket"
        indexes = [
            models.Index(fields=["time"], name="ticket_time_idx"),
            models.Index(fields=["status"], name="ticket_status_idx"),
        ]

    realm = "ticket"

    # Fields that must not be modified directly by the user
    # 'owner' should eventually be a protected field (#2045)
    protected_fields = "resolution", "status", "time", "changetime"

    # `ticket[name]` must not make a ticket iterable: there's no end to it.
    __iter__ = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._resource_version = None
        # The values of the fields and those they had before being
        # changed, filled on first use: see `values` and `_old`.
        self._values = None
        self._old_values = {}

    def __str__(self):
        return f"#{self.id}"

    def __repr__(self):
        return f"<{type(self).__name__} {self.id!r}>"

    def __getitem__(self, name):
        values = self.values
        if name in values:
            return values[name]
        # Django's templates try `ticket["id"]` before `ticket.id`: what is
        # an attribute of the ticket and not one of its fields is not
        # answered here, so that they get to the attribute.
        if (
            name not in self.fields
            and name not in _TICKET_COLUMNS
            and hasattr(type(self), name)
        ):
            raise KeyError(name)
        return None

    def __setitem__(self, name, value):
        """Log ticket modifications so the table ticket_change can be updated"""
        if value and name not in self.time_fields:
            if isinstance(value, list):
                raise TracError(_("Multi-values fields not supported yet"))
            if self.fields.by_name(name, {}).get("type") != "textarea":
                value = value.strip()
        values, old = self.values, self._old
        if name in values and values[name] == value:
            return
        if name not in old:  # Changed field
            old[name] = values.get(name)
        elif old[name] == value:  # Change of field reverted
            del old[name]
        values[name] = value
        self._mirror(name)

    def __contains__(self, item):
        return item in self.values

    def save(self, *args, **kwargs):
        """Write the row of the ticket, as Django does. See `insert` and
        `save_changes` for creating and changing a ticket."""
        loaded = self.__dict__
        for name in _TICKET_TEXT_COLUMNS:
            if loaded.get(name) == "":
                loaded[name] = None
        super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        """Delete the ticket, with its changes and the values of its custom
        fields."""
        tkt_id = self.id
        with transaction.atomic(using=using):
            deleted = super().delete(using=using, keep_parents=keep_parents)
            # As in Trac, the object still tells which ticket it was.
            self.id = tkt_id
            # Trac deletes the attachments of the ticket here. The
            # attachment app does it on this signal, which is therefore
            # sent inside the transaction.
            signals.ticket_deleted.send(sender=type(self), ticket=self)
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        ticket = super().from_db(db, field_names, values, **kwargs)
        ticket._forget_values()
        return ticket

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._forget_values()

    @classmethod
    def fetch(cls, tkt_id, version=None):
        """Return an existing ticket (Trac's ``Ticket(env, tkt_id)``).

        :param version: the version of the `resource` of the ticket
        :raises ResourceNotFound: if there's no such ticket
        """
        ticket = None
        if cls.id_is_valid(tkt_id):
            tkt_id = int(tkt_id)
            ticket = cls.objects.filter(pk=tkt_id).first()
        if ticket is None:
            raise ResourceNotFound(
                _("Ticket %(id)s does not exist.", id=tkt_id),
                _("Invalid ticket number"),
            )
        ticket._resource_version = version
        ticket._load_values()
        return ticket

    @staticmethod
    def id_is_valid(num):
        try:
            return 0 < int(num) <= 1 << 31
        except ValueError, TypeError:
            return False

    @property
    def resource(self):
        return Resource(self.realm, self.id, self._resource_version)

    @property
    def exists(self):
        return self.id is not None

    # -- the fields

    @lazy
    def fields(self):
        """The fields of tickets: see `TicketSystem.get_ticket_fields`."""
        return TicketSystem().get_ticket_fields()

    @lazy
    def editable_fields(self):
        return {
            f["name"] for f in self.fields if f["name"] not in self.protected_fields
        }

    @lazy
    def std_fields(self):
        return [f["name"] for f in self.fields if not f.get("custom")]

    @lazy
    def custom_fields(self):
        return [f["name"] for f in self.fields if f.get("custom")]

    @lazy
    def time_fields(self):
        return [f["name"] for f in self.fields if f["type"] == "time"]

    # -- their values

    @property
    def values(self):
        """The values of the fields, by field name."""
        if self._values is None:
            self._load_values()
        return self._values

    @values.setter
    def values(self, values):
        self._values = values

    @property
    def _old(self):
        """The values that the changed fields had, by field name."""
        if self._values is None:
            self._load_values()
        return self._old_values

    @_old.setter
    def _old(self, values):
        self._old_values = values

    def _forget_values(self):
        """Have the values taken from the row again when they are needed."""
        self._values = None
        self._old_values = {}

    def _load_values(self):
        """Take the values of the fields from the row and from the custom
        values of the ticket or, for a new ticket, from what the
        constructor was given and from the defaults."""
        self._values = {}
        self._old_values = {}
        if self._state.adding:
            for name in self.std_fields:
                value = getattr(self, name)
                if value is not None:
                    self._values[name] = value
            self._init_defaults()
        else:
            self._load_stored_values()

    def _init_defaults(self):
        for field in self.fields:
            name = field["name"]
            default = None
            if name in self.protected_fields:
                # Ignore for new - only change through workflow
                pass
            elif not field.get("custom"):
                default = config.get("ticket", "default_" + name)
            else:
                default = self._custom_field_default(field)
            if default and name not in self._values:
                self._values[name] = default
                self._mirror(name)

    def _custom_field_default(self, field):
        default = field.get("value")
        options = field.get("options")
        if default and options and default not in options:
            try:
                default = options[int(default)]
            except ValueError, IndexError:
                log.warning(
                    "Invalid default value '%s' for custom field '%s'",
                    default,
                    field["name"],
                )
        if default and field.get("type") == "time":
            try:
                default = parse_date(default, hint=field.get("format"))
            except TracError as e:
                log.warning(
                    "Invalid default value '%s' for custom field '%s': %s",
                    default,
                    field["name"],
                    e,
                )
                default = None
        return default

    def _load_stored_values(self):
        values = self._values
        time_fields = self.time_fields
        # The standard ticket fields
        for field in self.std_fields:
            value = getattr(self, field)
            if field in time_fields:
                values[field] = value
            elif value is None:
                values[field] = empty
            else:
                values[field] = value

        # Fetch custom fields if available
        custom_fields = self.custom_fields
        for name, value in TicketCustom.objects.filter(ticket_id=self.id).values_list(
            "name", "value"
        ):
            if name in custom_fields:
                if name in time_fields:
                    values[name] = _db_str_to_datetime(value)
                elif value is None:
                    values[name] = empty
                else:
                    values[name] = value

        # Set defaults for custom fields that haven't been fetched.
        for field in self.fields:
            name = field["name"]
            if field.get("custom") and name not in values:
                default = self._custom_field_default(field)
                if default:
                    self[name] = default

    def _fetch_ticket(self, tkt_id):
        """Read the ticket again."""
        self.refresh_from_db()
        self._load_values()

    def _mirror(self, name):
        """Keep the attribute of the column of a standard field equal to
        the value of the field."""
        if name in self.std_fields:
            setattr(self, name, _to_null(self._values[name]))

    def get_value_or_default(self, name):
        """Return the value of a field or the default value if it is undefined"""
        try:
            value = self.values[name]
            return value if value is not empty else self.get_default(name)
        except KeyError:
            pass

    def get_default(self, name):
        """Return the default value of a field."""
        return self.fields.by_name(name, {}).get("value", "")

    def populate(self, values):
        """Populate the ticket with 'suitable' values from a dictionary"""
        field_names = [f["name"] for f in self.fields]
        for name in [name for name in values if name in field_names]:
            self[name] = values[name]

        # We have to do an extra trick to catch unchecked checkboxes
        for name in [
            name
            for name in values
            if name[9:] in field_names and name.startswith("checkbox_")
        ]:
            if name[9:] not in values:
                self[name[9:]] = "0"

    # -- storing

    def insert(self, when=None):
        """Add ticket to database."""
        assert not self.exists, "Cannot insert an existing ticket"
        values = self.values

        if "cc" in values:
            self["cc"] = _fixup_cc_list(values["cc"])

        # Add a timestamp
        if when is None:
            when = datetime_now(utc)
        values["time"] = values["changetime"] = when

        # Perform type conversions
        db_values = self._to_db_types(values)

        # Insert ticket record
        std_fields = []
        custom_fields = []
        for f in self.fields:
            fname = f["name"]
            if fname in values:
                if f.get("custom"):
                    custom_fields.append(fname)
                else:
                    std_fields.append(fname)
        with transaction.atomic():
            # The row has the values of the fields and nothing else.
            for name in _TICKET_COLUMNS:
                setattr(
                    self, name, _to_null(values[name]) if name in std_fields else None
                )
            self.save(force_insert=True)

            # Insert custom fields
            if custom_fields:
                TicketCustom.objects.bulk_create(
                    TicketCustom(ticket=self, name=c, value=db_values.get(c))
                    for c in custom_fields
                )

        self._old = {}

        # As in Trac, a failing listener doesn't make the change fail.
        signals.ticket_created.send_robust(sender=type(self), ticket=self)

        return self.id

    insert.alters_data = True

    def get_comment_number(self, cdate):
        """Return a comment number by its date."""
        cnum = (
            TicketChange.objects.filter(ticket_id=self.id, time=cdate, field="comment")
            .values_list("oldvalue", flat=True)
            .first()
        )
        try:
            return int((cnum or "").rsplit(".", 1)[-1])
        except ValueError:
            return None

    def save_changes(self, author=None, comment=None, when=None, replyto=None):
        """
        Store ticket changes in the database. The ticket must already exist in
        the database.  Returns False if there were no changes to save, True
        otherwise.
        """
        assert self.exists, "Cannot update a new ticket"
        values = self.values

        if "cc" in values:
            self["cc"] = _fixup_cc_list(values["cc"])

        props_unchanged = all(values.get(k) == v for k, v in self._old.items())
        if (not comment or not stripws(comment)) and props_unchanged:
            return False  # Not modified

        if when is None:
            when = datetime_now(utc)
        values["changetime"] = when

        # Perform type conversions
        db_values = self._to_db_types(values)
        old_db_values = self._to_db_types(self._old)

        with transaction.atomic():
            num = 0
            for old in self._comment_values("oldvalue", descending=True):
                # Use oldvalue if available, else count edits
                try:
                    num += int((old or "").rsplit(".", 1)[-1])
                    break
                except ValueError:
                    num += 1
            cnum = str(num + 1)
            if replyto:
                cnum = f"{replyto}.{cnum}"

            # store fields
            changes = []
            columns = ["changetime"]
            for name in self._old:
                db_val = db_values.get(name)
                old_db_val = old_db_values.get(name)
                if name in self.custom_fields:
                    custom = TicketCustom.objects.filter(ticket_id=self.id, name=name)
                    if not custom.update(value=db_val):
                        TicketCustom.objects.create(
                            ticket_id=self.id, name=name, value=db_val
                        )
                        # Don't add ticket change entry for custom field that
                        # was added after ticket was created.
                        if old_db_val is None:
                            field = self.fields.by_name(name)
                            default = self._custom_field_default(field)
                            if values.get(name) == default:
                                continue
                else:
                    setattr(self, name, _to_null(values.get(name)))
                    columns.append(name)
                changes.append((name, old_db_val, db_val))

            # always save comment, even if empty
            # (numbering support for timeline)
            changes.append(("comment", cnum, comment))

            self.changetime = when
            self.save(update_fields=columns)
            TicketChange.objects.bulk_create(
                TicketChange(
                    ticket_id=self.id,
                    time=when,
                    author=author,
                    field=field,
                    oldvalue=oldvalue,
                    newvalue=newvalue,
                )
                for field, oldvalue, newvalue in changes
            )

        old_values = self._old
        self._old = {}

        # As in Trac, a failing listener doesn't make the change fail.
        signals.ticket_changed.send_robust(
            sender=type(self),
            ticket=self,
            comment=comment,
            author=author,
            old_values=old_values,
        )
        return int(cnum.rsplit(".", 1)[-1])

    save_changes.alters_data = True

    def _to_db_types(self, values):
        values = values.copy()
        for field, value in values.items():
            if field in self.time_fields:
                is_custom_field = field in self.custom_fields
                values[field] = _datetime_to_db_str(value, is_custom_field)
            else:
                values[field] = _to_null(value)
        return values

    # -- the history

    def _comment_values(self, *columns, descending=False):
        """Iterate over the times at which the ticket was changed, in
        order, with the given columns of the ``comment`` change made at
        that time (`None` when there's no such change): the values alone
        for one column, ``(time, value, ...)`` tuples otherwise."""
        comment = TicketChange.objects.filter(
            ticket_id=OuterRef("ticket_id"), time=OuterRef("time"), field="comment"
        )
        annotations = {
            "comment_" + column: Subquery(comment.values(column)[:1])
            for column in columns
        }
        rows = (
            TicketChange.objects.filter(ticket_id=self.id)
            .annotate(**annotations)
            .values_list("time", *annotations)
            .distinct()
            .order_by("-time" if descending else "time")
        )
        for row in rows.iterator():
            yield row[1] if len(columns) == 1 else row

    def get_changelog(self, when=None):
        """Return the changelog as a list of tuples of the form
        (time, author, field, oldvalue, newvalue, permanent).

        While the other tuple elements are quite self-explanatory,
        the `permanent` flag is used to distinguish collateral changes
        that are not yet immutable (like attachments, currently).
        """
        from tracjo.attachments.models import Attachment

        changes = TicketChange.objects.filter(ticket_id=self.id)
        attachments = Attachment.objects.filter(
            parent_realm=self.realm, parent_id=str(self.id)
        )
        if to_utimestamp(when):
            changes = changes.filter(time=when)
            attachments = attachments.filter(date=when)
        rows = {
            (*row, 1)
            for row in changes.values_list(
                "time", "author", "field", "oldvalue", "newvalue"
            )
        }
        # The attachments of the ticket, each an ``attachment`` change and a
        # ``comment`` change (its description).
        for t, author, filename, description in attachments.values_list(
            "date", "author", "filename", "description"
        ):
            rows.add((t, author, "attachment", None, filename, 0))
            rows.add((t, author, "comment", None, description, 0))

        # Trac's query is a UNION ordered by time, permanent, author and
        # field, NULL first (and here by new value, for a stable order).
        def order(row):
            t, author, field, _old, new, permanent = row
            return (
                to_utimestamp(t) or 0,
                permanent,
                author is not None,
                author or "",
                field,
                new or "",
            )

        log = []
        for t, author, field, oldvalue, newvalue, permanent in sorted(rows, key=order):
            if field in self.time_fields:
                oldvalue = _db_str_to_datetime(oldvalue)
                newvalue = _db_str_to_datetime(newvalue)
            log.append((t, author, field, oldvalue or "", newvalue or "", permanent))
        return log

    def get_change(self, cnum=None, cdate=None):
        """Return a ticket change by its number or date."""
        if cdate is None:
            row = self._find_change(cnum)
            if not row:
                return
            cdate = row[0]
        fields = {}
        change = {"date": cdate, "fields": fields}
        for field, author, old, new in TicketChange.objects.filter(
            ticket_id=self.id, time=cdate
        ).values_list("field", "author", "oldvalue", "newvalue"):
            fields[field] = {"author": author, "old": old, "new": new}
            if field == "comment":
                change["author"] = author
            elif not field.startswith("_"):
                change.setdefault("author", author)
        if fields:
            return change

    def delete_change(self, cnum=None, cdate=None, when=None):
        """Delete a ticket change identified by its number or date."""
        if cdate is None:
            row = self._find_change(cnum)
            if not row:
                return
            cdate = row[0]
        if when is None:
            when = datetime_now(utc)

        all_changes = TicketChange.objects.filter(ticket_id=self.id)
        with transaction.atomic():
            # Find modified fields and their previous value
            fields = [
                (field, old, new)
                for field, old, new in all_changes.filter(time=cdate).values_list(
                    "field", "oldvalue", "newvalue"
                )
                if field != "comment" and not field.startswith("_")
            ]
            columns = {"changetime": when}
            for field, oldvalue, newvalue in fields:
                # Find the next change
                next_ts = (
                    all_changes.filter(time__gt=cdate, field=field)
                    .order_by("time")
                    .values_list("time", flat=True)
                    .first()
                )
                if next_ts is not None:
                    # Modify the old value of the next change if it is equal
                    # to the new value of the deleted change
                    all_changes.filter(
                        time=next_ts, field=field, oldvalue=newvalue
                    ).update(oldvalue=oldvalue)
                # No next change, edit ticket field
                elif field in self.std_fields:
                    columns[field] = oldvalue
                else:
                    TicketCustom.objects.filter(ticket_id=self.id, name=field).update(
                        value=oldvalue
                    )

            # Delete the change
            all_changes.filter(time=cdate).delete()

            # Update the fields and the last changed time
            for name, value in columns.items():
                setattr(self, name, value)
            self.save(update_fields=list(columns))

        self._fetch_ticket(self.id)

        changes = {field: (oldvalue, newvalue) for field, oldvalue, newvalue in fields}
        signals.ticket_change_deleted.send(
            sender=type(self), ticket=self, cdate=cdate, changes=changes
        )

    delete_change.alters_data = True

    def modify_comment(self, cdate, author, comment, when=None):
        """Modify a ticket comment specified by its date, while keeping a
        history of edits.
        """
        if when is None:
            when = datetime_now(utc)

        changes = TicketChange.objects.filter(ticket_id=self.id, time=cdate)
        with transaction.atomic():
            # Find the current value of the comment
            row = changes.filter(field="comment").values_list("newvalue").first()
            old_comment = row[0] if row else False
            if comment == (old_comment or ""):
                return

            # Comment history is stored in fields named "_comment%d"
            # Find the next edit number
            fields = list(
                changes.filter(field__startswith="_comment").values_list(
                    "field", flat=True
                )
            )
            rev = max(int(field[8:]) for field in fields) + 1 if fields else 0
            TicketChange.objects.create(
                ticket_id=self.id,
                time=cdate,
                author=author,
                field=f"_comment{rev}",
                oldvalue=old_comment or "",
                newvalue=str(to_utimestamp(when)),
            )
            if old_comment is False:
                # There was no comment field, add one, find the
                # original author in one of the other changed fields
                old_author = (
                    changes.exclude(field__startswith="_").values_list("author").first()
                )
                if old_author:
                    TicketChange.objects.create(
                        ticket_id=self.id,
                        time=cdate,
                        author=old_author[0],
                        field="comment",
                        oldvalue="",
                        newvalue=comment,
                    )
            else:
                changes.filter(field="comment").update(newvalue=comment)

            # Update last changed time
            self.changetime = when
            self.save(update_fields=["changetime"])

        self.values["changetime"] = when

        old_comment = old_comment or ""
        signals.ticket_comment_modified.send(
            sender=type(self),
            ticket=self,
            cdate=cdate,
            author=author,
            comment=comment,
            old_comment=old_comment,
        )

    def get_comment_history(self, cnum=None, cdate=None):
        """Retrieve the edit history of a comment identified by its number or
        date.
        """
        if cdate is None:
            row = self._find_change(cnum)
            if not row:
                return
            ts0, author0, last_comment = row
        else:
            ts0, author0, last_comment = cdate, None, None
        changes = TicketChange.objects.filter(ticket_id=self.id, time=ts0)

        # Get last comment and author if not available
        if last_comment is None:
            last_comment = ""
            row = (
                changes.filter(field="comment")
                .values_list("author", "newvalue")
                .first()
            )
            if row:
                author0, last_comment = row
        if author0 is None:
            row = (
                changes.exclude(field__startswith="_")
                .values_list("author", "newvalue")
                .first()
            )
            if not row:
                return
            author0, last_comment = row

        # Get all fields of the form "_comment%d"
        rows = sorted(
            (int(field[8:]), author, old, new)
            for field, author, old, new in changes.filter(
                field__startswith="_comment"
            ).values_list("field", "author", "oldvalue", "newvalue")
        )
        ts0 = from_utimestamp(to_utimestamp(ts0))
        history = []
        for rev, author, comment, ts in rows:
            history.append((rev, ts0, author0, comment))
            ts0, author0 = from_utimestamp(int(ts)), author
        history.sort()
        rev = history[-1][0] + 1 if history else 0
        history.append((rev, ts0, author0, last_comment))
        return history

    def _find_change(self, cnum):
        """Find a comment by its number: the `datetime` of the change, its
        author and the comment."""
        scnum = str(cnum)
        changes = TicketChange.objects.filter(ticket_id=self.id)
        row = (
            changes.filter(field="comment")
            .filter(Q(oldvalue=scnum) | Q(oldvalue__endswith="." + scnum))
            .values_list("time", "author", "newvalue")
            .first()
        )
        if row:
            return row

        # Fallback when comment number is not available in oldvalue
        num = 0
        for ts, old, author, comment in self._comment_values(  # noqa: B007
            "oldvalue", "author", "newvalue"
        ):
            # Use oldvalue if available, else count edits
            try:
                num = int((old or "").rsplit(".", 1)[-1])
            except ValueError:
                num += 1
            if num == cnum:
                break
        else:
            return

        # Find author if NULL
        if author is None:
            author = (
                changes.filter(time=ts)
                .exclude(field__startswith="_")
                .values_list("author", flat=True)
                .first()
            )
        return ts, author, comment or ""


#: The columns of the ticket table, but the id.
_TICKET_COLUMNS = tuple(
    f.attname for f in Ticket._meta.local_concrete_fields if not f.primary_key
)
_TICKET_TEXT_COLUMNS = tuple(
    f.attname
    for f in Ticket._meta.local_concrete_fields
    if isinstance(f, (models.CharField, models.TextField))
)


class TicketChange(models.Model):
    """The change of one field of a ticket: one row of Trac's
    ``ticket_change`` table.

    The changes made together have the same `time`. Besides the fields of
    the ticket, `field` is ``comment`` for the comment of the change, whose
    number is in `oldvalue`, and ``_comment<n>`` for the previous versions
    of an edited comment.
    """

    # No database constraint, as in Trac's schema: Trac databases may hold
    # rows of deleted tickets, which must not prevent their import. Django
    # still deletes the rows of a ticket with it.
    ticket = models.ForeignKey(
        Ticket,
        db_column="ticket",
        db_constraint=False,
        on_delete=models.CASCADE,
        related_name="changes",
    )
    time = UTimestampField(null=True)
    author = models.TextField(null=True, blank=True)
    field = models.CharField(max_length=255)
    oldvalue = models.TextField(null=True, blank=True)
    newvalue = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "ticket_change"
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "time", "field"], name="ticket_change_unique"
            )
        ]
        indexes = [models.Index(fields=["time"], name="ticket_change_time_idx")]

    def __str__(self):
        return f"#{self.ticket_id}: {self.field}"


class TicketCustom(models.Model):
    """The value of a custom field of a ticket: one row of Trac's
    ``ticket_custom`` table."""

    ticket = models.ForeignKey(
        Ticket,
        db_column="ticket",
        db_constraint=False,  # see TicketChange.ticket
        on_delete=models.CASCADE,
        related_name="custom_values",
    )
    name = models.CharField(max_length=255)
    value = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "ticket_custom"
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "name"], name="ticket_custom_unique"
            )
        ]
        verbose_name = "ticket custom value"

    def __str__(self):
        return f"#{self.ticket_id}: {self.name}"


class EnumManager(models.Manager):
    """Limits a typed proxy of `Enum` to the rows of its type."""

    def get_queryset(self):
        queryset = super().get_queryset()
        enum_type = self.model._enum_type()
        if enum_type:
            queryset = queryset.filter(type=enum_type)
        return queryset


class Enum(models.Model):
    """A value that a ticket field can take: one row of Trac's ``enum``
    table (Trac's ``AbstractEnum``).

    The proxy models `Priority`, `Resolution`, `Severity` and `Type` are
    the values of each `type`, in which they are ordered by `value`, a
    number.
    """

    type = models.CharField(max_length=255)
    name = models.CharField(max_length=255, default=None)
    value = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)

    objects = EnumManager()

    class Meta:
        db_table = "enum"
        constraints = [
            models.UniqueConstraint(fields=["type", "name"], name="enum_unique")
        ]

    #: The column of the ticket table holding names of this type, if it is
    #: not named as the type.
    ticket_col = None
    #: The singular and the plural of what the type is called.
    label = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        enum_type = self._enum_type()
        if enum_type and not self.__dict__.get("type"):
            self.type = enum_type
        self._old_name = self._old_value = None

    def __str__(self):
        return self.name or ""

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r} {self.value!r}>"

    def save(self, *args, **kwargs):
        enum_type = self._enum_type()
        if enum_type:
            self.type = enum_type
        with _empty_as_null(self, "description"):
            super().save(*args, **kwargs)
        if _saves("name", **kwargs):
            self._old_name = self.name
        if _saves("value", **kwargs):
            self._old_value = self.value

    def delete(self, using=None, keep_parents=False):
        """Delete the enum.

        :raises TracError: if enum does not exist.
        """
        if not self.exists:
            raise TracError(
                _("Cannot delete non-existent %(type)s.", type=self._label())
            )

        log.info("Deleting %s '%s'", self.type, self.name)
        with transaction.atomic(using=using):
            deleted = super().delete(using=using, keep_parents=keep_parents)
            # Re-order any enums that have higher value than deleted
            # (close gap)
            for enum in list(self._typed().select()):
                if enum.type != self.type:
                    continue
                try:
                    if int(enum.value) > int(self._old_value):
                        enum.value = str(int(enum.value) - 1)
                        enum.update()
                except TypeError, ValueError:
                    pass  # Ignore cast error for this non-essential operation
        self.value = self._old_value = None
        self.name = self._old_name = None
        self.description = None
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        enum = super().from_db(db, field_names, values, **kwargs)
        enum._remember()
        return enum

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember()

    def _remember(self):
        """Keep the stored name and value, which tell that the enum exists
        and which one it is."""
        _nulls_to_empty(self, "description")
        loaded = self.__dict__
        self._old_name = loaded.get("name")
        self._old_value = loaded.get("value")

    @classmethod
    def _enum_type(cls):
        """Return the type of the enums of a typed proxy model."""
        # `type` is the column for `Enum` itself.
        return cls.type if isinstance(cls.type, str) else None

    def _typed(self):
        """Return the model of the type of this enum."""
        for model in (type(self), *Enum.__subclasses__()):
            if model._enum_type() == self.type:
                return model
        return type(self)

    @classmethod
    def _type_label(cls):
        return gettext(cls.label[0]) if cls.label else cls.__name__

    def _label(self):
        return self._typed()._type_label()

    @classmethod
    def fetch(cls, name=None):
        """Return the enum of that name, or a new one if no name is given
        (Trac's ``Priority(env, name)``).

        :raises ResourceNotFound: if `name` is not `None` and an enum
                                  with `name` does not exist.
        """
        if not name:
            return cls()
        enum = cls.objects.filter(name=name).first()
        if enum is None:
            raise ResourceNotFound(
                _(
                    "%(type)s %(name)s does not exist.",
                    type=cls._type_label(),
                    name=name,
                )
            )
        return enum

    @property
    def exists(self):
        # Trac tells it from the stored value, which is never NULL there.
        return self._old_name is not None

    def insert(self):
        """Add a new enum.

        :raises TracError: if enum name is empty.
        :raises ResourceExistsError: if enum with name already exists.
        """
        if self.exists:
            raise ResourceExistsError(
                _(
                    '%(type)s value "%(name)s" already exists.',
                    type=self._label(),
                    name=self.name,
                )
            )
        self._check_and_coerce_fields()

        log.debug("Creating new %s '%s'", self.type, self.name)
        with transaction.atomic():
            if not self.value:
                highest = Enum._base_manager.filter(type=self.type).aggregate(
                    value=Max(Cast("value", models.IntegerField()))
                )
                self.value = str(int(highest["value"] or 0) + 1)
            _insert(
                self,
                _(
                    '%(type)s value "%(name)s" already exists',
                    type=self._label(),
                    name=self.name,
                ),
            )

    insert.alters_data = True

    def update(self):
        """Update the enum.

        :raises TracError: if enum does not exist or enum name is empty.
        :raises ResourceExistsError: if renamed enum already exists.
        """
        if not self.exists:
            raise TracError(_("Cannot update non-existent enum."))
        self._check_and_coerce_fields()

        log.info("Updating %s '%s'", self.type, self.name)
        old_name = self._old_name
        with transaction.atomic():
            _update(
                self,
                _(
                    '%(type)s value "%(name)s" already exists',
                    type=self._label(),
                    name=self.name,
                ),
            )
            if self.name != old_name:
                # Update tickets
                ticket_col = self._typed().ticket_col or self.type
                Ticket.objects.filter(**{ticket_col: old_name}).update(
                    **{ticket_col: self.name}
                )

    update.alters_data = True

    @classmethod
    def select(cls):
        yield from cls.objects.order_by(Cast("value", models.IntegerField()))

    def _check_and_coerce_fields(self):
        self.name = simplify_whitespace(self.name)
        if not self.name:
            raise TracError(_("Invalid %(type)s name.", type=self._label()))


#: Trac's name of the base class of the enums.
AbstractEnum = Enum


class Type(Enum):
    type = "ticket_type"
    ticket_col = "type"
    label = N_("Ticket Type"), N_("Ticket Types")

    class Meta:
        proxy = True
        verbose_name = "ticket type"


class Status:
    def __init__(self):
        self.name = None

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r}>"

    @classmethod
    def select(cls):
        for state in TicketSystem().get_all_status():
            status = cls()
            status.name = state
            yield status


class Resolution(Enum):
    type = "resolution"
    label = N_("Resolution"), N_("Resolutions")

    class Meta:
        proxy = True


class Priority(Enum):
    type = "priority"
    label = N_("Priority"), N_("Priorities")

    class Meta:
        proxy = True
        verbose_name_plural = "priorities"


class Severity(Enum):
    type = "severity"
    label = N_("Severity"), N_("Severities")

    class Meta:
        proxy = True
        verbose_name_plural = "severities"


class Component(models.Model):
    """A component that tickets are about: one row of Trac's ``component``
    table."""

    name = models.CharField(max_length=255, unique=True, default=None)
    owner = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "component"

    realm = "component"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._old_name = None

    def __str__(self):
        return self.name or ""

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r}>"

    def save(self, *args, **kwargs):
        with _empty_as_null(self, "owner", "description"):
            super().save(*args, **kwargs)
        if _saves("name", **kwargs):
            self._old_name = self.name

    def delete(self, using=None, keep_parents=False):
        """Delete the component.

        :raises TracError: if component does not exist.
        """
        if not self.exists:
            raise TracError(_("Cannot delete non-existent component."))

        log.info("Deleting component '%s'", self.name)
        deleted = super().delete(using=using, keep_parents=keep_parents)
        self.name = self._old_name = None
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        component = super().from_db(db, field_names, values, **kwargs)
        component._remember()
        return component

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember()

    def _remember(self):
        """Keep the stored name, which tells that the component exists and
        which one it is."""
        _nulls_to_empty(self, "owner", "description")
        self._old_name = self.__dict__.get("name")

    @classmethod
    def fetch(cls, name=None):
        """Return the component of that name, or a new one if no name is
        given (Trac's ``Component(env, name)``).

        :raises ResourceNotFound: if `name` is not `None` and component
                                  with `name` does not exist.
        """
        if not name:
            return cls()
        component = cls.objects.filter(name=name).first()
        if component is None:
            raise ResourceNotFound(_("Component %(name)s does not exist.", name=name))
        return component

    @property
    def exists(self):
        return self._old_name is not None

    @property
    def resource(self):
        return Resource(self.realm, self.name)

    def insert(self):
        """Insert a new component.

        :raises TracError: if component name is empty.
        :raises ResourceExistsError: if component with name already exists.
        """
        if self.exists:
            raise ResourceExistsError(
                _('Component "%(name)s" already exists.', name=self.name)
            )
        self._check_and_coerce_fields()

        log.debug("Creating new component '%s'", self.name)
        _insert(self, _('Component "%(name)s" already exists.', name=self.name))

    insert.alters_data = True

    def update(self):
        """Update the component.

        :raises TracError: if component does not exist or component name
            is empty.
        :raises ResourceExistsError: if renamed component already exists.
        """
        if not self.exists:
            raise TracError(_("Cannot update non-existent component."))
        self._check_and_coerce_fields()

        log.info("Updating component '%s'", self.name)
        old_name = self._old_name
        with transaction.atomic():
            _update(self, _('Component "%(name)s" already exists.', name=self.name))
            if self.name != old_name:
                # Update tickets
                Ticket.objects.filter(component=old_name).update(component=self.name)

    update.alters_data = True

    @classmethod
    def select(cls):
        yield from cls.objects.order_by("name")

    def _check_and_coerce_fields(self):
        self.name = simplify_whitespace(self.name)
        self.owner = simplify_whitespace(self.owner)
        if not self.name:
            raise TracError(_("Invalid component name."))


class MilestoneCache(core.Component):
    """Cache for milestone data and factory for 'milestone' resources."""

    @cached
    def _data(self):
        """The milestone data and the primary keys of the milestones, both
        indexed by name."""
        # Invalidated whenever a `Milestone` row is saved or deleted (see
        # `tracjo.tickets.apps`), whichever way the change is made.
        milestones = {}
        ids = {}
        for pk, name, due, completed, description in Milestone.objects.values_list(
            "id", "name", "due", "completed", "description"
        ):
            milestones[name] = (name, due, completed, description or "")
            ids[name] = pk
        return milestones, ids

    @property
    def milestones(self):
        """Dictionary containing milestone data, indexed by name.

        Milestone data consist of a tuple containing the name, the
        datetime objects for due and completed dates and the
        description.
        """
        return self._data[0]

    @milestones.deleter
    def milestones(self):
        del self._data

    def fetchone(self, name, milestone=None):
        """Retrieve an existing milestone having the given `name`.

        If `milestone` is specified, fill that instance instead of creating
        a fresh one.

        :return: `None` if no such milestone exists
        """
        milestones, ids = self._data
        data = milestones.get(name)
        if data:
            return self.factory(data, milestone, ids[name])

    def fetchall(self):
        """Iterator on all milestones."""
        milestones, ids = self._data
        for name, data in milestones.items():
            yield self.factory(data, pk=ids[name])

    def factory(self, values, milestone=None, pk=None):
        """Build a `Milestone` object from milestone data.

        That instance remains *private*, i.e. can't be retrieved by
        name by other processes or even by other threads in the same
        process, until its `~Milestone.insert` method gets called with
        success.

        :param pk: the primary key of the row, for a stored milestone
        """
        name, due, completed, description = values
        milestone = milestone or Milestone()
        milestone.name = name
        milestone.due = due
        milestone.completed = completed
        milestone.description = description
        if pk is not None:
            milestone.pk = pk
            milestone._state.adding = False
            milestone._state.db = router.db_for_read(type(milestone))
        milestone.checkin(invalidate=False)
        return milestone


class Milestone(models.Model):
    """A milestone that tickets are scheduled for: one row of Trac's
    ``milestone`` table."""

    name = models.CharField(max_length=255, unique=True, default=None)
    due = UTimestampField(zero_is_null=True, default=None, blank=True)
    completed = UTimestampField(zero_is_null=True, default=None, blank=True)
    description = models.TextField(null=True, blank=True, default="")

    class Meta:
        db_table = "milestone"

    realm = "milestone"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The stored properties: nothing yet.
        self._old = {"name": None, "due": None, "completed": None, "description": ""}

    def __str__(self):
        return self.name or ""

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r}>"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # The stored properties are those of the object.
        self._old.update(
            (name, getattr(self, name)) for name in self._old if _saves(name, **kwargs)
        )

    def delete(self, using=None, keep_parents=False):
        """Delete the milestone."""
        log.info("Deleting milestone '%s'", self.name)
        pk, old_name = self.pk, self._old["name"]
        deleted = 0, {}
        with transaction.atomic(using=using):
            if pk is not None:
                deleted = super().delete(using=using, keep_parents=keep_parents)
            self._old["name"] = None
            try:
                # Trac deletes the attachments of the milestone here. The
                # attachment app does it on this signal, which is
                # therefore sent inside the transaction.
                signals.milestone_deleted.send(sender=type(self), milestone=self)
            except Exception:
                # the deletion is rolled back
                self.pk, self._old["name"] = pk, old_name
                raise
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        milestone = super().from_db(db, field_names, values, **kwargs)
        milestone._remember()
        return milestone

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember()

    def _remember(self):
        """Keep the stored properties, which tell that the milestone exists
        and what has changed."""
        _nulls_to_empty(self, "description")
        loaded = self.__dict__  # leaves deferred fields alone
        self._old = {name: loaded.get(name) for name in self._old}

    @classmethod
    def fetch(cls, name=None):
        """Return the milestone of that name, or an undefined milestone if
        no name is given (Trac's ``Milestone(env, name)``).

        :raises ResourceNotFound: if a milestone of that name doesn't
                                  exist yet.
        """
        milestone = cls()
        if name and not milestone.cache.fetchone(name, milestone):
            raise ResourceNotFound(
                _("Milestone %(name)s does not exist.", name=name),
                _("Invalid milestone name."),
            )
        return milestone

    @property
    def resource(self):
        return Resource(self.realm, self.name)  ### .version !!!

    @property
    def cache(self):
        return MilestoneCache()

    @property
    def exists(self):
        return self._old["name"] is not None

    @property
    def is_completed(self):
        return self.completed is not None

    @property
    def is_late(self):
        return self.due and self.due < datetime_now(utc)

    def checkin(self, invalidate=True):
        self._old = {
            "name": self.name,
            "due": self.due,
            "completed": self.completed,
            "description": self.description,
        }
        if invalidate:
            del self.cache.milestones

    def insert(self):
        """Insert a new milestone.

        :raises TracError: if milestone name is empty.
        :raises ResourceExistsError: if milestone with name already exists.
        """
        self.name = simplify_whitespace(self.name)
        if not self.name:
            raise TracError(_("Invalid milestone name."))

        log.debug("Creating new milestone '%s'", self.name)
        _insert(self, _('Milestone "%(name)s" already exists.', name=self.name))

        # As in Trac, a failing listener doesn't make the change fail.
        signals.milestone_created.send_robust(sender=type(self), milestone=self)

    insert.alters_data = True

    def update(self, author=None):
        """Update the milestone.

        :raises TracError: if milestone does not exist or milestone name
            is empty.
        :raises ResourceExistsError: if renamed milestone already exists.
        """
        self.name = simplify_whitespace(self.name)
        if not self.name:
            raise TracError(_("Invalid milestone name."))

        old = self._old.copy()
        with transaction.atomic():
            if self.name != old["name"]:
                # Update milestone field in tickets
                self.move_tickets(self.name, author, "Milestone renamed")

            log.info("Updating milestone '%s'", old["name"])
            if self.pk is not None:
                _update(self, _('Milestone "%(name)s" already exists.', name=self.name))
            # As in Trac, updating a milestone that was never inserted
            # writes nothing, and the object passes for stored afterwards.
            self.checkin(invalidate=False)

            old_values = {k: v for k, v in old.items() if getattr(self, k) != v}
            try:
                # Trac reparents the attachments of a renamed milestone
                # here. The attachment app does it on this signal, which is
                # therefore sent inside the transaction.
                signals.milestone_changed.send(
                    sender=type(self), milestone=self, old_values=old_values
                )
            except Exception:
                self._old = old  # the update is rolled back
                raise

    update.alters_data = True

    def move_tickets(self, new_milestone, author, comment=None, exclude_closed=False):
        """Move tickets associated with this milestone to another
        milestone.

        :param new_milestone: milestone to which the tickets are moved
        :param author: author of the change
        :param comment: comment that is inserted into moved tickets. The
                        string should not be translated.
        :param exclude_closed: whether tickets with status closed should be
                               excluded

        :return: a list of ids of tickets that were moved
        """
        # Check if milestone exists, but if the milestone is being renamed
        # the new milestone won't exist in the cache yet so skip the test
        if (
            new_milestone
            and new_milestone != self.name
            and not self.cache.fetchone(new_milestone)
        ):
            raise ResourceNotFound(
                _("Milestone %(name)s does not exist.", name=new_milestone),
                _("Invalid milestone name."),
            )
        now = datetime_now(utc)
        tickets = Ticket.objects.filter(milestone=self._old["name"])
        if exclude_closed:
            tickets = tickets.exclude(status="closed")
        with transaction.atomic():
            tkt_ids = list(tickets.values_list("id", flat=True))
            if tkt_ids:
                log.info(
                    "Moving tickets associated with milestone '%s' to milestone '%s'",
                    self._old["name"],
                    new_milestone,
                )
                for tkt_id in tkt_ids:
                    ticket = Ticket.fetch(tkt_id)
                    ticket["milestone"] = new_milestone
                    ticket.save_changes(author, comment, now)
        return tkt_ids

    move_tickets.alters_data = True

    @classmethod
    def select(cls, include_completed=True):
        milestones = MilestoneCache().fetchall()
        if not include_completed:
            milestones = [m for m in milestones if m.completed is None]

        def milestone_order(m):
            return (
                m.completed or utcmax,
                m.due or utcmax,
                embedded_numbers(m.name),
            )

        return sorted(milestones, key=milestone_order)


class Version(models.Model):
    """A version of the project that tickets are reported against: one row
    of Trac's ``version`` table."""

    name = models.CharField(max_length=255, unique=True, default=None)
    time = UTimestampField(zero_is_null=True, default=None, blank=True)
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "version"

    realm = "version"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._old_name = None

    def __str__(self):
        return self.name or ""

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r}>"

    def save(self, *args, **kwargs):
        with _empty_as_null(self, "description"):
            super().save(*args, **kwargs)
        if _saves("name", **kwargs):
            self._old_name = self.name

    def delete(self, using=None, keep_parents=False):
        """Delete the version.

        :raises TracError: if version does not exist.
        """
        if not self.exists:
            raise TracError(_("Cannot delete non-existent version."))

        log.info("Deleting version '%s'", self.name)
        deleted = super().delete(using=using, keep_parents=keep_parents)
        self.name = self._old_name = None
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        version = super().from_db(db, field_names, values, **kwargs)
        version._remember()
        return version

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember()

    def _remember(self):
        """Keep the stored name, which tells that the version exists and
        which one it is."""
        _nulls_to_empty(self, "description")
        self._old_name = self.__dict__.get("name")

    @classmethod
    def fetch(cls, name=None):
        """Return the version of that name, or a new one if no name is
        given (Trac's ``Version(env, name)``).

        :raises ResourceNotFound: if `name` is not `None` and version
                                  with `name` does not exist.
        """
        if not name:
            return cls()
        version = cls.objects.filter(name=name).first()
        if version is None:
            raise ResourceNotFound(_("Version %(name)s does not exist.", name=name))
        return version

    @property
    def exists(self):
        return self._old_name is not None

    @property
    def resource(self):
        return Resource(self.realm, self.name)

    def insert(self):
        """Insert a new version.

        :raises TracError: if version name is empty.
        :raises ResourceExistsError: if version with name already exists.
        """
        self._check_and_coerce_fields()

        log.debug("Creating new version '%s'", self.name)
        _insert(self, _('Version "%(name)s" already exists.', name=self.name))

    insert.alters_data = True

    def update(self):
        """Update the version.

        :raises TracError: if version does not exist or version name
            is empty.
        :raises ResourceExistsError: if renamed value already exists.
        """
        if not self.exists:
            raise TracError(_("Cannot update non-existent version."))
        self._check_and_coerce_fields()

        log.info("Updating version '%s'", self.name)
        old_name = self._old_name
        with transaction.atomic():
            _update(self, _('Version "%(name)s" already exists.', name=self.name))
            if self.name != old_name:
                # Update tickets
                Ticket.objects.filter(version=old_name).update(version=self.name)

    update.alters_data = True

    @classmethod
    def select(cls):
        def version_order(v):
            return v.time or utcmax, embedded_numbers(v.name)

        return sorted(cls.objects.all(), key=version_order, reverse=True)

    def _check_and_coerce_fields(self):
        self.name = simplify_whitespace(self.name)
        if not self.name:
            raise TracError(_("Invalid version name."))


class Report(models.Model):
    """A report, an SQL query or a saved custom query: one row of Trac's
    ``report`` table (`tracjo.tickets.report` shows them)."""

    author = models.TextField(null=True, blank=True)
    title = models.TextField(null=True, blank=True)
    query = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "report"

    realm = "report"

    def __str__(self):
        return self.title or ""

    def __repr__(self):
        return f"<{type(self).__name__} {self.id!r}>"

    def save(self, *args, **kwargs):
        with _empty_as_null(self, "author", "title", "query", "description"):
            super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        """Delete the report."""
        if not self.exists:
            raise AssertionError("Cannot delete non-existent report")
        deleted = super().delete(using=using, keep_parents=keep_parents)
        self.id = None
        return deleted

    delete.alters_data = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        report = super().from_db(db, field_names, values, **kwargs)
        _nulls_to_empty(report, "title", "description", "query")
        return report

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        _nulls_to_empty(self, "title", "description", "query")

    @classmethod
    def fetch(cls, id=None):
        """Return the report with that id, or a new one if `id` is `None`
        (Trac's ``Report(env, id)``).

        :raises ResourceNotFound: if `id` is not `None` and there is no
                                  report with that id.
        """
        if id is None:
            return cls()
        id_as_int = as_int(id, None)
        if id_as_int is not None:
            report = cls.objects.filter(id=id_as_int).first()
            if report is not None:
                return report
        raise ResourceNotFound(
            _("Report {%(num)s} does not exist.", num=id), _("Invalid Report Number")
        )

    @property
    def exists(self):
        return self.id is not None

    @property
    def resource(self):
        return Resource(self.realm, self.id)

    def insert(self):
        """Insert a new report.

        :raises TracError: if `query` is empty
        """
        if self.exists:
            raise AssertionError("Cannot insert existing report")
        if not self.query:
            raise TracError(_("Query cannot be empty."))

        log.debug("Creating new report '%s'", self.id)
        self.save(force_insert=True)

    insert.alters_data = True

    def update(self):
        """Update a report.

        :raises TracError: if `query` is empty
        """
        if not self.query:
            raise TracError(_("Query cannot be empty."))
        Report.objects.filter(id=self.id).update(
            title=_to_null(self.title),
            query=_to_null(self.query),
            description=_to_null(self.description),
        )

    update.alters_data = True

    @classmethod
    def select(cls, sort="id", asc=True):
        """The reports, ordered by title if `sort` is ``'title'``,
        otherwise by id."""
        order = "title" if sort == "title" else "id"
        yield from cls.objects.order_by(order if asc else "-" + order)


def invalidate_caches(milestones=True):
    """Invalidate what is cached from the rows of the components,
    milestones, versions and enums: the milestone data, unless `milestones`
    is false, and the ticket fields.

    Rows saved or deleted one by one do it by themselves (see
    `tracjo.tickets.apps`); this is for what changes rows without sending
    model signals, such as `QuerySet.update` and `bulk_create`.
    """
    if milestones:
        del MilestoneCache().milestones
    TicketSystem().reset_ticket_fields()
