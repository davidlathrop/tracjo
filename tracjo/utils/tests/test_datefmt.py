"""Tests of `tracjo.utils.datefmt`, ported from ``trac/util/tests/datefmt.py``.

The tests are grouped as in Trac, under the name of the original test case.
Where Trac compares with pytz or with what Babel prints, the tests compare
with `zoneinfo` and with what Django prints for the locale.
"""

import copy
import pickle
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.conf import global_settings
from django.test import RequestFactory
from django.utils import translation

from tracjo.core.exceptions import TracError
from tracjo.utils import datefmt


@pytest.fixture
def tzset():
    """Return a function setting the time zone of the process, which is
    restored after the test."""
    with pytest.MonkeyPatch.context() as monkeypatch:

        def tzset(name):
            monkeypatch.setenv("TZ", name)
            time.tzset()
            datefmt.LocalTimezone._initialize()

        yield tzset
    time.tzset()
    datefmt.LocalTimezone._initialize()


def gmt(hours):
    return datefmt.timezone(f"GMT {hours:+d}:00")


def make_request(lc_time=None, tz=None, language=None, accept_language=None):
    headers = {"accept-language": accept_language} if accept_language else None
    req = RequestFactory().get("/", headers=headers)
    req.lc_time = lc_time
    req.tz = tz
    if language:
        req.LANGUAGE_CODE = language
    return req


def assert_same_time(expected, actual):
    """Compare two datetimes that may be in different time zones. (During
    the hour a DST transition repeats, `==` is false between time zones.)"""
    assert expected.isoformat() == actual.isoformat()
    assert expected.astimezone(UTC) == actual.astimezone(UTC)


# -- PytzTestCase (with zoneinfo)


def test_pytz_conversion():
    tz = datefmt.get_timezone("GMT +3:00")
    assert tz.utcoffset(None) == timedelta(hours=3)


def test_posix_conversion():
    tz = datefmt.get_timezone("Etc/GMT-4")
    assert tz.utcoffset(None) == timedelta(hours=4)
    assert tz.zone == "GMT +4:00"
    assert isinstance(tz, datefmt.FixedOffset)

    tz = datefmt.get_timezone("Etc/GMT+12")
    assert tz.utcoffset(None) == timedelta(hours=-12)
    assert tz.zone == "GMT -12:00"
    assert isinstance(tz, datefmt.FixedOffset)

    tz = datefmt.get_timezone("Etc/GMT-14")
    assert tz.utcoffset(None) == timedelta(hours=14)
    assert tz.zone == "GMT +14:00"
    assert isinstance(tz, datefmt.FixedOffset)


def test_unicode_input():
    tz = datefmt.get_timezone(b"Etc/GMT-4")
    assert tz.utcoffset(None) == timedelta(hours=4)
    assert tz.zone == "GMT +4:00"


def test_parse_date():
    tz = datefmt.get_timezone("Europe/Zurich")
    t_utc = datetime(2009, 12, 1, 11, 0, 0, 0, datefmt.utc)
    assert datefmt.parse_date("2009-12-01T12:00:00", tz) == t_utc
    assert datefmt.parse_date("2009-12-01 12:00:00", tz) == t_utc


def test_parse_date_dst():
    tz = datefmt.get_timezone("Europe/Zurich")
    t_utc = datetime(2009, 8, 1, 10, 0, 0, 0, datefmt.utc)
    assert datefmt.parse_date("2009-08-01T12:00:00", tz) == t_utc
    assert datefmt.parse_date("2009-08-01 12:00:00", tz) == t_utc


def test_parse_date_across_dst_boundary():
    tz = datefmt.get_timezone("Europe/Zurich")
    # DST start - 31 March, 02:00
    format = "%Y-%m-%d %H:%M:%S %Z%z"
    expected = "2002-03-31 03:30:00 CEST+0200"
    # iso8601
    t = datefmt.parse_date("2002-03-31T02:30:00", tz)
    assert t.strftime(format) == expected
    # input format of the locale
    t = datefmt.parse_date("03/31/02 02:30:00", tz)
    assert t.strftime(format) == expected
    # i18n datetime
    t = datefmt.parse_date("Mar 31, 2002 02:30", tz, "en")
    assert t.strftime(format) == expected


def test_to_datetime_pytz_normalize():
    tz = datefmt.get_timezone("Europe/Zurich")
    dt = datefmt.to_datetime(date(2002, 3, 31), tz)
    format = "%Y-%m-%d %H:%M:%S %Z%z"
    assert dt.strftime(format) == "2002-03-31 00:00:00 CET+0100"


def test_to_datetime_normalized():
    tz = datefmt.get_timezone("Europe/Paris")
    t = datetime(2012, 3, 25, 2, 15)
    dt = datefmt.to_datetime(t, tz)
    assert dt.utcoffset() == timedelta(0, 7200)
    assert dt.isoformat() == "2012-03-25T03:15:00+02:00"


def test_to_datetime_astimezone():
    tz = datefmt.get_timezone("Europe/Paris")
    t = datetime(2012, 3, 25, 2, 15, tzinfo=datefmt.utc)
    dt = datefmt.to_datetime(t, tz)
    assert dt.utcoffset() == timedelta(0, 7200)


def test_to_datetime_tz_from_naive_datetime_is_localtz():
    t = datetime(2012, 3, 25, 2, 15)
    dt = datefmt.to_datetime(t)
    assert isinstance(dt.tzinfo, datefmt.LocalTimezone)


def test_to_datetime_tz_from_now_is_localtz():
    dt = datefmt.to_datetime(None)
    assert isinstance(dt.tzinfo, datefmt.LocalTimezone)


def test_to_datetime_ambiguous_time_is_standard_time():
    tz = datefmt.get_timezone("Europe/Paris")
    dt = datefmt.to_datetime(datetime(2011, 10, 30, 2, 45), tz)
    assert dt.isoformat() == "2011-10-30T02:45:00+01:00"


# -- ParseISO8601TestCase


def test_iso8601_microsecond():
    parse = datefmt.parse_date
    t = datetime(2012, 10, 11, 2, 40, 57, 987543, datefmt.utc)
    assert parse("2012-10-11T02:40:57.987543Z") == t
    assert parse("2012-10-10T14:40:57.987543-12:00") == t
    assert parse("2012-10-11T02:40:57.987543+00:00") == t
    assert parse("2012-10-11T02:40:57.987543-00:00") == t
    assert parse("2012-10-11T08:25:57.987543+05:45") == t
    assert parse("2012-10-11T16:40:57.987543+14:00") == t
    assert parse("20121011T024057.987543Z") == t
    assert parse("20121010T144057.987543-1200") == t
    assert parse("20121011T024057.987543+0000") == t
    assert parse("20121011T024057.987543-0000") == t
    assert parse("20121011T082557.987543+0545") == t
    assert parse("20121011T164057.987543+1400") == t

    def at(microsecond):
        return datetime(2012, 10, 11, 2, 40, 57, microsecond, datefmt.utc)

    assert parse("2012-10-11T02:40:57.1Z") == at(100000)
    assert parse("2012-10-11T02:40:57.12Z") == at(120000)
    assert parse("2012-10-11T02:40:57.123Z") == at(123000)
    assert parse("2012-10-11T02:40:57.1234Z") == at(123400)
    assert parse("2012-10-11T02:40:57.12345Z") == at(123450)

    with pytest.raises(TracError):
        parse("2012-10-11T02:40:57.1234567Z")


def test_iso8601_second():
    t = datetime(2012, 10, 11, 2, 40, 57, 0, datefmt.utc)
    assert datefmt.parse_date("2012-10-11T02:40:57Z") == t
    assert datefmt.parse_date("2012-10-10T14:40:57-12:00") == t
    assert datefmt.parse_date("2012-10-11T02:40:57+00:00") == t
    assert datefmt.parse_date("2012-10-11T02:40:57-00:00") == t
    assert datefmt.parse_date("2012-10-11T08:25:57+05:45") == t
    assert datefmt.parse_date("2012-10-11T16:40:57+14:00") == t
    assert datefmt.parse_date("20121011T024057Z") == t
    assert datefmt.parse_date("20121010T144057-1200") == t
    assert datefmt.parse_date("20121011T024057+0000") == t
    assert datefmt.parse_date("20121011T024057-0000") == t
    assert datefmt.parse_date("20121011T082557+0545") == t
    assert datefmt.parse_date("20121011T164057+1400") == t


def test_iso8601_minute():
    t = datetime(2012, 10, 11, 2, 40, 0, 0, datefmt.utc)
    assert datefmt.parse_date("2012-10-11T02:40Z") == t
    assert datefmt.parse_date("2012-10-10T14:40-12:00") == t
    assert datefmt.parse_date("2012-10-11T16:40+14:00") == t
    assert datefmt.parse_date("20121011T0240Z") == t
    assert datefmt.parse_date("20121010T1440-1200") == t
    assert datefmt.parse_date("20121011T1640+1400") == t


def test_iso8601_hour():
    t = datetime(2012, 10, 11, 2, 0, 0, 0, datefmt.utc)
    assert datefmt.parse_date("2012-10-11T02Z") == t
    assert datefmt.parse_date("2012-10-10T14-12") == t
    assert datefmt.parse_date("2012-10-10T14-12:00") == t
    assert datefmt.parse_date("2012-10-11T16+14") == t
    assert datefmt.parse_date("2012-10-11T16+14:00") == t
    assert datefmt.parse_date("20121011T02Z") == t
    assert datefmt.parse_date("20121010T14-12") == t
    assert datefmt.parse_date("20121010T14-1200") == t
    assert datefmt.parse_date("20121011T16+1400") == t
    assert datefmt.parse_date("20121011T16+14") == t


def test_iso8601_day():
    t = datetime(2012, 10, 11, 0, 0, 0, 0, datefmt.localtz)
    assert datefmt.parse_date("2012-10-11") == t
    assert datefmt.parse_date("20121011") == t


def test_iso8601_month():
    t = datetime(2012, 10, 1, 0, 0, 0, 0, datefmt.localtz)
    assert datefmt.parse_date("2012-10") == t
    assert datefmt.parse_date("201210") == t


def test_iso8601_year():
    t = datetime(2012, 1, 1, 0, 0, 0, 0, datefmt.localtz)
    assert datefmt.parse_date("2012") == t


def test_iso8601_tz():
    def utcoffset(text):
        return datefmt.parse_date(text).utcoffset()

    assert utcoffset("2012-10-11T02:40:57Z") == timedelta()
    assert utcoffset("2012-10-10T14:40:57-12") == timedelta(hours=-12)
    assert utcoffset("2012-10-10T17:10:57-09:30") == timedelta(hours=-9, minutes=-30)
    assert utcoffset("2012-10-11T02:40:57+00:00") == timedelta()
    assert utcoffset("2012-10-11T02:40:57-00:00") == timedelta()
    assert utcoffset("2012-10-11T08:25:57+05:45") == timedelta(hours=5, minutes=45)


@pytest.mark.parametrize(
    "text",
    [
        "2012-10-11T02:40:5703:45",  # no sign of timezone offset
        "2012-10-11T02:40:570345",
        "2012-10-11T02:40:57Z+01:15",  # Z and timezone offset
        "2012-10-11T02:40:57Z-02:30",
        "2012-10-11T02:40:57Z03:45",
        "2012-10-11T02:40:57Z+0115",
        "2012-10-11T02:40:57Z-0230",
        "2012-10-11T02:40:57Z0345",
        "2012-10-11T02:40:57Z+01",
        "2012-10-11T02:40:57Z-02",
        "2012-10-11T02:40:57Z03",
    ],
)
def test_iso8601_invalid_tz(text):
    with pytest.raises(TracError):
        datefmt.parse_date(text)


@pytest.mark.parametrize(
    "text",
    [
        "2012-10-11T02:40:57+00:60",
        "2012-10-11T02:40:57+00:99",
        "2012-10-11T02:40:57+23:60",
        "2012-10-11T02:40:57-23:60",
        "2012-10-11T02:40:57+24:00",
        "2012-10-11T02:40:57-24:00",
        "2012-10-11T02:40:57+99:00",
        "2012-10-11T02:40:57-99:00",
    ],
)
def test_iso8601_tz_invalid_range(text):
    with pytest.raises(TracError):
        datefmt.parse_date(text)


@pytest.mark.parametrize(
    ("expected", "text"),
    [
        ("+23:59", "2012-10-11T02:40:57+23:59"),
        ("+12:00", "2012-10-11T02:40:57+12:00"),
        ("+12:00", "2012-10-11T02:40:57+12"),
        ("+11:30", "2012-10-11T02:40:57+11:30"),
        ("+00:30", "2012-10-11T02:40:57+00:30"),
        ("UTC", "2012-10-11T02:40:57+00:00"),
        ("UTC", "2012-10-11T02:40:57+00"),
        ("UTC", "2012-10-11T02:40:57-00"),
        ("UTC", "2012-10-11T02:40:57-00:00"),
        ("-00:30", "2012-10-11T02:40:57-00:30"),
        ("-13:30", "2012-10-11T02:40:57-13:30"),
        ("-14:00", "2012-10-11T02:40:57-14:00"),
        ("-14:00", "2012-10-11T02:40:57-14"),
        ("-23:59", "2012-10-11T02:40:57-23:59"),
    ],
)
def test_iso8601_tz_zone(expected, text):
    dt = datefmt.parse_date(text)
    if expected == "UTC":
        assert dt.tzinfo is datefmt.utc
    else:
        assert type(dt.tzinfo) is datefmt.FixedOffset
        assert dt.tzinfo.zone == expected
    assert str(dt.tzinfo) == expected


