"""Helpers of the tests of the Subversion backend that need no binding.

- `read_dump` reads a Subversion dump file such as ``svnrepos.dump``, the
  repository of Trac's tests, into the state of each revision: the tests
  of the keyword substitution check `~..util.FileContentStreamBase`
  against the file contents it holds.
- `revision_dump` writes a revision in the format of ``svnadmin dump``:
  the functional tests commit to their repositories with ``svnadmin
  load``, so that they need ``svnadmin`` but not the ``svn`` client.
"""

import functools
import hashlib
import locale
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import UTC

from tracjo.utils.html import Fragment
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest

__all__ = [
    "DUMP_PATH",
    "SVNADMIN",
    "DumpNode",
    "DumpRevision",
    "create_context",
    "read_dump",
    "revision_dump",
    "row_col",
    "setlocale",
    "svn_date",
]

#: The dump of the repository of Trac's tests, copied from Trac.
DUMP_PATH = os.path.join(os.path.dirname(__file__), "svnrepos.dump")

#: The ``svnadmin`` program, or `None`.
SVNADMIN = shutil.which("svnadmin")


@dataclass
class DumpNode:
    """A file or directory in a revision of a dump."""

    kind: str  # "file" or "dir"
    props: dict = field(default_factory=dict)  # bytes: bytes
    text: bytes = b""
    created_rev: int = 0


@dataclass
class DumpRevision:
    """A revision of a dump: its properties (``svn:log``...) and the nodes
    of the repository at that revision, by path."""

    number: int
    props: dict  # bytes: bytes
    tree: dict  # str: DumpNode


def _read_headers(data, pos):
    """Read the header lines of a record starting at `pos` (blank lines
    before it are skipped). Return `(headers, pos)` with `pos` after the
    blank line ending the headers, or `(None, pos)` at the end."""
    while data.startswith(b"\n", pos):
        pos += 1
    if pos >= len(data):
        return None, pos
    end = data.index(b"\n\n", pos)
    headers = {}
    for line in data[pos:end].split(b"\n"):
        name, value = line.split(b": ", 1) if b": " in line else (line[:-1], b"")
        headers[name.decode("ascii")] = value.decode("utf-8")
    return headers, end + 2


def _parse_props(data):
    props = {}
    pos = 0
    while not data.startswith(b"PROPS-END\n", pos):
        match = re.compile(rb"([KD]) (\d+)\n").match(data, pos)
        kind, length = match.group(1), int(match.group(2))
        pos = match.end()
        key = data[pos : pos + length]
        pos += length + 1
        if kind == b"D":  # a deletion, in incremental dumps
            props.pop(key, None)
            continue
        match = re.compile(rb"V (\d+)\n").match(data, pos)
        length = int(match.group(1))
        pos = match.end()
        props[key] = data[pos : pos + length]
        pos += length + 1
    return props


def read_dump(path=DUMP_PATH):
    """Read a dump file made without ``--deltas`` and return its
    revisions, a list of `DumpRevision` indexed by revision number."""
    with open(path, "rb") as f:
        data = f.read()
    revisions = []
    pos = 0
    while True:
        headers, pos = _read_headers(data, pos)
        if headers is None:
            return revisions
        length = int(headers.get("Content-length", 0))
        content = data[pos : pos + length]
        pos += length
        prop_length = headers.get("Prop-content-length")
        props = _parse_props(content[: int(prop_length)]) if prop_length else None
        text = (
            content[int(prop_length or 0) :]
            if "Text-content-length" in headers
            else None
        )
        if "Revision-number" in headers:
            number = int(headers["Revision-number"])
            tree = dict(revisions[-1].tree) if revisions else {}
            revisions.append(DumpRevision(number, props or {}, tree))
            assert len(revisions) - 1 == number
        elif "Node-path" in headers:
            revision = revisions[-1]
            _apply_node(revisions, revision, headers, props, text)


def _subtree(tree, path):
    prefix = path + "/" if path else ""
    return {p: node for p, node in tree.items() if p == path or p.startswith(prefix)}


def _apply_node(revisions, revision, headers, props, text):
    path = headers["Node-path"]
    action = headers["Node-action"]
    tree = revision.tree
    if action in ("delete", "replace"):
        for p in _subtree(tree, path):
            del tree[p]
        if action == "delete":
            return
    if action in ("add", "replace"):
        if "Node-copyfrom-path" in headers:
            source = revisions[int(headers["Node-copyfrom-rev"])].tree
            from_path = headers["Node-copyfrom-path"]
            for p, node in _subtree(source, from_path).items():
                tree[path + p[len(from_path) :]] = DumpNode(
                    node.kind, dict(node.props), node.text, node.created_rev
                )
            tree[path].created_rev = revision.number
        else:
            tree[path] = DumpNode(headers["Node-kind"], created_rev=revision.number)
    node = tree.get(path) or DumpNode("dir")  # the root has no "add"
    node = tree[path] = DumpNode(
        node.kind, dict(node.props), node.text, node.created_rev
    )
    if props is not None:
        node.props = props
        node.created_rev = revision.number
    if text is not None:
        node.text = text
        node.created_rev = revision.number


