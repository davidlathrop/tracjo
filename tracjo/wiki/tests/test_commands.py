"""The ``wiki`` command of ``tracjo-admin`` (``TracAdminTestCase`` of
``trac/wiki/tests/admin.py``), checked against the output that Trac's
tests expect from ``trac-admin``: ``console-tests.txt`` is Trac's file,
unchanged.

`execute` runs a subcommand the way Trac's tests run ``trac-admin``: it
returns 0 and the output of the command, or 2 and the output followed by
``Error: <message>`` when the command fails. ``tracjo-admin`` itself
reports a failure as Django does, ``CommandError: <message>`` on the
standard error and exit status 1; the message is the same.
"""

import inspect
import io
import itertools
import logging
import os
import random
import re
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.admin.api import console_datetime_format
from tracjo.utils.datefmt import format_datetime
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

HERE = Path(__file__).resolve().parent

STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)


def load_expected_results(file, pattern):
    """Reads the file, named file, which contains test results separated
    by the regular expression pattern.

    The test results are returned as a dictionary.
    """
    expected = {}
    compiled_pattern = re.compile(pattern)
    with open(file, encoding="utf-8") as f:
        test = None
        for line in f:
            line = line.rstrip()
            match = compiled_pattern.search(line)
            if match:
                test = match.groups()[0]
                expected[test] = ""
            else:
                expected[test] += line + "\n"
    return expected


EXPECTED_RESULTS = load_expected_results(
    HERE / "console-tests.txt", r"===== (test_[^ ]+) ====="
)


def execute(cmd, *args):
    out = io.StringIO()
    try:
        call_command("wiki", cmd, *args, stdout=out)
    except CommandError as e:
        rv, output = 2, f"{out.getvalue()}Error: {e}\n"
    else:
        rv, output = 0, out.getvalue()
    return rv, STRIP_TRAILING_SPACE.sub("", output)


def assert_expected_result(output, args=None):
    test_name = inspect.stack()[1].function
    expected_result = EXPECTED_RESULTS[test_name]
    if args is not None:
        expected_result %= args
    assert output == expected_result


# -- content (``trac.tests.contentgen``)

WORDS = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
    "quebec",
    "romeo",
    "sierra",
    "tango",
    "uniform",
    "victor",
    "whiskey",
    "xray",
    "yankee",
    "zulu",
]
_used_names = set()
_counter = itertools.count()


def random_word():
    return random.choice(WORDS)


def random_unique_camel():
    """Return a CamelCase name that has not been returned before."""
    while True:
        name = "".join(word.capitalize() for word in random.sample(WORDS, 2))
        if name not in _used_names:
            _used_names.add(name)
            return name


def random_sentence(words=8):
    return " ".join(random_word() for _ in range(words)).capitalize() + "."


def random_paragraph(sentences=4):
    # unique, so that no two pages or files have the same content
    return " ".join(random_sentence() for _ in range(sentences)) + f" {next(_counter)}"


# -- fixtures and helpers


@pytest.fixture
def tempdir(tmp_path):
    return str(tmp_path)


@pytest.fixture
def log_messages(caplog):
    """The messages logged during the test, as the ``log_messages`` of
    Trac's ``EnvironmentStub``."""
    caplog.set_level(logging.INFO)

    class Messages:
        def __contains__(self, item):
            return item in [(r.levelname, r.getMessage()) for r in caplog.records]

    return Messages()


def _insert_page(name=None):
    if name is None:
        name = random_unique_camel()
    page = WikiPage.fetch(name)
    page.text = random_paragraph()
    page.save_changes("user1", "Page created.")
    return name


def _insert_pages(int_or_names):
    if isinstance(int_or_names, int):
        names = sorted(random_unique_camel() for _ in range(0, int_or_names))
    else:
        names = sorted(int_or_names)
    return [_insert_page(n) for n in names]


def _change_page(name):
    page = WikiPage.fetch(name)
    page.text = random_paragraph()
    page.save_changes("user2", "Page changed.")