def test_iso8601_naive_tz_is_localtz():
    t = datetime(2012, 10, 11, 2, 40, 57, 0, datefmt.localtz)
    dt = datefmt.parse_date("2012-10-11T02:40:57")
    assert dt == t
    assert isinstance(dt.tzinfo, datefmt.LocalTimezone)


def test_iso8601_naive_tz_used_tzinfo_arg():
    tz = gmt(+1)
    t = datetime(2012, 10, 11, 2, 40, 57, 0, tz)
    dt = datefmt.parse_date("2012-10-11T02:40:57", tz)
    assert dt == t
    assert dt.tzinfo is tz
    assert dt.utcoffset() == timedelta(hours=1)


def test_iso8601_tz_not_used_tzinfo_arg():
    tz = gmt(+1)
    dt = datefmt.parse_date("2012-10-10T17:10:57-09:30", tz)
    assert dt.utcoffset() == timedelta(hours=-9, minutes=-30)


def test_iso8601_naive_tz_normalize_non_existent_time():
    t = datetime(2012, 3, 25, 1, 15, 57, 0, datefmt.utc)
    tz = datefmt.timezone("Europe/Paris")
    dt = datefmt.parse_date("2012-03-25T02:15:57", tz)
    assert dt == t
    assert dt.hour == 3
    assert dt.utcoffset() == timedelta(hours=2)


def test_iso8601_naive_tz_normalize_ambiguous_time():
    t = datetime(2011, 10, 31, 1, 15, 57, 0, datefmt.utc)
    tz = datefmt.timezone("Europe/Paris")
    dt = datefmt.parse_date("2011-10-31T02:15:57", tz)
    assert dt == t
    assert dt.hour == 2
    assert dt.utcoffset() == timedelta(hours=1)


@pytest.mark.parametrize("locale", [None, "iso8601", "en"])
def test_hint_iso8601(locale):
    # test_hint_iso8601_locale_none, _locale_iso8601 and _locale_en
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("2001-0a-01", locale=locale, hint="iso8601")
    assert 'Try "YYYY-MM-DDThh:mm:ss±hh:mm" instead.' in str(excinfo.value)
    assert str(excinfo.value.title) == "Invalid Date"


# -- ParseDateWithoutBabelTestCase


def test_parse_date_libc():
    # The locale of the C library is, in Tracjo, the active language.
    tz = gmt(+2)
    expected = datetime(2010, 8, 28, 13, 45, 56, 0, tz)
    expected_minute = datetime(2010, 8, 28, 13, 45, 0, 0, tz)
    expected_date = datetime(2010, 8, 28, 0, 0, 0, 0, tz)
    parse_date = datefmt.parse_date

    assert translation.get_language() == "en-us"
    assert parse_date("08/28/10 13:45:56", tz) == expected
    assert parse_date("08/28/10 13:45", tz) == expected_minute
    assert parse_date("08/28/10", tz) == expected_date
    assert parse_date("28 Aug 2010 1:45 pm", tz) == expected_minute
    assert parse_date("Aug 28, 2010 1:45:56 PM", tz) == expected
    assert parse_date("8 28, 2010 1:45:56 PM", tz) == expected
    assert parse_date("28 Aug 2010 1:45:56 PM", tz) == expected
    assert parse_date("28 Aug 2010 PM 1:45:56", tz) == expected
    assert parse_date("28 Aug 2010 13:45:56", tz) == expected
    assert parse_date("28 Aug 2010 PM 1:45", tz) == expected_minute
    assert parse_date("28 Aug 2010", tz) == expected_date

    with translation.override("en-gb"):
        assert parse_date("28 Aug 2010 13:45:56", tz) == expected
        assert parse_date("28 Aug 2010 PM 1:45", tz) == expected_minute
        assert parse_date("28 Aug 2010", tz) == expected_date
        assert parse_date("28/08/10", tz) == expected_date

    with translation.override("fr"):
        assert parse_date("28 août 2010 13:45:56", tz) == expected
        assert parse_date("août 28 2010 13:45:56", tz) == expected
        assert parse_date("août 28 2010 13:45", tz) == expected_minute
        assert parse_date("août 28 2010", tz) == expected_date
        assert parse_date("Aug 28 2010 1:45 pm", tz) == expected_minute
        assert parse_date("28/08/2010 13:45:56", tz) == expected

    with translation.override("ja"):
        assert parse_date("2010/08/28 13:45:56", tz) == expected
        assert parse_date("2010/08/28 13:45", tz) == expected_minute
        assert parse_date("2010/08/28", tz) == expected_date
        assert parse_date("2010/Aug/28 1:45 pm", tz) == expected_minute

    with translation.override("zh-hans"):
        assert parse_date("2010年8月28日 13:45:56", tz) == expected
        assert parse_date("2010-8-28 13:45:56", tz) == expected
        assert parse_date("2010年8月28日 13:45", tz) == expected_minute
        assert parse_date("2010-8-28", tz) == expected_date
        assert parse_date("2010-Aug-28 01:45 pm", tz) == expected_minute


# -- ParseRelativeDateTestCase


