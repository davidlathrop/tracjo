import copy
from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from django import forms
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.utils.functional import lazystr

from tracjo.core.fields import UTimestampField
from tracjo.utils.datefmt import FixedOffset, utc

T = datetime(2001, 2, 3, 4, 5, 6, 123456, UTC)
TS = 981173106123456


def make_field(**kwargs):
    field = UTimestampField(**kwargs)
    field.set_attributes_from_name("time")
    return field


def test_column_type():
    field = make_field()
    assert isinstance(field, models.BigIntegerField)
    assert field.get_internal_type() == "BigIntegerField"
    assert field.db_type(connection) == models.BigIntegerField().db_type(connection)
    assert field.zero_is_null is False
    assert make_field(zero_is_null=True).zero_is_null is True


def test_from_db_value():
    field = make_field(null=True)
    value = field.from_db_value(TS, None, connection)
    assert value == T
    assert value.tzinfo is utc
    assert value.microsecond == 123456
    assert field.from_db_value(None, None, connection) is None
    assert field.from_db_value(0, None, connection) == datetime(1970, 1, 1, tzinfo=UTC)
    assert field.from_db_value(-1, None, connection) == datetime(
        1969, 12, 31, 23, 59, 59, 999999, UTC
    )


def test_from_db_value_zero_is_null():
    field = make_field(zero_is_null=True)
    assert field.from_db_value(0, None, connection) is None
    assert field.from_db_value(None, None, connection) is None
    assert field.from_db_value(TS, None, connection) == T
    assert field.from_db_value(1, None, connection) == datetime(
        1970, 1, 1, 0, 0, 0, 1, UTC
    )


def test_to_python_datetime():
    field = make_field()
    assert field.to_python(None) is None
    assert field.to_python(T) == T
    assert field.to_python(T).tzinfo is utc

    # another time zone is converted to UTC
    paris = datetime(2001, 2, 3, 5, 5, 6, 123456, ZoneInfo("Europe/Paris"))
    value = field.to_python(paris)
    assert value == T
    assert value.tzinfo is utc
    assert value.hour == 4
    value = field.to_python(T.astimezone(FixedOffset(-570, "-09:30")))
    assert (value, value.tzinfo, value.hour) == (T, utc, 4)

    # a naive datetime is UTC
    value = field.to_python(T.replace(tzinfo=None))
    assert value == T
    assert value.tzinfo is utc

    # a date is midnight UTC
    assert field.to_python(date(2001, 2, 3)) == datetime(2001, 2, 3, tzinfo=UTC)


def test_to_python_number():
    field = make_field()
    assert field.to_python(TS) == T
    assert field.to_python(TS).tzinfo is utc
    assert field.to_python(float(TS)) == T
    assert field.to_python(0) == datetime(1970, 1, 1, tzinfo=UTC)
    assert field.to_python(-1000000) == datetime(1969, 12, 31, 23, 59, 59, 0, UTC)


def test_to_python_string():
    field = make_field()
    # a number of microseconds
    assert field.to_python(str(TS)) == T
    assert field.to_python(f" {TS} ") == T
    assert field.to_python("0") == datetime(1970, 1, 1, tzinfo=UTC)
    assert field.to_python("-1000000") == datetime(1969, 12, 31, 23, 59, 59, 0, UTC)
    # ISO 8601
    assert field.to_python("2001-02-03T04:05:06.123456Z") == T
    assert field.to_python("2001-02-03T04:05:06.123456+00:00") == T
    assert field.to_python("2001-02-03 04:05:06.123456+00:00") == T
    assert field.to_python("2001-02-03T06:05:06.123456+02:00") == T
    assert field.to_python("2001-02-03T06:05:06.123456+02:00").tzinfo is utc
    # without a time zone it is UTC
    assert field.to_python("2001-02-03T04:05:06.123456") == T
    assert field.to_python("2001-02-03 04:05") == datetime(2001, 2, 3, 4, 5, tzinfo=UTC)
    assert field.to_python("2001-02-03") == datetime(2001, 2, 3, tzinfo=UTC)
    # what the serializers write
    assert field.to_python(str(T)) == T