def _file_content(dir_or_path, name=None):
    path = dir_or_path if name is None else os.path.join(dir_or_path, name)
    with open(path) as f:
        return f.read()


def _write_file(path, content=None):
    if content is None:
        content = random_paragraph()
    with open(path, "w") as f:
        f.write(content)
    return content


def _create_file(path):
    open(path, "w").close()


def assert_file_content_matches_page(tempdir, names):
    for n in names:
        assert WikiPage.fetch(n).text == _file_content(tempdir, n)


# -- TracAdminTestCase


def test_wiki_dump(tempdir):
    names = _insert_pages(2)
    rv, output = execute("dump", tempdir, *names)
    assert rv == 0, output
    assert_expected_result(
        output,
        {
            "name1": names[0],
            "name2": names[1],
            "path1": os.path.join(tempdir, names[0]),
            "path2": os.path.join(tempdir, names[1]),
        },
    )
    assert_file_content_matches_page(tempdir, names)


def test_wiki_dump_all(tempdir):
    names = _insert_pages(2)
    rv, output = execute("dump", tempdir)
    assert rv == 0, output
    assert_expected_result(
        output,
        {
            "name1": names[0],
            "name2": names[1],
            "path1": os.path.join(tempdir, names[0]),
            "path2": os.path.join(tempdir, names[1]),
        },
    )
    assert sorted(os.listdir(tempdir)) == names
    assert_file_content_matches_page(tempdir, names)


def test_wiki_dump_all_create_dst_dir(tempdir):
    names = _insert_pages(2)
    dstdir = os.path.join(tempdir, "subdir")
    rv, output = execute("dump", dstdir)
    assert rv == 0, output
    assert_expected_result(
        output,
        {
            "name1": names[0],
            "name2": names[1],
            "path1": os.path.join(dstdir, names[0]),
            "path2": os.path.join(dstdir, names[1]),
        },
    )
    assert sorted(os.listdir(dstdir)) == names


def test_wiki_dump_all_glob(tempdir):
    names = _insert_pages(["PageOne", "PageTwo", "ThreePage"])
    rv, output = execute("dump", tempdir, "Page*")
    assert rv == 0, output
    assert_expected_result(
        output,
        {
            "name1": names[0],
            "name2": names[1],
            "path1": os.path.join(tempdir, names[0]),
            "path2": os.path.join(tempdir, names[1]),
        },
    )
    assert sorted(os.listdir(tempdir)) == names[0:2]
    assert_file_content_matches_page(tempdir, names[0:2])


def test_wiki_dump_all_dst_is_file(tempdir):
    tempdir = os.path.join(tempdir, "dst")
    _create_file(tempdir)
    rv, output = execute("dump", tempdir)
    assert rv == 2, output
    assert_expected_result(output, {"dstdir": tempdir})


def test_wiki_export(tempdir):
    name = _insert_page()
    export_path = os.path.join(tempdir, name)
    rv, output = execute("export", name, export_path)
    assert rv == 0, output
    assert_expected_result(output, {"name": name, "path": export_path})
    assert_file_content_matches_page(tempdir, [name])


def test_wiki_export_page_not_found(tempdir):
    name = random_unique_camel()
    export_path = os.path.join(tempdir, name)
    rv, output = execute("export", name, export_path)
    assert rv == 2, output
    assert_expected_result(output, {"name": name})


def test_wiki_export_file_exists(tempdir):
    name = _insert_page()
    export_path = os.path.join(tempdir, name)
    _create_file(export_path)
    rv, output = execute("export", name, export_path)
    assert rv == 2, output
    assert_expected_result(output, {"export_path": export_path})


def test_wiki_export_print_to_stdout():
    name = _insert_page()
    rv, output = execute("export", name)
    assert rv == 0, output
    assert_expected_result(output, {"content": WikiPage.fetch(name).text})