def test_time_interval_seconds():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    in_53s = datetime(2012, 3, 25, 3, 16, 14, 987654, tzinfo=tz)
    past_42s = datetime(2012, 3, 25, 3, 14, 39, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("in53second", tz, now) == in_53s
    assert parse("+ 53second", tz, now) == in_53s
    assert parse("+53s", tz, now) is None
    assert parse("+ 53second ago", tz, now) is None

    assert parse("42second ago", tz, now) == past_42s
    assert parse("42 secondsago", tz, now) == past_42s
    assert parse("42 second", tz, now) == past_42s
    assert parse("42seconds", tz, now) == past_42s
    assert parse("-42seconds", tz, now) == past_42s
    assert parse("- 42second ago", tz, now) == past_42s
    assert parse("42s ago", tz, now) is None
    assert parse("42s", tz, now) is None


def test_time_interval_minutes():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    def at(hour, minute, second):
        return datetime(2012, 3, 25, hour, minute, second, 987654, tzinfo=tz)

    assert parse("+42minute", tz, now) == at(3, 57, 21)
    assert parse("in 42.50 minutes", tz, now) == at(3, 57, 51)

    assert parse("21minute", tz, now) == at(2, 54, 21)
    assert parse("21.25 minutes", tz, now) == at(2, 54, 6)
    assert parse("- 21.75 minutes", tz, now) == at(2, 53, 36)


def test_time_interval_hours():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    in_31h = datetime(2012, 3, 26, 10, 15, 21, 987654, tzinfo=tz)
    past_42h = datetime(2012, 3, 23, 9, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("in 31 hours", tz, now) == in_31h
    assert parse("+31. hours", tz, now) == in_31h
    assert parse("in31h", tz, now) == in_31h
    assert parse("42 hours", tz, now) == past_42h
    assert parse("42h ago", tz, now) == past_42h
    assert parse("-42h ago", tz, now) == past_42h


def test_time_interval_days():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    in_35d = datetime(2012, 4, 29, 3, 15, 21, 987654, tzinfo=tz)
    past_24d = datetime(2012, 3, 1, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("+35day", tz, now) == in_35d
    assert parse("in35ds", tz, now) == in_35d
    assert parse("24day", tz, now) == past_24d
    assert parse("24ds", tz, now) == past_24d
    assert parse("- 24ds", tz, now) == past_24d


def test_time_interval_weeks():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    in_4w = datetime(2012, 4, 22, 3, 15, 21, 987654, tzinfo=tz)
    past_3w = datetime(2012, 3, 4, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("in 4 weeks", tz, now) == in_4w
    assert parse("+4w", tz, now) == in_4w
    assert parse("3 weeks", tz, now) == past_3w
    assert parse("3w", tz, now) == past_3w
    assert parse("-3w", tz, now) == past_3w


def test_time_interval_months():
    tz = gmt(+1)
    now = datetime(2012, 1, 1, 3, 15, 21, 987654, tzinfo=tz)
    in_18m = datetime(2013, 6, 24, 3, 15, 21, 987654, tzinfo=tz)
    past_12m = datetime(2011, 1, 6, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("in 18 months", tz, now) == in_18m
    assert parse("+18 ms", tz, now) == in_18m
    assert parse("12 months", tz, now) == past_12m
    assert parse("12 ms ago", tz, now) == past_12m
    assert parse("- 12 ms ago", tz, now) == past_12m


def test_time_interval_years():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    in_5y = datetime(2017, 3, 24, 3, 15, 21, 987654, tzinfo=tz)
    past_2y = datetime(2010, 3, 26, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time

    assert parse("in 5 years", tz, now) == in_5y
    assert parse("+5y", tz, now) == in_5y
    assert parse("2 years", tz, now) == past_2y
    assert parse("2y", tz, now) == past_2y
    assert parse("-2y", tz, now) == past_2y


def test_time_start_now():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    assert datefmt._parse_relative_time("now", tz, now) == now


def test_time_start_today():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    today = datefmt.to_datetime(datetime(2012, 3, 25), tzinfo=tz)
    assert datefmt._parse_relative_time("today", tz, now) == today
    assert datefmt._parse_relative_time("this day", tz, now) == today


def test_time_start_yesterday():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    yesterday = datefmt.to_datetime(datetime(2012, 3, 24), tz)
    assert datefmt._parse_relative_time("yesterday", tz, now) == yesterday
    assert datefmt._parse_relative_time("last day", tz, now) == yesterday


def test_time_start_tomorrow():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    tomorrow = datefmt.to_datetime(datetime(2012, 3, 26), tz)
    assert datefmt._parse_relative_time("tomorrow", tz, now) == tomorrow
    assert datefmt._parse_relative_time("next day", tz, now) == tomorrow


def test_time_start_year():
    tz = gmt(+1)
    parse = datefmt._parse_relative_time

    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    assert parse("this year", tz, now) == datetime(2012, 1, 1, tzinfo=tz)
    assert parse("last year", tz, now) == datetime(2011, 1, 1, tzinfo=tz)
    assert parse("next year", tz, now) == datetime(2013, 1, 1, tzinfo=tz)

    now = datetime(2009, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    assert parse("this year", tz, now) == datetime(2009, 1, 1, tzinfo=tz)
    assert parse("last year", tz, now) == datetime(2008, 1, 1, tzinfo=tz)
    assert parse("next year", tz, now) == datetime(2010, 1, 1, tzinfo=tz)


def test_time_start_month():
    tz = gmt(+1)
    now = datetime(2012, 1, 23, 3, 15, 42, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this month", tz, now) == datetime(2012, 1, 1, tzinfo=tz)
    assert parse("last month", tz, now) == datetime(2011, 12, 1, tzinfo=tz)
    assert parse("next month", tz, now) == datetime(2012, 2, 1, tzinfo=tz)


def test_time_start_week():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this week", tz, now) == datetime(2012, 3, 19, tzinfo=tz)
    assert parse("last week", tz, now) == datetime(2012, 3, 12, tzinfo=tz)
    assert parse("next week", tz, now) == datetime(2012, 3, 26, tzinfo=tz)


def test_time_start_day():
    tz = gmt(+1)
    now = datetime(2012, 3, 1, 3, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this day", tz, now) == datetime(2012, 3, 1, tzinfo=tz)
    assert parse("last day", tz, now) == datetime(2012, 2, 29, tzinfo=tz)
    assert parse("next day", tz, now) == datetime(2012, 3, 2, tzinfo=tz)


def test_time_start_hour():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 0, 15, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this hour", tz, now) == datetime(2012, 3, 25, 0, tzinfo=tz)
    assert parse("last hour", tz, now) == datetime(2012, 3, 24, 23, tzinfo=tz)
    assert parse("next hour", tz, now) == datetime(2012, 3, 25, 1, tzinfo=tz)


def test_time_start_minute():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 0, 21, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this minute", tz, now) == datetime(2012, 3, 25, 3, 0, tzinfo=tz)
    assert parse("last minute", tz, now) == datetime(2012, 3, 25, 2, 59, tzinfo=tz)
    assert parse("next minute", tz, now) == datetime(2012, 3, 25, 3, 1, tzinfo=tz)


def test_time_start_second():
    tz = gmt(+1)
    now = datetime(2012, 3, 25, 3, 15, 0, 987654, tzinfo=tz)
    parse = datefmt._parse_relative_time
    assert parse("this second", tz, now) == datetime(2012, 3, 25, 3, 15, 0, tzinfo=tz)
    assert parse("last second", tz, now) == datetime(2012, 3, 25, 3, 14, 59, tzinfo=tz)
    assert parse("next second", tz, now) == datetime(2012, 3, 25, 3, 15, 1, tzinfo=tz)


def test_time_past_interval_across_dst():
    tz = datefmt.timezone("Europe/Paris")
    now = datefmt.to_datetime(datetime(2012, 3, 25, 3, 0, 41), tz)
    dt = datefmt._parse_relative_time("41 seconds", tz, now)
    assert dt.isoformat() == "2012-03-25T03:00:00+02:00"
    dt = datefmt._parse_relative_time("42 seconds", tz, now)
    assert dt.isoformat() == "2012-03-25T01:59:59+01:00"


def test_time_future_interval_across_dst():
    tz = datefmt.timezone("Europe/Paris")
    now = datefmt.to_datetime(datetime(2012, 3, 25, 1, 59, 39), tz)

    actual = datefmt._parse_relative_time("+20 seconds", tz, now)
    assert actual.isoformat() == "2012-03-25T01:59:59+01:00"
    actual = datefmt._parse_relative_time("+21 seconds", tz, now)
    assert actual.isoformat() == "2012-03-25T03:00:00+02:00"


def test_this_time_start_across_dst():
    tz = datefmt.timezone("Europe/Paris")
    now = datefmt.to_datetime(datetime(2012, 3, 25, 3, 15, 21, 987654), tz)
    dt = datefmt._parse_relative_time("this hour", tz, now)
    assert dt.isoformat() == "2012-03-25T03:00:00+02:00"
    dt = datefmt._parse_relative_time("today", tz, now)
    assert dt.isoformat() == "2012-03-25T00:00:00+01:00"
    dt = datefmt._parse_relative_time("this day", tz, now)
    assert dt.isoformat() == "2012-03-25T00:00:00+01:00"


def test_last_time_start_across_dst():
    tz = datefmt.timezone("Europe/Paris")
    now = datefmt.to_datetime(datetime(2012, 3, 26, 3, 0, 41), tz)
    dt = datefmt._parse_relative_time("this day", tz, now)
    assert dt.isoformat() == "2012-03-26T00:00:00+02:00"
    dt = datefmt._parse_relative_time("yesterday", tz, now)
    assert dt.isoformat() == "2012-03-25T00:00:00+01:00"
    dt = datefmt._parse_relative_time("last day", tz, now)
    assert dt.isoformat() == "2012-03-25T00:00:00+01:00"


def test_next_time_start_across_dst():
    tz = datefmt.timezone("Europe/Paris")
    now = datefmt.to_datetime(datetime(2012, 3, 25, 1, 15, 42, 123456), tz)
    dt = datefmt._parse_relative_time("next hour", tz, now)
    assert dt.isoformat() == "2012-03-25T03:00:00+02:00"
    dt = datefmt._parse_relative_time("tomorrow", tz, now)
    assert dt.isoformat() == "2012-03-26T00:00:00+02:00"
    dt = datefmt._parse_relative_time("next day", tz, now)
    assert dt.isoformat() == "2012-03-26T00:00:00+02:00"


def test_parse_date_relative():
    tz = gmt(+1)
    before = datetime.now(tz)
    dt = datefmt.parse_date("3 days ago", tz)
    after = datetime.now(tz)
    assert before - timedelta(days=3) <= dt <= after - timedelta(days=3)
    assert datefmt.parse_date(" yesterday ", tz) == datefmt.truncate_datetime(
        datefmt.parse_date("now", tz) - timedelta(days=1)
    )
    # relative dates are also read with the ISO 8601 "locale"
    assert datefmt.parse_date("this year", tz, "iso8601").month == 1


# -- ParseDateValidRangeTestCase


def test_max_timestamp():
    # At least all platforms support maximal signed 32 bits integer,
    # 2**31 - 1, INT32_MAX.
    datefmt.parse_date("2038-01-19T03:14:07Z")
    with pytest.raises(TracError, match="is outside valid range"):
        datefmt.parse_date("9999-12-31T23:59:59-12:00")


def test_min_timestamp():
    # At least all Unix support minimal signed 32 bits integer,
    # -(2**31), INT32_MIN
    datefmt.parse_date("1901-12-13T20:45:52Z")
    with pytest.raises(TracError, match="is outside valid range"):
        datefmt.parse_date("0001-01-01T00:00:00+14:00")


@pytest.mark.parametrize(
    "text",
    [
        "Jan 2147483647, 2016",
        "Jan 2147483648, 2016",
        "Jan 9223372036854775808, 2016",
        "Jan 18446744073709551616, 2016",
        "2147483647 02, 2016",
        "2147483648 02, 2016",
        "9223372036854775808 02, 2016",
        "18446744073709551616 02, 2016",
        "Jan 02, 2147483647",
        "Jan 02, 2147483648",
        "Jan 02, 9223372036854775808",
        "Jan 02, 18446744073709551616",
    ],
)
def test_large_integer_in_date_part(text):
    for locale in (None, "en"):
        with pytest.raises(TracError, match="is an invalid date"):
            datefmt.parse_date(text, datefmt.utc, locale)


@pytest.mark.parametrize(
    "text",
    [
        "Jan 02, 2016 24:34:56",
        "Jan 02, 2016 2147483647:34:56",
        "Jan 02, 2016 2147483648:34:56",
        "Jan 02, 2016 9223372036854775808:34:56",
        "Jan 02, 2016 18446744073709551616:34:56",
        "Jan 02, 2016 12:60:56",
        "Jan 02, 2016 12:2147483647:56",
        "Jan 02, 2016 12:2147483648:56",
        "Jan 02, 2016 12:9223372036854775808:56",
        "Jan 02, 2016 12:18446744073709551616:56",
        "Jan 02, 2016 12:34:60",
        "Jan 02, 2016 12:34:2147483647",
        "Jan 02, 2016 12:34:2147483648",
        "Jan 02, 2016 12:34:9223372036854775808",
        "Jan 02, 2016 12:34:18446744073709551616",
    ],
)
def test_large_integer_in_time_part(text):
    # as in Trac, a time that cannot be read is left out
    expected = datetime(2016, 1, 2, 0, 0, 0, 0, datefmt.utc)
    for locale in (None, "en"):
        assert datefmt.parse_date(text, datefmt.utc, locale) == expected


@pytest.mark.parametrize(
    "text",
    [
        "0000-01-02T12:34:56.987654Z",
        "10000-01-02T12:34:56.987654Z",
        "10001-01-02T12:34:56.987654Z",
        "2016-00-02T12:34:56.987654Z",
        "2016-13-02T12:34:56.987654Z",
        "2016-01-00T12:34:56.987654Z",
        "2016-01-32T12:34:56.987654Z",
        "2016-01-02T24:34:56.987654Z",
        "2016-01-02T12:60:56.987654Z",
        "2016-01-02T12:34:60.987654Z",
    ],
)
def test_iso8601_out_of_range(text):
    with pytest.raises(TracError):
        datefmt.parse_date(text)


# -- DateFormatTestCase


def test_time_now():
    now = time.time()
    actual = datefmt.time_now()
    assert type(actual) is float
    assert now - 1.0 < actual < now + 1.0


def test_datetime_now():
    assert datefmt.datetime_now().tzinfo == datetime.now().tzinfo
    assert datefmt.datetime_now(datefmt.utc).tzinfo == datetime.now(datefmt.utc).tzinfo
    gmt01 = gmt(+1)
    assert datefmt.datetime_now(gmt01).tzinfo == datetime.now(gmt01).tzinfo
    now = datetime.now(gmt01)
    actual = datefmt.datetime_now(gmt01)
    delta = timedelta(seconds=1)
    assert now - delta < actual < now + delta


def test_to_datetime():
    expected = datetime.fromtimestamp(23, datefmt.localtz)
    assert datefmt.to_datetime(23) == expected
    assert datefmt.to_datetime(23.0) == expected


def test_to_datetime_microsecond_timestamps():
    expected = datetime.fromtimestamp(2345.678912, datefmt.localtz)
    assert datefmt.to_datetime(2345678912) == expected
    assert datefmt.to_datetime(2345678912.0) == expected


def test_to_datetime_microsecond_negative_timestamps():
    expected = datetime.fromtimestamp(-2345, datefmt.localtz) - timedelta(
        seconds=0.678912
    )

    assert datefmt.to_datetime(-2345678912).microsecond == 321088  # 1000000 - 678912
    assert datefmt.to_datetime(-2345678912) == expected
    assert datefmt.to_datetime(-2345678912.0) == expected


def test_to_datetime_can_convert_dates():
    expected = datetime(2009, 5, 2, tzinfo=datefmt.localtz)
    assert datefmt.to_datetime(expected.date()) == expected


def test_to_datetime_tz():
    tz = gmt(+1)
    expected = datetime(1970, 1, 1, 1, 0, 23, 0, tz)
    assert datefmt.to_datetime(23, tz) == expected
    assert datefmt.to_datetime(23.0, tz) == expected
    tz = gmt(+4)
    expected = datetime(1970, 1, 1, 4, 0, 23, 0, tz)
    assert datefmt.to_datetime(23, tz) == expected
    assert datefmt.to_datetime(23.0, tz) == expected


def test_to_datetime_typeerror():
    with pytest.raises(TypeError):
        datefmt.to_datetime("blah")
    with pytest.raises(TypeError):
        datefmt.to_datetime("bl\xe1h")


def test_format_datetime_utc():
    t = datetime(1970, 1, 1, 1, 0, 23, 0, datefmt.utc)
    expected = "1970-01-01T01:00:23Z"
    utc = datefmt.utc
    assert datefmt.format_datetime(t, "%Y-%m-%dT%H:%M:%SZ", utc) == expected
    assert datefmt.format_datetime(t, "iso8601", utc) == expected
    assert datefmt.format_datetime(t, "iso8601date", utc) == expected.split("T")[0]
    assert datefmt.format_datetime(t, "iso8601time", utc) == expected.split("T")[1]
    assert datefmt.format_date(t, "iso8601", utc) == expected.split("T")[0]
    assert datefmt.format_time(t, "iso8601", utc) == expected.split("T")[1]


def test_format_datetime_gmt01():
    gmt01 = datefmt.FixedOffset(60, "GMT +1:00")
    t = datetime(1970, 1, 1, 1, 0, 23, 0, gmt01)
    assert (
        datefmt.format_datetime(t, "%Y-%m-%dT%H:%M:%S%z", gmt01)
        == "1970-01-01T01:00:23+0100"
    )
    expected = "1970-01-01T01:00:23+01:00"
    assert datefmt.format_datetime(t, "iso8601", gmt01) == expected
    assert datefmt.format_datetime(t, "iso8601date", gmt01) == expected.split("T")[0]
    assert datefmt.format_datetime(t, "iso8601time", gmt01) == expected.split("T")[1]
    assert datefmt.format_date(t, "iso8601", gmt01) == expected.split("T")[0]
    assert datefmt.format_time(t, "iso8601", gmt01) == expected.split("T")[1]


def test_format_iso8601_before_1900():
    t = datetime(1899, 12, 30, 23, 58, 59, 123456, datefmt.utc)
    utc = datefmt.utc
    assert datefmt.format_datetime(t, "iso8601", utc) == "1899-12-30T23:58:59Z"
    assert datefmt.format_datetime(t, "iso8601date", utc) == "1899-12-30"
    assert datefmt.format_date(t, "iso8601", utc) == "1899-12-30"
    assert datefmt.format_datetime(t, "iso8601time", utc) == "23:58:59Z"
    assert datefmt.format_time(t, "iso8601", utc) == "23:58:59Z"


def test_format_date_accepts_date_instances():
    a_date = date(2009, 8, 20)
    assert datefmt.format_date(a_date, format="%Y-%m-%d") == "2009-08-20"


def test_format_compatibility():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)

    # The named formats are the formats of Django for the active language
    assert datefmt.format_datetime(t, "short", tz) == "08/28/2010 1:45 p.m."
    assert datefmt.format_date(t, "short", tz) == "08/28/2010"
    assert datefmt.format_time(t, "short", tz) == "1:45 p.m."
    for f in ("medium", "long", "full"):
        assert datefmt.format_datetime(t, f, tz) == "Aug. 28, 2010, 1:45 p.m."
        assert datefmt.format_date(t, f, tz) == "Aug. 28, 2010"
        assert datefmt.format_time(t, f, tz) == "1:45 p.m."
    # and the default formats are the short ones
    assert datefmt.format_datetime(t, tzinfo=tz) == "08/28/2010 1:45 p.m."
    assert datefmt.format_datetime(t, None, tz) == "08/28/2010 1:45 p.m."
    assert datefmt.format_date(t, tzinfo=tz) == "08/28/2010"
    assert datefmt.format_time(t, tzinfo=tz) == "1:45 p.m."
    # explicit strftime formats still work
    assert datefmt.format_datetime(t, "%Y/%m/%d %H.%M.%S", tz) == "2010/08/28 13.45.56"
    assert datefmt.format_time(t, "%H:%M", tz, "fr") == "13:45"


def test_format_uses_active_language():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)
    with translation.override("fr"):
        assert datefmt.format_datetime(t, tzinfo=tz) == "28/08/2010 13:45"
        assert datefmt.format_date(t, "medium", tz) == "28 août 2010"
        # an explicit locale takes precedence
        assert datefmt.format_date(t, tzinfo=tz, locale="en-us") == "08/28/2010"
        assert datefmt.format_date(t, "medium", tz, "de") == "28. August 2010"
    assert translation.get_language() == "en-us"


def test_format_locale_names():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)
    # the spelling of Trac and of Babel
    assert datefmt.format_date(t, tzinfo=tz, locale="en_GB") == "28/08/2010"
    assert datefmt.format_date(t, "medium", tz, "pt_BR") == "28 de Agosto de 2010"
    # a variant of a language Django knows
    assert datefmt.format_date(t, tzinfo=tz, locale="fr-fr") == "28/08/2010"
    # an unknown language is the active language
    assert datefmt.format_date(t, tzinfo=tz, locale="xx") == "08/28/2010"
    with translation.override("de"):
        assert datefmt.format_date(t, tzinfo=tz, locale="xx") == "28.08.2010"


def test_format_datetime_of_locale_without_datetime_format(settings):
    # Django's Bulgarian formats have a date format (day first) but no short
    # datetime format: the one of the settings has the month first.
    # Tracjo has no Bulgarian catalog, so the language must be made available.
    settings.LANGUAGES = [*settings.LANGUAGES, ("bg", "Bulgarian")]
    tz = gmt(+2)
    t = datetime(2010, 8, 5, 11, 45, 56, 123456, datefmt.utc)
    assert datefmt.format_date(t, tzinfo=tz, locale="bg") == "05.08.2010"
    assert datefmt.format_datetime(t, tzinfo=tz, locale="bg") == "05.08.2010 13:45"
    assert datefmt.get_datetime_format_hint("bg") == "dd.MM.YYYY HH:mm"
    assert datefmt.parse_date("05.08.2010", tz, "bg") == datetime(2010, 8, 5, tzinfo=tz)


def test_format_noon_and_midnight():
    # Django's "P" format of the English locales
    tz = gmt(+2)
    noon = datetime(2010, 8, 28, 12, 0, tzinfo=tz)
    midnight = datetime(2010, 8, 28, 0, 0, tzinfo=tz)
    one = datetime(2010, 8, 28, 13, 0, tzinfo=tz)
    assert datefmt.format_datetime(noon, tzinfo=tz) == "08/28/2010 noon"
    assert datefmt.format_datetime(midnight, tzinfo=tz) == "08/28/2010 midnight"
    assert datefmt.format_datetime(one, tzinfo=tz) == "08/28/2010 1 p.m."
    assert datefmt.parse_date("08/28/2010 noon", tz) == noon
    assert datefmt.parse_date("08/28/2010 midnight", tz) == midnight
    assert datefmt.parse_date("08/28/2010 1 p.m.", tz) == one


# -- UTimestampTestCase


def test_sub_second():
    t = datetime(2001, 2, 3, 4, 5, 6, 123456, datefmt.utc)
    ts = datefmt.to_utimestamp(t)
    assert ts == 981173106123456
    assert datefmt.from_utimestamp(ts) == t
    assert datefmt.from_utimestamp(ts).tzinfo is datefmt.utc


def test_timestamp_conversions():
    tz = gmt(+2)
    t = datetime(2001, 2, 3, 6, 5, 6, 123456, tz)
    assert datefmt.to_timestamp(t) == 981173106
    assert datefmt.to_utimestamp(t) == 981173106123456
    assert datefmt.to_timestamp(None) == 0
    assert datefmt.to_utimestamp(None) == 0
    assert datefmt.from_utimestamp(None) == datetime(1970, 1, 1, tzinfo=datefmt.utc)
    assert datefmt.from_utimestamp(0) == datetime(1970, 1, 1, tzinfo=datefmt.utc)
    assert datefmt.from_utimestamp(-1) == datetime(
        1969, 12, 31, 23, 59, 59, 999999, datefmt.utc
    )
    assert datefmt.truncate_datetime(t) == datetime(2001, 2, 3, tzinfo=tz)


# -- ISO8601TestCase


def test_default():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, tz)
    assert datefmt.format_date(t, tzinfo=tz, locale="iso8601") == "2010-08-28"
    assert datefmt.format_time(t, tzinfo=tz, locale="iso8601") == "11:45:56+02:00"
    assert (
        datefmt.format_datetime(t, tzinfo=tz, locale="iso8601")
        == "2010-08-28T11:45:56+02:00"
    )
    assert (
        datefmt.format_datetime(t, None, tz, "iso8601") == "2010-08-28T11:45:56+02:00"
    )
    # the default format of another function gives what that function gives
    assert datefmt.format_datetime(t, "%x", tz, "iso8601") == "2010-08-28"
    assert datefmt.format_datetime(t, "%X", tz, "iso8601") == "11:45:56+02:00"
    # explicit strftime formats are not affected
    assert datefmt.format_datetime(t, "%d/%m/%Y", tz, "iso8601") == "28/08/2010"


def test_with_iso8601():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, tz)
    assert datefmt.format_date(t, "iso8601", tz, "iso8601") == "2010-08-28"
    assert datefmt.format_time(t, "iso8601", tz, "iso8601") == "11:45:56+02:00"
    assert (
        datefmt.format_datetime(t, "iso8601", tz, "iso8601")
        == "2010-08-28T11:45:56+02:00"
    )


def test_parse_date_offset():
    t_utc = datetime(2009, 12, 1, 11, 0, 0, 0, datefmt.utc)
    assert datefmt.parse_date("2009-12-01T11:00:00Z") == t_utc
    assert datefmt.parse_date("2009-12-01T11:00:00+00:00") == t_utc
    assert datefmt.parse_date("2009-12-01T11:00:00-00:00") == t_utc
    assert datefmt.parse_date("2009-12-01T09:00:00-02:00") == t_utc
    assert datefmt.parse_date("2009-12-01T11:30:00+00:30") == t_utc


def test_parse_date_usec():
    tz = datefmt.get_timezone("GMT +1:00")

    def at(microsecond):
        return datetime(2009, 12, 1, 11, 0, 0, microsecond, datefmt.utc)

    assert datefmt.parse_date("2009-12-01T12:00:00.098765", tz) == at(98765)
    assert datefmt.parse_date("2009-12-01T12:00:00,098765", tz) == at(98765)
    assert datefmt.parse_date("2009-12-01T12:00:00.0987", tz) == at(98700)
    assert datefmt.parse_date("2009-12-01T12:00:00.09", tz) == at(90000)
    assert datefmt.parse_date("2009-12-01T12:00:00.0", tz) == at(0)


@pytest.mark.parametrize("year", [2010, 1899])
def test_with_babel_format(year):
    # test_with_babel_format and test_with_babel_format_before_1900
    tz = gmt(+2)
    t = datetime(year, 8, 28, 11, 45, 56, 123456, tz)
    day = f"{year}-08-28"
    for f in ("short", "medium", "long", "full"):
        assert datefmt.format_date(t, f, tz, "iso8601") == day

    def formatted(format):
        return (
            datefmt.format_time(t, format, tz, "iso8601"),
            datefmt.format_datetime(t, format, tz, "iso8601"),
        )

    assert formatted("short") == ("11:45", f"{day}T11:45")
    assert formatted("medium") == ("11:45:56", f"{day}T11:45:56")
    assert formatted("long") == ("11:45:56+02:00", f"{day}T11:45:56+02:00")
    assert formatted("full") == (
        "11:45:56.123456+02:00",
        f"{day}T11:45:56.123456+02:00",
    )


def test_hint_date():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="iso8601", hint="date")
    assert 'Try "YYYY-MM-DD" instead.' in str(excinfo.value)


def test_hint_datetime():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="iso8601", hint="datetime")
    assert 'Try "YYYY-MM-DDThh:mm:ss±hh:mm" instead.' in str(excinfo.value)


def test_hint_foobar():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="iso8601", hint="foobar")
    assert 'Try "foobar" or "YYYY-MM-DDThh:mm:ss±hh:mm" instead.' in str(excinfo.value)


def test_parse_date_iso8601_locale_reads_iso8601_only():
    tz = gmt(+2)
    assert datefmt.parse_date("2010-08-28", tz, "iso8601") == datetime(
        2010, 8, 28, tzinfo=tz
    )
    with pytest.raises(TracError):
        datefmt.parse_date("08/28/2010", tz, "iso8601")


# -- I18nDateFormatTestCase (with the formats of Django)


def test_i18n_format_datetime():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)

    def format_datetime(locale):
        return datefmt.format_datetime(t, tzinfo=tz, locale=locale)

    assert format_datetime("en") == "08/28/2010 1:45 p.m."
    assert format_datetime("en-gb") == "28/08/2010 1:45 p.m."
    assert format_datetime("fr") == "28/08/2010 13:45"
    assert format_datetime("ja") == "2010/08/28 13:45"
    assert format_datetime("vi") == "13:45 28-08-2010"
    assert format_datetime("zh-hans") == "2010年8月28日 13:45"

    def format_medium(locale):
        return datefmt.format_datetime(t, "medium", tz, locale)

    assert format_medium("en") == "Aug. 28, 2010, 1:45 p.m."
    assert format_medium("en-gb") == "28 Aug 2010, 1:45 p.m."
    assert format_medium("fr") == "28 août 2010 13:45"
    assert format_medium("ja") == "2010年8月28日13:45"


