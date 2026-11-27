"""The ``timeline:`` link resolver (``trac/timeline/tests/wikisyntax.py``)."""

import time

import pytest

from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db

TIMELINE_TEST_CASES = """
============================== timeline: link resolver
timeline:2008-01-29
timeline:2008-01-29T15:48
timeline:2008-01-29T15:48Z
timeline:2008-01-29T16:48+01
timeline:2008-01-0A
timeline:@datestr_libc@
------------------------------
<p>
<a class="timeline" href="/timeline?from=2008-01-29T00%3A00%3A00Z" title="See timeline at 2008-01-29T00:00:00Z">timeline:2008-01-29</a>
<a class="timeline" href="/timeline?from=2008-01-29T15%3A48%3A00Z&amp;precision=minutes" title="See timeline at 2008-01-29T15:48:00Z">timeline:2008-01-29T15:48</a>
<a class="timeline" href="/timeline?from=2008-01-29T15%3A48%3A00Z&amp;precision=minutes" title="See timeline at 2008-01-29T15:48:00Z">timeline:2008-01-29T15:48Z</a>
<a class="timeline" href="/timeline?from=2008-01-29T15%3A48%3A00Z&amp;precision=seconds" title="See timeline at 2008-01-29T15:48:00Z">timeline:2008-01-29T16:48+01</a>
<a class="timeline missing" title="&#34;2008-01-0A&#34; is an invalid date, or the date format is not known. Try &#34;YYYY-MM-DDThh:mm:ss±hh:mm&#34; instead.">timeline:2008-01-0A</a>
<a class="timeline missing" title="&#34;@datestr_libc@&#34; is an invalid date, or the date format is not known. Try &#34;YYYY-MM-DDThh:mm:ss±hh:mm&#34; instead.">timeline:@datestr_libc@</a>
</p>
------------------------------
"""  # noqa: E501

#: Not in Trac's tests: the query string and the fragment of a link, and
#: the precision of the hour.
MORE_TEST_CASES = """
============================== timeline: link resolver, query and fragment
[timeline:2008-01-29T15?max=5 The 29th]
[timeline:2008-01-29T15:48:12Z?ticket=on#here At that second]
------------------------------
<p>
<a class="timeline" href="/timeline?from=2008-01-29T15%3A00%3A00Z&amp;precision=hours&amp;max=5" title="See timeline at 2008-01-29T15:00:00Z">The 29th</a>
<a class="timeline" href="/timeline?from=2008-01-29T15%3A48%3A12Z&amp;precision=seconds&amp;ticket=on#here" title="See timeline at 2008-01-29T15:48:12Z">At that second</a>
</p>
------------------------------
"""  # noqa: E501


def _test_cases():
    datestr_libc = time.strftime("%x", (2013, 10, 24, 0, 0, 0, 0, 0, -1))
    test_cases = TIMELINE_TEST_CASES.replace("@datestr_libc@", datestr_libc)
    return wikisyntax_test_cases(test_cases + MORE_TEST_CASES, file=__file__)


@pytest.mark.parametrize("case", _test_cases())
def test_wikisyntax(case):
    run_wikisyntax_test(case)
