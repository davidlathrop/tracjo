"""Date and time helpers ported from ``trac.util.datefmt``.

The functions keep the names and signatures they have in Trac. What changed
is where the locale data comes from: Trac uses Babel (or the C library) and
pytz, Tracjo uses Django's formats and translations and `zoneinfo`.

**Locales.** The ``locale`` argument of these functions is `None` for the
active Django language, a Django language code such as ``'fr'`` or
``'en-gb'``, or the special value ``'iso8601'``. Locale names spelled the
way Trac stores them (``'pt_BR'``) are accepted; a language Django does not
support counts as `None`.

**Formats.** ``format`` is ``'short'``, ``'medium'``, ``'long'``,
``'full'``, ``'iso8601'`` or an explicit `strftime` format. The named
formats map onto the closest format Django has for the locale:

============  =====================  =================  ===========
format        format_datetime        format_date        format_time
============  =====================  =================  ===========
``'short'``   SHORT_DATETIME_FORMAT  SHORT_DATE_FORMAT  TIME_FORMAT
``'medium'``  DATETIME_FORMAT        DATE_FORMAT        TIME_FORMAT
``'long'``    DATETIME_FORMAT        DATE_FORMAT        TIME_FORMAT
``'full'``    DATETIME_FORMAT        DATE_FORMAT        TIME_FORMAT
============  =====================  =================  ===========

The default formats ``'%x %X'``, ``'%x'`` and ``'%X'`` (and `None`) are the
``'short'`` ones. They are what the format hints describe, what the jQuery
UI pickers are configured with and what `parse_date` reads back. Django's
locales have no seconds in their time formats, so neither do these. Where a
locale defines its date format but not the datetime one, the datetime
format is the date format followed by the time format, rather than the
American default of the settings.

With ``locale='iso8601'`` the named formats are ISO 8601 with increasing
precision, exactly as in Trac. Explicit `strftime` formats are passed to
`datetime.strftime`; as in Trac, names produced by ``%b`` or ``%A`` come
from the C library, whatever the ``locale`` argument says.

**Parsing.** `parse_date` tries, in this order: ISO 8601; the input formats
of the locale (Django's ``DATETIME_INPUT_FORMATS`` and
``DATE_INPUT_FORMATS`` where the locale defines them, then a lenient
reading of the fields in the order of the locale's display formats, which
is Trac's own parser and accepts what `format_datetime` produces);
relative dates such as ``3 days ago`` or ``last week``.

**Time zones.** `utc` is `datetime.UTC`. `get_timezone` returns
`zoneinfo.ZoneInfo` instances for IANA names and `FixedOffset` instances
for Trac's ``GMT +2:00`` names. `localtz` is the time zone of the server,
which under Django is the ``TIME_ZONE`` setting. Naive times that a DST
transition skips or repeats are resolved as pytz does by default: to the
later of the two candidates (standard time). Mind that adding a
`timedelta` to a datetime in a `zoneinfo` time zone moves the hands of the
clock; with pytz, followed by ``normalize()``, it added elapsed time.

Not ported from Trac:

- the ``babel`` and ``pytz`` module attributes and ``get_period_names``,
  which only tell callers which optional library is installed;
- the ``_libc_*`` helpers and ``_BABEL_FORMATS``, the formatting and
  parsing fallbacks used without Babel (Django always has locale data);
- the Windows-specific ``time_now``/``datetime_now`` and the workaround
  for negative timestamps in `to_datetime`, both only needed on Python 2.
"""

import contextlib
import functools
import importlib.util
import pkgutil
import re
import time
import zoneinfo
from bisect import bisect
from datetime import UTC, date, datetime, timedelta, tzinfo
from datetime import time as dt_time

from django.utils import dateformat, formats, translation
from django.utils.dates import (
    MONTHS,
    MONTHS_3,
    MONTHS_ALT,
    MONTHS_AP,
    WEEKDAYS,
    WEEKDAYS_ABBR,
)
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from tracjo.core.exceptions import TracError
from tracjo.utils.text import to_unicode

__all__ = [
    "DSTDIFF",
    "DSTOFFSET",
    "STDOFFSET",
    "FixedOffset",
    "LocalTimezone",
    "all_timezones",
    "datetime_now",
    "format_date",
    "format_date_or_datetime",
    "format_datetime",
    "format_time",
    "from_utimestamp",
    "get_date_format_hint",
    "get_date_format_jquery_ui",
    "get_datetime_format_hint",
    "get_day_names_jquery_ui",
    "get_first_week_day_jquery_ui",
    "get_hour_names_jquery_ui",
    "get_month_names_jquery_ui",
    "get_period_names_jquery_ui",
    "get_time_format_jquery_ui",
    "get_timepicker_separator_jquery_ui",
    "get_timezone",
    "get_timezone_list_jquery_ui",
    "http_date",
    "is_24_hours",
    "localtz",
    "parse_date",
    "pretty_timedelta",
    "time_now",
    "timezone",
    "to_datetime",
    "to_timestamp",
    "to_utimestamp",
    "truncate_datetime",
    "user_time",
    "utc",
    "utcmax",
    "utcmin",
]

# Date/time utilities

time_now = time.time
datetime_now = datetime.now

# -- conversion


def _localize(tz, dt):
    """Attach the time zone `tz` to the naive datetime `dt`.

    This is ``tz.localize(dt)`` of pytz: a time skipped by a DST transition
    gets the offset in force before the transition, a time repeated by one
    is taken to be its second occurrence. Both are the later of the two
    possible readings, and standard time in the ordinary case.
    """
    localize = getattr(tz, "localize", None)
    if localize is not None:
        return localize(dt)
    first = dt.replace(tzinfo=tz, fold=0)
    second = dt.replace(tzinfo=tz, fold=1)
    return first if first.utcoffset() <= second.utcoffset() else second


def _normalize(tz, dt):
    """Return the aware datetime `dt` as a time that exists in `tz`.

    This is ``tz.normalize(dt)`` of pytz: a skipped time moves forward to
    the time the clocks really showed at that instant.
    """
    normalize = getattr(tz, "normalize", None)
    if normalize is not None:
        return normalize(dt)
    return dt.astimezone(utc).astimezone(tz)