def test_i18n_format_date():
    tz = gmt(+2)
    t = datetime(2010, 8, 7, 11, 45, 56, 123456, datefmt.utc)

    def format_date(locale, format="%x"):
        return datefmt.format_date(t, format, tzinfo=tz, locale=locale)

    assert format_date("en") == "08/07/2010"
    assert format_date("en-gb") == "07/08/2010"
    assert format_date("fr") == "07/08/2010"
    assert format_date("ja") == "2010/08/07"
    assert format_date("vi") == "07-08-2010"
    assert format_date("zh-hans") == "2010年8月7日"

    assert format_date("en", "medium") == "Aug. 7, 2010"
    assert format_date("en-gb", "medium") == "7 Aug 2010"
    assert format_date("fr", "medium") == "7 août 2010"
    assert format_date("ja", "medium") == "2010年8月7日"


def test_i18n_format_time():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)

    def format_time(locale):
        return datefmt.format_time(t, tzinfo=tz, locale=locale)

    assert format_time("en") == "1:45 p.m."
    assert format_time("en-gb") == "1:45 p.m."
    assert format_time("fr") == "13:45"
    assert format_time("ja") == "13:45"
    assert format_time("vi") == "13:45"
    assert format_time("zh-hans") == "13:45"
    assert format_time("ko") == "오후 1:45"


def test_i18n_datetime_hint():
    hint = datefmt.get_datetime_format_hint
    assert hint() == "MM/dd/YYYY h:mm a"
    assert hint("en") == "MM/dd/YYYY h:mm a"
    assert hint("en-gb") == "dd/MM/YYYY h:mm a"
    assert hint("fr") == "dd/MM/YYYY HH:mm"
    assert hint("ja") == "YYYY/MM/dd H:mm"
    assert hint("vi") == "HH:mm dd-MM-YYYY"
    assert hint("zh-hans") == "YYYY年M月d日 HH:mm"
    assert hint("iso8601") == "YYYY-MM-DDThh:mm:ss±hh:mm"
    with translation.override("fr"):
        assert hint() == "dd/MM/YYYY HH:mm"


def test_i18n_date_hint():
    hint = datefmt.get_date_format_hint
    assert hint() == "MM/dd/YYYY"
    assert hint("en") == "MM/dd/YYYY"
    assert hint("en-gb") == "dd/MM/YYYY"
    assert hint("fr") == "dd/MM/YYYY"
    assert hint("ja") == "YYYY/MM/dd"
    assert hint("vi") == "dd-MM-YYYY"
    assert hint("zh-hans") == "YYYY年M月d日"
    assert hint("iso8601") == "YYYY-MM-DD"
    with translation.override("fr"):
        assert hint() == "dd/MM/YYYY"


def test_i18n_parse_date_iso8609():
    tz = gmt(+2)
    dt = datetime(2010, 8, 28, 13, 45, 56, 0, tz)
    d = datetime(2010, 8, 28, 0, 0, 0, 0, tz)

    assert datefmt.parse_date("2010-08-28T15:45:56+0400", tz, "en") == dt
    assert datefmt.parse_date("2010-08-28T11:45:56+0000", tz, "vi") == dt
    assert datefmt.parse_date("2010-08-28T11:45:56Z", tz, "vi") == dt
    assert datefmt.parse_date("20100828T144556+0300", tz, "en") == dt
    assert datefmt.parse_date("20100828T114556Z", tz, "vi") == dt

    assert datefmt.parse_date("2010-08-28+0200", tz, "en") == d
    assert datefmt.parse_date("2010-08-28", tz, "vi") == d
    assert datefmt.parse_date("20100828+0200", tz, "en") == d


