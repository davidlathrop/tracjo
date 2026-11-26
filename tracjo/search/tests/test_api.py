import pytest

from tracjo.accounts.models import User
from tracjo.search.api import search_to_q, search_to_regexps, shorten_result


@pytest.mark.django_db
def test_search_to_q():
    User.objects.create(username="alpha", name="First one", email="a@example.org")
    User.objects.create(username="beta", name="Second ONE", email="b@example.org")
    User.objects.create(username="gamma", name="100% other")

    def search(*terms):
        q = search_to_q(["username", "name", "email"], terms)
        return list(User.objects.filter(q).values_list("username", flat=True))

    assert search("one") == ["alpha", "beta"]
    assert search("one", "second") == ["beta"]
    assert search("one", "example", "ALPHA") == ["alpha"]
    assert search("nothing") == []
    # LIKE wildcards in a term are literal
    assert search("100%") == ["gamma"]
    assert search("_") == []


def test_search_to_regexps():
    regexps = search_to_regexps(["a.b", "C"])
    assert regexps[0].search("xA.By")
    assert not regexps[0].search("aXb")
    assert regexps[1].search("abc")


def test_shorten_result():
    assert shorten_result() == ""
    assert shorten_result("short text", ["text"]) == "short text"
    text = "a" * 100 + ". The keyword is here, " + "b" * 300
    excerpt = shorten_result(text, ["keyword"])
    assert excerpt.startswith("...  The keyword is here")
    assert excerpt.endswith(" ...")
    assert len(excerpt) < 320
    assert shorten_result(text, ["missing"]).endswith(" ...")
