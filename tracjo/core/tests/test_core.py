"""``TracErrorTestCase`` of ``trac/tests/core.py`` (the tests of the
components are in ``test_components.py``) and the doctest of Trac's test
helper ``trac.test.Mock``, whose Tracjo counterpart is
`tracjo.versioncontrol.tests.helpers.Mock`."""

import doctest

from tracjo.core.exceptions import TracError
from tracjo.versioncontrol.tests import helpers

# -- Trac's TracErrorTestCase


def test_trac_error_init():
    e = TracError("the message", "the title", True)
    assert e.message == "the message"
    assert e.title == "the title"
    assert e.show_traceback


def test_trac_error_unicode():
    e = TracError("the message")
    assert str(e) == "the message"


# -- trac.test.Mock

#: The examples of the docstring of ``trac.test.Mock``.
MOCK_EXAMPLES = """
>>> mock = Mock(dict)
>>> mock['foo'] = 'bar'
>>> mock['foo']
'bar'

>>> mock = Mock(foo='bar')
>>> mock.foo
'bar'

>>> mock = Mock(add=lambda x,y: x+y)
>>> mock.add(1, 1)
2

>>> mock = Mock(dict, do=lambda x: 'going to the %s' % mock[x])
>>> mock['foo'] = 'bar'
>>> mock.do('foo')
'going to the bar'

>>> myvar = [None]
>>> mock = Mock(set=lambda x: myvar.__setitem__(0, x))
>>> mock.set(1)
>>> myvar[0]
1
"""


def test_mock_doctest():
    """Trac's examples run on Tracjo's `Mock`, and the doctest of the
    module defining it."""
    test = doctest.DocTestParser().get_doctest(
        MOCK_EXAMPLES, {"Mock": helpers.Mock}, "Mock", __file__, 0
    )
    runner = doctest.DocTestRunner()
    failures, tests = runner.run(test)
    assert (failures, tests) == (0, 14)
    failures, tests = doctest.testmod(helpers)
    assert failures == 0
    assert tests