def test_i18n_parse_date_datetime():
    tz = gmt(+2)
    expected = datetime(2010, 8, 28, 13, 45, 56, 0, tz)
    expected_minute = datetime(2010, 8, 28, 13, 45, 0, 0, tz)
    parse_date = datefmt.parse_date

    assert parse_date("Aug 28, 2010 1:45:56 PM", tz, "en") == expected
    assert parse_date("8 28, 2010 1:45:56 PM", tz, "en") == expected
    assert parse_date("28 Aug 2010 1:45:56 PM", tz, "en") == expected
    assert parse_date("28 Aug 2010 PM 1:45:56", tz, "en") == expected
    assert parse_date("28 Aug 2010 13:45:56", tz, "en") == expected
    assert parse_date("28 Aug 2010 PM 1:45", tz, "en") == expected_minute
    # what Django writes
    assert parse_date("08/28/2010 1:45 p.m.", tz, "en") == expected_minute
    assert parse_date("Aug. 28, 2010, 1:45 p.m.", tz, "en") == expected_minute
    assert parse_date("08/28/2010 1:45:56 p.m", tz, "en") == expected

    assert parse_date("28 Aug 2010 13:45:56", tz, "en-gb") == expected
    assert parse_date("28/08/2010 1:45 p.m.", tz, "en-gb") == expected_minute

    assert parse_date("28 août 2010 13:45:56", tz, "fr") == expected
    assert parse_date("août 28 2010 13:45:56", tz, "fr") == expected
    assert parse_date("août 28 2010 13:45", tz, "fr") == expected_minute
    assert parse_date("Aug 28 2010 1:45 PM", tz, "fr") == expected_minute
    assert parse_date("28/08/2010 13:45", tz, "fr") == expected_minute

    assert parse_date("2010/08/28 13:45:56", tz, "ja") == expected
    assert parse_date("2010/08/28 13:45", tz, "ja") == expected_minute
    assert parse_date("2010/Aug/28 1:45 PM", tz, "ja") == expected_minute
    assert parse_date("2010年8月28日13:45", tz, "ja") == expected_minute

    assert parse_date("13:45:56 28-08-2010", tz, "vi") == expected
    assert parse_date("13:45 28-08-2010", tz, "vi") == expected_minute
    assert parse_date("1:45PM 28-Aug-2010", tz, "vi") == expected_minute

    assert parse_date("2010年8月28日 13:45:56", tz, "zh-hans") == expected
    assert parse_date("2010-8-28 13:45:56", tz, "zh-hans") == expected
    assert parse_date("2010年8月28日 13:45", tz, "zh-hans") == expected_minute
    assert parse_date("2010-8-28 13:45", tz, "zh-hans") == expected_minute
    assert parse_date("2010-Aug-28 01:45PM", tz, "zh-hans") == expected_minute


def test_i18n_parse_date_datetime_meridiem():
    tz = gmt(+2)
    expected_am = datetime(2011, 2, 22, 0, 45, 56, 0, tz)
    expected_pm = datetime(2011, 2, 22, 12, 45, 56, 0, tz)
    parse_date = datefmt.parse_date

    # Korean stands in for the Chinese of Trac's test: Django has no am/pm
    # markers for Chinese.
    assert parse_date("Feb 22, 2011 0:45:56 AM", tz, "en") == expected_am
    assert parse_date("Feb 22, 2011 12:45:56 AM", tz, "en") == expected_am
    assert parse_date("Feb 22, 2011 12:45:56 a.m.", tz, "en") == expected_am
    assert parse_date("2011-2-22 오전 0:45:56", tz, "ko") == expected_am
    assert parse_date("2011-2-22 오전 12:45:56", tz, "ko") == expected_am

    assert parse_date("Feb 22, 2011 0:45:56 PM", tz, "en") == expected_pm
    assert parse_date("Feb 22, 2011 12:45:56 PM", tz, "en") == expected_pm
    assert parse_date("Feb 22, 2011 12:45:56 p.m.", tz, "en") == expected_pm
    assert parse_date("2011-2-22 오후 0:45:56", tz, "ko") == expected_pm
    assert parse_date("2011-2-22 오후 12:45:56", tz, "ko") == expected_pm


def test_i18n_parse_date_date():
    tz = gmt(+2)
    expected = datetime(2010, 8, 28, 0, 0, 0, 0, tz)

    assert datefmt.parse_date("Aug 28, 2010", tz, "en") == expected
    assert datefmt.parse_date("28 Aug 2010", tz, "en-gb") == expected
    assert datefmt.parse_date("28 août 2010", tz, "fr") == expected
    assert datefmt.parse_date("2010/08/28", tz, "ja") == expected
    assert datefmt.parse_date("28-08-2010", tz, "vi") == expected
    assert datefmt.parse_date("2010-8-28", tz, "zh-hans") == expected


def test_i18n_parse_date_day_and_month_order():
    tz = gmt(+2)
    may_8 = datetime(2010, 5, 8, tzinfo=tz)
    aug_5 = datetime(2010, 8, 5, tzinfo=tz)
    assert datefmt.parse_date("05/08/2010", tz, "en") == may_8
    assert datefmt.parse_date("05/08/2010", tz, "en-gb") == aug_5
    assert datefmt.parse_date("05/08/2010", tz, "fr") == aug_5
    # Hebrew writes d/m/Y, and its formats in Django have no input formats:
    # those of the settings (m/d/Y) must not be used in their place
    assert datefmt.format_date(aug_5, tzinfo=tz, locale="he") == "05/08/2010"
    assert datefmt.parse_date("05/08/2010", tz, "he") == aug_5
    # two digits for the year are in this century, as in Trac
    assert datefmt.parse_date("5 Aug 31", tz, "en-gb") == datetime(
        2031, 8, 5, tzinfo=tz
    )


def test_i18n_parse_date_month_names():
    tz = gmt(+2)

    def month(text, locale):
        return datefmt.parse_date(text, tz, locale).month

    # the full names and the abbreviations of the locale, in any case
    assert month("28 juin 2010", "fr") == 6
    assert month("28 jui 2010", "fr") == 6
    assert month("28 Juillet 2010", "fr") == 7
    assert month("28 juil. 2010", "fr") == 7
    assert month("28 DÉC 2010", "fr") == 12
    assert month("5. marraskuuta 2010", "fi") == 11  # not "mar" for March
    # and the English abbreviations in every locale
    assert month("28 Dec 2010", "fr") == 12
    assert month("28 August 2010", "fi") == 8
    # unless they are names of the locale: "mar" is November in Finnish
    assert month("28 mar 2010", "fi") == 11


def test_distinct_names():
    names = datefmt._distinct_names(
        [
            ("Jan.", 1),
            ("jan", 1),
            (" Sept. ", 9),
            ("Jui", 6),
            ("jui", 7),  # stands for two months: left out
            ("8月", 8),  # a number is not a name
            ("", 3),
        ]
    )
    assert names == {"jan": 1, "sept": 9}


def test_i18n_parse_date_day_names():
    tz = gmt(+2)
    expected = datetime(2017, 9, 12, 3, 4, tzinfo=tz)
    # "mar" in "Martedì" is not the month of March
    text = datefmt.format_datetime(expected, "medium", tz, "it")
    assert text == "Martedì 12 Settembre 2017 03:04"
    assert datefmt.parse_date(text, tz, "it") == expected
    assert (
        datefmt.parse_date("Tuesday, Sept. 12, 2017, 3:04 a.m.", tz, "en") == expected
    )


# Django's Hindi translation has the same word for AM and PM
#: Every language Django has formats for, not only those Tracjo offers
#: (``LANGUAGES``): ``parse_date`` must read back what ``format_datetime``
#: writes in any of them.
ROUNDTRIP_LANGUAGES = sorted(
    code for code, name in global_settings.LANGUAGES if code != "hi"
)


@pytest.mark.parametrize("locale", ROUNDTRIP_LANGUAGES)
def test_i18n_parse_date_roundtrip(locale, settings):
    settings.LANGUAGES = global_settings.LANGUAGES
    tz = gmt(+2)
    for t in (
        datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc),
        datetime(2011, 3, 4, 3, 5, 0, 0, datefmt.utc),
        datetime(2012, 12, 11, 10, 0, 0, 0, datefmt.utc),
        datetime(2013, 2, 1, 22, 0, 0, 0, datefmt.utc),
    ):
        tz_t = t.astimezone(tz).replace(second=0, microsecond=0)

        formatted = datefmt.format_datetime(t, tzinfo=tz, locale=locale)
        actual = datefmt.parse_date(formatted, tz, locale)
        assert actual == tz_t, formatted
        assert actual.isoformat() == tz_t.isoformat()
        assert datefmt.format_datetime(tz_t, tzinfo=tz, locale=locale) == formatted

        formatted = datefmt.format_date(t, tzinfo=tz, locale=locale)
        actual = datefmt.parse_date(formatted, tz, locale)
        assert actual == datefmt.truncate_datetime(tz_t), formatted


def test_i18n_format_compatibility():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)

    # Converting default format to the format of the locale
    assert datefmt.format_datetime(t, "%x %X", tz, "en") == "08/28/2010 1:45 p.m."
    assert datefmt.format_datetime(t, "%x", tz, "en") == "08/28/2010"
    assert datefmt.format_datetime(t, "%X", tz, "en") == "1:45 p.m."
    assert datefmt.format_date(t, "%x", tz, "en") == "08/28/2010"
    assert datefmt.format_time(t, "%X", tz, "en") == "1:45 p.m."
    assert datefmt.format_datetime(t, "%x %X", tz, "fr") == "28/08/2010 13:45"


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("", "date"),
        ("2011 Apr Mar", "date"),
        ("29 Feb", "date"),
        ("Feb 2011", "date"),
        ("29 Feb 2010", "date"),
        ("29 Xxx 2012", "date"),
        ("29 Xxx 2012 4:00:00 AM", "datetime"),
        ("29 2012 4:01:02 AM Feb", "datetime"),
        ("29 2012 4:00 Feb", "datetime"),
    ],
)
def test_parse_invalid_date(text, hint):
    with pytest.raises(TracError):
        datefmt.parse_date(text, tzinfo=gmt(+2), locale="en", hint=hint)


def test_i18n_hint_date():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="en", hint="date")
    assert 'Try "MM/dd/YYYY" or "YYYY-MM-DD" instead.' in str(excinfo.value)
    assert str(excinfo.value).startswith('"***" is an invalid date, or the date ')


def test_i18n_hint_datetime():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="en", hint="datetime")
    assert ('Try "MM/dd/YYYY h:mm a" or "YYYY-MM-DDThh:mm:ss±hh:mm" instead.') in str(
        excinfo.value
    )
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="fr", hint="relative")
    assert 'Try "dd/MM/YYYY HH:mm" or "YYYY-MM-DDThh:mm:ss±hh:mm"' in str(excinfo.value)


def test_i18n_hint_foobar():
    with pytest.raises(TracError) as excinfo:
        datefmt.parse_date("***", locale="en", hint="foobar")
    assert 'Try "foobar" or "YYYY-MM-DDThh:mm:ss±hh:mm" instead.' in str(excinfo.value)


# -- HttpDateTestCase


def test_http_date():
    t = datetime(2001, 2, 3, 4, 5, 6, 123456, datefmt.utc)
    assert datefmt.http_date(t) == "Sat, 03 Feb 2001 04:05:06 GMT"
    assert datefmt.http_date(981173106) == "Sat, 03 Feb 2001 04:05:06 GMT"
    assert datefmt.http_date(t.astimezone(gmt(+2))) == "Sat, 03 Feb 2001 04:05:06 GMT"


# -- LocalTimezoneTestCase


def test_gmt01(tzset):
    tzset("GMT-1")
    assert datefmt.LocalTimezone._std_offset == timedelta(hours=1)
    assert datefmt.LocalTimezone._dst_offset == timedelta(hours=1)
    assert datefmt.LocalTimezone._dst_diff == timedelta(0)


def test_europe_paris(tzset):
    tzset("Europe/Paris")
    assert datefmt.LocalTimezone._std_offset == timedelta(hours=1)
    assert datefmt.LocalTimezone._dst_offset == timedelta(hours=2)
    assert datefmt.LocalTimezone._dst_diff == timedelta(hours=1)


def test_utcoffset_not_localized(tzset):
    tzset("Europe/Paris")
    localtz = datefmt.localtz
    assert datetime(2012, 3, 25, 1, 15, 42, 123456, localtz).utcoffset() == timedelta(
        hours=1
    )
    assert datetime(2012, 3, 25, 3, 15, 42, 123456, localtz).utcoffset() == timedelta(
        hours=2
    )
    # non existent time
    assert datetime(2012, 3, 25, 2, 15, 42, 123456, localtz).utcoffset() == timedelta(
        hours=1
    )
    # ambiguous time
    assert datetime(2011, 10, 30, 2, 45, 42, 123456, localtz).utcoffset() == timedelta(
        hours=1
    )