def to_datetime(t, tzinfo=None):
    """Convert ``t`` into a `datetime` object in the ``tzinfo`` timezone.

    If no ``tzinfo`` is given, the local timezone `localtz` will be used.

    ``t`` is converted using the following rules:

    * If ``t`` is already a `datetime` object,

     * if it is timezone-"naive", it is localized to ``tzinfo``
     * if it is already timezone-aware, ``t`` is mapped to the given
       timezone (`datetime.datetime.astimezone`)

    * If ``t`` is None, the current time will be used.
    * If ``t`` is a number, it is interpreted as a timestamp.

    Any other input will trigger a `TypeError`.

    All returned datetime instances are timezone aware and normalized.
    """
    tz = tzinfo or localtz
    if t is None:
        dt = datetime_now(tz)
    elif isinstance(t, datetime):
        dt = t.astimezone(tz) if t.tzinfo is not None else _localize(tz, t)
    elif isinstance(t, date):
        dt = _localize(tz, datetime(t.year, t.month, t.day))
    elif isinstance(t, (int, float)):
        if not (_min_ts <= t <= _max_ts):
            # Handle microsecond timestamps for 0.11 compatibility
            t *= 0.000001
        dt = datetime.fromtimestamp(t, tz)
    else:
        raise TypeError(f"expecting datetime, int, float, or None; got {type(t)}")
    return _normalize(tz, dt)


def truncate_datetime(dt):
    """Truncate a datetime object to the start of the day."""
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def to_timestamp(dt):
    """Return the corresponding POSIX timestamp"""
    if dt:
        diff = dt - _epoc
        return diff.days * 86400 + diff.seconds
    return 0


def to_utimestamp(dt):
    """Return a microsecond POSIX timestamp for the given `datetime`."""
    if not dt:
        return 0
    diff = dt - _epoc
    return diff.days * 86400000000 + diff.seconds * 1000000 + diff.microseconds


def from_utimestamp(ts):
    """Return the `datetime` for the given microsecond POSIX timestamp."""
    return _epoc + timedelta(microseconds=ts or 0)


# -- formatting

_units = (
    (3600 * 24 * 365, lambda r: ngettext("%(num)d year", "%(num)d years", r)),
    (3600 * 24 * 30, lambda r: ngettext("%(num)d month", "%(num)d months", r)),
    (3600 * 24 * 7, lambda r: ngettext("%(num)d week", "%(num)d weeks", r)),
    (3600 * 24, lambda r: ngettext("%(num)d day", "%(num)d days", r)),
    (3600, lambda r: ngettext("%(num)d hour", "%(num)d hours", r)),
    (60, lambda r: ngettext("%(num)d minute", "%(num)d minutes", r)),
)


def pretty_timedelta(time1, time2=None, resolution=None):
    """Calculate time delta between two `datetime` objects.
    (the result is somewhat imprecise, only use for prettyprinting).

    If either `time1` or `time2` is None, the current time will be used
    instead.
    """
    time1 = to_datetime(time1)
    time2 = to_datetime(time2)
    if time1 > time2:
        time2, time1 = time1, time2

    diff = time2 - time1
    age_s = int(diff.days * 86400 + diff.seconds)
    if resolution and age_s < resolution:
        return ""
    if age_s <= 60 * 1.9:
        return ngettext("%(num)i second", "%(num)i seconds", age_s) % {"num": age_s}
    for u, format_units in _units:
        r = float(age_s) / float(u)
        if r >= 1.9:
            r = round(r)
            return format_units(r) % {"num": r}
    return ""


#: The Django format behind each of Trac's named formats.
_DJANGO_FORMATS = {
    "datetime": {
        "short": "SHORT_DATETIME_FORMAT",
        "medium": "DATETIME_FORMAT",
        "long": "DATETIME_FORMAT",
        "full": "DATETIME_FORMAT",
    },
    "date": {
        "short": "SHORT_DATE_FORMAT",
        "medium": "DATE_FORMAT",
        "long": "DATE_FORMAT",
        "full": "DATE_FORMAT",
    },
    "time": {
        "short": "TIME_FORMAT",
        "medium": "TIME_FORMAT",
        "long": "TIME_FORMAT",
        "full": "TIME_FORMAT",
    },
}
_STRFTIME_HINTS = {"%x %X": "datetime", "%x": "date", "%X": "time"}

#: The datetime formats and the date format each one starts with.
_COMPOUND_FORMATS = {
    "SHORT_DATETIME_FORMAT": "SHORT_DATE_FORMAT",
    "DATETIME_FORMAT": "DATE_FORMAT",
}

#: Every character that stands for a field in a Django date format.
_DJANGO_FORMAT_CHARS = frozenset("aAbcdDeEfFgGhHiIjlLmMnNoOPrsStTUuwWyYzZ")
#: The ones among them that belong to the time of day.
_DJANGO_TIME_CHARS = frozenset("aAefgGhHiIOPsTuZ")

#: What the usual Django format characters stand for: the fields they hold
#: for `parse_date`, their spelling in a format hint, and their spelling
#: for the jQuery UI date picker and its time picker add-on.
_FORMAT_CHARS = {
    "d": ("d", "dd", "dd"),
    "j": ("d", "d", "d"),
    "m": ("M", "MM", "mm"),
    "n": ("M", "M", "m"),
    "M": ("M", "MMM", "M"),
    "b": ("M", "MMM", "M"),
    "N": ("M", "MMM", "M"),
    "F": ("M", "MMMM", "MM"),
    "E": ("M", "MMMM", "MM"),
    "Y": ("y", "YYYY", "yy"),
    "y": ("y", "YY", "y"),
    "D": ("", "EEE", "D"),
    "l": ("", "EEEE", "DD"),
    "H": ("h", "HH", "HH"),
    "G": ("h", "H", "H"),
    "h": ("h", "hh", "hh"),
    "g": ("h", "h", "h"),
    "i": ("m", "mm", "mm"),
    "s": ("s", "ss", "ss"),
    "a": ("", "a", "tt"),
    "A": ("", "a", "TT"),
    "P": ("hm", "h:mm a", "h:mm tt"),
    "f": ("hm", "h:mm", "h:mm"),
}
_FIELDS, _HINT, _JQUERY_UI = range(3)


def _language(locale):
    """Return the Django language code for `locale`, or `None` when the
    active language applies."""
    if not locale or locale == "iso8601":
        return None
    try:
        return translation.get_supported_language_variant(
            translation.to_language(str(locale))
        )
    except LookupError:
        return None


def _activate(lang):
    """Return a context manager in which `lang` is the active language."""
    return translation.override(lang) if lang else contextlib.nullcontext()


