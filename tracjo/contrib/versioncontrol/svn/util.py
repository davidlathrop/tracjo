"""The parts of the Subversion backend that need no binding (ported from
``tracopt.versioncontrol.svn.svn_fs``).

`svn_fs` re-exports these helpers under Trac's names, and its
`~svn_fs.FileContentStream` derives from `FileContentStreamBase`, which
reads the content of a file and substitutes the keywords and the line
endings. `svn_prop` imports `_path_within_scope` from here, so that the
property renderers work without the bindings.
"""

import functools
import os
import re
from urllib.parse import quote

from tracjo.utils.datefmt import to_datetime, utc
from tracjo.utils.text import to_unicode

__all__ = ["FileContentStreamBase"]


def _from_svn(path):
    """Expect an UTF-8 encoded string and transform it to a `str` object

    But Subversion repositories built from conversion utilities can have
    non-UTF-8 byte strings, so we have to convert using `to_unicode`.
    """
    if isinstance(path, bytes):
        path = to_unicode(path, "utf-8")
    return path


def _quote_b(value):
    return quote(value).encode("ascii")


# The following 3 helpers deal with unicode paths


def _normalize_path(path):
    """Remove leading "/", except for the root."""
    return (path and path.strip("/")) or "/"


def _path_within_scope(scope, fullpath):
    """Remove the leading scope from repository paths.

    Return `None` if the path is not is scope.
    """
    if fullpath is not None:
        fullpath = fullpath.lstrip("/")
        if scope == "/":
            return _normalize_path(fullpath)
        scope = scope.strip("/")
        if (fullpath + "/").startswith(scope + "/"):
            return fullpath[len(scope) + 1 :] or "/"


def _is_path_within_scope(scope, fullpath):
    """Check whether the given `fullpath` is within the given `scope`"""
    if scope == "/":
        return fullpath is not None
    fullpath = fullpath.lstrip("/") if fullpath else ""
    scope = scope.strip("/")
    return (fullpath + "/").startswith(scope + "/")