def svn_date(dt):
    """The ``svn:date`` property for an aware `datetime`."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _props_block(props):
    block = b""
    for key, value in props:
        key = key.encode("utf-8")
        value = value.encode("utf-8") if isinstance(value, str) else value
        block += b"K %d\n%s\nV %d\n%s\n" % (len(key), key, len(value), value)
    return block + b"PROPS-END\n"


def revision_dump(number, revprops, nodes, header=True):
    """Return a revision in the format of ``svnadmin dump``.

    :param number: the revision number
    :param revprops: the revision properties, a sequence of `(name, value)`
        pairs (``svn:log``, ``svn:author``, ``svn:date``), written in that
        order
    :param nodes: the directories and files added: a sequence of `(path,
        kind, text)`, `kind` being ``"dir"`` or ``"file"`` and `text` the
        content of a file (bytes or text, written as UTF-8)
    :param header: whether to start with the format header, as a dump
        file does
    """
    chunks = [b"SVN-fs-dump-format-version: 2\n\n"] if header else []
    props = _props_block(revprops)
    chunks.append(
        b"Revision-number: %d\nProp-content-length: %d\nContent-length: %d\n\n"
        % (number, len(props), len(props))
    )
    chunks += [props, b"\n"]
    for path, kind, text in nodes:
        node_props = _props_block([])
        headers = b"Node-path: %s\nNode-kind: %s\nNode-action: add\n" % (
            path.encode("utf-8"),
            kind.encode("ascii"),
        )
        headers += b"Prop-content-length: %d\n" % len(node_props)
        content = node_props
        if kind == "file":
            if isinstance(text, str):
                text = text.encode("utf-8")
            headers += b"Text-content-length: %d\n" % len(text)
            headers += (
                b"Text-content-md5: %s\n" % hashlib.md5(text).hexdigest().encode()
            )
            headers += (
                b"Text-content-sha1: %s\n" % hashlib.sha1(text).hexdigest().encode()
            )
            content += text
        headers += b"Content-length: %d\n\n" % len(content)
        chunks += [headers, content, b"\n\n"]
    return b"".join(chunks)


def setlocale(fn=None, locales=None):
    """Decorator to call test method with each locale (Trac's, from the
    tests of ``svn_fs``): the keyword substitution must not depend on
    it. A locale that is not installed is skipped, as in Trac."""
    if os.name != "nt":
        locales_map = {
            "de": "de_DE.UTF8",
            "fr": "fr_FR.UTF8",
            "pl": "pl_PL.UTF8",
            "ja": "ja_JP.UTF8",
            "zh_CN": "zh_CN.UTF8",
        }
    else:
        locales_map = {
            "de": "German_Germany",
            "fr": "French_France",
            "pl": "Polish_Poland",
            "ja": "Japanese_Japan",
            "zh_CN": "Chinese_People's Republic of China",
        }
    locales_map["C"] = "C"

    def setlocale(locale_id):
        locale_id = locales_map[locale_id]
        try:
            return locale.setlocale(locale.LC_ALL, locale_id)
        except locale.Error:
            return None

    def wrap(fn, locales):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            for locale_id in locales:
                saved_locale = setlocale(locale_id)
                try:
                    fn(*args, **kwargs)
                finally:
                    if saved_locale:
                        locale.setlocale(locale.LC_ALL, saved_locale)

        return wrapped

    if locales is None:
        locales = sorted(locales_map)
    if fn is not None:
        return wrap(fn, locales)
    else:

        def decorator(fn):
            return wrap(fn, locales)

        return decorator


def create_context():
    """Trac's ``web_context(MockRequest(env))``: the script name is
    ``/trac.cgi`` and everything is allowed."""
    req = MockRequest(script_name="/trac.cgi")
    req.perm = MockPerm()
    return web_context(req)


def row_col(elt, row, col):
    """The markup of the cell at `row` and `col` (from 1) of the first
    table in `elt` (Trac's ``NormalTests._row_col``)."""
    row_idx = 1
    if not isinstance(elt, Fragment):
        return
    for tr in elt.children:
        if isinstance(tr, Fragment) and getattr(tr, "tag", None) == "tr":
            if row_idx == row:
                col_idx = 1
                for td in tr.children:
                    if isinstance(td, Fragment) and getattr(td, "tag", None) == "td":
                        if col_idx == col:
                            return str(td)
                        col_idx += 1
            row_idx += 1
        else:
            td = row_col(tr, row, col)  # recurse
            if td:
                return td
