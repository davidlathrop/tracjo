"""The golden-file harness for wiki syntax tests."""

import pytest

from tracjo.core.resource import Resource
from tracjo.web.chrome import web_context
from tracjo.web.context import RenderingContext
from tracjo.web.testing import MockRequest
from tracjo.wiki.models import WikiPage
from tracjo.wiki.testing import (
    MockPerm,
    WikiTestCase,
    run_wikisyntax_test,
    wikisyntax_test_cases,
)

pytestmark = pytest.mark.django_db

DATA = """\
Text before the first test is ignored.
============================================================

        A section title

============================== All four results
= Title =
''text''
------------------------------
<h1 class="section" id="Title">Title</h1>
<p>
<em>text</em>
</p>
------------------------------
= Title =
<em>text</em>
------------------------------
<h1 class="section" id="Title">Title</h1>
<p>
<em>text</em><br />
</p>
------------------------------

<ol>
  <li>
    <a href="#Title">Title</a>
  </li>
</ol>
============================== Not done yet (SKIP)
x
------------------------------
y
============================== Never (WONTFIX)
x
------------------------------
y
==============================
============================== HTML only
WikiStart and MissingPage
------------------------------
<p>
<a class="wiki" href="/wiki/WikiStart">WikiStart</a> and <a class="missing wiki" href="/wiki/MissingPage" rel="nofollow">MissingPage</a>
</p>
------------------------------
============================== One-liner only
'''bold'''
------------------------------
------------------------------
<strong>bold</strong>
"""  # noqa: E501


def cases(**kwargs):
    return [param.values[0] for param in wikisyntax_test_cases(DATA, **kwargs)]


def test_cases_found():
    found = [(case.title, case.flavor, case.line) for case in cases()]
    assert found == [
        ("All four results", "html", 6),
        ("All four results", "oneliner", 6),
        ("All four results", "escape_newlines", 6),
        ("All four results", "outline", 6),
        ("HTML only", "html", 38),
        ("One-liner only", "oneliner", 45),
    ]
    assert all(DATA.split("\n")[case.line - 1].endswith(case.title) for case in cases())


def test_case_content():
    html, oneliner, _escape_newlines, outline = cases()[:4]
    assert html.input == "\n= Title =\n''text''\n"
    assert html.expected == (
        '<h1 class="section" id="Title">Title</h1>\n<p>\n<em>text</em>\n</p>\n'
    )
    assert oneliner.expected == "= Title =\n<em>text</em>"
    assert outline.expected.startswith("\n<ol>\n")
    assert html.file == "<data>"
    assert cases(file="/some/tests.py")[0].file == "/some/tests.py"
    assert repr(html) == "<WikiTestCase '6: All four results [html]'>"


def test_parameters():
    params = wikisyntax_test_cases(DATA)
    assert [param.id for param in params] == [
        "6: All four results [html]",
        "6: All four results [oneliner]",
        "6: All four results [escape_newlines]",
        "6: All four results [outline]",
        "38: HTML only [html]",
        "45: One-liner only [oneliner]",
    ]
    assert all(isinstance(param.values[0], WikiTestCase) for param in params)
    assert not any(param.marks for param in params)


def test_cases_from_file(tmp_path):
    path = tmp_path / "wiki-tests.txt"
    path.write_text(DATA, encoding="utf-8")
    found = [param.values[0] for param in wikisyntax_test_cases(file=path)]
    assert [case.id for case in found] == [case.id for case in cases()]
    assert found[0].file == str(path)
    with pytest.raises(FileNotFoundError):
        wikisyntax_test_cases(file=tmp_path / "missing.txt")


def test_expected_failures():
    params = wikisyntax_test_cases(
        DATA,
        xfail={
            "All four results": "not yet",
            ("All four results", "outline"): "no outline",
            ("HTML only", "html"): "no pages",
        },
    )
    marks = {
        param.id: [(mark.name, mark.kwargs) for mark in param.marks] for param in params
    }
    assert marks == {
        "6: All four results [html]": [
            ("xfail", {"reason": "not yet", "strict": True})
        ],
        "6: All four results [oneliner]": [
            ("xfail", {"reason": "not yet", "strict": True})
        ],
        "6: All four results [escape_newlines]": [
            ("xfail", {"reason": "not yet", "strict": True})
        ],
        "6: All four results [outline]": [
            ("xfail", {"reason": "no outline", "strict": True})
        ],
        "38: HTML only [html]": [("xfail", {"reason": "no pages", "strict": True})],
        "45: One-liner only [oneliner]": [],
    }


