"""URL builder ported from ``trac.web.href``.

Tracjo keeps Trac's URL layout (``/wiki/WikiStart``, ``/ticket/42``), which
is a public contract: wiki links, InterTrac links and e-mails all rely on
it. `Href` builds such URLs relative to an arbitrary base, so the same code
can produce site-relative links for pages and absolute links for
notifications and feeds. Fixed routes can equally be reversed by name with
`django.urls.reverse`.
"""

import re

from django.urls import get_script_prefix

from tracjo.utils.text import unicode_quote, unicode_urlencode

__all__ = ["Href", "site_href"]

_slashes_re = re.compile(r"/{2,}")
_printable_safe = "".join(map(chr, range(0x21, 0x7F)))


class Href:
    """A callable that constructs URLs below a given base.

    Positional arguments become path segments and keyword arguments
    become query string parameters:

    >>> href = Href('/trac')
    >>> href('ticket', 540)
    '/trac/ticket/540'
    >>> href('ticket', 540, 'attachment', None)
    '/trac/ticket/540/attachment'
    >>> href.changeset(42, format='diff')
    '/trac/changeset/42?format=diff'
    >>> href()
    '/trac'
    >>> href('timeline', format=None)
    '/trac/timeline'
    >>> href('search', q='foo bar')
    '/trac/search?q=foo+bar'
    >>> href('timeline', show=['ticket', 'wiki', 'changeset'])
    '/trac/timeline?show=ticket&show=wiki&show=changeset'

    A dict or a sequence of pairs passed as the last positional argument
    also contributes query parameters; a sequence keeps its order:

    >>> href('timeline', {'from': '02/24/05', 'daysback': 30})
    '/trac/timeline?daysback=30&from=02%2F24%2F05'
    >>> href('query', (('group', 'component'), ('groupdesc', 1)))
    '/trac/query?group=component&groupdesc=1'
    >>> href('timeline', from_='02/24/05', daysback=30)
    '/trac/timeline?daysback=30&from=02%2F24%2F05'

    >>> Href('https://trac.edgewall.org')('ticket', 540)
    'https://trac.edgewall.org/ticket/540'
    >>> Href('').milestone('<look,here>', param='<here,too>')
    '/milestone/%3Clook%2Chere%3E?param=%3Chere%2Ctoo%3E'
    """

    #: Django templates call callable variables; this object is one, but
    #: must be used as is.
    do_not_call_in_templates = True

    def __init__(self, base, path_safe="/!~*'()", query_safe="!~*'()"):
        self.base = base.rstrip("/")
        self.path_safe = path_safe
        self.query_safe = query_safe
        self._derived = {}

    def __repr__(self):
        return f"<{type(self).__name__} {self.base!r}>"

    def __call__(self, *args, **kw):
        href = self.base
        params = []

        def add_param(name, value):
            if isinstance(value, (list, tuple)):
                params.extend((name, i) for i in value if i is not None)
            elif value is not None:
                params.append((name, value))

        if args:
            lastp = args[-1]
            if isinstance(lastp, dict):
                for k, v in sorted(lastp.items(), key=lambda i: i[0]):
                    add_param(k, v)
                args = args[:-1]
            elif isinstance(lastp, (list, tuple)):
                for k, v in lastp:
                    add_param(k, v)
                args = args[:-1]

        path = "/".join(
            unicode_quote(str(arg).strip("/"), self.path_safe)
            for arg in args
            if arg is not None
        )
        if path:
            href += "/" + _slashes_re.sub("/", path).lstrip("/")
        elif not href:
            href = "/"

        for k, v in sorted(kw.items(), key=lambda i: i[0]):
            add_param(k.removesuffix("_"), v)
        if params:
            href += "?" + unicode_urlencode(params, self.query_safe)

        return href

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name not in self._derived:
            self._derived[name] = lambda *args, **kw: self(name, *args, **kw)
        return self._derived[name]

    def __add__(self, rhs):
        if not rhs:
            return self.base or "/"
        if rhs.startswith("?"):
            return (self.base or "/") + unicode_quote(rhs, _printable_safe)
        if not rhs.startswith("/"):
            rhs = "/" + rhs
        return self.base + unicode_quote(rhs, _printable_safe)


def site_href():
    """Return an `Href` rooted at the mount point of the current request
    (the WSGI script prefix)."""
    return Href(get_script_prefix())
