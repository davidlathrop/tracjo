"""Tests of the request processing around the views (Trac's
``trac/web/tests/main.py``, where Trac's ``RequestDispatcher`` does it).

Authentication is Django's (``AUTHENTICATION_BACKENDS`` and the
middleware of ``tracjo.accounts``): there is no ``IAuthenticator``
interface for the dispatcher to try. A request filter cannot answer the
request in Trac's way, by calling ``req.redirect`` (which raises
``RequestDone``) from ``post_process_request`` while an error is handled:
code that turns an error into a redirect is Django middleware, whose
``process_exception`` returns the redirect.
"""

import logging

import pytest
from django.test import Client
from django.test.utils import override_script_prefix

from tracjo.accounts.models import User
from tracjo.core.components import Component, registry
from tracjo.core.config import ConfigurationError, config
from tracjo.core.exceptions import TracError
from tracjo.perm.api import PermissionSystem
from tracjo.web.api import IRequestFilter
from tracjo.web.main import RequestDispatcher
from tracjo.web.testing import MockRequest
from tracjo.web.tests.components import RecordingFilter, SampleModule

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.web.tests.urls")]


@pytest.fixture
def joe():
    return User.objects.create(username="joe")


# -- request attributes


def test_request_attributes(client):
    info = client.get("/info?a=1&a=2&b=x").json()
    assert info == {
        "args": {"a": ["1", "2"], "b": "x"},
        "locale": "en",
        "lc_time": "en",
        "tz": "UTC",
        "href": "/x",
        "abs_href": "http://testserver/x",
    }


def test_post_arguments(client):
    """As in Trac, the arguments of a POST are those of its form."""
    info = client.post("/info?a=1", {"a": "2", "c": "3"}).json()
    assert info["args"] == {"a": "2", "c": "3"}


def test_script_name_is_the_base_of_urls(client):
    with override_script_prefix("/trac/"):
        info = client.get("/info").json()
    assert info["href"] == "/trac/x"
    assert info["abs_href"] == "http://testserver/trac/x"


@pytest.fixture
def base_url(client, settings):
    """The base URL of a request to a site mounted at ``/trac``, made with
    the given WSGI variables (Trac's ``req.base_url``, the base of
    ``request.abs_href``)."""
    settings.ALLOWED_HOSTS = ["example.org", "example.com", "localhost"]

    def base_url(secure=False, **environ):
        environ.setdefault("SERVER_NAME", "example.org")
        with override_script_prefix("/trac/"):
            return client.get("/base-url", secure=secure, **environ).content.decode()

    return base_url


def test_base_url(base_url):
    assert base_url() == "http://example.org/trac"


def test_base_url_host(base_url):
    assert base_url(SERVER_PORT="8080", HTTP_HOST="example.com") == (
        "http://example.com/trac"
    )


def test_base_url_nondefaultport(base_url):
    assert base_url(SERVER_PORT="8080") == "http://example.org:8080/trac"


def test_base_url_https(base_url):
    assert base_url(secure=True, SERVER_PORT="443") == "https://example.org/trac"


def test_base_url_https_host(base_url):
    assert base_url(secure=True, SERVER_PORT="443", HTTP_HOST="example.com") == (
        "https://example.com/trac"
    )


def test_base_url_https_nondefaultport(base_url):
    assert base_url(secure=True, SERVER_PORT="8443") == (
        "https://example.org:8443/trac"
    )


def test_base_url_proxy(base_url):
    assert base_url(HTTP_HOST="localhost", HTTP_X_FORWARDED_HOST="example.com") == (
        "http://localhost/trac"
    )


def test_base_url_option(client):
    config.set("trac", "base_url", "https://trac.example.org/project")
    config.save()
    assert client.get("/info").json()["abs_href"] == "http://testserver/x"
    config.set("trac", "use_base_url_for_redirect", "true")
    config.save()
    assert client.get("/info").json()["abs_href"] == (
        "https://trac.example.org/project/x"
    )


# -- language, date format and time zone


def test_language_from_the_browser(client):
    info = client.get("/info", headers={"accept-language": "fr,en;q=0.5"}).json()
    assert info["locale"] == "fr"
    assert info["lc_time"] == "fr"


def test_default_language_option(client):
    config.set("trac", "default_language", "de")
    config.save()
    info = client.get("/info", headers={"accept-language": "fr"}).json()
    assert info["locale"] == "de"


def test_language_preference(client, joe):
    joe.preferences.create(name="language", value="pt_BR")
    config.set("trac", "default_language", "de")
    config.save()
    client.force_login(joe)
    assert client.get("/info").json()["locale"] == "pt-br"


def test_unsupported_language_preference_is_ignored(client, joe):
    joe.preferences.create(name="language", value="xx_YY")
    client.force_login(joe)
    assert client.get("/info").json()["locale"] == "en"


