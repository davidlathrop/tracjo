"""Golden-file tests of the wiki syntax (ported from ``trac.wiki.test``).

Wiki syntax is specified by examples, in files or strings of this format::

    ============================== Title of the first test
    The '''wiki''' text
    ------------------------------
    <p>
    The <strong>wiki</strong> text
    </p>
    ------------------------------
    The <strong>wiki</strong> text
    ============================== Title of the second test
    ...

A line of at least 30 ``=`` followed by a title starts a test. Its sections
are separated by lines of 30 ``-``: the wiki text, then what is expected
from the HTML formatter, from the one-liner formatter, from the HTML
formatter preserving the line breaks, and from the outline formatter.
Sections left out or empty are not tested, and neither are the tests with
``SKIP`` or ``WONTFIX`` in their title.

Any app can test the syntax it adds to the wiki this way::

    import pytest
    from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

    def ticket_setup(tc):
        ...     # create what the wiki text refers to; tc.req, tc.context

    CASES = wikisyntax_test_cases(TICKET_TEST_CASES, ticket_setup, __file__)

    @pytest.mark.django_db
    @pytest.mark.parametrize("case", CASES)
    def test_wikisyntax(case):
        run_wikisyntax_test(case)

`wikisyntax_test_cases` is the counterpart of Trac's
``wikisyntax_test_suite``, with the same leading arguments. Components that
the tests need are enabled by a fixture of the test or by `setup`.
"""

import difflib
import io
import re
from pathlib import Path

import pytest

from tracjo.core.config import config
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.utils.text import strip_line_ws
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest

from .formatter import HtmlFormatter, InlineHtmlFormatter, OutlineFormatter

__all__ = [
    "MockPerm",
    "WikiTestCase",
    "run_wikisyntax_test",
    "wikisyntax_test_cases",
]

_ZWSP = chr(0x200B)


def _generate_html(context, text):
    return HtmlFormatter(context, text).generate()


def _generate_oneliner(context, text):
    return InlineHtmlFormatter(context, text).generate()


def _generate_escape_newlines(context, text):
    return HtmlFormatter(context, text).generate(escape_newlines=True)


def _generate_outline(context, text):
    out = io.StringIO()
    OutlineFormatter(context).format(text, out)
    return out.getvalue()


#: The formatter applied for each expected section of a test, in the order
#: of the sections.
FLAVORS = {
    "html": _generate_html,
    "oneliner": _generate_oneliner,
    "escape_newlines": _generate_escape_newlines,
    "outline": _generate_outline,
}


class WikiTestCase:
    """One wiki text and what one formatter is expected to make of it.

    While the test runs, `req` is the request (of an anonymous user who
    is allowed everything) and `context` the rendering context; the
    `setup` and `teardown` functions get the test case as argument.
    """

    def __init__(
        self,
        title,
        input,
        expected,
        file,
        line,
        flavor="html",
        setup=None,
        teardown=None,
        context=None,
    ):
        self.title = title
        self.input = input
        self.expected = expected
        self.file = file
        self.line = line
        self.flavor = flavor
        self._setup = setup
        self._teardown = teardown
        self._context = context
        self.req = None
        self.context = None

    def __repr__(self):
        return f"<{type(self).__name__} {self.id!r}>"

    @property
    def id(self):
        """The name of the test: the line, the title and the flavor."""
        return f"{self.line}: {self.title} [{self.flavor}]"

    def configure(self):
        """Set the configuration all wiki tests expect."""
        # -- intertrac support
        config.set("intertrac", "genshi.title", "Genshi's Trac")
        config.set("intertrac", "genshi.url", "https://genshi.edgewall.org")
        config.set("intertrac", "t", "trac")
        config.set("intertrac", "th.title", "Trac Hacks")
        config.set("intertrac", "th.url", "http://trac-hacks.org")
        # -- safe schemes
        config.set(
            "wiki",
            "safe_schemes",
            "data,file,ftp,http,https,svn,svn+ssh,"
            "rfc-2396.compatible,rfc-2396+under_score",
        )

    def setUp(self):
        from .models import WikiPage

        self.configure()
        self.req = MockRequest()
        self.req.perm = MockPerm()
        context = self._context
        if context:
            if isinstance(context, tuple):
                context = web_context(self.req, *context)
        else:
            context = web_context(self.req, "wiki", "WikiStart")
        self.context = context
        WikiPage.objects.create(
            name="WikiStart",
            version=1,
            time=datetime_now(utc),
            author="joe",
            text="--",
            comment="Entry page",
            readonly=0,
        )
        if self._setup:
            self._setup(self)

    def tearDown(self):
        try:
            if self._teardown:
                self._teardown(self)
        finally:
            self.req = self.context = None

    def generate(self):
        """Format the wiki text and return the result as the expected
        results are written: without zero-width spaces and trailing
        white space."""
        v = str(FLAVORS[self.flavor](self.context, self.input))
        v = v.replace("\r", "").replace(_ZWSP, "")  # FIXME: keep ZWSP
        return strip_line_ws(v, leading=False)

    def test(self):
        """Compare what the formatter produces with what is expected."""
        actual = self.generate()
        if actual != self.expected:
            pytest.fail(self.failure_message(actual), pytrace=False)

    def failure_message(self, actual):
        expected = self.expected.splitlines(keepends=True)
        actual = actual.splitlines(keepends=True)
        diff = "".join(difflib.unified_diff(expected, actual, "expected", "actual"))

        # Tip: sometimes, 'expected' and 'actual' differ only by
        #      whitespace, so it can be useful to visualize them, e.g.
        # expected = [line.replace(' ', '.') for line in expected]
        def info(name, text):
            return f"\n========== {name}: ==========\n{text}"

        msg = info("expected", "".join(expected))
        msg += info("actual", "".join(actual))
        msg += info("wiki", self.input)
        msg += info("diff", diff)
        return (
            f'{msg}\n\n{self.file}:{self.line}: "{self.title}" ({self.flavor} flavor)'
        )

    def run(self):
        """Run the test: `setUp`, `test`, `tearDown`."""
        try:
            self.setUp()
            self.test()
        finally:
            self.tearDown()