def _own_format(name, lang=None):
    """Return the format `name` as the locale itself defines it, or `None`
    where Django falls back to the settings of the project."""
    for module in formats.get_format_modules(lang):
        value = getattr(module, name, None)
        if value is not None:
            return value
    return None


def _locale_format(name, lang=None):
    """Return the display format `name` of the language.

    A number of Django's locales define their date format but no datetime
    format. Django then uses the one of the settings, which puts the month
    first where the date format of the locale puts the day first. Such a
    datetime format is built from the date and time formats instead.
    """
    date_name = _COMPOUND_FORMATS.get(name)
    if (
        date_name
        and _own_format(name, lang) is None
        and (
            _own_format(date_name, lang) is not None
            or _own_format("TIME_FORMAT", lang) is not None
        )
    ):
        date_format = formats.get_format(date_name, lang)
        time_format = formats.get_format("TIME_FORMAT", lang)
        return f"{date_format} {time_format}"
    return formats.get_format(name, lang)


def _split_format(format):
    """Split a Django date format into ``(is_field, text)`` pairs, the
    text being a format character or a run of literal text."""
    parts = []
    chars = iter(format)
    for char in chars:
        if char in _DJANGO_FORMAT_CHARS:
            parts.append((True, char))
            continue
        if char == "\\":
            char = next(chars, "")
        if parts and not parts[-1][0]:
            parts[-1] = (False, parts[-1][1] + char)
        else:
            parts.append((False, char))
    return parts


def _time_parts(lang):
    """Return the part of the datetime format of the language that holds
    the time, split as `_split_format` does.

    This need not be its ``TIME_FORMAT``: in Korean a time on its own has
    an am/pm marker, the time in a datetime has not.
    """
    parts = _split_format(_locale_format("SHORT_DATETIME_FORMAT", lang))
    fields = [
        idx
        for idx, (is_field, text) in enumerate(parts)
        if is_field and text in _DJANGO_TIME_CHARS
    ]
    return parts[fields[0] : fields[-1] + 1] if fields else []


def _convert_format(parts, target, quote=None):
    """Spell a Django date format, split as `_split_format` does, in the
    notation `target`."""
    result = []
    for is_field, text in parts:
        if is_field:
            result.append(_FORMAT_CHARS[text][target] if text in _FORMAT_CHARS else "")
        else:
            result.append(quote(text) if quote else text)
    return "".join(result)


def _quote_jquery_ui(text):
    """Quote literal text for the jQuery UI pickers where it has to be."""
    if re.search("[A-Za-z@!']", text):
        return "'" + text.replace("'", "''") + "'"
    return text


def _format_datetime_django(t, format, hint, locale):
    lang = _language(locale)
    with _activate(lang):
        return dateformat.format(t, _locale_format(_DJANGO_FORMATS[hint][format], lang))


def _format_datetime_iso8601(t, format, hint):
    if format != "full":
        t = t.replace(microsecond=0)
    text = t.isoformat()  # YYYY-MM-DDThh:mm:ss.SSSSSS±hh:mm
    if format == "short":
        text = text[:16]  # YYYY-MM-DDThh:mm
    elif format == "medium":
        text = text[:19]  # YYYY-MM-DDThh:mm:ss
    elif text.endswith("+00:00"):
        text = text[:-6] + "Z"
    if hint == "date":
        text = text.split("T", 1)[0]
    elif hint == "time":
        text = text.split("T", 1)[1]
    return text


def _format_datetime(t, format, tzinfo, locale, hint):
    t = to_datetime(t, tzinfo or localtz)

    if format == "iso8601":
        return _format_datetime_iso8601(t, "long", hint)
    if format in ("iso8601date", "iso8601time"):
        return _format_datetime_iso8601(t, "long", format[7:])
    if locale == "iso8601":
        if format is None:
            format = "long"
        elif format in _STRFTIME_HINTS:
            hint = _STRFTIME_HINTS[format]
            format = "long"
        if format in ("short", "medium", "long", "full"):
            return _format_datetime_iso8601(t, format, hint)
        return t.strftime(format)

    if format is None:
        format = "short"
    elif format in _STRFTIME_HINTS:
        hint = _STRFTIME_HINTS[format]
        format = "short"
    if format in ("short", "medium", "long", "full"):
        return _format_datetime_django(t, format, hint, locale)
    return t.strftime(format)


def format_datetime(t=None, format="%x %X", tzinfo=None, locale=None):
    """Format the `datetime` object `t` into a `str` string

    If `t` is None, the current time will be used.

    The formatting will be done using the given `format`, which consist
    of conventional `strftime` keys. In addition the format can be 'iso8601'
    to specify the international date format (compliant with RFC 3339),
    or one of 'short', 'medium', 'long' and 'full' for a format of the
    `locale`. The default is the 'short' format.

    `tzinfo` will default to the local timezone if left to `None`.
    """
    return _format_datetime(t, format, tzinfo, locale, "datetime")


def format_date(t=None, format="%x", tzinfo=None, locale=None):
    """Convenience method for formatting the date part of a `datetime` object.
    See `format_datetime` for more details.
    """
    return _format_datetime(t, format, tzinfo, locale, "date")


def format_time(t=None, format="%X", tzinfo=None, locale=None):
    """Convenience method for formatting the time part of a `datetime` object.
    See `format_datetime` for more details.
    """
    return _format_datetime(t, format, tzinfo, locale, "time")


def get_date_format_hint(locale=None):
    """Present the default format used by `format_date` in a human readable
    form.
    This is a format that will be recognized by `parse_date` when reading a
    date.
    """
    if locale == "iso8601":
        return "YYYY-MM-DD"
    format = _locale_format("SHORT_DATE_FORMAT", _language(locale))
    return _convert_format(_split_format(format), _HINT)


def get_datetime_format_hint(locale=None):
    """Present the default format used by `format_datetime` in a human readable
    form.
    This is a format that will be recognized by `parse_date` when reading a
    date.
    """
    if locale == "iso8601":
        return "YYYY-MM-DDThh:mm:ss±hh:mm"
    format = _locale_format("SHORT_DATETIME_FORMAT", _language(locale))
    return _convert_format(_split_format(format), _HINT)


def _names_language(req):
    """Return the language of the month, day and period names of `req`."""
    locale = req.lc_time
    if locale == "iso8601":
        locale = getattr(req, "LANGUAGE_CODE", None)
    return _language(locale)


