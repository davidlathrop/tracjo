"""InterTrac links and their dispatcher (``trac/wiki/tests/intertrac.py``,
and the ``[[InterTrac]]`` cases of ``trac/wiki/tests/macros.py``)."""
# ruff: noqa: E501 - the test data is kept as it is in Trac

import pytest
from django.urls import resolve

from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.web.testing import MockRequest
from tracjo.wiki.intertrac import InterTracDispatcher, intertrac
from tracjo.wiki.models import WikiPage
from tracjo.wiki.testing import MockPerm, run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db


def _dispatch(wikitext, perm=None):
    path = "/intertrac/" + wikitext
    match = resolve(path)
    assert match.func is intertrac
    req = MockRequest(path_info=path)
    req.perm = perm or MockPerm()
    return match.func(req, *match.args, **match.kwargs)


def _assert_dispatch(wikitext, redirected):
    response = _dispatch(wikitext)
    assert response.status_code == 302
    url = response["Location"]
    assert type(url) is str
    assert url == redirected


def _save_wikipage(name, text="content\r\n"):
    page = WikiPage.fetch(name)
    page.text = text
    page.save_changes("john", "")
    return page


def test_normal():
    _save_wikipage("WikiStart", "content\r\n")
    _save_wikipage("WikiStart", "content\r\n" * 2)
    _assert_dispatch("WikiStart@1", "/wiki/WikiStart?version=1")


def test_with_ampersand_character():
    _save_wikipage("Page&Name")
    _save_wikipage("Page&mp;Name")
    _assert_dispatch("wiki:Page&Name", "/wiki/Page%26Name")
    _assert_dispatch("wiki:Page&amp;Name", "/wiki/Page%26amp%3BName")


def test_link_without_resolver_is_a_path():
    _assert_dispatch("roadmap", "/roadmap")
    _assert_dispatch("", "/")


def test_link_given_as_parameter():
    _save_wikipage("WikiStart")
    req = MockRequest(path_info="/intertrac/", args={"link": "wiki:WikiStart"})
    req.perm = MockPerm()
    response = intertrac(req, "")
    assert response["Location"] == "/wiki/WikiStart"


def test_external_link():
    _assert_dispatch("http://example.org/x", "http://example.org/x")


def test_resource_that_cannot_be_viewed():
    _save_wikipage("WikiStart")
    # an anonymous user without WIKI_VIEW
    perm = MockRequest().perm
    with pytest.raises(TracError) as excinfo:
        _dispatch("wiki:WikiStart", perm)
    assert str(excinfo.value) == (
        "Can't view wiki:\"WikiStart\". Resource doesn't exist or "
        "you don't have the required permission."
    )


def test_view(client):
    response = client.get("/intertrac/roadmap")
    assert response.status_code == 302
    assert response["Location"] == "/roadmap"
    assert client.get("/intertrac").status_code == 404


def test_view_of_disabled_component(client):
    registry.disable_component(InterTracDispatcher)
    assert client.get("/intertrac/roadmap").status_code == 404


def test_not_a_default_handler():
    from tracjo.web.api import is_valid_default_handler

    assert not is_valid_default_handler(InterTracDispatcher())


# == [[InterTrac]]


def intertrac_setup(tc):
    config.set("intertrac", "example", "example2")
    # Definition conflict with alias, but must not raise a TypeError.
    config.set("intertrac", "example.url", "http://example.org")


INTERTRAC_MACRO_TEST_CASES = """\
==============================
[[InterTrac]]
------------------------------
<p>
</p><table class="wiki intertrac"><tr><th><em>Prefix</em></th><th><em>Trac Site</em></th></tr><tr><td><strong>example</strong></td><td>Alias for <strong>example2</strong></td></tr><tr><td><a href="https://genshi.edgewall.org/timeline"><strong>genshi</strong></a></td><td><a href="https://genshi.edgewall.org">Genshi\'s Trac</a></td></tr><tr><td><strong>t</strong></td><td>Alias for <strong>trac</strong></td></tr><tr><td><a href="http://trac-hacks.org/timeline"><strong>th</strong></a></td><td><a href="http://trac-hacks.org">Trac Hacks</a></td></tr><tr><td><a href="https://trac.edgewall.org/timeline"><strong>trac</strong></a></td><td><a href="https://trac.edgewall.org">The Trac Project</a></td></tr></table><p>
</p>
"""


@pytest.mark.parametrize(
    "case",
    wikisyntax_test_cases(INTERTRAC_MACRO_TEST_CASES, intertrac_setup, __file__),
)
def test_intertrac_macro(case):
    run_wikisyntax_test(case)


def test_macro_description():
    dispatcher = InterTracDispatcher()
    assert list(dispatcher.get_macros()) == ["InterTrac"]
    assert dispatcher.get_macro_description("InterTrac") == (
        "messages",
        "Provide a list of known InterTrac prefixes.",
    )