def test_unknown_expected_failure():
    with pytest.raises(ValueError, match="No such wiki test"):
        wikisyntax_test_cases(DATA, xfail={"All four result": "typo"})
    with pytest.raises(ValueError, match="No such wiki test"):
        wikisyntax_test_cases(DATA, xfail={("HTML only", "oneliner"): "no such flavor"})


@pytest.mark.parametrize("case", wikisyntax_test_cases(DATA))
def test_run(case):
    run_wikisyntax_test(case)
    assert case.req is None
    assert case.context is None


def test_failure_message():
    data = DATA.replace("<em>text</em>\n</p>", "<i>text</i>\n</p>")
    case = wikisyntax_test_cases(data, file="/some/tests.py")[0].values[0]
    with pytest.raises(pytest.fail.Exception) as excinfo:
        run_wikisyntax_test(case)
    message = str(excinfo.value)
    assert "========== expected: ==========\n<h1" in message
    assert "========== actual: ==========\n<h1" in message
    assert "========== wiki: ==========\n\n= Title =\n''text''\n" in message
    assert "-<i>text</i>\n+<em>text</em>\n" in message
    assert message.endswith('/some/tests.py:6: "All four results" (html flavor)')


def test_setup_and_teardown():
    calls = []

    def setup(tc):
        assert isinstance(tc.context, RenderingContext)
        assert tc.context.req is tc.req
        assert tc.context.resource == Resource("wiki", "WikiStart")
        assert tc.req.authname == "anonymous"
        assert "ANYTHING" in tc.req.perm
        assert "ANYTHING" in tc.context.perm("wiki", "Other")
        # the start page is there
        assert WikiPage.fetch("WikiStart").text == "--"
        calls.append(("setup", tc.title, tc.flavor))

    def teardown(tc):
        calls.append(("teardown", tc.title, tc.flavor))

    for param in wikisyntax_test_cases(DATA, setup, teardown=teardown)[4:]:
        run_wikisyntax_test(param.values[0])
        WikiPage.objects.all().delete()
    assert calls == [
        ("setup", "HTML only", "html"),
        ("teardown", "HTML only", "html"),
        ("setup", "One-liner only", "oneliner"),
        ("teardown", "One-liner only", "oneliner"),
    ]


def test_teardown_after_failure():
    calls = []
    data = DATA.replace("<strong>bold</strong>", "<b>bold</b>")
    case = wikisyntax_test_cases(data, teardown=calls.append)[-1].values[0]
    with pytest.raises(pytest.fail.Exception):
        run_wikisyntax_test(case)
    assert calls == [case]


def test_context():
    data = "=" * 30 + " Relative link\n[..]\n" + "-" * 30 + "\n"
    expected = (
        '<p>\n<a class="missing wiki" href="/wiki/{}" rel="nofollow">..</a>\n</p>\n'
    )

    case = wikisyntax_test_cases(
        data + expected.format("Main"), context=("wiki", "Main/Sub")
    )[0].values[0]
    run_wikisyntax_test(case)

    # a context made beforehand is used as is
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "wiki", "Other/Sub")
    WikiPage.objects.all().delete()
    case = wikisyntax_test_cases(data + expected.format("Other"), context=context)[
        0
    ].values[0]
    run_wikisyntax_test(case)


def test_configuration_of_the_tests():
    from tracjo.core.config import config

    def setup(tc):
        assert config.get("intertrac", "t") == "trac"
        assert config.get("intertrac", "th.url") == "http://trac-hacks.org"
        assert "rfc-2396.compatible" in config.getlist("wiki", "safe_schemes")

    run_wikisyntax_test(wikisyntax_test_cases(DATA, setup)[-1].values[0])


def test_mock_perm():
    perm = MockPerm()
    assert "TRAC_ADMIN" in perm
    assert perm.has_permission("WIKI_VIEW", "wiki", "WikiStart")
    assert perm("wiki", "WikiStart") is perm
    assert perm(Resource("wiki", "WikiStart")) is perm
    perm.require("WIKI_DELETE")
    perm.assert_permission("WIKI_DELETE", Resource("wiki", "WikiStart"))
    assert perm.do_not_call_in_templates