class FileContentStreamBase:
    """Reading of the content of a Subversion file, with the substitution
    of the ``svn:keywords`` and of the line endings of the files whose
    ``svn:eol-style`` is ``native`` (Trac's ``FileContentStream`` without
    what needs the bindings).

    The constructor of a subclass sets the attributes that Trac's
    ``FileContentStream.__init__`` sets: `node`, `repos`, `stream` (an
    object with a ``read(n)`` method returning bytes), `buffer` and
    `translated` (``b''``) and, as needed, `keywords` (from
    `_get_keyword_values`), `keywords_re` (from `_build_keywords_re`),
    `native_eol` and `newline`. It implements `_get_author`.
    """

    KEYWORD_GROUPS = {
        "rev": ["LastChangedRevision", "Rev", "Revision"],
        "date": ["LastChangedDate", "Date"],
        "author": ["LastChangedBy", "Author"],
        "url": ["HeadURL", "URL"],
        "id": ["Id"],
        "header": ["Header"],
    }
    KEYWORDS = functools.reduce(set.union, map(set, KEYWORD_GROUPS.values()))
    KEYWORD_SPLIT_RE = re.compile(r"[ \t\v\n\b\r\f]+")
    KEYWORD_EXPAND_RE = re.compile(r"%[abdDPrRu_%HI]")
    NEWLINES = {
        "LF": b"\n",
        "CRLF": b"\r\n",
        "CR": b"\r",
        "native": b"\r\n" if os.name == "nt" else b"\n",
    }
    KEYWORD_MAX_SIZE = 255
    CHUNK_SIZE = 4096

    keywords_re = None
    native_eol = None
    newline = b"\n"

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        self.close()

    def close(self):
        self.stream = None

    def read(self, n=None):
        if self.stream is None:
            raise ValueError("I/O operation on closed file")
        if self.keywords_re is None and not self.native_eol:
            return self._read_dumb(self.stream, n)
        else:
            return self._read_substitute(self.stream, n)

    def _get_author(self, rev):
        """Return the ``svn:author`` property of the revision `rev`, as
        given by the bindings."""
        raise NotImplementedError

    def _get_keyword_values(self, keywords):
        if not keywords:
            return None
        keywords = list(filter(None, self.KEYWORD_SPLIT_RE.split(keywords)))
        if not keywords:
            return None

        node = self.node
        mtime = to_datetime(node.last_modified, utc)
        shortdate = self._format_shortdate(mtime)
        longdate = self._format_longdate(mtime)
        created_rev = str(node.created_rev)
        # Note that the `_from_svn` has a small probability to mess-up binary
        # properties, see #4321.
        author = _from_svn(self._get_author(node.created_rev))
        path = node.path.lstrip("/")
        url = node.repos.get_path_url(path, node.rev) or path
        root_url = node.repos.get_path_url("", node.rev) or "/"
        id_ = " ".join((node.name, created_rev, shortdate, author))
        data = {
            "rev": created_rev,
            "author": author,
            "url": url,
            "date": longdate,
            "id": id_,
            "header": " ".join((url, created_rev, shortdate, author)),
            "%a": author,
            "%b": node.name,
            "%d": shortdate,
            "%D": longdate,
            "%P": path,
            "%r": created_rev,
            "%R": root_url,
            "%u": url,
            "%_": " ",
            "%%": "%",
            "%I": id_,
            "%H": " ".join((path, created_rev, shortdate, author)),
        }

        def expand(match):
            match = match.group(0)
            return data.get(match, match)

        values = {}
        for name, aliases in self.KEYWORD_GROUPS.items():
            if any(kw in keywords for kw in aliases):
                values.update((kw, data[name]) for kw in aliases)
        for keyword in keywords:
            if "=" not in keyword:
                continue
            name, definition = keyword.split("=", 1)
            if name not in self.KEYWORDS:
                values[name] = self.KEYWORD_EXPAND_RE.sub(expand, definition)

        if values:
            return {
                key.encode("utf-8"): str(value).encode("utf-8")
                for key, value in values.items()
            }
        else:
            return None

    def _build_keywords_re(self, keywords):
        if keywords:
            return re.compile(
                b"""
                [$]
                (?P<keyword>%s)
                (?:
                    :[ ][^$\r\n]+?[ ]   |
                    ::[ ](?P<fixed>[^$\r\n]+?)[ #]
                )?
                [$]"""
                % b"|".join(map(re.escape, keywords)),
                re.VERBOSE,
            )
        else:
            return None

    def _format_shortdate(self, mtime):
        return mtime.strftime("%Y-%m-%d %H:%M:%SZ")

    def _format_longdate(self, mtime):
        text = mtime.strftime("%Y-%m-%d %H:%M:%S +0000 (%%(a)s, %d %%(b)s %Y)")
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
        return text % {"a": weekdays[mtime.weekday()], "b": months[mtime.month - 1]}

    def _read_dumb(self, stream, n):
        return stream.read(n)

    def _read_substitute(self, stream, n):
        if n is None:
            n = -1

        buffer = self.buffer
        translated = self.translated
        while True:
            if 0 <= n <= len(translated):
                self.buffer = buffer
                self.translated = translated[n:]
                return translated[:n]

            if len(buffer) < self.KEYWORD_MAX_SIZE:
                buffer += stream.read(self.CHUNK_SIZE) or b""
                if not buffer:
                    self.buffer = buffer
                    self.translated = b""
                    return translated

            # search first "$" character
            pos = buffer.find(b"$") if self.keywords_re else -1
            if pos == -1:
                translated += self._translate_newline(buffer)
                buffer = b""
                continue
            if pos > 0:
                # move to the first "$" character
                translated += self._translate_newline(buffer[:pos])
                buffer = buffer[pos:]

            match = None
            while True:
                # search second "$" character
                pos = buffer.find(b"$", 1)
                if pos == -1:
                    translated += self._translate_newline(buffer)
                    buffer = b""
                    break
                if pos < self.KEYWORD_MAX_SIZE:
                    match = self.keywords_re.match(buffer)
                    if match:
                        break  # found "$Keyword$" in the first 255 bytes
                # move to the second "$" character
                translated += self._translate_newline(buffer[:pos])
                buffer = buffer[pos:]
            if pos == -1 or not match:
                continue

            # move to the next character of the second "$" character
            pos += 1
            translated += self._translate_keyword(buffer[:pos], match)
            buffer = buffer[pos:]
            continue

    def _translate_newline(self, data):
        if self.native_eol:
            data = data.replace(b"\n", self.newline)
        return data

    def _translate_keyword(self, text, match):
        keyword = match.group("keyword")
        value = self.keywords.get(keyword)
        if value is None:
            return text
        fixed = match.group("fixed")
        if fixed is None:
            n = self.KEYWORD_MAX_SIZE - len(keyword) - 5
            return b"$%s: %.*s $" % (keyword, n, value) if n >= 0 else text
        else:
            n = len(fixed)
            return b"$%s:: %-*.*s%s$" % (
                keyword,
                n,
                n,
                value,
                b"#" if n < len(value) else b" ",
            )
