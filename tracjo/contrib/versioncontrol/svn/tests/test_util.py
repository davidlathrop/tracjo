"""Tests of the parts of the Subversion backend that need no binding
(`tracjo.contrib.versioncontrol.svn.util`).

The keyword and end-of-line substitutions are checked with Trac's
expectations (``test_get_file_content_with_*`` of
``tracopt/versioncontrol/svn/tests/svn_fs.py``), against the file contents
and properties of ``svnrepos.dump``, read without the bindings: a stand-in
of ``FileContentStream`` reads the file from the dump instead of
``fs.file_contents``. `test_svn_fs` runs the same checks on the real
repository where the bindings are installed.
"""

import io
import os
from datetime import UTC, datetime

import pytest

from tracjo.contrib.versioncontrol.svn.util import (
    FileContentStreamBase,
    _from_svn,
    _is_path_within_scope,
    _normalize_path,
    _path_within_scope,
    _quote_b,
)
from tracjo.core.href import Href

from .helpers import read_dump, setlocale

NATIVE_EOL = b"\r\n" if os.name == "nt" else b"\n"

URL = "svn://test"


# -- path helpers


def test_normalize_path():
    assert _normalize_path("/") == "/"
    assert _normalize_path("") == "/"
    assert _normalize_path(None) == "/"
    assert _normalize_path("tête") == "tête"
    assert _normalize_path("/tête") == "tête"
    assert _normalize_path("tête/") == "tête"
    assert _normalize_path("/tête/") == "tête"
    assert _normalize_path("/tête/dir1/") == "tête/dir1"


def test_path_within_scope_root():
    assert _path_within_scope("/", "/") == "/"
    assert _path_within_scope("/", "") == "/"
    assert _path_within_scope("/", "/tête/README.txt") == "tête/README.txt"
    assert _path_within_scope("/", "tête/") == "tête"
    assert _path_within_scope("/", None) is None


def test_path_within_scope():
    assert _path_within_scope("/tête/", "/tête") == "/"
    assert _path_within_scope("/tête/", "tête/") == "/"
    assert _path_within_scope("/tête/", "/tête/dir1") == "dir1"
    assert _path_within_scope("/tête", "tête/dir1/dir2") == "dir1/dir2"
    assert _path_within_scope("/tête/", "/têtes/dir1") is None
    assert _path_within_scope("/tête/", "/branches/v1x") is None
    assert _path_within_scope("/tête/", None) is None


def test_is_path_within_scope():
    assert _is_path_within_scope("/", "") is True
    assert _is_path_within_scope("/", "/tags/v1") is True
    assert _is_path_within_scope("/", None) is False
    assert _is_path_within_scope("/tête/", "/tête") is True
    assert _is_path_within_scope("/tête/", "tête/dir1") is True
    assert _is_path_within_scope("/tête/", "/têtes") is False
    assert _is_path_within_scope("/tête/", "") is False
    assert _is_path_within_scope("/tête/", None) is False


def test_from_svn():
    assert _from_svn("tête") == "tête"
    assert _from_svn("tête".encode()) == "tête"
    # not UTF-8 (repositories converted from other systems)
    assert _from_svn("tête".encode("latin1")) == "tête"
    assert _from_svn(None) is None


def test_quote_b():
    assert _quote_b("/tmp/t\xeate/r%po s") == b"/tmp/t%C3%AAte/r%25po%20s"


# -- FileContentStreamBase, on the contents of svnrepos.dump

REVISIONS = read_dump()


class DumpRepository:
    """What a `SubversionRepository` gives the file content streams: its
    parameters and `get_path_url`; `get_node` returns `DumpNode`."""

    def __init__(self):
        self.params = {"url": URL, "eol_style": "native"}

    def get_path_url(self, path, rev):
        # SubversionRepository.get_path_url
        url = self.params.get("url", "").rstrip("/")
        if url:
            href = Href(url)
            if path:
                path = path.lstrip("/")
            return href(path)

    def get_node(self, path, rev):
        return DumpNode(self, path, rev)


