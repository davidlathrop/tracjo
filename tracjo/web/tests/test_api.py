from datetime import UTC, datetime
from hashlib import md5

import pytest
from django.http import Http404

from tracjo.core.config import config
from tracjo.web.api import (
    HTTPBadRequest,
    HTTPForbidden,
    HTTPNotFound,
    RequestArgs,
    arg_list_to_args,
    check_modified,
    handled_by,
    handler_of,
    is_valid_default_handler,
    is_valid_header,
    is_xhr,
    parse_arg_list,
    send_file,
)
from tracjo.web.testing import MockRequest
from tracjo.web.tests.components import SampleModule

# -- request arguments (Trac's RequestArgs and parse_arg_list tests)


def test_parse_arg_list():
    assert parse_arg_list("") == []
    assert parse_arg_list("a=1&b=two+words&a=%C3%A9") == [
        ("a", "1"),
        ("b", "two words"),
        ("a", "é"),
    ]
    assert parse_arg_list("?flag&x=") == [("flag", ""), ("x", "")]
    assert parse_arg_list("=novalue") == []


def test_arg_list_to_args():
    args = arg_list_to_args([("a", "1"), ("b", "2"), ("a", "3"), ("a", "4")])
    assert args == {"a": ["1", "3", "4"], "b": "2"}
    assert isinstance(args, RequestArgs)


@pytest.fixture
def args():
    return arg_list_to_args(
        [("int", "42"), ("bool", "yes"), ("text", "x"), ("multi", "1"), ("multi", "2")]
    )


def test_get_returns_the_first_value(args):
    assert args.get("text") == "x"
    assert args.get("multi") == "1"
    assert args.getfirst("multi") == "1"
    assert args.get("missing") is None
    assert args.get("missing", "default") == "default"
    assert args["multi"] == ["1", "2"]


def test_getlist(args):
    assert args.getlist("multi") == ["1", "2"]
    assert args.getlist("text") == ["x"]
    assert args.getlist("missing") == []


def test_as_int_and_as_bool_are_lenient(args):
    assert args.as_int("int") == 42
    assert args.as_int("int", max=10) == 10
    assert args.as_int("text", 7) == 7
    assert args.as_int("missing") is None
    assert args.as_bool("bool") is True
    assert args.as_bool("text") is None
    assert args.as_bool("text", False) is False
    assert args.as_bool("missing", True) is True


def test_getint_and_getbool_are_strict(args):
    assert args.getint("int") == 42
    assert args.getint("int", min=50) == 50
    assert args.getint("missing", 3) == 3
    assert args.getbool("bool") is True
    assert args.getbool("missing") is None
    with pytest.raises(HTTPBadRequest, match="Invalid value for request argument"):
        args.getint("text")
    with pytest.raises(HTTPBadRequest) as excinfo:
        args.getbool("text")
    assert "<em>text</em>" in str(excinfo.value)
    with pytest.raises(HTTPBadRequest):
        args.getbool("multi")


def test_require(args):
    args.require("text")
    with pytest.raises(HTTPBadRequest, match="Missing request argument"):
        args.require("missing")


@pytest.mark.django_db
def test_request_args_merge_query_string_and_form_data():
    request = MockRequest(
        path_info="/x?q=1&q=2&shared=get",
        method="POST",
        args={"field": "v", "shared": "post"},
    )
    assert request.args.getlist("q") == ["1", "2"]
    assert request.args.get("field") == "v"
    assert request.args.getlist("shared") == ["get", "post"]
    assert "missing" not in request.args


# -- errors


def test_http_exceptions_format_their_detail():
    error = HTTPNotFound("No handler matched request to %s", "/nope")
    assert str(error) == error.message == "No handler matched request to /nope"
    assert isinstance(error, Http404)
    assert str(error.title) == "Not Found"
    assert str(HTTPBadRequest("bad").title) == "Bad Request"
    assert str(HTTPForbidden("no %s", "way")) == "no way"


# -- handlers