@pytest.mark.parametrize(
    "value",
    [
        "",
        "yesterday",
        "2001-02-30",
        "2001-02-03T25:00:00",
        "1.5",
        "12abc",
        True,
        [TS],
        object(),
        10**30,
        float("nan"),
        float("inf"),
    ],
)
def test_to_python_invalid(value):
    field = make_field()
    with pytest.raises(ValidationError) as excinfo:
        field.to_python(value)
    assert excinfo.value.code == "invalid"
    assert "must be a date and time" in excinfo.value.messages[0]


def test_to_python_zero_is_null():
    field = make_field(zero_is_null=True)
    assert field.to_python(None) is None
    assert field.to_python(0) is None
    assert field.to_python("0") is None
    assert field.to_python(0.0) is None
    assert field.to_python(TS) == T
    assert field.to_python(str(TS)) == T
    assert field.to_python(T) == T
    # a datetime is a datetime, the epoch included
    assert field.to_python(datetime(1970, 1, 1, tzinfo=UTC)) == datetime(
        1970, 1, 1, tzinfo=UTC
    )


def test_get_prep_value():
    field = make_field(null=True)
    assert field.get_prep_value(None) is None
    assert field.get_prep_value(T) == TS
    assert type(field.get_prep_value(T)) is int
    # aware datetimes of any time zone
    assert field.get_prep_value(T.astimezone(ZoneInfo("Asia/Tokyo"))) == TS
    assert field.get_prep_value(T.astimezone(timezone(timedelta(hours=-5)))) == TS
    assert field.get_prep_value(T.astimezone(FixedOffset(120, "GMT +2:00"))) == TS
    # a naive datetime is UTC
    assert field.get_prep_value(T.replace(tzinfo=None)) == TS
    # numbers are microseconds
    assert field.get_prep_value(TS) == TS
    assert field.get_prep_value(0) == 0
    assert field.get_prep_value(-1) == -1
    # the rest of what `to_python` accepts
    assert field.get_prep_value(str(TS)) == TS
    assert field.get_prep_value("2001-02-03T04:05:06.123456Z") == TS
    assert field.get_prep_value(date(2001, 2, 3)) == 981158400000000
    assert field.get_prep_value(lazystr(str(TS))) == TS
    assert field.get_prep_value(datetime(1970, 1, 1, tzinfo=UTC)) == 0
    assert field.get_prep_value(datetime(1969, 12, 31, 23, 59, 59, tzinfo=UTC)) == (
        -1000000
    )
    with pytest.raises(ValidationError):
        field.get_prep_value("tomorrow")


def test_get_prep_value_zero_is_null():
    field = make_field(zero_is_null=True)
    assert field.get_prep_value(None) == 0
    assert field.get_prep_value(0) == 0
    assert field.get_prep_value("0") == 0
    assert field.get_prep_value(T) == TS
    assert field.get_prep_value(T.replace(tzinfo=None)) == TS
    assert field.get_prep_value(TS) == TS


@pytest.mark.parametrize("zero_is_null", [False, True])
def test_database_roundtrip(zero_is_null):
    field = make_field(zero_is_null=zero_is_null, null=not zero_is_null)

    def roundtrip(value):
        stored = field.get_db_prep_save(value, connection)
        assert stored is None or type(stored) is int
        return field.from_db_value(stored, None, connection)

    assert roundtrip(T) == T
    assert roundtrip(T).tzinfo is utc
    assert roundtrip(T.replace(tzinfo=None)) == T
    assert roundtrip(T.astimezone(ZoneInfo("America/New_York"))) == T
    assert roundtrip(TS) == T
    assert roundtrip(None) is None
    assert field.get_db_prep_save(None, connection) == (0 if zero_is_null else None)
    # the first and the last microsecond of the range of `datetime`
    for limit in (datetime.min, datetime.max):
        limit = limit.replace(tzinfo=UTC)
        assert roundtrip(limit) == limit


def test_lookup_values():
    field = make_field()
    # what `filter(time__gte=...)`, `time__in` and `time__range` send
    assert field.get_db_prep_value(T, connection) == TS
    assert field.get_db_prep_value(T.replace(tzinfo=None), connection) == TS
    assert field.get_db_prep_value(TS, connection, prepared=True) == TS
    lookup = field.get_lookup("gte")(models.Value(0, output_field=field), T)
    assert lookup.rhs == TS
    lookup = field.get_lookup("in")(
        models.Value(0, output_field=field), [T, TS + 1, None]
    )
    assert lookup.rhs == [TS, TS + 1, None]
    lookup = field.get_lookup("range")(
        models.Value(0, output_field=field), (T, T + timedelta(seconds=1))
    )
    assert tuple(lookup.rhs) == (TS, TS + 1000000)

    field = make_field(zero_is_null=True)
    lookup = field.get_lookup("exact")(models.Value(0, output_field=field), None)
    assert lookup.rhs == 0