def test_utcoffset_non_whole_number_of_minutes(tzset):
    tzset("Europe/Dublin")
    dt = datetime(1910, 12, 13, 20, 20, 31)
    assert datefmt.localtz.utcoffset(dt) == timedelta(days=-1, seconds=84900)


def test_utcoffset_overflow_error_on_osx(tzset):
    tzset("Europe/Dublin")
    tt = (1901, 12, 13, 20, 20, 30)
    try:
        time.mktime((*tt, -1, 0, 0))
    except OverflowError:  # OSX
        expected = timedelta()
    else:  # Linux
        expected = timedelta(days=-1, seconds=84900)
    assert datefmt.localtz.utcoffset(datetime(*tt)) == expected


def test_localized_non_existent_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 3, 25, 2, 15, 42, 123456)
    assert (
        datefmt.localtz.localize(dt).isoformat() == "2012-03-25T02:15:42.123456+01:00"
    )
    with pytest.raises(ValueError) as excinfo:
        datefmt.localtz.localize(dt, is_dst=None)
    assert str(excinfo.value) == 'Non existent time "2012-03-25 02:15:42.123456"'


def test_localized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2011, 10, 30, 2, 45, 42, 123456)
    assert (
        datefmt.localtz.localize(dt).isoformat() == "2011-10-30T02:45:42.123456+01:00"
    )
    with pytest.raises(ValueError) as excinfo:
        datefmt.localtz.localize(dt, is_dst=None)
    assert str(excinfo.value) == 'Ambiguous time "2011-10-30 02:45:42.123456"'


def test_normalized_non_existent_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 3, 25, 2, 15, 42, 123456)
    dt = datefmt.localtz.normalize(datefmt.localtz.localize(dt))
    assert dt.isoformat() == "2012-03-25T03:15:42.123456+02:00"


def test_normalized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2011, 10, 30, 2, 45, 42, 123456)
    dt = datefmt.localtz.normalize(datefmt.localtz.localize(dt))
    assert dt.isoformat() == "2011-10-30T02:45:42.123456+01:00"


def test_normalized_not_localized_non_existent_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 3, 25, 2, 15, 42, 123456, datefmt.localtz)
    assert dt.isoformat() == "2012-03-25T02:15:42.123456+01:00"
    dt = datefmt.localtz.normalize(dt)
    assert dt.tzinfo is datefmt.localtz
    assert dt.isoformat() == "2012-03-25T02:15:42.123456+01:00"


def test_normalized_not_localized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2011, 10, 30, 2, 45, 42, 123456, datefmt.localtz)
    assert dt.isoformat() == "2011-10-30T02:45:42.123456+01:00"
    dt = datefmt.localtz.normalize(dt)
    assert dt.tzinfo is datefmt.localtz
    assert dt.isoformat() == "2011-10-30T02:45:42.123456+01:00"


def test_astimezone_utc(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 1, 23, 23, 32, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2012-01-24T00:32:42.123456+01:00"
    )
    dt = datetime(2011, 7, 15, 23, 57, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2011-07-16T01:57:42.123456+02:00"
    )


def test_astimezone_non_utc(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 1, 23, 16, 32, 42, 123456, gmt(-7))
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2012-01-24T00:32:42.123456+01:00"
    )
    dt = datetime(2011, 7, 16, 10, 57, 42, 123456, gmt(+11))
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2011-07-16T01:57:42.123456+02:00"
    )


def test_astimezone_non_existent_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2012, 3, 25, 0, 15, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2012-03-25T01:15:42.123456+01:00"
    )
    dt = datetime(2012, 3, 25, 1, 15, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2012-03-25T03:15:42.123456+02:00"
    )


def test_astimezone_ambiguous_time(tzset):
    tzset("Europe/Paris")
    dt = datetime(2011, 10, 30, 0, 45, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2011-10-30T02:45:42.123456+02:00"
    )
    dt = datetime(2011, 10, 30, 1, 45, 42, 123456, datefmt.utc)
    assert (
        dt.astimezone(datefmt.localtz).isoformat() == "2011-10-30T02:45:42.123456+01:00"
    )


def test_astimezone_invalid_range_on_gmt01(tzset):
    tzset("GMT-1")
    localtz = datefmt.localtz

    # 1899-12-30T23:59:58+00:00 is -0x83ac4e92 for time_t, out of range
    # for 32-bit signed integer
    dt = datetime(1899, 12, 30, 23, 59, 58, 123456, datefmt.utc)
    assert dt.astimezone(localtz).isoformat() == "1899-12-31T00:59:58.123456+01:00"
    dt = datetime(1899, 12, 30, 23, 59, 58, 123456, localtz)
    assert dt.astimezone(datefmt.utc).isoformat() == "1899-12-30T22:59:58.123456+00:00"

    # 2040-12-31T23:59:58+00:00 is 0x858c84ee for time_t, out of range for
    # 32-bit signed integer
    dt = datetime(2040, 12, 31, 23, 59, 58, 123456, datefmt.utc)
    assert dt.astimezone(localtz).isoformat() == "2041-01-01T00:59:58.123456+01:00"
    dt = datetime(2040, 12, 31, 23, 59, 58, 123456, localtz)
    assert dt.astimezone(datefmt.utc).isoformat() == "2040-12-31T22:59:58.123456+00:00"


def test_arithmetic_localized_non_existent_time(tzset):
    tzset("Europe/Paris")
    t = datetime(2012, 3, 25, 1, 15, 42, 123456)
    t_utc = t.replace(tzinfo=datefmt.utc)
    t1 = datefmt.localtz.localize(t)
    assert t1.isoformat() == "2012-03-25T01:15:42.123456+01:00"
    t2 = t1 + timedelta(hours=1)
    assert t2.isoformat() == "2012-03-25T02:15:42.123456+01:00"
    t3 = t1 + timedelta(hours=2)
    assert t3.isoformat() == "2012-03-25T03:15:42.123456+01:00"
    assert (t2 - t_utc) - (t1 - t_utc) == timedelta(hours=1)
    assert (t3 - t_utc) - (t1 - t_utc) == timedelta(hours=2)


def test_arithmetic_localized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    t = datetime(2011, 10, 30, 1, 45, 42, 123456)
    t_utc = t.replace(tzinfo=datefmt.utc)
    t1 = datefmt.localtz.localize(t)
    assert t1.isoformat() == "2011-10-30T01:45:42.123456+02:00"
    t2 = t1 + timedelta(hours=1)
    assert t2.isoformat() == "2011-10-30T02:45:42.123456+02:00"
    t3 = t1 + timedelta(hours=2)
    assert t3.isoformat() == "2011-10-30T03:45:42.123456+02:00"
    assert (t2 - t_utc) - (t1 - t_utc) == timedelta(hours=1)
    assert (t3 - t_utc) - (t2 - t_utc) == timedelta(hours=1)


def test_arithmetic_normalized_non_existent_time(tzset):
    tzset("Europe/Paris")
    localtz = datefmt.localtz
    t = datetime(2012, 3, 25, 1, 15, 42, 123456)
    t_utc = t.replace(tzinfo=datefmt.utc)
    t1 = localtz.normalize(localtz.localize(t))
    assert t1.isoformat() == "2012-03-25T01:15:42.123456+01:00"
    t2 = localtz.normalize(t1 + timedelta(hours=1))
    assert t2.isoformat() == "2012-03-25T03:15:42.123456+02:00"
    t3 = localtz.normalize(t1 + timedelta(hours=2))
    assert t3.isoformat() == "2012-03-25T04:15:42.123456+02:00"

    assert (t2 - t_utc) - (t1 - t_utc) == timedelta(hours=1)
    assert (t3 - t_utc) - (t2 - t_utc) == timedelta(hours=1)


def test_arithmetic_normalized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    localtz = datefmt.localtz
    t = datetime(2011, 10, 30, 1, 45, 42, 123456)
    t_utc = t.replace(tzinfo=datefmt.utc)
    t1 = localtz.normalize(localtz.localize(t))
    assert t1.isoformat() == "2011-10-30T01:45:42.123456+02:00"
    t2 = localtz.normalize(t1 + timedelta(hours=1))
    assert t2.isoformat() == "2011-10-30T02:45:42.123456+02:00"
    t3 = localtz.normalize(t1 + timedelta(hours=2))
    assert t3.isoformat() == "2011-10-30T02:45:42.123456+01:00"
    t4 = localtz.normalize(t1 + timedelta(hours=3))
    assert t4.isoformat() == "2011-10-30T03:45:42.123456+01:00"

    assert (t2 - t_utc) - (t1 - t_utc) == timedelta(hours=1)
    assert (t3 - t_utc) - (t2 - t_utc) == timedelta(hours=1)
    assert (t4 - t_utc) - (t3 - t_utc) == timedelta(hours=1)


def test_arithmetic_not_localized_normalized_non_existent_time(tzset):
    tzset("Europe/Paris")
    localtz = datefmt.localtz
    t1 = datetime(2012, 3, 25, 1, 15, 42, 123456, localtz)
    assert t1.isoformat() == "2012-03-25T01:15:42.123456+01:00"
    t2 = localtz.normalize(t1 + timedelta(hours=1))
    assert t2.isoformat() == "2012-03-25T02:15:42.123456+01:00"
    t3 = localtz.normalize(t1 + timedelta(hours=2))
    assert t3.isoformat() == "2012-03-25T03:15:42.123456+02:00"

    assert t2 - t1 == timedelta(hours=1)
    assert t3 - t2 == timedelta(hours=1)


def test_arithmetic_not_localized_normalized_ambiguous_time(tzset):
    tzset("Europe/Paris")
    localtz = datefmt.localtz
    t1 = datetime(2011, 10, 30, 1, 45, 42, 123456, localtz)
    assert t1.isoformat() == "2011-10-30T01:45:42.123456+02:00"
    t2 = localtz.normalize(t1 + timedelta(hours=1))
    assert t2.isoformat() == "2011-10-30T02:45:42.123456+01:00"
    t3 = localtz.normalize(t1 + timedelta(hours=2))
    assert t3.isoformat() == "2011-10-30T03:45:42.123456+01:00"
    t4 = localtz.normalize(t1 + timedelta(hours=3))
    assert t4.isoformat() == "2011-10-30T04:45:42.123456+01:00"

    assert t2 - t1 == timedelta(hours=1)
    assert t3 - t2 == timedelta(hours=1)
    assert t4 - t3 == timedelta(hours=1)


def local_isoformat(*args):
    """Return the UTC time given by `args` in the local time zone."""
    ts = datefmt.to_timestamp(datetime(*args, tzinfo=datefmt.utc))
    return datefmt.to_datetime(ts, datefmt.localtz).isoformat()


def test_london_between_1968_and_1971(tzset):
    tzset("Europe/London")
    localtz = datefmt.localtz
    # -1:00 (DST end) at 1967-10-29 03:00
    assert local_isoformat(1967, 10, 30) == "1967-10-30T00:00:00+00:00"
    # +1:00 (DST start) at 1968-02-18 02:00
    assert local_isoformat(1968, 2, 19) == "1968-02-19T01:00:00+01:00"
    # No DST between 1968-02-18 02:00 and 1971-10-31 03:00
    assert local_isoformat(1970, 1, 1, 0, 0, 23) == "1970-01-01T01:00:23+01:00"
    # -1:00 (TZ change) at 1971-10-31 03:00
    t = datefmt.to_datetime(datetime(1971, 10, 31, 1, 30), localtz)
    delta = timedelta(hours=1)
    assert t.isoformat() == "1971-10-31T01:30:00+01:00"
    t = datefmt.to_datetime(t + delta, localtz)
    assert t.isoformat() == "1971-10-31T02:30:00+01:00"
    t = datefmt.to_datetime(t + delta, localtz)
    assert t.isoformat() == "1971-10-31T02:30:00+00:00"
    t = datefmt.to_datetime(t + delta, localtz)
    assert t.isoformat() == "1971-10-31T03:30:00+00:00"

    assert local_isoformat(1971, 11, 1) == "1971-11-01T00:00:00+00:00"


def test_guatemala_dst_in_2006(tzset):
    tzset("America/Guatemala")
    # No DST before 2006-04-30 00:00
    assert local_isoformat(2006, 4, 29) == "2006-04-28T18:00:00-06:00"
    # +1:00 (DST start) at 2006-04-30 00:00
    assert local_isoformat(2006, 8, 1) == "2006-07-31T19:00:00-05:00"
    # -1:00 (DST end) at 2006-10-01 00:00
    assert local_isoformat(2006, 10, 2) == "2006-10-01T18:00:00-06:00"
    # No DST after 2006-10-01 00:00


def test_venezuela_in_2007(tzset):
    tzset("America/Caracas")
    assert local_isoformat(2007, 12, 8) == "2007-12-07T20:00:00-04:00"
    # -0:30 (TZ change) at 2007-12-09 03:00
    assert local_isoformat(2007, 12, 10) == "2007-12-09T19:30:00-04:30"