def test_handled_by_and_handler_of():
    @handled_by(SampleModule)
    def by_class(request): ...

    @handled_by("tracjo.web.tests.components.SampleModule")
    def by_path(request): ...

    def untagged(request): ...

    class ClassBased:
        handler = SampleModule

    def as_view(request): ...

    as_view.view_class = ClassBased

    assert handler_of(by_class) is SampleModule
    assert handler_of(by_path) is SampleModule
    assert handler_of(as_view) is SampleModule
    assert handler_of(untagged) is None


def test_is_valid_default_handler():
    class Valid:
        pass

    class Invalid:
        is_valid_default_handler = False

    assert is_valid_default_handler(Valid())
    assert not is_valid_default_handler(Invalid())
    assert not is_valid_default_handler(None)


@pytest.mark.django_db
def test_is_xhr():
    """Requests made by a script say so with ``X-Requested-With`` (Trac's
    ``req.is_xhr``)."""
    assert not is_xhr(MockRequest())
    assert is_xhr(MockRequest(headers={"X-Requested-With": "XMLHttpRequest"}))
    assert not is_xhr(MockRequest(headers={"X-Requested-With": "Other"}))


# -- headers


@pytest.mark.parametrize(
    ("name", "value", "valid"),
    [
        ("X-Frame-Options", "SAMEORIGIN", True),
        ("Strict-Transport-Security", "max-age=3600", True),
        ("X-Custom", None, True),
        ("X-Custom", "tab\tis fine", True),
        ("Content-Type", "text/html", False),
        ("ETag", "x", False),
        ("Bad Header", "x", False),
        ("", "x", False),
        ("X-Custom", "line\nbreak", False),
    ],
)
def test_is_valid_header(name, value, valid):
    assert is_valid_header(name, value) is valid


# -- conditional requests and files


@pytest.mark.django_db
def test_check_modified():
    when = datetime(2020, 1, 1, tzinfo=UTC)
    request = MockRequest()
    assert check_modified(request, when, "v1") is None
    etag = request.trac_etag
    assert etag == 'W/"anonymous/Wed, 01 Jan 2020 00:00:00 GMT/v1"'

    request = MockRequest(headers={"If-None-Match": etag})
    assert check_modified(request, when, "v1").status_code == 304
    # another variant, user or date is a different entity
    assert check_modified(request, when, "v2") is None
    assert check_modified(request, when.replace(year=2021), "v1") is None
    assert (
        check_modified(
            MockRequest(authname="joe", headers={"If-None-Match": etag}), when, "v1"
        )
        is None
    )
    # a list is digested
    assert check_modified(request, when, ["a", 1]) is None
    digest = md5(b"'a'1", usedforsecurity=False).hexdigest()
    assert request.trac_etag.endswith(f'/{digest}"')


@pytest.mark.django_db
def test_send_file(tmp_path):
    path = tmp_path / "hello.txt"
    path.write_text("hello")
    response = send_file(MockRequest(), str(path))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    assert b"".join(response.streaming_content) == b"hello"
    last_modified = response["Last-Modified"]

    response = send_file(
        MockRequest(headers={"If-Modified-Since": last_modified}), str(path)
    )
    assert response.status_code == 304

    response = send_file(MockRequest(), str(path), "application/x-custom")
    assert response["Content-Type"] == "application/x-custom"
    response.close()

    with pytest.raises(HTTPNotFound):
        send_file(MockRequest(), str(tmp_path / "missing.txt"))


@pytest.mark.django_db
def test_send_file_with_xsendfile(tmp_path):
    path = tmp_path / "hello.txt"
    path.write_text("hello")
    config.set("trac", "use_xsendfile", "true")
    config.save()
    response = send_file(MockRequest(), str(path))
    assert response["X-Sendfile"] == str(path)
    assert response.content == b""

    config.set("trac", "xsendfile_header", "X-Accel-Redirect")
    config.save()
    assert send_file(MockRequest(), str(path))["X-Accel-Redirect"] == str(path)

    # an invalid header name disables the feature
    config.set("trac", "xsendfile_header", "(invalid)")
    config.save()
    response = send_file(MockRequest(), str(path))
    assert b"".join(response.streaming_content) == b"hello"