def test_wiki_import(tempdir, log_messages):
    name = random_unique_camel()
    import_path = os.path.join(tempdir, name)
    content = _write_file(import_path)
    rv, output = execute("import", name, import_path)
    page = WikiPage.fetch(name)
    assert rv == 0, output
    assert_expected_result(output, {"name": name, "path": import_path})
    assert ("INFO", f"{name} imported from {import_path}") in log_messages
    assert page.text == content


def test_wiki_import_page_exists(tempdir):
    name = _insert_page()
    import_path = os.path.join(tempdir, name)
    _write_file(import_path)
    rv, output = execute("import", name, import_path)
    assert rv == 0, output
    assert_expected_result(output, {"name": name, "path": import_path})
    assert WikiPage.fetch(name).version == 2


def test_wiki_import_page_up_to_date(tempdir, log_messages):
    name = _insert_page()
    import_path = os.path.join(tempdir, name)
    _write_file(import_path, WikiPage.fetch(name).text)
    rv, output = execute("import", name, import_path)
    assert rv == 0, output
    assert_expected_result(output, {"tempdir": tempdir, "name": name})
    assert ("INFO", f"{name} is already up to date") in log_messages
    assert WikiPage.fetch(name).version == 1


def test_wiki_import_page_name_invalid(tempdir):
    name = "PageOne/../PageTwo"
    import_path = os.path.join(tempdir, "PageOne")
    _write_file(import_path)
    rv, output = execute("import", name, import_path)
    assert rv == 2, output
    assert_expected_result(output, {"tempdir": tempdir, "name": name})
    assert not WikiPage.fetch(name).exists


def test_wiki_import_file_not_found(tempdir):
    name = random_unique_camel()
    import_path = os.path.join(tempdir, name)
    rv, output = execute("import", name, import_path)
    assert rv == 2, output
    assert_expected_result(output, {"import_path": import_path})
    assert not WikiPage.fetch(name).exists


def test_wiki_list():
    name1 = _insert_page("PageOne")
    name2 = _insert_page("PageTwo")
    _change_page(name2)
    rv, output = execute("list")
    assert rv == 0, output

    def fmt(m):
        return format_datetime(m, console_datetime_format)

    assert_expected_result(
        output,
        {
            "page1_modified": fmt(WikiPage.fetch(name1).time),
            "page2_modified": fmt(WikiPage.fetch(name2).time),
        },
    )


def test_wiki_list_no_pages():
    rv, output = execute("list")
    assert rv == 0, output
    assert_expected_result(output)


def test_wiki_load(tempdir, log_messages):
    name1 = "PageOne"
    name2 = "PageTwo"
    path1 = os.path.join(tempdir, name1)
    path2 = os.path.join(tempdir, name2)
    content1 = random_paragraph()
    content2 = random_paragraph()
    with open(path1, "w") as f:
        f.write(content1)
    with open(path2, "w") as f:
        f.write(content2)
    rv, output = execute("load", path1, path2)
    page1 = WikiPage.fetch(name1)
    page2 = WikiPage.fetch(name2)
    assert rv == 0, output
    assert_expected_result(
        output, {"name1": name1, "name2": name2, "path1": path1, "path2": path2}
    )
    assert ("INFO", f"{name1} imported from {path1}") in log_messages
    assert ("INFO", f"{name2} imported from {path2}") in log_messages
    assert page1.text == content1
    assert page2.text == content2
    assert page1.version == 1
    assert page2.version == 1


def test_wiki_load_page_exists(tempdir):
    name = _insert_page()
    path = os.path.join(tempdir, name)
    content = _write_file(path)
    rv, output = execute("load", path)
    page = WikiPage.fetch(name)
    assert rv == 0, output
    assert_expected_result(output, {"name": name, "path": path})
    assert page.text == content
    assert page.version == 2