class DumpNode:
    """A file of the dump at a revision, with the attributes and methods
    of `SubversionNode` that the streams use."""

    def __init__(self, repos, path, rev):
        self.repos = repos
        self.path = path
        self.rev = rev
        node = REVISIONS[rev].tree[path.strip("/")]
        self.text = node.text
        self.created_rev = node.created_rev
        self.props = {_from_svn(k): _from_svn(v) for k, v in node.props.items()}
        date = REVISIONS[self.created_rev].props[b"svn:date"].decode()
        self.last_modified = datetime.strptime(date, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=UTC
        )

    @property
    def name(self):
        return self.path.split("/")[-1]

    def get_properties(self):
        return self.props

    def _get_prop(self, name):
        return self.props.get(name)

    def get_content(self):
        return DumpContentStream(self)

    def get_processed_content(self, keyword_substitution=True, eol_hint=None):
        # SubversionNode.get_processed_content
        eol_style = self.repos.params.get("eol_style") if eol_hint is None else eol_hint
        return DumpContentStream(self, keyword_substitution, eol_style)


class DumpContentStream(FileContentStreamBase):
    """`svn_fs.FileContentStream`, reading the file from the dump: its
    constructor is Trac's, but for the source of the stream."""

    def __init__(self, node, keyword_substitution=None, eol=None):
        self.translated = b""
        self.buffer = b""
        self.repos = node.repos
        self.node = node
        if keyword_substitution:
            self.keywords = self._get_keyword_values(node._get_prop("svn:keywords"))
            self.keywords_re = self._build_keywords_re(self.keywords)
        if (
            self.NEWLINES.get(eol, "\n") != "\n"
            and node._get_prop("svn:eol-style") == "native"
        ):
            self.native_eol = True
            self.newline = self.NEWLINES[eol]
        self.stream = io.BytesIO(node.text)

    def _get_author(self, rev):
        return REVISIONS[rev].props[b"svn:author"]


@pytest.fixture
def repos():
    return DumpRepository()


def test_get_file_content(repos):
    f = repos.get_node("/tête/README.txt", 31)
    assert f.get_content().read() == b"A test.\n"


def test_get_file_content_without_native_eol_style(repos):
    f = repos.get_node("/tête/README.txt", 2)
    props = f.get_properties()
    assert props.get("svn:eol-style") is None
    assert f.get_content().read() == b"A text.\n"
    assert f.get_processed_content().read() == b"A text.\n"


def test_get_file_content_with_native_eol_style(repos):
    f = repos.get_node("/tête/README.txt", 3)
    props = f.get_properties()
    assert props.get("svn:eol-style") == "native"

    repos.params["eol_style"] = "native"
    assert f.get_content().read() == b"A test.\n"
    assert f.get_processed_content().read() == b"A test." + NATIVE_EOL

    repos.params["eol_style"] = "LF"
    assert f.get_content().read() == b"A test.\n"
    assert f.get_processed_content().read() == b"A test.\n"

    repos.params["eol_style"] = "CRLF"
    assert f.get_content().read() == b"A test.\n"
    assert f.get_processed_content().read() == b"A test.\r\n"

    repos.params["eol_style"] = "CR"
    assert f.get_content().read() == b"A test.\n"
    assert f.get_processed_content().read() == b"A test.\r"
    # check that the hint is stronger than the repos default
    assert f.get_processed_content(eol_hint="CRLF").read() == b"A test.\r\n"


def test_get_file_content_with_native_eol_style_and_no_keywords_28(repos):
    f = repos.get_node("/branches/v4/README.txt", 28)
    props = f.get_properties()
    assert props.get("svn:eol-style") == "native"
    assert props.get("svn:keywords") is None

    assert (
        f.get_content().read()
        == b"A test.\n" + b"# $Rev$ is not substituted with no svn:keywords.\n"
    )
    assert (
        f.get_processed_content(eol_hint="CRLF").read()
        == b"A test.\r\n" + b"# $Rev$ is not substituted with no svn:keywords.\r\n"
    )


def test_get_file_content_with_keyword_substitution_23(repos):
    f = repos.get_node("/tête/Résumé.txt", 23)
    props = f.get_properties()
    assert props["svn:keywords"] == "Revision Author URL"
    assert (
        f.get_processed_content().read().splitlines()
        == b"""\
# Simple test for svn:keywords property substitution (#717)
# $Rev: 23 $:     Revision of last commit
# $Author: cboos $:  Author of last commit
# $Date$:    Date of last commit (not substituted)

Now with fixed width fields:
# $URL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt    $ the configured URL
# $HeadURL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.tx#$ same
# $URL:: svn://test/t%C#$ same, but truncated

En r\xe9sum\xe9 ... \xe7a marche.
""".splitlines()
    )
    # Note: "En résumé ... ça marche." in the content is really encoded in
    #       latin1 in the file, and our substitutions are UTF-8 encoded...
    #       This is expected.


