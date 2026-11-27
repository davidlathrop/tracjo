"""Logging in and out (``LoginModuleTestCase`` of ``trac/web/tests/auth.py``).

Trac's login module keeps its own authentication cookies; Tracjo logs
users in with Django's authentication, whose session cookie replaces them,
so the tests of Trac checking the ``auth_cookie`` table check here what a
client sees. Two tests of Trac are not ported, by design:

- ``test_login_no_username``: Trac's ``/login`` only works behind a web
  server that authenticates it, and is an error otherwise; Tracjo's is a
  login form, which the web server may protect as well
  (``LoginModule``, ``docs/DEPLOYMENT.md``).
- ``test_already_logged_in_different_user``: when the web server
  authenticates a logged-in user as someone else, Django's
  ``RemoteUserMiddleware`` logs the new user in, as Trac's pages do;
  only Trac's ``/login`` refuses ("Already logged in as ...").
"""

import pytest
from django.contrib.auth import authenticate

from tracjo.accounts.backends import RemoteUserBackend
from tracjo.accounts.middleware import AUTH_IP_KEY
from tracjo.accounts.models import User
from tracjo.core.config import config

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.accounts.tests.urls")]


@pytest.fixture
def joe():
    return User.objects.create_user("joe", password="secret")


def whoami(client):
    return client.get("/prefs").json()["authname"]


# -- authentication


def test_anonymous_access(client):
    assert whoami(client) == "anonymous"


def test_unknown_cookie_access(client, settings):
    client.cookies[settings.SESSION_COOKIE_NAME] = "123"
    assert whoami(client) == "anonymous"


# -- login