def get_month_names_jquery_ui(req):
    """Get the month names for the jQuery UI datepicker library"""
    with _activate(_names_language(req)):
        return {
            "wide": [str(MONTHS[num]) for num in range(1, 13)],
            "abbreviated": [str(MONTHS_3[num]).title() for num in range(1, 13)],
        }


def get_day_names_jquery_ui(req):
    """Get the day names for the jQuery UI datepicker library"""
    with _activate(_names_language(req)):
        # Django counts the days from Monday, jQuery UI from Sunday
        days = [(idx + 6) % 7 for idx in range(7)]
        abbreviated = [str(WEEKDAYS_ABBR[day]) for day in days]
        return {
            "wide": [str(WEEKDAYS[day]) for day in days],
            "abbreviated": abbreviated,
            "narrow": [name[:2] for name in abbreviated],
        }


def get_date_format_jquery_ui(locale):
    """Get the date format for the jQuery UI datepicker library."""
    if locale == "iso8601":
        return "yy-mm-dd"
    format = _locale_format("SHORT_DATE_FORMAT", _language(locale))
    return _convert_format(_split_format(format), _JQUERY_UI, _quote_jquery_ui)


def get_time_format_jquery_ui(locale):
    """Get the time format for the jQuery UI timepicker addon."""
    if locale == "iso8601":
        return "HH:mm:ssZ"
    parts = _time_parts(_language(locale))
    return _convert_format(parts, _JQUERY_UI, _quote_jquery_ui)


def get_timezone_list_jquery_ui(t=None):
    """Get timezone list for jQuery timepicker addon"""

    def utcoffset(tz, t):  # in minutes
        offset = t.astimezone(get_timezone(tz)).utcoffset()
        return offset.days * 24 * 60 + offset.seconds // 60

    def label(offset):
        sign = "-" if offset < 0 else "+"
        hours, minutes = divmod(abs(offset), 60)
        return f"{sign}{hours:02d}:{minutes:02d}"

    t = to_datetime(t, utc)
    offsets = {utcoffset(tz, t) for tz in all_timezones}
    return [{"value": offset, "label": label(offset)} for offset in sorted(offsets)]


@functools.cache
def _territory_languages():
    """Return the language codes with a territory, such as ``fr-ca``, that
    Django has formats for."""
    from django.conf import locale

    return frozenset(
        translation.to_language(module.name)
        for module in pkgutil.iter_modules(locale.__path__)
        if "_" in module.name
        and importlib.util.find_spec(f"{locale.__name__}.{module.name}.formats")
    )


def _preferred_languages(req):
    """Return the languages of the ``Accept-Language`` header of `req`, in
    lower case, the preferred ones first."""
    header = getattr(req, "headers", {}).get("Accept-Language", "")
    languages = []
    for idx, language in enumerate(header.split(",")):
        code, _sep, params = language.partition(";")
        name, _sep, value = params.partition("=")
        q = 1.0
        if name.strip() == "q":
            try:
                q = float(value)
            except ValueError:
                q = 0.0
        languages.append((-q, idx, code.strip().lower()))
    return [code for _q, _idx, code in sorted(languages)]


def get_first_week_day_jquery_ui(req):
    """Get first week day for jQuery date picker"""
    locale = req.lc_time
    if locale == "iso8601":
        return 1  # Monday
    lang = _language(locale) or translation.get_language()
    if lang and "-" not in lang:
        # search first language which has the same language and a territory
        # in preferred languages
        for code in _preferred_languages(req):
            if code.startswith(lang + "-") and code in _territory_languages():
                lang = code
                break
    return formats.get_format("FIRST_DAY_OF_WEEK", lang)


def get_timepicker_separator_jquery_ui(req):
    locale = req.lc_time
    if locale == "iso8601":
        return "T"
    # the text between the date and the time of the datetime format
    format = _locale_format("SHORT_DATETIME_FORMAT", _language(locale))
    separator = ""
    previous = None
    for is_field, text in _split_format(format):
        if not is_field:
            separator += text
            continue
        is_time = text in _DJANGO_TIME_CHARS
        if previous is not None and is_time != previous and separator:
            return separator
        previous = is_time
        separator = ""
    return " "


def _period_names(lang):
    """Return the am/pm markers that Django writes in the language."""
    format = "A" if (True, "A") in _time_parts(lang) else "a"
    with _activate(lang):
        return {
            period: dateformat.time_format(dt_time(hour), format)
            for period, hour in (("am", 11), ("pm", 23))
        }


def get_period_names_jquery_ui(req):
    # allow to use always English am/pm markers
    english_names = {"am": "AM", "pm": "PM"}
    locale = req.lc_time
    if locale == "iso8601":
        return {"am": [english_names["am"]], "pm": [english_names["pm"]]}
    names = _period_names(_language(locale))
    return {period: [names[period], english_names[period]] for period in ("am", "pm")}


def get_hour_names_jquery_ui(req):
    """Return how the time format of the user's locale writes noon and
    midnight when the time picker cannot read it: Django's "P" format
    (English) writes them "noon" and "midnight", and leaves out zero
    minutes ("1 p.m."). ``{"noon": ..., "midnight": ...}``, or an empty
    dict for the other formats.

    ``jquery-ui-i18n.js`` spells such times as the time picker does
    ("12:00 p.m.") before the picker reads them.
    """
    locale = req.lc_time
    if locale == "iso8601":
        return {}
    lang = _language(locale)
    if (True, "P") not in _time_parts(lang):
        return {}
    with _activate(lang):
        return {
            name: dateformat.time_format(dt_time(hour), "P")
            for name, hour in (("noon", 12), ("midnight", 0))
        }


def is_24_hours(locale):
    """Returns `True` for 24 hour time formats."""
    if locale == "iso8601":
        return True
    t = datetime(1999, 10, 29, 23, tzinfo=utc)
    tmpl = format_datetime(t, tzinfo=utc, locale=locale)
    return "23" in tmpl


def http_date(t=None):
    """Format `datetime` object `t` as a rfc822 timestamp"""
    t = to_datetime(t, utc)
    weekdays = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    months = (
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
    )
    return (
        f"{weekdays[t.weekday()]}, {t.day:02d} {months[t.month - 1]} {t.year:04d} "
        f"{t.hour:02d}:{t.minute:02d}:{t.second:02d} GMT"
    )


# -- parsing

