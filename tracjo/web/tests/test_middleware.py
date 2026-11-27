import pytest
from django.test.utils import override_script_prefix

from tracjo.accounts.models import User
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.web.main import RequestDispatcher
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
    info = client.post("/info?a=1", {"a": "2", "c": "3"}).json()
    assert info["args"] == {"a": ["1", "2"], "c": "3"}


def test_script_name_is_the_base_of_urls(client):
    with override_script_prefix("/trac/"):
        info = client.get("/info").json()
    assert info["href"] == "/trac/x"
    assert info["abs_href"] == "http://testserver/trac/x"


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


# -- response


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
    assert client.get("/no-such-page/").status_code == 404
    with override_script_prefix("/trac/"):
        assert client.get("/unhandled/")["Location"] == "/trac/unhandled"
