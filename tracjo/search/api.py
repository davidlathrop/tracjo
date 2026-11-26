"""Search sources (ported from ``trac.search.api``)."""

import re
from abc import abstractmethod
from functools import reduce
from operator import and_, or_

from django.db.models import Q

from tracjo.core.components import Interface

__all__ = [
    "ISearchSource",
    "search_to_q",
    "search_to_regexps",
    "shorten_result",
]


class ISearchSource(Interface):
    """Extension point interface for adding search sources to the search
    system.
    """

    @abstractmethod
    def get_search_filters(self, request):
        """Return a list of filters that this search source supports.

        Each filter must be a `(name, label[, default])` tuple, where `name` is
        the internal name, `label` is a human-readable name for display and
        `default` is an optional boolean for determining whether this filter
        is searchable by default.
        """

    @abstractmethod
    def get_search_results(self, request, terms, filters):
        """Return a list of search results matching each search term in `terms`.

        The `filters` parameters is a list of the enabled filters, each item
        being the name of the tuples returned by `get_search_filters`.

        The events returned by this function must be tuples of the form
        `(href, title, date, author, excerpt).`
        """


def search_to_q(columns, terms):
    """Convert a search query into a Django `Q` object: every term must be
    found, case-insensitively, in at least one of the `columns` (field
    lookups such as ``"text"`` or ``"changes__newvalue"``).

    This takes the place of Trac's ``search_to_sql``, which builds the
    same condition as an SQL ``WHERE`` clause with ``LIKE``.
    """
    assert columns and terms
    return reduce(
        and_,
        (
            reduce(or_, (Q(**{f"{column}__icontains": term}) for column in columns))
            for term in terms
        ),
    )


def search_to_regexps(terms):
    """Convert search query terms into regular expressions."""
    return [re.compile(re.escape(term), re.IGNORECASE) for term in terms]


def shorten_result(text="", keywords=(), maxlen=240, fuzz=60):
    """Return the part of `text` around the first of the `keywords` found,
    for display as an excerpt."""
    if not text:
        text = ""
    text_low = text.lower()
    beg = -1
    for k in keywords:
        i = text_low.find(k.lower())
        if (-1 < i < beg) or beg == -1:
            beg = i
    excerpt_beg = 0
    if beg > fuzz:
        for sep in (".", ":", ";", "="):
            eb = text.find(sep, beg - fuzz, beg - 1)
            if eb > -1:
                eb += 1
                break
        else:
            eb = beg - fuzz
        excerpt_beg = eb
    if excerpt_beg < 0:
        excerpt_beg = 0
    msg = text[excerpt_beg : beg + maxlen]
    if beg > fuzz:
        msg = "... " + msg
    if beg < len(text) - maxlen:
        msg += " ..."
    return msg