_ISO_8601_RE = re.compile(
    r"""
    (\d\d\d\d)(?:-?(\d\d)(?:-?(\d\d))?)?    # date
    (?:
        [T ]
        (\d\d)(?::?(\d\d)(?::?(\d\d)        # time
        (?:[,.](\d{1,6}))?)?)?              # microseconds
    )?
    (                                       # timezone
        Z                                   #   Z
      | ([-+])(\d\d):?(\d\d)?               #   ±hh:mm, ±hhmm, ±hh
    )?
    $""",
    re.VERBOSE,
)


def _parse_date_iso8601(text, tzinfo):
    match = _ISO_8601_RE.match(text)
    if match:
        try:
            g = match.groups()
            years = g[0]
            months = g[1] or "01"
            days = g[2] or "01"
            hours, minutes, seconds, useconds = [x or "00" for x in g[3:7]]
            useconds = (useconds + "000000")[:6]
            z = g[7]
            if z:
                tzsign = g[8]
                tzhours = int(g[9] or 0)
                tzminutes = int(g[10] or 0)
                if not (0 <= tzhours < 24 and 0 <= tzminutes < 60):
                    return None
                tz = tzhours * 60 + tzminutes
                if tz == 0:
                    tzinfo = utc
                else:
                    tzinfo = FixedOffset(
                        -tz if tzsign == "-" else tz,
                        f"{tzsign}{tzhours:02d}:{tzminutes:02d}",
                    )
            tm = [
                int(x) for x in (years, months, days, hours, minutes, seconds, useconds)
            ]
            return _normalize(tzinfo, _localize(tzinfo, datetime(*tm)))
        except ValueError, OverflowError:
            pass

    return None


def _strptime_parse_date(text, tzinfo, lang):
    """Parse `text` with the input formats that the locale defines.

    The input formats of the settings, which Django uses for the locales
    that define none, are left out: they put the month first, and would
    silently swap day and month for a locale that displays the day first.
    """
    for name in ("DATETIME_INPUT_FORMATS", "DATE_INPUT_FORMATS"):
        for format in _own_format(name, lang) or ():
            try:
                dt = datetime.strptime(text, format)
            except ValueError, OverflowError:
                continue
            return _normalize(tzinfo, _localize(tzinfo, dt))
    return None


def parse_date(text, tzinfo=None, locale=None, hint="date"):
    tzinfo = tzinfo or localtz
    text = text.strip()

    dt = _parse_date_iso8601(text, tzinfo)
    if dt is None and locale != "iso8601":
        lang = _language(locale)
        dt = _strptime_parse_date(text, tzinfo, lang)
        if dt is None:
            dt = _i18n_parse_date(text, tzinfo, lang)
    if dt is None:
        dt = _parse_relative_time(text, tzinfo)
    if dt is None:
        formatted_hint = {
            "datetime": get_datetime_format_hint,
            "date": get_date_format_hint,
            "relative": get_datetime_format_hint,
            "iso8601": lambda locale: get_datetime_format_hint("iso8601"),
        }.get(hint, lambda locale: hint)(locale)
        if (locale == "iso8601" and hint in ("date", "datetime")) or hint == "iso8601":
            msg = _(
                '"%(date)s" is an invalid date, or the date format '
                'is not known. Try "%(hint)s" instead.'
            ) % {"date": text, "hint": formatted_hint}
        else:
            isohint = (
                get_date_format_hint("iso8601")
                if hint == "date"
                else get_datetime_format_hint("iso8601")
            )
            msg = _(
                '"%(date)s" is an invalid date, or the date format is '
                'not known. Try "%(hint)s" or "%(isohint)s" instead.'
            ) % {"date": text, "hint": formatted_hint, "isohint": isohint}
        raise TracError(msg, _("Invalid Date"))
    # Make sure we can convert it to a timestamp and back -
    # fromtimestamp(..., utc) may raise OverflowError and OSError if out of
    # range by platform C gmtime() and gmtime() failure
    ts = to_timestamp(dt)
    try:
        datetime.fromtimestamp(ts, utc)
    except (ValueError, OverflowError, OSError) as e:
        raise TracError(
            _(
                'The date "%(date)s" is outside valid range. '
                "Try a date closer to present time."
            )
            % {"date": text},
            _("Invalid Date"),
        ) from e
    return dt


def _field_order(format):
    """Return the position of the year, month, day, hour, minute and second
    in a Django date format, as a dict keyed by ``yMdhms`` characters."""
    keys = []
    for is_field, text in _split_format(format):
        if is_field and text in _FORMAT_CHARS:
            keys.extend(key for key in _FORMAT_CHARS[text][_FIELDS] if key not in keys)
    if "m" in keys and "s" not in keys:
        # Django's time formats have no seconds, but allow entering them
        keys.insert(keys.index("m") + 1, "s")
    return {key: idx for idx, key in enumerate(keys)}


def _distinct_names(pairs):
    """Return the ``(name, value)`` pairs as a dict keyed by the names in
    lower case and without the dot of an abbreviation, leaving out the
    names that have digits or that stand for more than one value."""
    found = {}
    for name, value in pairs:
        name = str(name).strip().rstrip(".").lower()
        if name and not any(char.isdigit() for char in name):
            found.setdefault(name, set()).add(value)
    return {name: values.pop() for name, values in found.items() if len(values) == 1}


def _i18n_parse_date_pattern(lang, display_formats):
    orders = []
    for format in display_formats:
        order = _field_order(format)
        if order not in orders:
            orders.append(order)

    # always allow using English names regardless of locale
    month_names = dict(
        zip(
            (
                "jan",
                "feb",
                "mar",
                "apr",
                "may",
                "jun",
                "jul",
                "aug",
                "sep",
                "oct",
                "nov",
                "dec",
            ),
            range(1, 13),
            strict=True,
        )
    )
    period_names = {"am": "am", "pm": "pm", "a.m": "am", "p.m": "pm"}
    # the names that Django's "P" format gives to 12:00 and 0:00
    hour_names = {"noon": 12, "midnight": 0}

    with _activate(lang):
        month_names.update(
            _distinct_names(
                (names[num], num)
                for num in range(1, 13)
                for names in (MONTHS, MONTHS_3, MONTHS_AP, MONTHS_ALT)
            )
        )
        period_names.update(
            _distinct_names(
                (_(name), period)
                for period, names in (("am", ("a.m.", "AM")), ("pm", ("p.m.", "PM")))
                for name in names
            )
        )
        hour_names.update(
            _distinct_names((_(name), hour) for name, hour in hour_names.items())
        )
        # the names of the days say nothing, but must not be read as
        # something else ("mar" in the Italian "martedì" is not March)
        day_names = _distinct_names((name, None) for name in WEEKDAYS.values())

    # the longest names first: the first alternative that matches wins
    names = {*month_names, *period_names, *hour_names}
    day_names = set(day_names) - names
    regexp = ["[0-9]+"]
    regexp.extend(
        re.escape(name) for name in sorted(names | day_names, key=len, reverse=True)
    )

    return {
        "orders": orders,
        "regexp": re.compile(r"({})\.?".format("|".join(regexp)), re.IGNORECASE),
        "month_names": month_names,
        "period_names": period_names,
        "hour_names": hour_names,
        "day_names": day_names,
    }