def test_login_form(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert b'name="username"' in response.content
    assert b'name="password"' in response.content
    assert b"csrfmiddlewaretoken" in response.content


def test_login_and_logout_urls_accept_a_trailing_slash(client, joe):
    assert client.get("/login/").status_code == 200
    client.force_login(joe)
    assert client.post("/logout/").status_code == 302


def test_login(client, joe):
    response = client.post("/login", {"username": "joe", "password": "secret"})
    assert response.status_code == 302
    assert response.url == "/"
    assert whoami(client) == "joe"
    assert client.session[AUTH_IP_KEY] == "127.0.0.1"


def test_login_with_wrong_password(client, joe):
    response = client.post("/login", {"username": "joe", "password": "wrong"})
    assert response.status_code == 200
    assert b"system-message" in response.content
    assert whoami(client) == "anonymous"


def test_login_returns_to_the_referring_page(client, joe):
    response = client.get("/login", headers={"referer": "http://testserver/wiki/Page"})
    assert b'name="next" value="http://testserver/wiki/Page"' in response.content
    response = client.post(
        "/login",
        {
            "username": "joe",
            "password": "secret",
            "next": "http://testserver/wiki/Page",
        },
    )
    assert response.url == "http://testserver/wiki/Page"


@pytest.mark.parametrize(
    "referer",
    [
        "http://evil.example.org/wiki/Page",  # another site
        "http://testserver/login",  # would loop
        "http://testserver/logout/",
    ],
)
def test_login_ignores_unsuitable_referers(client, joe, referer):
    response = client.get("/login", headers={"referer": referer})
    assert b'name="next" value=""' in response.content


def test_login_does_not_redirect_to_another_site(client, joe):
    response = client.post(
        "/login",
        {"username": "joe", "password": "secret", "next": "http://evil.example.org/"},
    )
    assert response.url == "/"


def test_login_honours_trac_s_referer_argument(client, joe):
    # Trac's links to authenticated feeds are /login?referer=<feed>.
    feed = "/timeline?format=rss"
    response = client.get("/login", {"referer": feed})
    assert b'name="next" value="/timeline?format=rss"' in response.content
    response = client.post(
        "/login", {"username": "joe", "password": "secret", "referer": feed}
    )
    assert response.url == feed
    # Already logged in, the feed reader goes straight to the feed.
    response = client.get("/login", {"referer": feed})
    assert response.status_code == 302
    assert response.url == feed
    # Not to another site, though.
    response = client.get("/login", {"referer": "http://evil.example.org/"})
    assert response.url == "/"


def test_logout_honours_trac_s_referer_argument(client, joe):
    client.force_login(joe)
    response = client.post("/logout", {"referer": "/roadmap"})
    assert response.url == "/roadmap"


def test_login_when_already_logged_in(client, joe):
    client.force_login(joe)
    response = client.get("/login", headers={"referer": "http://testserver/timeline"})
    assert response.status_code == 302
    assert response.url == "http://testserver/timeline"


def test_ignore_auth_case(client, joe):
    assert authenticate(username="JOE", password="secret") is None
    config.set("trac", "ignore_auth_case", "true")
    config.save()
    assert authenticate(username="JOE", password="secret") == joe
    client.post("/login", {"username": "Joe", "password": "secret"})
    assert whoami(client) == "joe"


def test_inactive_user_cannot_log_in(client, joe):
    joe.is_active = False
    joe.save()
    client.post("/login", {"username": "joe", "password": "secret"})
    assert whoami(client) == "anonymous"


# -- logout


def test_logout_requires_post(client, joe):
    client.force_login(joe)
    assert client.get("/logout").status_code == 405
    assert whoami(client) == "joe"


def test_logout(client, joe):
    client.force_login(joe)
    response = client.post("/logout")
    assert response.status_code == 302
    assert response.url == "/"
    assert whoami(client) == "anonymous"


def test_logout_not_logged_in(client):
    response = client.post("/logout")  # this shouldn't raise an error
    assert response.status_code == 302
    assert whoami(client) == "anonymous"


def test_logout_returns_to_the_referring_page(client, joe):
    client.force_login(joe)
    response = client.post("/logout", headers={"referer": "http://testserver/roadmap"})
    assert response.url == "http://testserver/roadmap"


def test_logout_redirect_option(client, joe):
    config.set("metanav", "logout.redirect", "wiki/Goodbye")
    config.save()
    client.force_login(joe)
    response = client.post("/logout", headers={"referer": "http://testserver/roadmap"})
    assert response.url == "/wiki/Goodbye"

    config.set("metanav", "logout.redirect", "https://example.org/bye")
    config.save()
    client.force_login(joe)
    assert client.post("/logout").url == "https://example.org/bye"


# -- check_auth_ip


def test_check_auth_ip(client, joe):
    client.post("/login", {"username": "joe", "password": "secret"})
    assert client.get("/prefs", REMOTE_ADDR="10.0.0.9").json()["authname"] == "joe"

    config.set("trac", "check_auth_ip", "true")
    config.save()
    assert whoami(client) == "joe"
    assert (
        client.get("/prefs", REMOTE_ADDR="10.0.0.9").json()["authname"] == "anonymous"
    )
    # the session is gone for good
    assert whoami(client) == "anonymous"


# -- web server authentication


def test_remote_user_backend_creates_the_account(rf):
    backend = RemoteUserBackend()
    user = backend.authenticate(rf.get("/"), remote_user="Remote.User")
    assert user.username == "Remote.User"
    assert not user.has_usable_password()
    assert backend.authenticate(rf.get("/"), remote_user="Remote.User") == user
    assert User.objects.count() == 1


def test_remote_user_backend_honours_ignore_auth_case(rf):
    config.set("trac", "ignore_auth_case", "true")
    config.save()
    user = RemoteUserBackend().authenticate(rf.get("/"), remote_user="Remote.User")
    assert user.username == "remote.user"


def test_remote_user_login(client, settings):
    # what TRACJO_REMOTE_USER=1 configures
    middleware = list(settings.MIDDLEWARE)
    index = middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    middleware.insert(index + 1, "django.contrib.auth.middleware.RemoteUserMiddleware")
    settings.MIDDLEWARE = middleware
    settings.AUTHENTICATION_BACKENDS = [
        "tracjo.accounts.backends.RemoteUserBackend",
        *settings.AUTHENTICATION_BACKENDS,
    ]
    response = client.get("/prefs", REMOTE_USER="webuser")
    assert response.json()["authname"] == "webuser"
    assert User.objects.filter(username="webuser").exists()


def test_remote_user_login_persists_beyond_login(client, settings):
    """As with Trac, the web server need only authenticate /login: the user
    stays logged in on the pages it does not authenticate."""
    middleware = list(settings.MIDDLEWARE)
    index = middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    middleware.insert(
        index + 1, "django.contrib.auth.middleware.PersistentRemoteUserMiddleware"
    )
    settings.MIDDLEWARE = middleware
    settings.AUTHENTICATION_BACKENDS = [
        "tracjo.accounts.backends.RemoteUserBackend",
        *settings.AUTHENTICATION_BACKENDS,
    ]
    assert client.get("/login", REMOTE_USER="webuser").status_code == 302
    assert whoami(client) == "webuser"
    client.post("/logout")
    assert whoami(client) == "anonymous"