def test_get_file_content_with_keyword_substitution_24(repos):
    f = repos.get_node("/tête/Résumé.txt", 24)
    props = f.get_properties()
    assert props["svn:keywords"] == "Revision Author URL Id"
    expected = (
        """\
# Simple test for svn:keywords property substitution (#717)
# $Rev: 24 $:     Revision of last commit
# $Author: cboos $:  Author of last commit
# $Date$:    Date of last commit (now substituted)
# $Id: Résumé.txt 24 2013-04-27 14:38:50Z cboos $:      Combination

Now with fixed width fields:
# $URL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt    $ the configured URL
# $HeadURL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.tx#$ same
# $URL:: svn://test/t%C#$ same, but truncated
# $Header::                                           $ combination with URL

""".encode()
        + b"En r\xe9sum\xe9 ... \xe7a marche.\n"
    )
    assert f.get_processed_content().read().splitlines() == expected.splitlines()


@setlocale
def test_get_file_content_with_keyword_substitution_25(repos):
    f = repos.get_node("/tête/Résumé.txt", 25)
    props = f.get_properties()
    assert props["svn:keywords"] == "Revision Author URL Date Id Header"
    expected = (
        """\
# Simple test for svn:keywords property substitution (#717)
# $Rev: 25 $:     Revision of last commit
# $Author: cboos $:  Author of last commit
# $Date: 2013-04-27 14:43:15 +0000 (Sat, 27 Apr 2013) $:    Date of last commit (now really substituted)
# $Id: Résumé.txt 25 2013-04-27 14:43:15Z cboos $:      Combination

Now with fixed width fields:
# $URL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt    $ the configured URL
# $HeadURL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.tx#$ same
# $URL:: svn://test/t%C#$ same, but truncated
# $Header:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt#$ combination with URL

""".encode()  # noqa: E501
        + b"En r\xe9sum\xe9 ... \xe7a marche.\n"
    )
    assert f.get_processed_content().read().splitlines() == expected.splitlines()


#: The expected content of /branches/v4/Résumé.txt at revision 30, shared
#: with `test_svn_fs`.
KEYWORD_SUBSTITUTION_30 = [
    b"# Simple test for svn:keywords property substitution (#717)",
    b"# $Rev: 30 $:     Revision of last commit",
    b"# $Author: jomae $:  Author of last commit",
    (
        b"# $Date: 2015-06-15 14:09:13 +0000 (Mon, 15 Jun 2015) $:    "
        b"Date of last commit (now really substituted)"
    ),
    ("# $Id: Résumé.txt 30 2015-06-15 14:09:13Z jomae $:      Combination").encode(),
    b"",
    b"Now with fixed width fields:",
    (b"# $URL:: svn://test/branches/v4/R%C3%A9sum%C3%A9.txt  $ the configured URL"),
    b"# $HeadURL:: svn://test/branches/v4/R%C3%A9sum%C3%A9.#$ same",
    b"# $URL:: svn://test/bra#$ same, but truncated",
    (b"# $Header:: svn://test/branches/v4/R%C3%A9sum%C3%A9.t#$ combination with URL"),
    b"",
    b"Overlapped keywords:",
    b"# $Xxx$Rev: 30 $Xxx$",
    b"# $Rev: 30 $Xxx$Rev: 30 $",
    b"# $Rev: 30 $Rev$Rev: 30 $",
    b"",
    b"Custom keyword definitions (#11364)",
    b"# $_Author: jomae $:",
    b"# $_Basename: R\xc3\xa9sum\xc3\xa9.txt $:",
    b"# $_ShortDate: 2015-06-15 14:09:13Z $:",
    b"# $_LongDate: 2015-06-15 14:09:13 +0000 (Mon, 15 Jun 2015) $:",
    b"# $_Path: branches/v4/R\xc3\xa9sum\xc3\xa9.txt $:",
    b"# $_Rev: 30 $:",
    b"# $_RootURL: svn://test $:",
    b"# $_URL: svn://test/branches/v4/R%C3%A9sum%C3%A9.txt $:",
    (
        b"# $_Header: branches/v4/R\xc3\xa9sum\xc3\xa9.txt 30 "
        b"2015-06-15 14:09:13Z jomae $:"
    ),
    (b"# $_Id: R\xc3\xa9sum\xc3\xa9.txt 30 2015-06-15 14:09:13Z jomae $:"),
    (
        b"# $_Header2: branches/v4/R\xc3\xa9sum\xc3\xa9.txt 30 "
        b"2015-06-15 14:09:13Z jomae $:"
    ),
    (b"# $_Id2: R\xc3\xa9sum\xc3\xa9.txt 30 2015-06-15 14:09:13Z jomae $:"),
    b"# $_t\xc3\xa9t\xc3\xa9: jomae $:",
    b"# $42: jomae $:",
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"123456789012345678901234567890123456789: j $:"
    ),
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"1234567890123456789012345678901234567890:  $:"
    ),
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901$:"
    ),
    (
        b"# $_TooLong: branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"branches/v4/R\xc3\xa9sum\xc3\xa9.txt"
        b"br $:"
    ),
    b"",
    b"Custom keyword definitions with fixed width",
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"1234567890123456789012345678901234:: jomae $"
    ),
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"1234567890123456789012345678901234::        $"
    ),
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678:: j#$"
    ),
    (
        b"# $123456789012345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678901234567890"
        b"12345678901234567890123456789012345678::    $"
    ),
]


