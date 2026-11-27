"""The administration of the wiki pages (``WikiAdminTestCase`` of
``trac/wiki/tests/admin.py``), followed by the default pages, which Trac's
tests leave to its functional tests. The ``wiki`` command is tested in
``test_commands.py``."""

import contextlib
import io
import os

import pytest

from tracjo.core.management.base import AdminCommandError
from tracjo.core.signals import environment_created
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

page_text = "Link to WikiStart"


@pytest.fixture
def filename(tmp_path):
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    filename = tmpdir / "file.txt"
    filename.write_text(page_text, encoding="utf-8")
    return str(filename)


@pytest.fixture
def pages():
    for name, readonly in (
        ("WritablePage", [0, 1, 0]),
        ("ReadOnlyPage", [1, 0, 1, 0, 1]),
    ):
        for r in readonly:
            page = WikiPage.fetch(name)
            page.text = f"[wiki:{name}@{page.version + 1}]"
            page.readonly = r
            page.save_changes("trac", "")


def _import_page(*args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        WikiAdmin().import_page(*args, **kwargs)


def test_import_page_new(pages, filename):
    _import_page(filename, "NewPage")
    page = WikiPage.fetch("NewPage")
    assert page.name == "NewPage"
    assert page.version == 1
    assert page.text == page_text
    assert page.readonly == 0


def test_import_page_readonly(pages, filename):
    page = WikiPage.fetch("ReadOnlyPage")
    assert page.version == 5
    assert page.readonly == 1
    assert page.text != page_text
    _import_page(filename, "ReadOnlyPage")
    page = WikiPage.fetch("ReadOnlyPage")
    assert page.version == 6
    assert page.readonly == 1
    assert page.text == page_text


def test_import_page_not_readonly(pages, filename):
    page = WikiPage.fetch("WritablePage")
    assert page.version == 3
    assert page.readonly == 0
    assert page.text != page_text
    _import_page(filename, "WritablePage")
    page = WikiPage.fetch("WritablePage")
    assert page.version == 4
    assert page.readonly == 0
    assert page.text == page_text


def test_import_page_uptodate(pages, filename):
    page = WikiPage.fetch("WritablePage")
    assert page.version == 3
    assert page.readonly == 0
    with open(filename, "w", encoding="utf-8") as f:
        f.write(page.text)
    page_text = page.text
    _import_page(filename, "WritablePage")
    page = WikiPage.fetch("WritablePage")
    assert page.version == 3
    assert page.readonly == 0
    assert page.text == page_text


def test_import_page_replace(pages, filename):
    page = WikiPage.fetch("WritablePage")
    assert page.version == 3
    assert page.readonly == 0
    assert page.text != page_text
    _import_page(filename, "WritablePage", replace=True)
    page = WikiPage.fetch("WritablePage")
    assert page.version == 3
    assert page.readonly == 0
    assert page.text == page_text


# -- beyond Trac's tests


def test_import_page_from_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("From the standard input"))
    assert WikiAdmin().import_page(None, "StdinPage") is True
    page = WikiPage.fetch("StdinPage")
    assert (page.text, page.author) == ("From the standard input", "trac")


def test_import_page_unquotes_the_name(filename):
    assert WikiAdmin().import_page(filename, "Parent%2FChild") is True
    assert WikiPage.fetch("Parent/Child").text == page_text


def test_import_page_create_only(pages, filename):
    assert WikiAdmin().import_page(filename, "WritablePage", ["WritablePage"]) is False
    assert WikiPage.fetch("WritablePage").version == 3
    # a page that doesn't exist yet is created all the same
    assert WikiAdmin().import_page(filename, "NewPage", ["NewPage"]) is True


def test_export_page(pages, tmp_path):
    out = io.StringIO()
    WikiAdmin().export_page("WritablePage", None, out)
    assert out.getvalue() == "[wiki:WritablePage@3]\n"

    target = tmp_path / "WritablePage"
    WikiAdmin().export_page("WritablePage", str(target))
    assert target.read_text(encoding="utf-8") == "[wiki:WritablePage@3]"
    with pytest.raises(AdminCommandError, match=r"File '.*WritablePage' exists"):
        WikiAdmin().export_page("WritablePage", str(target))
    with pytest.raises(AdminCommandError, match="Page 'NoSuchPage' not found"):
        WikiAdmin().export_page("NoSuchPage", None)


def test_load_pages(tmp_path):
    (tmp_path / "PageOne").write_text("one", encoding="utf-8")
    (tmp_path / "Parent%2FChild").write_text("child", encoding="utf-8")
    (tmp_path / "Ignored").write_text("ignored", encoding="utf-8")
    (tmp_path / "subdir").mkdir()
    loaded = WikiAdmin().load_pages(str(tmp_path), ignore=["Ignored"])
    assert loaded == ["PageOne", "Parent/Child"]
    assert sorted(WikiSystem().get_pages()) == ["PageOne", "Parent/Child"]
    # loading the same files again changes nothing
    assert WikiAdmin().load_pages(str(tmp_path), ignore=["Ignored"]) == []


# -- the default pages (``IEnvironmentSetupParticipant``)


def test_default_pages_dir():
    names = os.listdir(WikiAdmin().default_pages_dir)
    assert len(names) == 60
    assert {"WikiStart", "SandBox", "InterMapTxt", "TracGuide"} <= set(names)


def test_environment_created_installs_the_default_pages():
    environment_created.send(sender=None, default_data=True)
    names = os.listdir(WikiAdmin().default_pages_dir)
    assert sorted(WikiSystem().get_pages()) == sorted(names)
    for name in names:
        page = WikiPage.fetch(name)
        assert (page.version, page.author) == (1, "trac"), name
        with open(
            os.path.join(WikiAdmin().default_pages_dir, name), encoding="utf-8"
        ) as f:
            assert page.text == f.read(), name
        # the pages that the users are meant to change are not read-only
        expected = 0 if name in ("InterMapTxt", "SandBox", "WikiStart") else 1
        assert page.readonly == expected, name