def test_language_is_reset_between_requests(client):
    client.get("/info", headers={"accept-language": "fr"})
    assert client.get("/info").json()["locale"] == "en"


def test_date_format(client, joe):
    config.set("trac", "default_date_format", "iso8601")
    config.save()
    assert client.get("/info").json()["lc_time"] == "iso8601"
    joe.preferences.create(name="lc_time", value="locale")
    client.force_login(joe)
    assert client.get("/info").json()["lc_time"] == "en"
    joe.preferences.filter(name="lc_time").update(value="iso8601")
    assert client.get("/info").json()["lc_time"] == "iso8601"


def test_invalid_default_date_format_raises_exception(client):
    config.set("trac", "default_date_format", "ĭšo8601")

    assert config.get("trac", "default_date_format") == "ĭšo8601"
    with pytest.raises(ConfigurationError):
        _ = RequestDispatcher().default_date_format

    config.save()
    response = client.get("/info")
    assert response.status_code == 500
    assert b"Configuration Error" in response.content


def test_time_zone(client, joe):
    assert client.get("/info").json()["tz"] == "UTC"
    config.set("trac", "default_timezone", "Europe/Paris")
    config.save()
    assert client.get("/info").json()["tz"] == "Europe/Paris"
    joe.preferences.create(name="tz", value="Asia/Tokyo")
    client.force_login(joe)
    assert client.get("/info").json()["tz"] == "Asia/Tokyo"
    # an unknown zone falls back to the server's, as in Trac
    joe.preferences.filter(name="tz").update(value="No/Such_Zone")
    assert client.get("/info").json()["tz"] == "UTC"


# -- handlers


def test_view_without_handler(client):
    assert client.get("/unhandled").content == b"None"


def test_view_knows_its_handler(client):
    registry.enable_component(SampleModule)
    assert client.get("/handled").content == b"SampleModule"


def test_urls_of_a_disabled_component_do_not_exist(client):
    assert not registry.is_enabled(SampleModule)
    response = client.get("/handled")
    assert response.status_code == 404
    assert b"No handler matched request to /handled" in response.content


def test_default_handler(client):
    registry.enable_component(SampleModule)
    config.set("trac", "default_handler", "SampleModule")
    config.save()
    assert client.get("/").content == b"start page of SampleModule"


def test_default_handler_preference(client, joe):
    registry.enable_component(SampleModule)
    config.set("trac", "default_handler", "AboutModule")
    config.save()
    joe.preferences.create(name="default_handler", value="SampleModule")
    client.force_login(joe)
    assert client.get("/").content == b"start page of SampleModule"
    # an invalid preference falls back to the configured handler
    joe.preferences.filter(name="default_handler").update(value="LoginModule")
    assert b"About Trac" in client.get("/").content


def test_missing_default_handler_is_a_configuration_error(client):
    config.set("trac", "default_handler", "NoSuchModule")
    config.save()
    response = client.get("/")
    assert response.status_code == 500
    assert b"Configuration Error" in response.content
    assert b"NoSuchModule" in response.content


def test_invalid_default_handler_is_a_configuration_error(client):
    config.set("trac", "default_handler", "LoginModule")
    config.save()
    response = client.get("/")
    assert response.status_code == 500
    assert b"is not a valid default handler" in response.content


# -- request filters


@pytest.fixture
def recording_filter():
    registry.enable_component(RecordingFilter)
    registry.enable_component(SampleModule)
    config.set("trac", "request_filters", "RecordingFilter")
    config.save()
    return RecordingFilter()


def test_filters_see_the_handler(client, recording_filter):
    client.get("/handled")
    client.get("/unhandled")
    assert RecordingFilter().calls == [("pre", "SampleModule"), ("pre", None)]


def test_filters_can_change_template_data(client, recording_filter):
    response = client.get("/page")
    assert b"value=filtered" in response.content
    assert RecordingFilter().calls == [("pre", None), ("post", "test_page.html")]


def test_filters_are_called_when_the_view_fails(client, recording_filter):
    client.get("/trac-error")
    assert RecordingFilter().calls == [("pre", None), ("post", None)]


def test_filter_can_reject_a_handler(client):
    from tracjo.core.components import Component
    from tracjo.web.api import IRequestFilter

    class Rejecting(Component, IRequestFilter):
        def pre_process_request(self, request, handler):
            return None

    registry.enable_component(Rejecting)
    registry.enable_component(SampleModule)
    assert client.get("/handled").status_code == 404
    assert client.get("/unhandled").status_code == 200


