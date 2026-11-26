"""Various utility functions and classes that support common presentation
tasks such as grouping or pagination (ported from
``trac.util.presentation``).

The functions that Trac registers as Jinja2 filters are plain functions
here, ready to be wrapped by template tags and filters: `flatten`,
`groupattr`, `htmlattr`, `max_filter`, `min_filter` and `trim_filter`.
"""

import datetime
import re
from json import JSONEncoder
from math import ceil

from django.utils.functional import Promise
from django.utils.safestring import SafeData, SafeString
from django.utils.translation import gettext as _

from tracjo.core.exceptions import TracError

from .html import Fragment, classes, html_attribute, styles, tag
from .text import javascript_quote

__all__ = [
    "Paginator",
    "TracJSONEncoder",
    "captioned_button",
    "classes",
    "first_last",
    "flatten",
    "flatten_filter",
    "group",
    "groupattr",
    "htmlattr",
    "istext",
    "max_filter",
    "min_filter",
    "paginate",
    "prepared_paginate",
    "separated",
    "styles",
    "tag",
    "to_json",
    "trim_filter",
]


# -- Helpers that Trac offers to templates as filters

_invalid_attr_name_re = re.compile(r"[\s/>=]")


def htmlattr(d, autospace=True):
    """Create an SGML/XML attribute string based on the items in a dict.

    If the dict itself is `None`, it returns the empty string. ``d`` can
    also be an iterable or a mapping, in which case it will be converted
    to a ``dict``.

    Attributes set to `None` or `False` are left out. All other values
    are automatically escaped.

    For HTML attributes like `'checked'` and `'selected'`, a truth
    value will be converted to the key value itself. For others it
    will be `'true'` or `'on'`. For `'class'`, the `classes`
    processing will be applied.

    Example:

    >>> htmlattr({'class': {'my': 1, 'list': True, 'empty': False},
    ...           'missing': None, 'checked': 1, 'selected': False,
    ...           'autocomplete': True, 'id': 'list-%d' % 42,
    ...           'style': {'border-radius': '3px',
    ...                     'background': '#f7f7f7'}})
    ... # doctest: +NORMALIZE_WHITESPACE
    ' autocomplete="on" checked="checked" class="list my" id="list-42"
    style="background: #f7f7f7; border-radius: 3px"'

    As you can see it automatically prepends a space in front of the item
    if the filter returned something unless the second parameter is false.

    The result is markup. As the names of the attributes are written as
    they are, a name that would end the attribute is refused:

    >>> htmlattr({'title onclick': 'x'})
    Traceback (most recent call last):
      ...
    ValueError: Invalid character in attribute name: 'title onclick'
    """
    if not d:
        return SafeString()
    d = d if isinstance(d, dict) else dict(d)
    attrs = []
    for key in sorted(d):
        val = html_attribute(key, d[key])
        if val is not None:
            if _invalid_attr_name_re.search(key):
                raise ValueError(f"Invalid character in attribute name: {key!r}")
            attrs.append(f'{key}="{val}"')
    rv = " ".join(attrs)
    if autospace and rv:
        rv = " " + rv
    return SafeString(rv)


def max_filter(seq, default=None):
    """Returns the max value from the sequence."""
    if len(seq):
        return max(seq)
    return default


def min_filter(seq, default=None):
    """Returns the min value from the sequence."""
    if len(seq):
        return min(seq)
    return default


def trim_filter(value, what=None):
    """Strip leading and trailing whitespace or other specified character."""
    return str(value).strip(what)


def flatten(value):
    """Combine incoming sequences in one."""
    seq = []
    for s in value:
        seq.extend(s)
    return seq


flatten_filter = flatten


def captioned_button(req, symbol, text):
    """Return symbol and text or only symbol, according to user preferences."""
    return symbol if req.prefs.get("ui.use_symbols") else f"{symbol} {text}"


def first_last(idx, seq):
    """Generate ``first`` or ``last`` or both, according to the
    position `idx` in sequence `seq`.

    >>> first_last(0, 'abc'), first_last(1, 'abc'), first_last(2, 'abc')
    ('first', '', 'last')
    >>> first_last(0, 'a')
    'first last'
    """
    return classes(first=idx == 0, last=idx == len(seq) - 1)