_I18N_PARSE_DATE_PATTERNS = {}


def _i18n_parse_date(text, tzinfo, lang):
    """Parse `text` leniently: read the numbers, month names and am/pm
    markers it contains in the order of the display formats of `lang`."""
    display_formats = tuple(
        _locale_format(name, lang)
        for name in (
            "SHORT_DATETIME_FORMAT",
            "DATETIME_FORMAT",
            "SHORT_DATE_FORMAT",
            "DATE_FORMAT",
        )
    )
    key = (lang or translation.get_language(), display_formats)
    pattern = _I18N_PARSE_DATE_PATTERNS.get(key)
    if pattern is None:
        pattern = _i18n_parse_date_pattern(lang, display_formats)
        _I18N_PARSE_DATE_PATTERNS[key] = pattern

    text = text.lower()
    for order in pattern["orders"]:
        try:
            return _i18n_parse_date_0(text, order, pattern, tzinfo)
        except ValueError, OverflowError:
            continue

    return None


def _i18n_parse_date_0(text, order, pattern, tzinfo):
    matches = [
        match
        for match in pattern["regexp"].findall(text)
        if match not in pattern["day_names"]
    ]
    if not matches:
        return None

    # remove am/pm markers on ahead
    period = None
    for idx, match in enumerate(matches):
        period = pattern["period_names"].get(match)
        if period is not None:
            del matches[idx]
            break

    # same for "noon" and "midnight"
    named_hour = None
    for idx, match in enumerate(matches):
        named_hour = pattern["hour_names"].get(match)
        if named_hour is not None:
            del matches[idx]
            break

    # for date+time, use 0 seconds if seconds are missing
    if "s" in order and len(matches) == 5:
        matches.insert(order["s"], 0)

    values = {}
    for key, idx in order.items():
        if idx < len(matches):
            value = matches[idx]
            if key == "y" and len(value) == 2 and value.isdigit():
                value = "20" + value
            values[key] = value

    if "y" not in values or "M" not in values or "d" not in values:
        raise ValueError

    for key in ("y", "M", "d"):
        value = values[key]
        value = pattern["month_names"].get(value)
        if value is not None:
            if key == "M":
                values[key] = value
            else:
                values[key], values["M"] = values["M"], value
            break

    values = {key: int(value) for key, value in values.items()}
    values.setdefault("h", named_hour or 0)
    values.setdefault("m", 0)
    values.setdefault("s", 0)

    if period and values["h"] <= 12:
        if period == "am":
            values["h"] %= 12
        elif period == "pm":
            values["h"] = values["h"] % 12 + 12

    t = _localize(tzinfo, datetime(*(values[k] for k in "yMdhms")))
    return _normalize(tzinfo, t)


_REL_FUTURE_RE = re.compile(
    r"(?:in|\+)\s*(\d+\.?\d*)\s*"
    r"(second|minute|hour|day|week|month|year|[hdwmy])s?$"
)
_REL_PAST_RE = re.compile(
    r"(?:-\s*)?(\d+\.?\d*)\s*"
    r"(second|minute|hour|day|week|month|year|[hdwmy])s?\s*(?:ago)?$"
)
_time_intervals = dict(
    second=lambda v: timedelta(seconds=v),
    minute=lambda v: timedelta(minutes=v),
    hour=lambda v: timedelta(hours=v),
    day=lambda v: timedelta(days=v),
    week=lambda v: timedelta(weeks=v),
    month=lambda v: timedelta(days=30 * v),
    year=lambda v: timedelta(days=365 * v),
    h=lambda v: timedelta(hours=v),
    d=lambda v: timedelta(days=v),
    w=lambda v: timedelta(weeks=v),
    m=lambda v: timedelta(days=30 * v),
    y=lambda v: timedelta(days=365 * v),
)
_TIME_START_RE = re.compile(
    r"(this|last|next)\s*"
    r"(second|minute|hour|day|week|month|year)$"
)
_time_starts = dict(
    second=lambda now: datetime(
        now.year, now.month, now.day, now.hour, now.minute, now.second
    ),
    minute=lambda now: datetime(now.year, now.month, now.day, now.hour, now.minute),
    hour=lambda now: datetime(now.year, now.month, now.day, now.hour),
    day=lambda now: datetime(now.year, now.month, now.day),
    week=lambda now: (
        datetime(now.year, now.month, now.day) - timedelta(days=now.weekday())
    ),
    month=lambda now: datetime(now.year, now.month, 1),
    year=lambda now: datetime(now.year, 1, 1),
)


def _parse_relative_time(text, tzinfo, now=None):
    if now is None:  # now argument for unit tests
        now = datetime_now(tzinfo)
    if text == "now":
        return now

    dt = None
    if text == "today":
        dt = _time_starts["day"](now)
    elif text == "yesterday":
        dt = _time_starts["day"](now) - timedelta(days=1)
    elif text == "tomorrow":
        dt = _time_starts["day"](now) + timedelta(days=1)
    # An interval is an amount of elapsed time. With pytz, `now + interval`
    # followed by `normalize()` gives that; with `zoneinfo` the sum moves
    # the hands of the clock instead, so it is computed in UTC.
    elapsed = now.astimezone(utc) if now.tzinfo is not None else now
    if dt is None:
        match = _REL_FUTURE_RE.match(text)
        if match:
            (value, interval) = match.groups()
            dt = elapsed + _time_intervals[interval](float(value))
    if dt is None:
        match = _REL_PAST_RE.match(text)
        if match:
            (value, interval) = match.groups()
            dt = elapsed - _time_intervals[interval](float(value))
    if dt is None:
        match = _TIME_START_RE.match(text)
        if match:
            (which, start) = match.groups()
            dt = _time_starts[start](now)
            if which == "last":
                if start == "month":
                    if dt.month > 1:
                        dt = dt.replace(month=dt.month - 1)
                    else:
                        dt = dt.replace(year=dt.year - 1, month=12)
                elif start == "year":
                    dt = dt.replace(year=dt.year - 1)
                else:
                    dt -= _time_intervals[start](1)
            elif which == "next":
                if start == "month":
                    if dt.month < 12:
                        dt = dt.replace(month=dt.month + 1)
                    else:
                        dt = dt.replace(year=dt.year + 1, month=1)
                elif start == "year":
                    dt = dt.replace(year=dt.year + 1)
                else:
                    dt += _time_intervals[start](1)

    if dt is None:
        return None
    if dt.tzinfo is None:
        return _normalize(tzinfo, _localize(tzinfo, dt))
    return _normalize(tzinfo, dt.astimezone(tzinfo))


