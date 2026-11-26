"""Model fields shared by the Tracjo apps."""

from datetime import date, datetime

from django import forms
from django.core import exceptions
from django.db import models
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from tracjo.utils.datefmt import from_utimestamp, to_utimestamp, utc

__all__ = ["UTimestampField"]


class UTimestampField(models.BigIntegerField):
    """A point in time stored as Trac stores it: an integer number of
    microseconds since the epoch (UTC).

    Read from the database, the value is a timezone-aware `datetime` in
    UTC, or `None`. Saving and querying also accept a datetime in another
    time zone, a naive datetime (taken to be UTC), a date (midnight UTC), a
    number of microseconds, and a string holding such a number or an ISO
    8601 date.

    With ``zero_is_null=True``, `None` is stored as ``0`` and ``0`` is read
    back as `None`, which is how Trac stores a date that is not set (the
    due date of a milestone, for example). The column then needs no
    ``null=True``, and the default to give the field is `None`, not ``0``.
    ``filter(field=None)`` finds the rows without a date. ``isnull`` does
    not: it looks for SQL ``NULL``.
    """

    description = _("Date and time (microseconds since the epoch)")
    default_error_messages = {
        "invalid": _(
            '"%(value)s" value must be a date and time, or a number of '
            "microseconds since the epoch."
        ),
    }

    def __init__(self, *args, zero_is_null=False, **kwargs):
        self.zero_is_null = zero_is_null
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.zero_is_null:
            kwargs["zero_is_null"] = True
        return name, path, args, kwargs

    @cached_property
    def validators(self):
        # Not the validators of the integer fields: they compare the value,
        # here a datetime, with the range of the column.
        return [*self.default_validators, *self._validators]

    def validate(self, value, model_instance):
        if value is None and self.zero_is_null and self.blank:
            return  # stored as 0: the column takes it without being nullable
        super().validate(value, model_instance)

    def _invalid(self, value):
        return exceptions.ValidationError(
            self.error_messages["invalid"], code="invalid", params={"value": value}
        )

    def _parse(self, text):
        """Return the number or the datetime that the string holds."""
        try:
            return int(text)
        except ValueError:
            pass
        try:
            parsed = parse_datetime(text) or parse_date(text)
        except ValueError:
            parsed = None
        if parsed is None:
            raise self._invalid(text)
        return parsed

    def to_python(self, value):
        original = value
        if isinstance(value, str):
            value = self._parse(value)
        if value is None:
            return None
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=utc)
            return value.astimezone(utc)
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day, tzinfo=utc)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                value = int(value)
                if value == 0 and self.zero_is_null:
                    return None
                return from_utimestamp(value)
            except (ValueError, OverflowError) as e:
                raise self._invalid(original) from e
        raise self._invalid(original)

    def from_db_value(self, value, expression, connection):
        if value is None or (self.zero_is_null and value == 0):
            return None
        return from_utimestamp(int(value))

    def get_prep_value(self, value):
        # `Field.get_prep_value`, not the one of the integer fields, which
        # only takes numbers
        value = self.to_python(models.Field.get_prep_value(self, value))
        if value is None:
            return 0 if self.zero_is_null else None
        return to_utimestamp(value)

    def formfield(self, **kwargs):
        # likewise, not the form field of the integer fields
        return models.Field.formfield(
            self, **{"form_class": forms.DateTimeField, **kwargs}
        )