@setlocale
def test_get_file_content_with_keyword_substitution_30(repos):
    f = repos.get_node("/branches/v4/Résumé.txt", 30)
    assert f.get_processed_content().read().splitlines() == KEYWORD_SUBSTITUTION_30


@setlocale
def test_get_file_content_with_keyword_substitution_31(repos):
    """$Author$ is is the last user to change this file in the repository.
    Regression test for #12655.
    """
    assert REVISIONS[31].props[b"svn:author"] == b"john"
    assert REVISIONS[26].props[b"svn:author"] == b"jomae"
    f = repos.get_node("/tête/Résumé.txt", 31)
    assert f.rev == 31
    assert f.created_rev == 26
    props = f.get_properties()
    assert props["svn:keywords"] == "Revision Author URL Date Id Header"
    expected = (
        """\
# Simple test for svn:keywords property substitution (#717)
# $Rev: 26 $:     Revision of last commit
# $Author: jomae $:  Author of last commit
# $Date: 2013-04-28 05:36:06 +0000 (Sun, 28 Apr 2013) $:    Date of last commit (now really substituted)
# $Id: Résumé.txt 26 2013-04-28 05:36:06Z jomae $:      Combination

Now with fixed width fields:
# $URL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt    $ the configured URL
# $HeadURL:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.tx#$ same
# $URL:: svn://test/t%C#$ same, but truncated
# $Header:: svn://test/t%C3%AAte/R%C3%A9sum%C3%A9.txt#$ combination with URL

Overlapped keywords:
# $Xxx$Rev: 26 $Xxx$
# $Rev: 26 $Xxx$Rev: 26 $
# $Rev: 26 $Rev$Rev: 26 $

""".encode()  # noqa: E501
        + b"En r\xe9sum\xe9 ... \xe7a marche.\n"
    )
    assert f.get_processed_content().read().splitlines() == expected.splitlines()


# -- Tracjo: more of the stream


@pytest.mark.parametrize("size", [1, 2, 7, 100, 255, 256, 4096])
def test_read_by_chunks(repos, size):
    """Reading a few bytes at a time gives what reading all at once
    gives, keywords and line endings substituted."""
    f = repos.get_node("/branches/v4/Résumé.txt", 30)
    expected = f.get_processed_content(eol_hint="CRLF").read()
    stream = f.get_processed_content(eol_hint="CRLF")
    chunks = []
    while chunk := stream.read(size):
        assert len(chunk) <= size
        chunks.append(chunk)
    assert b"".join(chunks) == expected
    assert stream.read() == b""


def test_read_closed_stream(repos):
    f = repos.get_node("/tête/README.txt", 31)
    with f.get_content() as stream:
        assert stream.read(2) == b"A "
    with pytest.raises(ValueError, match="I/O operation on closed file"):
        stream.read()


def test_no_keyword_values(repos):
    stream = repos.get_node("/tête/README.txt", 31).get_content()
    assert stream._get_keyword_values(None) is None
    assert stream._get_keyword_values(" \t\n") is None
    assert stream._get_keyword_values("Unknown") is None
    assert stream._build_keywords_re(None) is None


def test_format_dates(repos):
    stream = repos.get_node("/tête/README.txt", 31).get_content()
    mtime = datetime(2015, 6, 15, 14, 9, 13, 120000, UTC)
    assert stream._format_shortdate(mtime) == "2015-06-15 14:09:13Z"
    assert (
        stream._format_longdate(mtime) == "2015-06-15 14:09:13 +0000 (Mon, 15 Jun 2015)"
    )