def test_wiki_load_pages_from_dir(tempdir):
    name1 = "PageOne"
    name2 = "PageTwo"
    path1 = os.path.join(tempdir, name1)
    path2 = os.path.join(tempdir, name2)
    content1 = random_paragraph()
    content2 = random_paragraph()
    with open(path1, "w") as f:
        f.write(content1)
    with open(path2, "w") as f:
        f.write(content2)
    os.mkdir(os.path.join(tempdir, "subdir"))
    rv, output = execute("load", tempdir)
    page1 = WikiPage.fetch(name1)
    page2 = WikiPage.fetch(name2)
    assert rv == 0, output
    assert_expected_result(
        output, {"name1": name1, "name2": name2, "path1": path1, "path2": path2}
    )
    assert page1.text == content1
    assert page2.text == content2
    assert page1.version == 1
    assert page2.version == 1


def test_wiki_load_from_invalid_path(tempdir):
    name = random_unique_camel()
    path = os.path.join(tempdir, name)
    rv, output = execute("load", path)
    assert rv == 2, output
    assert_expected_result(output, {"path": path})
    assert not WikiPage.fetch(name).exists


def test_wiki_remove(log_messages):
    name = _insert_page()

    rv, output = execute("remove", name)
    assert ("INFO", f"Deleted page {name}") in log_messages
    assert rv == 0, output
    assert_expected_result(output, {"name": name})
    assert not WikiPage.fetch(name).exists


def test_wiki_remove_glob(log_messages):
    names = _insert_pages(["PageOne", "PageTwo", "PageThree"])

    rv, output = execute("remove", "Page*")
    assert rv == 0, output
    assert_expected_result(output)
    for n in names:
        assert ("INFO", f"Deleted page {n}") in log_messages
        assert not WikiPage.fetch(n).exists


def test_wiki_rename(log_messages):
    name1 = _insert_page()
    name2 = random_unique_camel()

    rv, output = execute("rename", name1, name2)
    assert rv == 0, output
    assert_expected_result(output, {"name1": name1, "name2": name2})
    assert ("INFO", f"Renamed page {name1} to {name2}") in log_messages
    assert not WikiPage.fetch(name1).exists
    assert WikiPage.fetch(name2).exists


def test_wiki_rename_name_unchanged():
    name = _insert_page()

    rv, output = execute("rename", name, name)
    assert rv == 2, output
    assert_expected_result(output)
    assert WikiPage.fetch(name).exists


def test_wiki_rename_name_not_specified():
    """``trac-admin`` answers "Invalid arguments" followed by the help of
    the command. Django's argument parser names the missing argument
    instead: ``tracjo-admin`` prints the usage of the subcommand and
    ``error: the following arguments are required: new_name`` (exit
    status 2), and ``call_command`` raises it as a `CommandError`."""
    name = _insert_page()

    rv, output = execute("rename", name)
    assert rv == 2, output
    assert EXPECTED_RESULTS["test_wiki_rename_name_not_specified"].startswith(
        "Error: Invalid arguments\n"
    )
    assert output == "Error: Error: the following arguments are required: new_name\n"
    assert WikiPage.fetch(name).exists


def test_wiki_rename_new_name_invalid():
    name = _insert_page()
    new_name = "PageOne/../PageTwo"

    rv, output = execute("rename", name, new_name)
    assert rv == 2, output
    assert_expected_result(output, {"name": new_name})
    assert WikiPage.fetch(name).exists


def test_wiki_rename_new_page_exists():
    names = _insert_pages(["PageOne", "PageTwo"])
    page1_content = WikiPage.fetch(names[0]).text
    page2_content = WikiPage.fetch(names[1]).text

    rv, output = execute("rename", *names)
    assert rv == 2, output
    assert_expected_result(output)
    page1 = WikiPage.fetch(names[0])
    page2 = WikiPage.fetch(names[1])
    assert page1.exists
    assert page2.exists
    assert page1.text == page1_content
    assert page2.text == page2_content