# -- formatting/parsing helper functions


def user_time(req, func, *args, **kwargs):
    """A helper function which passes to `tzinfo` and `locale` keyword
    arguments of `func` using `req` parameter. It is expected to be used with
    `format_*` and `parse_date` methods in `tracjo.utils.datefmt` package.

    :param req: a instance of `HttpRequest`, on which the middleware has
                set the time zone `tz` and the locale `lc_time` of the user
    :param func: a function which must accept `tzinfo` and `locale` keyword
                 arguments
    :param args: arguments which pass to `func` function
    :param kwargs: keyword arguments which pass to `func` function
    """
    if "tzinfo" not in kwargs:
        kwargs["tzinfo"] = getattr(req, "tz", None)
    if "locale" not in kwargs:
        kwargs["locale"] = getattr(req, "lc_time", None)
    return func(*args, **kwargs)


def format_date_or_datetime(format, *args, **kwargs):
    if format == "date":
        return format_date(*args, **kwargs)
    else:
        return format_datetime(*args, **kwargs)


# -- timezone utilities


class FixedOffset(tzinfo):
    """Fixed offset in minutes east from UTC."""

    def __init__(self, offset, name):
        self._offset = timedelta(minutes=offset)
        self.zone = name

    def __str__(self):
        return self.zone

    def __repr__(self):
        return f'<FixedOffset "{self.zone}" {self._offset}>'

    def __reduce__(self):
        # `tzinfo` recreates instances without arguments: say which to use,
        # for datetimes in this time zone to be copied and pickled
        return self.__class__, (self._offset // timedelta(minutes=1), self.zone)

    def utcoffset(self, dt):
        return self._offset

    def tzname(self, dt):
        return self.zone

    def dst(self, dt):
        return _zero

    def localize(self, dt, is_dst=False):
        if dt.tzinfo is not None:
            raise ValueError("Not naive datetime (tzinfo is already set)")
        return dt.replace(tzinfo=self)

    def normalize(self, dt, is_dst=False):
        if dt.tzinfo is None:
            raise ValueError("Naive time (no tzinfo set)")
        return dt


class LocalTimezone(tzinfo):
    """A 'local' time zone implementation"""

    _std_offset = None
    _dst_offset = None
    _dst_diff = None
    _std_tz = None
    _dst_tz = None
    _tzset = None

    @classmethod
    def _initialize(cls):
        cls._tzset = (time.timezone, time.altzone, time.daylight, time.tzname)
        cls._std_offset = timedelta(seconds=-time.timezone)
        cls._std_tz = cls(cls._std_offset)
        if time.daylight:
            cls._dst_offset = timedelta(seconds=-time.altzone)
            cls._dst_tz = cls(cls._dst_offset)
        else:
            cls._dst_offset = cls._std_offset
            cls._dst_tz = cls._std_tz
        cls._dst_diff = cls._dst_offset - cls._std_offset

    @staticmethod
    def _refresh():
        """Follow `time.tzset()`. Django calls it with the ``TIME_ZONE``
        setting when the settings are loaded, which may be after this
        module is imported, and again when a test overrides the setting."""
        tzset = (time.timezone, time.altzone, time.daylight, time.tzname)
        if tzset != LocalTimezone._tzset:
            LocalTimezone._initialize()

    def __init__(self, offset=None):
        self._offset = offset

    def __str__(self):
        return self._tzname_offset(self.utcoffset(datetime_now()))

    def __repr__(self):
        if self._offset is None:
            self._refresh()
            return (
                f'<LocalTimezone "{time.tzname[False]}" {self._std_offset} '
                f'"{time.tzname[True]}" {self._dst_offset}>'
            )
        return f'<LocalTimezone "{self._tzname()}" {self._offset}>'

    def __reduce__(self):
        # `localtz` and the instances for standard and daylight saving time
        # are compared by identity: unpickle and copy to those very objects
        return _get_localtz, (self._offset,)

    def _tzname(self):
        if self is self._std_tz:
            return time.tzname[False]
        elif self is self._dst_tz:
            return time.tzname[True]
        elif self._offset is not None:
            return self._tzname_offset(self._offset)
        else:
            return "{}, {}".format(*time.tzname)

    def _tzname_offset(self, offset):
        secs = offset.days * 3600 * 24 + offset.seconds
        hours, rem = divmod(abs(secs), 3600)
        return f"UTC{'+-'[secs < 0]}{hours:02d}:{rem // 60:02d}"

    def _tzinfo(self, dt, is_dst=False):
        tzinfo = dt.tzinfo
        if isinstance(tzinfo, LocalTimezone) and tzinfo._offset is not None:
            return tzinfo
        self._refresh()

        base_tt = (
            dt.year,
            dt.month,
            dt.day,
            dt.hour,
            dt.minute,
            dt.second,
            dt.weekday(),
            0,
        )
        local_tt = [None, None]
        for idx in (0, 1):
            with contextlib.suppress(ValueError, OverflowError):
                local_tt[idx] = time.localtime(time.mktime((*base_tt, idx)))
        if local_tt[0] is local_tt[1] is None:
            return self._std_tz

        std_correct = local_tt[0] and local_tt[0].tm_isdst == 0
        dst_correct = local_tt[1] and local_tt[1].tm_isdst == 1
        if is_dst is None and std_correct is dst_correct:
            if std_correct:
                raise ValueError(f'Ambiguous time "{dt}"')
            if not std_correct:
                raise ValueError(f'Non existent time "{dt}"')
        tt = None
        if std_correct and dst_correct:
            tt = local_tt[bool(is_dst)]
        elif std_correct:
            tt = local_tt[0]
        elif dst_correct:
            tt = local_tt[1]
        if tt:
            utc_ts = to_timestamp(datetime(*tt[:6], tzinfo=utc))
            tz_offset = timedelta(seconds=utc_ts - time.mktime(tt))
        else:
            dt = dt.replace(tzinfo=utc)
            utc_ts = to_timestamp(dt)
            dt -= timedelta(seconds=21600)
            tt = (
                dt.year,
                dt.month,
                dt.day,
                dt.hour,
                dt.minute,
                dt.second,
                dt.weekday(),
                0,
                -1,
            )
            try:
                tz_offset = timedelta(seconds=utc_ts - time.mktime(tt) - 21600)
            except ValueError, OverflowError:
                return self._std_tz

        # if UTC offset doesn't match timezone offset, create a
        # LocalTimezone instance with the UTC offset (#11563)
        if tz_offset == self._std_offset:
            tz = self._std_tz
        elif tz_offset == self._dst_offset:
            tz = self._dst_tz
        else:
            tz = LocalTimezone(tz_offset)
        return tz

    def _is_dst(self, dt, is_dst=False):
        tz = self._tzinfo(dt, is_dst)
        return tz is self._dst_tz

    def utcoffset(self, dt):
        offset = self._tzinfo(dt)._offset
        if offset.seconds % 60 != 0:
            # Avoid "ValueError: tzinfo.utcoffset() must return a whole
            # number of minutes" (#12617)
            seconds = offset.days * 86400 + offset.seconds
            offset = timedelta(seconds=int((seconds + 30) // 60) * 60)
        return offset

    def dst(self, dt):
        if self._is_dst(dt):
            return self._dst_diff
        else:
            return _zero

    def tzname(self, dt):
        return self._tzinfo(dt)._tzname()

    def localize(self, dt, is_dst=False):
        if dt.tzinfo is not None:
            raise ValueError("Not naive datetime (tzinfo is already set)")
        return dt.replace(tzinfo=self._tzinfo(dt, is_dst))

    def normalize(self, dt, is_dst=False):
        if dt.tzinfo is None:
            raise ValueError("Naive time (no tzinfo set)")
        if dt.tzinfo is localtz:  # if not localized, returns without changes
            return dt
        return self.fromutc(dt.replace(tzinfo=self) - dt.utcoffset())

    def fromutc(self, dt):
        if dt.tzinfo is None or dt.tzinfo is not self:
            raise ValueError("fromutc: dt.tzinfo is not self")
        self._refresh()
        dt = dt.replace(tzinfo=utc)
        try:
            tt = time.localtime(to_timestamp(dt))
        except ValueError, OverflowError:
            return dt.replace(tzinfo=self._std_tz) + self._std_offset
        # if UTC offset from localtime() doesn't match timezone offset,
        # create a LocalTimezone instance with the UTC offset (#11563)
        new_dt = datetime(*tt[:6], dt.microsecond, utc)
        tz_offset = new_dt - dt
        if tz_offset == self._std_offset:
            tz = self._std_tz
        elif tz_offset == self._dst_offset:
            tz = self._dst_tz
        else:
            tz = LocalTimezone(tz_offset)
        return new_dt.replace(tzinfo=tz)


def _get_localtz(offset):
    """Return the `LocalTimezone` instance for `offset` (used by pickle)."""
    if offset is None:
        return localtz
    LocalTimezone._refresh()
    if offset == LocalTimezone._std_offset:
        return LocalTimezone._std_tz
    if offset == LocalTimezone._dst_offset:
        return LocalTimezone._dst_tz
    return LocalTimezone(offset)


utc = UTC
utcmin = datetime.min.replace(tzinfo=utc)
utcmax = datetime.max.replace(tzinfo=utc)
_epoc = datetime(1970, 1, 1, tzinfo=utc)
_zero = timedelta(0)
_min_ts = -(1 << 31)
_max_ts = (1 << 31) - 1

LocalTimezone._initialize()
localtz = LocalTimezone()

# The offsets of `localtz` when this module was imported. Unlike `localtz`
# itself, these names do not follow a later `time.tzset()`.
STDOFFSET = LocalTimezone._std_offset
DSTOFFSET = LocalTimezone._dst_offset
DSTDIFF = LocalTimezone._dst_diff


# The fixed offset time zones that Trac offers next to the IANA ones, under
# names of its own: "GMT -12:00" ... "GMT -1:00", "GMT", "GMT +1:00" ...
# "GMT +14:00".
_timezones = [
    FixedOffset(hours * 60, f"GMT {hours:+d}:00" if hours else "GMT")
    for hours in range(-12, 15)
]
_tzmap = {"UTC": utc, **{z.zone: z for z in _timezones}}
_tzoffsetmap = {tz.utcoffset(None): tz for tz in _timezones}


def timezone(tzname):
    """Fetch timezone instance by name or raise `KeyError`"""
    tz = get_timezone(tzname)
    if not tz:
        raise KeyError(tzname)
    return tz


def get_timezone(tzname):
    """Fetch timezone instance by name or return `None`"""
    tzname = to_unicode(tzname)
    tz = _tzmap.get(tzname)
    if tz is None:
        try:
            tz = zoneinfo.ZoneInfo(tzname)
        except KeyError, ValueError, OSError:
            return None
        if tzname.startswith("Etc/"):
            tz = _tzoffsetmap.get(tz.utcoffset(None))
        if tz is not None:
            # `zoneinfo` only keeps a few zones loaded: keep them all
            _tzmap[tzname] = tz
    return tz


def _all_timezones():
    """Return the names of the known time zones: the IANA names in
    alphabetical order, with Trac's GMT names where "GMT" sorts."""
    zones = sorted(
        tzname
        for tzname in zoneinfo.available_timezones()
        if not tzname.startswith(("Etc/", "GMT")) and tzname != "Factory"
    )
    # insert just the GMT timezones into the IANA zones at the right location
    gmt_index = bisect(zones, "GMT")
    zones[gmt_index:gmt_index] = [z.zone for z in _timezones]
    if "UTC" not in zones:  # no time zone database
        zones.insert(0, "UTC")
    return zones


all_timezones = _all_timezones()