def group(iterable, num, predicate=None):
    """Combines the elements produced by the given iterable so that every `n`
    items are returned as a tuple.

    >>> items = [1, 2, 3, 4]
    >>> for item in group(items, 2):
    ...     print(item)
    (1, 2)
    (3, 4)

    The last tuple is padded with `None` values if its' length is smaller than
    `num`.

    >>> items = [1, 2, 3, 4, 5]
    >>> for item in group(items, 2):
    ...     print(item)
    (1, 2)
    (3, 4)
    (5, None)

    The optional `predicate` parameter can be used to flag elements that should
    not be packed together with other items. Only those elements where the
    predicate function returns True are grouped with other elements, otherwise
    they are returned as a tuple of length 1:

    >>> items = [1, 2, 3, 4]
    >>> for item in group(items, 2, lambda x: x != 3):
    ...     print(item)
    (1, 2)
    (3,)
    (4, None)
    """
    buf = []
    for item in iterable:
        flush = predicate and not predicate(item)
        if buf and flush:
            buf += [None] * (num - len(buf))
            yield tuple(buf)
            del buf[:]
        buf.append(item)
        if flush or len(buf) == num:
            yield tuple(buf)
            del buf[:]
    if buf:
        buf += [None] * (num - len(buf))
        yield tuple(buf)


def _lookup(item, attr):
    """Return the item or attribute `attr` of `item`, as a template does.
    A dotted name is looked up one part at a time."""
    for part in attr.split("."):
        try:
            item = item[part]
        except TypeError, LookupError:
            item = getattr(item, part)
    return item


def groupattr(iterable, num, attr, test=bool):
    """Similar to `group`, but the predicate is the `test` function applied
    to the item or attribute `attr` of each element.

    >>> fields = [{'name': 'summary', 'type': 'text'},
    ...           {'name': 'description', 'type': 'textarea'},
    ...           {'name': 'owner', 'type': 'text'}]
    >>> for row in groupattr(fields, 2, 'type', lambda t: t != 'textarea'):
    ...     print([f and f['name'] for f in row])
    ['summary', None]
    ['description']
    ['owner', None]
    """
    return group(iterable, num, lambda item: test(_lookup(item, attr)))


def istext(text):
    """`True` for text (`str`), but `False` for `Markup`."""
    return isinstance(text, str) and not isinstance(text, SafeData)


def prepared_paginate(items, num_items, max_per_page):
    if max_per_page == 0:
        num_pages = 1
    else:
        num_pages = ceil(float(num_items) / max_per_page)
    return items, num_items, num_pages


def paginate(items, page=0, max_per_page=10):
    """Simple generic pagination.

    Given an iterable, this function returns:
     * the slice of objects on the requested page,
     * the total number of items, and
     * the total number of pages.

    The `items` parameter can be a list, tuple, or iterator:

    >>> items = list(range(12))
    >>> items
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
    >>> paginate(items)
    ([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], 12, 2)
    >>> paginate(items, page=1)
    ([10, 11], 12, 2)
    >>> paginate(iter(items))
    ([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], 12, 2)
    >>> paginate(iter(items), page=1)
    ([10, 11], 12, 2)

    This function also works with generators:

    >>> def generate():
    ...     for idx in range(12):
    ...         yield idx
    >>> paginate(generate())
    ([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], 12, 2)
    >>> paginate(generate(), page=1)
    ([10, 11], 12, 2)

    The `max_per_page` parameter can be used to set the number of items that
    should be displayed per page:

    >>> items = list(range(12))
    >>> paginate(items, page=0, max_per_page=6)
    ([0, 1, 2, 3, 4, 5], 12, 2)
    >>> paginate(items, page=1, max_per_page=6)
    ([6, 7, 8, 9, 10, 11], 12, 2)

    :raises TracError: if `page` is out of the range of the paginated
                       results.
    """
    if not page:
        page = 0
    start = page * max_per_page
    stop = start + max_per_page

    count = None
    if hasattr(items, "__len__"):
        count = len(items)
        if count and start >= count:
            raise TracError(_("Page %(page)s is out of range.") % {"page": page})

    try:  # Try slicing first for better performance
        retval = items[start:stop]
    except TypeError:  # Slicing not supported, so iterate through the whole list
        retval = []
        idx = -1  # Needed if items = []
        for idx, item in enumerate(items):
            if start <= idx < stop:
                retval.append(item)
            # If we already obtained the total number of items via `len()`,
            # we can break out of the loop as soon as we've got the last item
            # for the requested page
            if count is not None and idx >= stop:
                break
        if count is None:
            count = idx + 1

    return retval, count, ceil(float(count) / max_per_page)