def test_filters_are_ordered_by_the_option(recording_filter):
    from tracjo.core.components import Component
    from tracjo.web.api import IRequestFilter

    class Other(Component, IRequestFilter):
        pass

    # only the two filters of the test
    for cls in registry.implementations(IRequestFilter):
        if cls is not RecordingFilter:
            registry.disable_component(cls)
    registry.enable_component(Other)
    dispatcher = RequestDispatcher()
    assert [type(f).__name__ for f in dispatcher.filters] == [
        "RecordingFilter",
        "Other",
    ]
    config.set("trac", "request_filters", "Other, RecordingFilter")
    assert [type(f).__name__ for f in dispatcher.filters] == [
        "Other",
        "RecordingFilter",
    ]


def only_filters(*filter_classes):
    """Enable the request filters given, and no other."""
    for cls in registry.implementations(IRequestFilter):
        if cls not in filter_classes:
            registry.disable_component(cls)
    for cls in filter_classes:
        registry.enable_component(cls)


def test_pre_process_request_trac_error_raises_http_internal_server_error(client):
    """TracError in pre_process_request is trapped and an
    HTTPInternalServerError is raised.
    """

    class RequestFilter(Component, IRequestFilter):
        def pre_process_request(self, request, handler):
            raise TracError("Raised in pre_process_request")

        def post_process_request(self, request, template, data, metadata):
            return template, data, metadata

    only_filters(RequestFilter)
    registry.enable_component(SampleModule)
    response = client.get("/handled")
    assert response.status_code == 500
    assert b"<h1>Trac Error</h1>" in response.content
    assert b'<p class="message">Raised in pre_process_request</p>' in response.content


def raise_in_view(exc_type):
    return Client(raise_request_exception=False).get(
        "/raise-exception", {"type": exc_type}
    )


def test_permission_error_raises_http_forbidden():
    """PermissionDenied in the view is trapped and an HTTPForbidden error
    is raised.
    """
    response = raise_in_view("permission")
    assert response.status_code == 403
    assert b"<h1>Error: Forbidden</h1>" in response.content
    assert (
        b'<p class="message">Raised in process_request privileges are required '
        b"to perform this operation. You don&#x27;t have the required "
        b"permissions.</p>"
    ) in response.content


def test_resource_not_found_raises_http_not_found():
    """ResourceNotFound error in the view is trapped and an HTTPNotFound
    error is raised.
    """
    response = raise_in_view("resource")
    assert response.status_code == 404
    assert b"<h1>Trac Error</h1>" in response.content
    assert b'<p class="message">Raised in process_request</p>' in response.content


def test_process_request_trac_error_raises_http_internal_server_error():
    """TracError in the view is trapped and an HTTPInternalServerError is
    raised.
    """
    response = raise_in_view("trac")
    assert response.status_code == 500
    assert b"<h1>Trac Error</h1>" in response.content
    assert b'<p class="message">Raised in process_request</p>' in response.content


def test_not_implemented_error_raises_http_internal_server_error():
    """NotImplementedError in the view is trapped and an
    HTTPInternalServerError is raised.
    """
    response = raise_in_view("notimplemented")
    assert response.status_code == 500
    assert b"<h1>Not Implemented Error</h1>" in response.content
    assert b'<p class="message">Raised in process_request</p>' in response.content


@pytest.fixture
def post_process_filters():
    """Trac's ``PostProcessRequestTestCase``: two filters, one returning
    ``(template, data)``, the other ``(template, data, metadata)``."""

    class RequestFilterReturns2Args(Component, IRequestFilter):
        def post_process_request(self, request, template, data, metadata):
            if metadata is not None:
                metadata["text"] = True
            return template, data

    class RequestFilterReturns3Args(Component, IRequestFilter):
        def post_process_request(self, request, template, data, metadata):
            if metadata is not None:
                metadata["domain"] = "en_US"
            return template, data, metadata

    only_filters(RequestFilterReturns2Args, RequestFilterReturns3Args)
    return RequestDispatcher(), MockRequest()


def test_post_process_request_error_handling(post_process_filters):
    """The post_process_request methods are called with a triple of
    `None` values when an exception is raised in process_request or
    post_process_request, or an empty response is returned by
    process_request.
    """
    request_dispatcher, req = post_process_filters
    args = (None,) * 3
    resp = request_dispatcher.post_process_request(req, *args)
    assert len(request_dispatcher.filters) == 2
    assert resp == (None, None, None)


def test_post_process_request_with_2_args(post_process_filters):
    request_dispatcher, req = post_process_filters
    args = ("template.html", {})
    resp = request_dispatcher.post_process_request(req, *args)
    assert len(request_dispatcher.filters) == 2
    assert len(resp) == 3
    assert len(resp[2]) == 2
    assert resp[2]["domain"] == "en_US"
    assert resp[2]["text"] is True