def test_deconstruct():
    name, path, args, kwargs = make_field().deconstruct()
    assert name == "time"
    assert path == "tracjo.core.fields.UTimestampField"
    assert args == []
    assert kwargs == {}

    field = make_field(zero_is_null=True, default=0, db_index=True)
    name, path, args, kwargs = field.deconstruct()
    assert path == "tracjo.core.fields.UTimestampField"
    assert args == []
    assert kwargs == {"zero_is_null": True, "default": 0, "db_index": True}

    field = make_field(null=True, blank=True)
    assert field.deconstruct()[3] == {"null": True, "blank": True}

    # a field built from what it deconstructs to is the same field
    for original in (
        make_field(),
        make_field(zero_is_null=True),
        make_field(null=True, blank=True, db_column="changetime"),
    ):
        name, path, args, kwargs = original.deconstruct()
        clone = UTimestampField(*args, **kwargs)
        clone.set_attributes_from_name(name)
        assert clone.zero_is_null == original.zero_is_null
        assert clone.deconstruct() == original.deconstruct()
    assert copy.deepcopy(make_field(zero_is_null=True)).zero_is_null is True
    assert make_field(zero_is_null=True).clone().zero_is_null is True


def test_default():
    field = make_field(zero_is_null=True, default=None)
    assert field.get_default() is None
    assert field.get_db_prep_save(field.get_default(), connection) == 0
    field = make_field(default=T)
    assert field.get_default() == T
    assert field.get_db_prep_save(field.get_default(), connection) == TS


def test_clean():
    # the range validators of the integer fields are not applied to datetimes
    field = make_field()
    assert field.validators == []
    assert field.clean(T, None) == T
    assert field.clean(str(TS), None) == T
    assert field.clean("2001-02-03T04:05:06.123456Z", None) == T
    with pytest.raises(ValidationError):
        field.clean(None, None)
    with pytest.raises(ValidationError):
        field.clean("not a date", None)
    assert make_field(null=True, blank=True).clean(None, None) is None
    with pytest.raises(ValidationError):
        make_field(null=True).clean(None, None)


def test_clean_zero_is_null():
    # no date is a value of the column, although the column is not nullable
    field = make_field(zero_is_null=True, blank=True)
    assert field.null is False
    assert field.clean(None, None) is None
    assert field.clean(0, None) is None
    assert field.clean("0", None) is None
    assert field.clean(T, None) == T
    # unless a date is required
    field = make_field(zero_is_null=True)
    assert field.clean(T, None) == T
    with pytest.raises(ValidationError):
        field.clean(None, None)
    with pytest.raises(ValidationError):
        field.clean(0, None)


def test_formfield(settings):
    field = make_field(verbose_name="due date", help_text="When it is due")
    form_field = field.formfield()
    assert type(form_field) is forms.DateTimeField
    assert form_field.required is True
    assert form_field.label == "Due date"
    assert form_field.help_text == "When it is due"

    form_field = make_field(zero_is_null=True, blank=True).formfield()
    assert type(form_field) is forms.DateTimeField
    assert form_field.required is False
    assert form_field.clean("") is None

    # what the form field cleans is what the model field takes
    cleaned = form_field.clean("2001-02-03 04:05:06")
    assert field.to_python(cleaned) == T.replace(microsecond=0)
    assert field.get_prep_value(cleaned) == TS - 123456

    # the form field reads the time in the current time zone
    settings.TIME_ZONE = "Europe/Paris"
    cleaned = field.formfield().clean("2001-02-03 05:05:06")
    assert field.get_prep_value(cleaned) == TS - 123456

    class OtherField(forms.DateTimeField):
        pass

    form_field = field.formfield(form_class=OtherField, required=False)
    assert type(form_field) is OtherField
    assert form_field.required is False


def test_value_to_string():
    class Holder:
        time = T

    field = make_field()
    text = field.value_to_string(Holder())
    assert text == "2001-02-03 04:05:06.123456+00:00"
    assert field.to_python(text) == T
