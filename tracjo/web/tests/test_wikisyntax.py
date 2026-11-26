"""The ``htdocs:`` link resolver (``trac/web/tests/wikisyntax.py``)."""

import pytest

from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db

TEST_CASES = """
============================== htdocs: links resolver
htdocs:release-1.0.tar.gz

[htdocs:release-1.0.tar.gz Release 1.0]
------------------------------
<p>
<a href="/chrome/site/release-1.0.tar.gz">htdocs:release-1.0.tar.gz</a>
</p>
<p>
<a href="/chrome/site/release-1.0.tar.gz">Release 1.0</a>
</p>
------------------------------
"""


@pytest.mark.parametrize("case", wikisyntax_test_cases(TEST_CASES, file=__file__))
def test_wikisyntax(case):
    run_wikisyntax_test(case)