_title_re = re.compile("^({}.*)$".format("=" * 30), re.MULTILINE)
_separator = "-" * 30 + "\n"


def wikisyntax_test_cases(
    data=None, setup=None, file=None, teardown=None, context=None, xfail=None
):
    """Return the tests found in `data`, or in `file` if no data is given,
    as a list of parameters for ``pytest.mark.parametrize``. Each one is a
    `WikiTestCase` to give to `run_wikisyntax_test`.

    :param data: the text of the tests
    :param setup: a function called with the test case before each test,
        once the request and the rendering context are there
    :param file: the path of the file holding the tests. With `data`, it
        is the file the data comes from and only serves in messages.
    :param teardown: a function called with the test case after each test
    :param context: the rendering context of the tests, or the ``(realm,
        id)`` tuple of the resource it is for; ``('wiki', 'WikiStart')``
        by default
    :param xfail: the tests that are expected to fail, as a dict mapping a
        title, or a ``(title, flavor)`` tuple, to the reason. They are
        marked as strict expected failures: when one starts to pass, its
        entry has to go.
    """
    if not data:
        data = Path(file).read_text(encoding="utf-8")
    filename = str(file) if file else "<data>"
    xfail = dict(xfail or {})
    used = set()

    def marks(title, flavor):
        for key in ((title, flavor), title):
            if key in xfail:
                used.add(key)
                return [pytest.mark.xfail(reason=xfail[key], strict=True)]
        return []

    cases = []
    tests = _title_re.split(data)
    line = tests[0].count("\n") + 1
    for title, test in zip(tests[1::2], tests[2::2], strict=True):
        title_line = line
        line += test.count("\n")
        title = title.lstrip("=").strip()
        if not test or test == "\n":
            continue
        if "SKIP" in title or "WONTFIX" in title:
            continue
        blocks = test.split(_separator)
        if len(blocks) < 5:
            blocks.extend([None] * (5 - len(blocks)))
        input, page, oneliner, page_escape_nl, outline = blocks[:5]
        expected_results = (
            page,
            oneliner and oneliner[:-1],
            page_escape_nl,
            outline,
        )
        for flavor, expected in zip(FLAVORS, expected_results, strict=True):
            if expected:
                case = WikiTestCase(
                    title,
                    input,
                    expected,
                    filename,
                    title_line,
                    flavor,
                    setup,
                    teardown,
                    context,
                )
                cases.append(pytest.param(case, id=case.id, marks=marks(title, flavor)))

    unknown = set(xfail) - used
    if unknown:
        raise ValueError(f"No such wiki test in {filename}: {sorted(unknown, key=str)}")
    return cases


def run_wikisyntax_test(case):
    """Format the wiki text of a test case in its context and compare the
    result with what is expected. Needs the database."""
    case.run()