def test_wiki_replace(tempdir, log_messages):
    name1 = random_unique_camel()
    name2 = random_unique_camel()
    path1 = os.path.join(tempdir, name1)
    path2 = os.path.join(tempdir, name2)
    content1 = random_paragraph()
    content2 = random_paragraph()
    _insert_page(name1)
    _insert_page(name2)
    with open(path1, "w") as f:
        f.write(content1)
    with open(path2, "w") as f:
        f.write(content2)
    rv, output = execute("replace", path1, path2)
    page1 = WikiPage.fetch(name1)
    page2 = WikiPage.fetch(name2)
    assert rv == 0, output
    assert_expected_result(
        output, {"name1": name1, "name2": name2, "path1": path1, "path2": path2}
    )
    assert ("INFO", f"{name1} imported from {path1}") in log_messages
    assert ("INFO", f"{name2} imported from {path2}") in log_messages
    assert page1.text == content1
    assert page2.text == content2
    assert page1.version == 1
    assert page2.version == 1


def test_wiki_replace_new_page(tempdir):
    name = random_unique_camel()
    path = os.path.join(tempdir, name)
    content = _write_file(path)
    rv, output = execute("replace", path)
    page = WikiPage.fetch(name)
    assert rv == 0, output
    assert_expected_result(output, {"name": name, "path": path})
    assert page.version == 1
    assert page.text == content


def test_wiki_replace_pages_from_dir(tempdir):
    names = _insert_pages(2)
    path1 = os.path.join(tempdir, names[0])
    path2 = os.path.join(tempdir, names[1])
    content1 = random_paragraph()
    content2 = random_paragraph()
    with open(path1, "w") as f:
        f.write(content1)
    with open(path2, "w") as f:
        f.write(content2)
    os.mkdir(os.path.join(tempdir, "subdir"))
    rv, output = execute("replace", tempdir)
    page1 = WikiPage.fetch(names[0])
    page2 = WikiPage.fetch(names[1])
    assert rv == 0, output
    assert_expected_result(
        output,
        {"name1": names[0], "name2": names[1], "path1": path1, "path2": path2},
    )
    assert page1.text == content1
    assert page2.text == content2
    assert page1.version == 1
    assert page2.version == 1


def test_wiki_replace_from_invalid_path(tempdir):
    name = random_unique_camel()
    path = os.path.join(tempdir, name)
    rv, output = execute("replace", path)
    assert rv == 2, output
    assert_expected_result(output, {"path": path})
    assert not WikiPage.fetch(name).exists


def test_wiki_upgrade():
    rv, output = execute("upgrade")
    assert rv == 0, output
    assert_expected_result(output)


def test_wiki_upgrade_up_to_date():
    execute("upgrade")
    rv, output = execute("upgrade")
    assert rv == 0, output
    assert_expected_result(output)


# -- beyond Trac's tests


def test_expected_results_are_all_used():
    """Every case of ``console-tests.txt`` is played above."""
    assert len(EXPECTED_RESULTS) == 33
    assert set(EXPECTED_RESULTS) <= set(globals())


def test_wiki_upgrade_keeps_the_pages_of_the_site():
    """``WikiStart`` and ``SandBox`` are left alone, ``InterMapTxt`` is
    only created."""
    for name in ("WikiStart", "SandBox", "InterMapTxt"):
        page = WikiPage.fetch(name)
        page.text = "Our own text"
        page.save_changes("admin", "")
    assert execute("upgrade") == (0, "Upgrade done: 57 pages upgraded.\n")
    for name in ("WikiStart", "SandBox", "InterMapTxt"):
        assert WikiPage.fetch(name).text == "Our own text"
    assert WikiPage.fetch("TracGuide").author == "trac"


def test_wiki_dump_quotes_the_names_of_subpages(tempdir):
    _insert_page("Parent/Child")
    path = os.path.join(tempdir, "Parent%2FChild")
    assert execute("dump", tempdir) == (0, f" 'Parent/Child' => '{path}'\n")
    assert _file_content(path) == WikiPage.fetch("Parent/Child").text


def test_wiki_remove_missing_page():
    rv, output = execute("remove", "NoSuchPage")
    assert (rv, output) == (2, "Error: Cannot delete non-existent page\n")


def test_wiki_import_from_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("From the standard input"))
    rv, output = execute("import", "StdinPage")
    assert (rv, output) == (0, " 'None' => 'StdinPage'\n")
    assert WikiPage.fetch("StdinPage").text == "From the standard input"