def test_lord_howe_island_in_198x(tzset):
    tzset("Australia/Lord_Howe")
    assert local_isoformat(1985, 3, 1) == "1985-03-01T11:30:00+11:30"
    # -1:00 (DST end) at 1985-03-03 02:00
    assert local_isoformat(1985, 8, 1) == "1985-08-01T10:30:00+10:30"
    # +0:30 (DST start) at 1985-10-27 02:00
    assert local_isoformat(1985, 11, 1) == "1985-11-01T11:00:00+11:00"


def compare_pytz_arithmetic(tz, dt_naive):
    """Compare arithmetic timezone-aware datetime between localtz and
    the `zoneinfo` timezone"""
    localtz = datefmt.localtz
    delta = timedelta(minutes=20)
    n = timedelta(hours=3).seconds // delta.seconds
    # create timezone-aware datetime instances
    dt_localtz = datefmt.to_datetime(dt_naive - delta * n, localtz)
    dt_tz = datefmt.to_datetime(dt_naive - delta * n, tz)
    # compare datetime instances between -3 hours and +3 hours
    for _i in range(n * 2 + 1):
        assert_same_time(dt_tz, dt_localtz)
        dt_localtz = datefmt.to_datetime(dt_localtz + delta, localtz)
        # elapsed time: with `zoneinfo`, `dt_tz + delta` is wall clock time
        dt_tz = datefmt.to_datetime(dt_tz.astimezone(UTC) + delta, tz)


def compare_pytz_localize_and_normalize(tz, dt_naive):
    """Compare localize() and normalize() of LocalTimezone with what is done
    for a `zoneinfo` timezone"""
    localtz = datefmt.localtz
    delta = timedelta(minutes=20)
    n = timedelta(hours=3).seconds // delta.seconds
    dt_naive -= delta * n
    # compare localize and normalize with naive datetime
    # between -3 hours and +3 hours
    for _i in range(n * 2 + 1):
        dt_localtz = localtz.localize(dt_naive)
        dt_tz = datefmt._localize(tz, dt_naive)
        assert_same_time(dt_tz, dt_localtz)
        dt_localtz = localtz.normalize(localtz.localize(dt_naive))
        dt_tz = datefmt._normalize(tz, datefmt._localize(tz, dt_naive))
        assert_same_time(dt_tz, dt_localtz)
        dt_naive += delta


def compare_pytz(tzset, name, cases):
    """Compare `localtz` with the `zoneinfo` timezone `name` around the
    given times. A case ending with ``-`` is a change of the timezone
    backwards, where `localize()` of `LocalTimezone` differs, as it differs
    from the one of pytz."""
    tz = datefmt.timezone(name)
    assert isinstance(tz, ZoneInfo)
    tzset(name)
    for case in cases:
        value = datefmt.parse_date(case.rstrip("-") + "Z", datefmt.utc)
        dt_naive = value.replace(tzinfo=None)
        compare_pytz_arithmetic(tz, dt_naive)
        if not case.endswith("-"):
            compare_pytz_localize_and_normalize(tz, dt_naive)


def test_pytz_choibalsan(tzset):
    cases = [
        "1977-01-01T00:00",  # No DST
        "1978-01-01T01:00",  # +1:00 (TZ change)
        "1978-01-01T02:00",  # (TZ change)
        "1982-04-01T00:00",  # No DST
        "1983-04-01T00:00",  # +2:00 (TZ change)
        "1983-04-01T02:00",  # (TZ change)
        "1983-10-01T00:00-",  # -1:00 (DST end)
        "2006-03-25T02:00",  # +1:00 (DST start)
        "2006-09-30T02:00-",  # -1:00 (DST end)
        "2007-07-01T00:00",  # No DST in 2007
        "2008-03-30T23:00-",  # (TZ change)
        "2008-03-31T00:00-",  # -1:00 (TZ change)
        "2009-07-01T00:00",  # No DST
    ]
    compare_pytz(tzset, "Asia/Choibalsan", cases)


def test_pytz_guatemala(tzset):
    cases = [
        "2005-07-01T00:00",  # No DST
        "2006-04-30T00:00",  # +1:00 (DST start)
        "2006-10-01T00:00",  # -1:00 (DST end)
        "2007-07-01T00:00",  # No DST
    ]
    compare_pytz(tzset, "America/Guatemala", cases)


def test_pytz_london(tzset):
    cases = [
        "1968-02-18T02:00",  # +1:00 (DST start)
        "1971-10-31T02:00-",  # (TZ change)
        "1971-10-31T03:00-",  # -1:00 (TZ change)
        "1972-03-19T02:00",  # +1:00 (DST start)
        "1972-10-29T03:00",  # -1:00 (DST end)
    ]
    compare_pytz(tzset, "Europe/London", cases)


def test_pytz_lord_howe_island(tzset):
    cases = [
        "1980-07-01T00:00",  # No DST
        "1981-03-01T00:00",  # +0:30 (TZ change)
        "1981-03-01T00:30",  # (TZ change)
        "1981-10-25T02:00",  # +1:00 (DST start)
        "1985-03-03T02:00",  # -1:00 (DST end)
        "1985-10-27T02:00",  # +0:30 (DST start)
        "1986-03-16T02:00",  # -0:30 (DST end)
    ]
    compare_pytz(tzset, "Australia/Lord_Howe", cases)


def test_pytz_moscow(tzset):
    cases = [
        "1991-09-29T03:00",  # -1:00 (DST end)
        "1992-01-19T02:00",  # +1:00 (TZ change)
        "1992-01-19T03:00",  # (TZ change)
        "1993-03-28T02:00",  # +1:00 (DST start)
        "1993-09-26T03:00",  # -1:00 (DST end)
        "2010-03-28T02:00",  # +1:00 (DST start)
        "2010-10-31T03:00",  # -1:00 (DST end)
        "2011-03-27T02:00",  # +1:00 (TZ change)
        "2011-03-27T03:00",  # (TZ change)
        "2011-10-31T03:00",  # No DST
    ]
    compare_pytz(tzset, "Europe/Moscow", cases)


def test_pytz_paris(tzset):
    cases = [
        "1975-07-01T01:00",  # No DST
        "1976-03-28T01:00",  # +1:00 (DST start)
        "1976-09-26T01:00",  # -1:00 (DST end)
        "2009-03-29T02:00",  # +1:00 (DST start)
        "2009-10-25T03:00",  # -1:00 (DST end)
    ]
    compare_pytz(tzset, "Europe/Paris", cases)


def test_pytz_venezuela(tzset):
    cases = [
        "2006-07-01T00:00",  # No DST
        "2007-12-09T02:30-",  # (TZ change)
        "2007-12-09T03:00-",  # -0:30 (TZ change)
        "2008-07-01T00:00",  # No DST
    ]
    compare_pytz(tzset, "America/Caracas", cases)


def test_localtz_follows_tzset(tzset):
    # without a call to LocalTimezone._initialize()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        time.tzset()
        dt = datefmt.to_datetime(datetime(2012, 7, 1, 12, 0))
        assert dt.isoformat() == "2012-07-01T12:00:00+09:00"
        assert dt.tzname() == "JST"
        dt = datefmt.to_datetime(datetime(2012, 7, 1, 12, 0, tzinfo=datefmt.utc))
        assert dt.isoformat() == "2012-07-01T21:00:00+09:00"
    time.tzset()
    assert datefmt.to_datetime(datetime(2012, 7, 1, 12, 0)).utcoffset() == timedelta(0)


def test_localtz_follows_time_zone_setting(settings):
    assert datefmt.to_datetime(datetime(2012, 7, 1, 12, 0)).utcoffset() == timedelta(0)
    settings.TIME_ZONE = "Europe/Paris"
    dt = datefmt.to_datetime(datetime(2012, 7, 1, 12, 0))
    assert dt.isoformat() == "2012-07-01T12:00:00+02:00"
    assert datefmt.format_datetime(1341136800, "iso8601") == "2012-07-01T12:00:00+02:00"


# -- LocalTimezoneStrTestCase


def test_localtz_str():
    class FixedLocalTz(datefmt.LocalTimezone):
        def __init__(self, hours, minutes):
            self._offset = timedelta(hours=hours, seconds=minutes * 60)

        def utcoffset(self, dt):
            return self._offset

    assert str(FixedLocalTz(2, 3)) == "UTC+02:03"
    assert str(FixedLocalTz(1, 0)) == "UTC+01:00"
    assert str(FixedLocalTz(0, 23)) == "UTC+00:23"
    assert str(FixedLocalTz(0, 0)) == "UTC+00:00"
    assert str(FixedLocalTz(-0, -23)) == "UTC-00:23"
    assert str(FixedLocalTz(-1, -0)) == "UTC-01:00"
    assert str(FixedLocalTz(-2, -3)) == "UTC-02:03"


# -- time zones


def test_utc():
    assert datefmt.utc is UTC
    assert datefmt.get_timezone("UTC") is datefmt.utc
    assert datefmt.timezone("UTC") is datefmt.utc
    assert str(datefmt.utc) == "UTC"
    assert datefmt.utcmin == datetime.min.replace(tzinfo=UTC)
    assert datefmt.utcmax == datetime.max.replace(tzinfo=UTC)


def test_get_timezone():
    tz = datefmt.get_timezone("Europe/Paris")
    assert isinstance(tz, ZoneInfo)
    assert str(tz) == "Europe/Paris"
    assert datefmt.get_timezone("Europe/Paris") is tz
    assert datefmt.timezone("Europe/Paris") is tz

    tz = datefmt.get_timezone("GMT +2:00")
    assert isinstance(tz, datefmt.FixedOffset)
    assert tz.utcoffset(None) == timedelta(hours=2)
    assert str(tz) == tz.zone == tz.tzname(None) == "GMT +2:00"
    assert tz.dst(None) == timedelta(0)
    assert repr(tz) == '<FixedOffset "GMT +2:00" 2:00:00>'
    assert datefmt.get_timezone("GMT -7:00").utcoffset(None) == timedelta(hours=-7)
    assert datefmt.get_timezone("GMT").utcoffset(None) == timedelta(0)

    for name in ("", "Nowhere/Nothing", "GMT +2", "America", "../UTC", "/etc", None):
        assert datefmt.get_timezone(name) is None
        with pytest.raises(KeyError):
            datefmt.timezone(name)


def test_all_timezones():
    zones = datefmt.all_timezones
    gmt_zones = [
        "GMT -12:00",
        "GMT -11:00",
        "GMT -10:00",
        "GMT -9:00",
        "GMT -8:00",
        "GMT -7:00",
        "GMT -6:00",
        "GMT -5:00",
        "GMT -4:00",
        "GMT -3:00",
        "GMT -2:00",
        "GMT -1:00",
        "GMT",
        "GMT +1:00",
        "GMT +2:00",
        "GMT +3:00",
        "GMT +4:00",
        "GMT +5:00",
        "GMT +6:00",
        "GMT +7:00",
        "GMT +8:00",
        "GMT +9:00",
        "GMT +10:00",
        "GMT +11:00",
        "GMT +12:00",
        "GMT +13:00",
        "GMT +14:00",
    ]
    # the GMT zones are together, where "GMT" is in alphabetical order
    start = zones.index("GMT -12:00")
    assert zones[start : start + len(gmt_zones)] == gmt_zones
    others = zones[:start] + zones[start + len(gmt_zones) :]
    assert others == sorted(others)
    assert all(name < "GMT" for name in zones[:start])
    assert all(name > "GMT" for name in zones[start + len(gmt_zones) :])

    assert len(zones) == len(set(zones))
    assert zones.count("UTC") == 1
    assert {"Europe/Paris", "America/New_York", "Asia/Tokyo"} <= set(zones)
    assert not [name for name in zones if name.startswith("Etc/")]
    for name in zones:
        assert datefmt.get_timezone(name) is not None, name


def test_fixed_offset_localize_and_normalize():
    tz = gmt(+2)
    dt = tz.localize(datetime(2012, 3, 25, 2, 15))
    assert dt.isoformat() == "2012-03-25T02:15:00+02:00"
    assert tz.normalize(dt) is dt
    with pytest.raises(ValueError):
        tz.localize(dt)
    with pytest.raises(ValueError):
        tz.normalize(datetime(2012, 3, 25, 2, 15))


@pytest.mark.parametrize("duplicate", [copy.deepcopy, pickle.dumps])
def test_copy_and_pickle_datetimes(duplicate, tzset):
    if duplicate is pickle.dumps:

        def duplicate(value):
            return pickle.loads(pickle.dumps(value))

    tzset("Europe/Paris")
    winter = datefmt.to_datetime(datetime(2012, 1, 23, 12, 0))
    summer = datefmt.to_datetime(datetime(2012, 7, 23, 12, 0))
    naive = datetime(2012, 7, 23, 12, 0, tzinfo=datefmt.localtz)
    for dt in (winter, summer, naive):
        other = duplicate(dt)
        assert other == dt
        assert other.tzinfo is dt.tzinfo
        assert other.tzname() == dt.tzname()
    assert (winter.tzname(), summer.tzname()) == ("CET", "CEST")
    odd = datetime(1900, 1, 1, tzinfo=datefmt.LocalTimezone(timedelta(minutes=9)))
    assert duplicate(odd).utcoffset() == timedelta(minutes=9)

    for tz in (gmt(+2), datefmt.FixedOffset(-570, "-09:30")):
        dt = datetime(2012, 7, 23, 12, 0, tzinfo=tz)
        other = duplicate(dt)
        assert other == dt
        assert other.isoformat() == dt.isoformat()
        assert other.tzinfo.zone == tz.zone
    dt = datefmt.from_utimestamp(981173106123456)
    assert duplicate(dt).tzinfo is datefmt.utc