def test_post_process_request_with_3_args(post_process_filters):
    request_dispatcher, req = post_process_filters
    args = ("template.html", {}, {"content_type": "text/html"})
    resp = request_dispatcher.post_process_request(req, *args)
    assert len(request_dispatcher.filters) == 2
    assert len(resp) == 3
    assert resp[2]["content_type"] == "text/html"
    assert resp[2]["domain"] == "en_US"
    assert resp[2]["text"] is True
    assert resp == args


def test_filters_get_none_values_when_the_view_fails():
    """What can be ported of Trac's ``test_redirect_on_permission_error``:
    after the view raised an error, the filters are called with a triple
    of `None` values."""

    class RecordingErrors(Component, IRequestFilter):
        calls = []

        def post_process_request(self, request, template, data, metadata):
            self.calls.append((template, data, metadata))
            return template, data, metadata

    only_filters(RecordingErrors)
    assert raise_in_view("permission").status_code == 403
    assert RecordingErrors.calls == [(None, None, None)]


# -- response


def test_hdfdump(client):
    only_filters()  # filters would add their own data
    PermissionSystem().grant_permission("anonymous", "TRAC_ADMIN")
    response = client.get("/template-data", {"hdfdump": "1"})
    assert b"{'name': 'value'}" in response.content
    assert b"'template': 'test_page.html'" in response.content
    assert response["Content-Type"] == "text/plain;charset=utf-8"


def test_hdfdump_requires_trac_admin(client):
    response = client.get("/template-data", {"hdfdump": "1"})
    assert response.status_code == 403
    assert b"TRAC_ADMIN privileges are required" in response.content


def set_configurable_headers():
    # Reserved headers not allowed.
    config.set("http-headers", "Content-Type", "not-allowed")
    # Control code not allowed.
    config.set("http-headers", "X-Custom-1", "\x00custom1")
    # Many special characters allowed in header name.
    config.set("http-headers", "Custom2-!#$%&'*+.^_`|~", "custom2")
    # Some special characters not allowed in header name.
    config.set("http-headers", "X-Custom-(3)", "custom3")
    config.save()


def assert_configurable_headers(response, caplog):
    assert response.get("Content-Type") != "not-allowed"
    assert "x-custom-1" not in response
    assert response["custom2-!#$%&'*+.^_`|~"] == "custom2"
    assert "x-custom-(3)" not in response
    prefix = "[http-headers] invalid headers are ignored: "
    (message,) = [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and r.getMessage().startswith(prefix)
    ]
    # Trac lists them in the order of trac.ini; the configuration stored in
    # the database has no order.
    assert sorted(message.removeprefix(prefix).split(", ")) == [
        "'content-type': 'not-allowed'",
        "'x-custom-(3)': 'custom3'",
        "'x-custom-1': '\\x00custom1'",
    ]


def test_send_configurable_headers(client, caplog):
    set_configurable_headers()
    response = client.post("/unhandled")
    assert response.status_code == 200
    assert_configurable_headers(response, caplog)


def test_send_error_configurable_headers(client, caplog):
    set_configurable_headers()
    response = client.post("/trac-error")
    assert response.status_code == 500
    assert_configurable_headers(response, caplog)


def test_send_configurable_headers_no_override(client):
    """Headers in request not overridden by configurable headers."""
    config.set("http-headers", "X-XSS-Protection", "1; mode=block")
    config.save()

    response = client.get("/xss-protection")
    assert response["X-XSS-Protection"] == "1; mode=block"

    response = client.post("/xss-protection")
    assert response["X-XSS-Protection"] == "0"


def test_configurable_headers(client):
    config.set("http-headers", "X-Custom", "custom value")
    config.set("http-headers", "Content-Type", "text/evil")
    config.set("http-headers", "Bad Name", "x")
    config.save()
    response = client.get("/unhandled")
    assert response["X-Custom"] == "custom value"
    assert response["Content-Type"].startswith("text/html")
    assert "Bad Name" not in response


def test_entity_tag(client):
    response = client.get("/conditional")
    assert response.status_code == 200
    etag = response["ETag"]
    assert etag.startswith('W/"anonymous/')
    response = client.get("/conditional", headers={"if-none-match": etag})
    assert response.status_code == 304
    assert response.content == b""


def test_no_redirect_when_a_view_answers_not_found(client):
    """A 404 from a view that serves the URL is not a reason to redirect."""
    response = client.get("/not-found/")
    assert response.status_code == 404


def test_trailing_slash_redirects_to_the_canonical_url(client):
    response = client.get("/unhandled/?x=1")
    assert response.status_code == 301
    assert response["Location"] == "/unhandled?x=1"
    # as in Trac, whether or not the URL without the slash exists
    response = client.get("/no-such-page/")
    assert response.status_code == 301
    assert response["Location"] == "/no-such-page"
    with override_script_prefix("/trac/"):
        assert client.get("/unhandled/")["Location"] == "/trac/unhandled"