class Paginator:
    """Pagination controller"""

    def __init__(self, items, page=0, max_per_page=10, num_items=None):
        if not page:
            page = 0

        if num_items is None:
            items, num_items, num_pages = paginate(items, page, max_per_page)
        else:
            items, num_items, num_pages = prepared_paginate(
                items, num_items, max_per_page
            )
        offset = page * max_per_page
        self.page = page
        self.max_per_page = max_per_page
        self.items = items
        self.num_items = num_items
        self.num_pages = num_pages
        self.span = offset, offset + len(items)
        self.show_index = True

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def __bool__(self):
        return len(self.items) > 0

    def __setitem__(self, idx, value):
        self.items[idx] = value

    @property
    def has_more_pages(self):
        return self.num_pages > 1

    @property
    def has_next_page(self):
        return self.page + 1 < self.num_pages

    @property
    def has_previous_page(self):
        return self.page > 0

    def get_shown_pages(self, page_index_count=11):
        if not self.has_more_pages:
            return list(range(1, 2))

        min_page = 1
        max_page = ceil(float(self.num_items) / self.max_per_page)
        current_page = self.page + 1
        start_page = current_page - page_index_count // 2
        end_page = current_page + page_index_count // 2 + (page_index_count % 2 - 1)

        if start_page < min_page:
            start_page = min_page
        if end_page > max_page:
            end_page = max_page

        return list(range(start_page, end_page + 1))

    def displayed_items(self):
        start, stop = self.span
        total = self.num_items
        if start + 1 == stop:
            return _("%(last)d of %(total)d") % {"last": stop, "total": total}
        else:
            return _("%(start)d - %(stop)d of %(total)d") % {
                "start": start + 1,
                "stop": stop,
                "total": total,
            }


def separated(items, sep=",", last=None):
    """Yield `(item, sep)` tuples, one for each element in `items`.

    The separator after the last item is specified by the `last` parameter,
    which defaults to `None`. (Since 1.1.3)

    >>> list(separated([1, 2]))
    [(1, ','), (2, None)]

    >>> list(separated([1]))
    [(1, None)]

    >>> list(separated('abc', ':'))
    [('a', ':'), ('b', ':'), ('c', None)]

    >>> list(separated((1, 2, 3), sep=';', last='.'))
    [(1, ';'), (2, ';'), (3, '.')]
    """
    items = iter(items)
    try:
        nextval = next(items)
    except StopIteration:
        return
    for i in items:
        yield nextval, sep
        nextval = i
    yield nextval, last


_js_quote = {c: f"\\u{ord(c):04x}" for c in "&<>"}
_js_quote_re = re.compile("[" + "".join(_js_quote) + "]")


class TracJSONEncoder(JSONEncoder):
    """Encodes, in addition to the standard types, a `datetime` as a
    microsecond timestamp (a naive one being taken as UTC), a lazy
    translation as a string and a `Fragment` as a quoted Javascript
    string."""

    def default(self, o):
        if isinstance(o, datetime.datetime):
            from .datefmt import to_utimestamp

            return to_utimestamp(o if o.tzinfo else o.replace(tzinfo=datetime.UTC))
        elif isinstance(o, Fragment):
            return f'"{javascript_quote(str(o))}"'
        elif isinstance(o, Promise):
            return str(o)
        return super().default(o)


def to_json(value):
    """Encode `value` to JSON.

    The result can be embedded as is in a ``<script>`` element, as the
    characters ``&``, ``<`` and ``>`` are written as ``\\uXXXX`` escapes,
    as are all non-ASCII characters.

    >>> to_json({'b': '</script>', 'a': [1, None, True]})
    '{"a":[1,null,true],"b":"\\\\u003c/script\\\\u003e"}'
    """

    def replace(match):
        return _js_quote[match.group(0)]

    text = TracJSONEncoder(sort_keys=True, separators=(",", ":")).encode(value)
    return _js_quote_re.sub(replace, text)