# -- pretty_timedelta


def test_pretty_timedelta():
    t = datetime(2012, 3, 25, 3, 15, 21, 987654, tzinfo=datefmt.utc)

    def pretty(**kwargs):
        return datefmt.pretty_timedelta(t, t + timedelta(**kwargs))

    assert pretty(seconds=0) == "0 seconds"
    assert pretty(seconds=1) == "1 second"
    assert pretty(seconds=45) == "45 seconds"
    assert pretty(seconds=114) == "114 seconds"
    assert pretty(seconds=115) == "2 minutes"
    assert pretty(minutes=45) == "45 minutes"
    assert pretty(minutes=113) == "113 minutes"
    assert pretty(minutes=114) == "2 hours"
    assert pretty(hours=45) == "45 hours"
    assert pretty(hours=46) == "2 days"
    assert pretty(days=13) == "13 days"
    assert pretty(days=14) == "2 weeks"
    assert pretty(days=56) == "8 weeks"
    assert pretty(days=57) == "2 months"
    assert pretty(days=365) == "12 months"
    assert pretty(days=730) == "2 years"
    assert pretty(days=3650) == "10 years"


def test_pretty_timedelta_arguments():
    t = datetime(2012, 3, 25, 3, 15, 21, tzinfo=datefmt.utc)
    later = t + timedelta(hours=5)
    # the order of the arguments does not matter
    assert datefmt.pretty_timedelta(later, t) == "5 hours"
    # nor does their time zone
    assert datefmt.pretty_timedelta(t.astimezone(gmt(+2)), later) == "5 hours"
    # timestamps and dates are accepted
    assert datefmt.pretty_timedelta(datefmt.to_timestamp(t), later) == "5 hours"
    # the current time is the default
    past = datetime.now(UTC) - timedelta(days=3, minutes=1)
    assert datefmt.pretty_timedelta(past) == "3 days"
    assert datefmt.pretty_timedelta(None, past) == "3 days"
    # nothing below the resolution
    assert datefmt.pretty_timedelta(t, later, resolution=3600 * 6) == ""
    assert datefmt.pretty_timedelta(t, later, resolution=3600 * 5) == "5 hours"


# -- user_time, format_date_or_datetime


def test_user_time():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)
    req = make_request(lc_time="fr", tz=tz)
    assert datefmt.user_time(req, datefmt.format_datetime, t) == "28/08/2010 13:45"
    assert datefmt.user_time(req, datefmt.format_date, t, "medium") == "28 août 2010"
    assert datefmt.user_time(req, datefmt.parse_date, "28/08/2010 13:45") == t.replace(
        second=0, microsecond=0
    )

    # explicit arguments are kept
    assert (
        datefmt.user_time(req, datefmt.format_datetime, t, tzinfo=datefmt.utc)
        == "28/08/2010 11:45"
    )
    assert (
        datefmt.user_time(req, datefmt.format_datetime, t, locale="en")
        == "08/28/2010 1:45 p.m."
    )
    assert datefmt.user_time(req, datefmt.format_date, t, locale=None) == "08/28/2010"

    req = make_request(lc_time="iso8601", tz=tz)
    assert (
        datefmt.user_time(req, datefmt.format_datetime, t)
        == "2010-08-28T13:45:56+02:00"
    )

    # a request the middleware has not seen: local time zone, active language
    req = SimpleNamespace()
    assert datefmt.user_time(req, datefmt.format_datetime, t) == "08/28/2010 11:45 a.m."


def test_format_date_or_datetime():
    tz = gmt(+2)
    t = datetime(2010, 8, 28, 11, 45, 56, 123456, datefmt.utc)
    format = datefmt.format_date_or_datetime
    assert format("date", t, tzinfo=tz) == "08/28/2010"
    assert format("datetime", t, tzinfo=tz) == "08/28/2010 1:45 p.m."
    assert format("date", t, "iso8601", tz) == "2010-08-28"
    assert format("datetime", t, "iso8601", tz) == "2010-08-28T13:45:56+02:00"


# -- jQuery UI helpers


def test_get_month_names_jquery_ui():
    names = datefmt.get_month_names_jquery_ui(make_request("en"))
    assert names["wide"][0] == "January"
    assert names["wide"][11] == "December"
    assert names["abbreviated"] == [
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ]
    names = datefmt.get_month_names_jquery_ui(make_request("fr"))
    assert names["wide"][7] == "août"
    assert (len(names["wide"]), len(names["abbreviated"])) == (12, 12)
    # the names are those of the language when the dates are ISO 8601
    names = datefmt.get_month_names_jquery_ui(make_request("iso8601", language="de"))
    assert names["wide"][2] == "März"
    names = datefmt.get_month_names_jquery_ui(make_request("iso8601"))
    assert names["wide"][2] == "March"


def test_get_day_names_jquery_ui():
    names = datefmt.get_day_names_jquery_ui(make_request("en"))
    assert names == {
        "wide": [
            "Sunday",
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
        ],
        "abbreviated": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        "narrow": ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"],
    }
    names = datefmt.get_day_names_jquery_ui(make_request("fr"))
    assert names["wide"][0] == "dimanche"
    names = datefmt.get_day_names_jquery_ui(make_request("iso8601", language="fr"))
    assert names["wide"][1] == "lundi"


def test_get_date_format_jquery_ui():
    assert datefmt.get_date_format_jquery_ui("iso8601") == "yy-mm-dd"
    assert datefmt.get_date_format_jquery_ui(None) == "mm/dd/yy"
    assert datefmt.get_date_format_jquery_ui("en") == "mm/dd/yy"
    assert datefmt.get_date_format_jquery_ui("en-gb") == "dd/mm/yy"
    assert datefmt.get_date_format_jquery_ui("de") == "dd.mm.yy"
    assert datefmt.get_date_format_jquery_ui("ja") == "yy/mm/dd"
    assert datefmt.get_date_format_jquery_ui("nl") == "d-m-yy"
    assert datefmt.get_date_format_jquery_ui("tr") == "dd M yy"
    assert datefmt.get_date_format_jquery_ui("zh-hans") == "yy年m月d日"


def test_get_time_format_jquery_ui():
    assert datefmt.get_time_format_jquery_ui("iso8601") == "HH:mm:ssZ"
    assert datefmt.get_time_format_jquery_ui(None) == "h:mm tt"
    assert datefmt.get_time_format_jquery_ui("en") == "h:mm tt"
    assert datefmt.get_time_format_jquery_ui("fr") == "HH:mm"
    assert datefmt.get_time_format_jquery_ui("ja") == "H:mm"
    assert datefmt.get_time_format_jquery_ui("fi") == "H.mm"
    assert datefmt.get_time_format_jquery_ui("ar") == "h:mm TT"
    # the time of a datetime: Korean has an am/pm marker in times only
    assert datefmt.get_time_format_jquery_ui("ko") == "HH:mm"


def test_jquery_ui_format_literals():
    def convert(format):
        return datefmt._convert_format(
            datefmt._split_format(format), datefmt._JQUERY_UI, datefmt._quote_jquery_ui
        )

    assert convert(r"j \d\e F \d\e Y") == "d' de 'MM' de 'yy"
    assert convert(r"Y. \g\a\d\a j. F") == "yy'. gada 'd. MM"
    assert convert(r"j F Y \k\e\l\l\o G.i") == "d MM yy' kello 'H.mm"
    assert convert(r"H\h i") == "HH'h 'mm"
    assert convert(r"d/m/y 'x'") == "dd/mm/y' ''x'''"
    # the fields that the pickers do not have are left out
    assert convert("D j M Y, G:i T") == "D d M yy, H:mm "


def test_get_timezone_list_jquery_ui():
    t = datetime(2012, 1, 1, tzinfo=datefmt.utc)
    zones = datefmt.get_timezone_list_jquery_ui(t)
    assert {"value": -60, "label": "-01:00"} in zones
    assert {"value": 0, "label": "+00:00"} in zones
    assert {"value": 60, "label": "+01:00"} in zones
    assert {"value": 840, "label": "+14:00"} in zones
    assert {"value": 345, "label": "+05:45"} in zones  # Asia/Kathmandu
    assert {"value": -210, "label": "-03:30"} in zones  # America/St_Johns
    assert zones == sorted(zones, key=lambda zone: zone["value"])
    assert len(zones) == len({zone["value"] for zone in zones})
    assert {"value": 0, "label": "+00:00"} in datefmt.get_timezone_list_jquery_ui()


def test_get_first_week_day_jquery_ui():
    def first_week_day(lc_time, languages=None):
        return datefmt.get_first_week_day_jquery_ui(
            make_request(lc_time, accept_language=languages)
        )

    assert first_week_day(None) == 0
    assert first_week_day("iso8601") == 1
    assert first_week_day("en") == 0
    assert first_week_day("iso8601", "en") == 1
    assert first_week_day("ja") == 0
    assert first_week_day("ja", "ja,ja-jp") == 0
    assert first_week_day("de") == 1
    assert first_week_day("de", "de,de-de") == 1
    assert first_week_day("fr") == 1
    assert first_week_day("fr", "fr,fr-fr") == 1
    assert first_week_day("fr", "fr,fr-ca") == 0
    assert first_week_day("fr", "en-gb;q=0.9,fr-CA;q=0.8,fr-fr;q=0.7") == 0
    # invalid locale identifier (#12408)
    assert first_week_day("fr", "fr,fr-") == 1
    assert first_week_day("fr", "fr,fr-,fr-ca") == 0
    assert first_week_day("fr", "fr;q=x,,;q=0.5,fr-ca;q=abc") == 0
    # the preferred language first
    assert first_week_day("en", "en-us;q=0.5,en-gb") == 1
    assert first_week_day("en", "en-gb;q=0.5,en-au;q=0.7") == 0
    # the territory of another language says nothing
    assert first_week_day("en", "fr-fr,en-gb") == 1
    assert first_week_day("en", "fr-fr,de") == 0
    with translation.override("fr"):
        assert first_week_day(None) == 1
    # a request without headers
    assert datefmt.get_first_week_day_jquery_ui(SimpleNamespace(lc_time="fr")) == 1


def test_get_timepicker_separator_jquery_ui():
    def separator(lc_time):
        return datefmt.get_timepicker_separator_jquery_ui(make_request(lc_time))

    assert separator("iso8601") == "T"
    assert separator(None) == " "
    assert separator("en") == " "
    assert separator("fr") == " "
    assert separator("ro") == ", "
    assert separator("vi") == " "


def test_get_period_names_jquery_ui():
    def period_names(lc_time):
        return datefmt.get_period_names_jquery_ui(make_request(lc_time))

    assert period_names("iso8601") == {"am": ["AM"], "pm": ["PM"]}
    assert period_names(None) == {"am": ["a.m.", "AM"], "pm": ["p.m.", "PM"]}
    assert period_names("en") == {"am": ["a.m.", "AM"], "pm": ["p.m.", "PM"]}
    assert period_names("ko") == {"am": ["오전", "AM"], "pm": ["오후", "PM"]}
    assert period_names("de") == {"am": ["vorm.", "AM"], "pm": ["nachm.", "PM"]}


def test_get_hour_names_jquery_ui():
    # The names that the time picker cannot read, which jquery-ui-i18n.js
    # spells as the picker does before it reads a field.
    def hour_names(lc_time):
        return datefmt.get_hour_names_jquery_ui(make_request(lc_time))

    assert hour_names(None) == {"noon": "noon", "midnight": "midnight"}
    assert hour_names("en") == {"noon": "noon", "midnight": "midnight"}
    # Formats without Django's "P" format write 12:00 and 0:00 as such.
    assert hour_names("iso8601") == {}
    assert hour_names("fr") == {}
    assert hour_names("de") == {}


def test_jquery_ui_i18n_spells_hour_names_for_the_time_picker():
    from pathlib import Path

    import tracjo.web

    script = (
        Path(tracjo.web.__file__).parent / "static/common/js/jquery-ui-i18n.js"
    ).read_text()
    assert "jquery_ui.hour_names" in script
    assert "beforeShow: function(input)" in script


def test_is_24_hours():
    assert datefmt.is_24_hours("iso8601") is True
    assert datefmt.is_24_hours(None) is False
    assert datefmt.is_24_hours("en") is False
    assert datefmt.is_24_hours("en-gb") is False
    assert datefmt.is_24_hours("fr") is True
    assert datefmt.is_24_hours("ja") is True
    assert datefmt.is_24_hours("ko") is True
    with translation.override("de"):
        assert datefmt.is_24_hours(None) is True
