"""Tests of the request API (Trac's ``trac/web/tests/api.py``).

Trac's ``Request`` is Django's request here, so the tests of what Django
does in its place are not ported: the request's ``repr``, reading the body
(``req.read``), parsing cookies, writing and sending the response
(``req.write``, ``req.send``: views return an ``HttpResponse``) and
redirecting (``req.redirect`` is ``return redirect(url)``, without Trac's
303 workaround for MSIE 9 and older). ``req.is_authenticated`` is Django's
``request.user.is_authenticated``; ``req.languages`` is Django's
negotiation of the ``Accept-Language`` header
(``get_language_from_request``, see ``test_middleware.py``). Django decodes
the query string, replacing invalid UTF-8, where Trac answers "400 Bad
Request"; and it removes non-printable characters from the names of
uploaded files, null bytes included, where Trac rejects them. Uploaded
files are Django's ``request.FILES``, not part of ``request.args``, so
``args.getfile`` and ``args.getfilelist`` do not exist. As in Trac, the
query string of a POST is ignored. No ``X-XSS-Protection`` header is sent:
browsers no longer have the filter Trac disables with it.
"""

from datetime import UTC, datetime
from hashlib import md5

import pytest
from django.http import Http404
from django.test import RequestFactory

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


def test_qs_str():
    args = parse_arg_list("k%C3%A9y=resum%C3%A9&r%C3%A9sum%C3%A9")
    assert isinstance(args[0][0], str)
    assert isinstance(args[0][1], str)
    assert args[0][0] == "kéy"
    assert args[0][1] == "resumé"
    assert isinstance(args[1][0], str)
    assert args[1][0] == "résumé"


def test_qs_str_with_prefix():
    """The leading `?` should be stripped from the query string."""
    args = parse_arg_list("?k%C3%A9y=resum%C3%A9&r%C3%A9sum%C3%A9")
    assert isinstance(args[0][0], str)
    assert isinstance(args[0][1], str)
    assert args[0][0] == "kéy"
    assert args[0][1] == "resumé"
    assert isinstance(args[1][0], str)
    assert args[1][0] == "résumé"


def test_qs_unicode():
    args = parse_arg_list("ké%3Dy=re%26su=mé&résu%26mé")
    assert isinstance(args[0][0], str)
    assert isinstance(args[0][1], str)
    assert args[0][0] == "ké=y"
    assert args[0][1] == "re&su=mé"
    assert isinstance(args[1][0], str)
    assert args[1][0] == "résu&mé"


def request_args(query_string):
    """The ``request.args`` of a GET request with `query_string`."""
    return MockRequest(path_info=f"/?{query_string}").args


@pytest.mark.django_db
def test_as_bool():
    args = request_args("arg1=0&arg2=1&arg3=yes&arg4=a&arg5=1&arg5=0")

    assert args.as_bool("arg0") is None
    assert args.as_bool("arg0", True) is True
    assert args.as_bool("arg1") is False
    assert args.as_bool("arg1", True) is False
    assert args.as_bool("arg2") is True
    assert args.as_bool("arg3") is True
    assert not args.as_bool("arg4")
    assert args.as_bool("arg4", True) is True
    assert args.as_bool("arg5") is True


@pytest.mark.django_db
def test_as_int():
    args = request_args("arg1=1&arg2=a&arg3=3&arg3=4")

    assert args.as_int("arg0") is None
    assert args.as_int("arg0", 2) == 2
    assert args.as_int("arg1") == 1
    assert args.as_int("arg1", 2) == 1
    assert args.as_int("arg1", min=2) == 2
    assert args.as_int("arg1", None, 2) == 2
    assert args.as_int("arg1", max=0) == 0
    assert args.as_int("arg1", None, max=0) == 0
    assert args.as_int("arg1", None, -1, 0) == 0
    assert args.as_int("arg2") is None
    assert args.as_int("arg2", 2) == 2
    assert args.as_int("arg3") == 3


@pytest.mark.django_db
def test_getbool():
    args = request_args("arg1=0&arg2=1&arg3=yes&arg4=a&arg5=1&arg5=0")

    assert args.getbool("arg0") is None
    assert args.getbool("arg0", True) is True
    assert args.getbool("arg1") is False
    assert args.getbool("arg1", True) is False
    assert args.getbool("arg2") is True
    assert args.getbool("arg3") is True
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg4")
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg4", True)
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg5")
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg5", True)


@pytest.mark.django_db
def test_getint():
    args = request_args("arg1=1&arg2=a&arg3=3&arg3=4")

    assert args.getint("arg0") is None
    assert args.getint("arg0", 2) == 2
    assert args.getint("arg1") == 1
    assert args.getint("arg1", 2) == 1
    assert args.getint("arg1", min=2) == 2
    assert args.getint("arg1", None, 2) == 2
    assert args.getint("arg1", max=0) == 0
    assert args.getint("arg1", None, max=0) == 0
    assert args.getint("arg1", None, -1, 0) == 0
    # Trac's test calls getbool here, as the following lines do.
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg2")
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg2", 2)
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg3")
    with pytest.raises(HTTPBadRequest):
        args.getbool("arg3", 2)
    with pytest.raises(HTTPBadRequest):
        args.getint("arg2")
    with pytest.raises(HTTPBadRequest):
        args.getint("arg3", 2)


# -- form data and invalid arguments

BOUNDARY = "_BOUNDARY_"


def post_form_data(form_data):
    """A POST request sending `form_data` (with ``%(boundary)s``) as
    ``multipart/form-data``."""
    form_data = (form_data % {"boundary": BOUNDARY}).encode("utf-8")
    return RequestFactory().generic(
        "POST",
        "/",
        form_data,
        content_type=f'multipart/form-data; boundary="{BOUNDARY}"',
    )


def assert_invalid_request_arguments(request):
    with pytest.raises(HTTPBadRequest) as excinfo:
        RequestArgs.from_request(request)["action"]
    assert str(excinfo.value) == "Invalid request arguments."


def test_qs_with_null_bytes_for_name():
    request = RequestFactory().get("/", QUERY_STRING="acti\x00n=fOO")
    assert_invalid_request_arguments(request)


def test_qs_with_null_bytes_for_value():
    request = RequestFactory().get("/", QUERY_STRING="action=f\x00O")
    assert_invalid_request_arguments(request)


def test_post_with_unnamed_value():
    """Django keeps the value whose name is empty and drops the one without
    a name, which Trac lists with the name `None`."""
    request = post_form_data(
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name="foo"\r\n'
        "\r\n"
        "named value\r\n"
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name=""\r\n'
        "\r\n"
        "name is empty\r\n"
        "--%(boundary)s\r\n"
        "Content-Disposition: form-data\r\n"
        "\r\n"
        "unnamed value\r\n"
        "--%(boundary)s--\r\n"
    )
    args = RequestArgs.from_request(request)

    assert args["foo"] == "named value"
    assert args == {"foo": "named value", "": "name is empty"}


def test_post_with_null_bytes_for_name():
    request = post_form_data(
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name="acti\x00n"\r\n'
        "\r\n"
        "new\r\n"
        "--%(boundary)s--\r\n"
    )
    assert_invalid_request_arguments(request)


def test_post_with_null_bytes_for_value():
    request = post_form_data(
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name="action"\r\n'
        "\r\n"
        "ne\x00w\r\n"
        "--%(boundary)s--\r\n"
    )
    assert_invalid_request_arguments(request)


def test_post_with_null_bytes_for_file_field_name():
    """Trac also rejects a null byte in the name of a file field."""
    request = post_form_data(
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name="attach\x00ment"; '
        'filename="thefile.txt"\r\n'
        "Content-Type: text/plain\r\n"
        "\r\n"
        "The file content.\r\n"
        "--%(boundary)s\r\n"
        'Content-Disposition: form-data; name="action"\r\n'
        "\r\n"
        "new\r\n"
        "--%(boundary)s--\r\n"
    )
    assert_invalid_request_arguments(request)


@pytest.mark.django_db
@pytest.mark.urls("tracjo.web.tests.urls")
def test_null_bytes_are_a_bad_request(client):
    response = client.get("/info?acti%00n=fOO")
    assert response.status_code == 400
    assert b"Invalid request arguments." in response.content


@pytest.mark.django_db
def test_qs_on_post():
    """Make sure req.args parsing is consistent even after the backwards
    incompatible change introduced in Python 2.6: the query string of a
    POST request is ignored."""
    assert MockRequest(path_info="/x?action=foo").args["action"] == "foo"
    request = MockRequest(
        path_info="/x?action=foo&q=1", method="POST", args={"action": "bar"}
    )
    assert request.args["action"] == "bar"
    assert "q" not in request.args


@pytest.mark.django_db
def test_request_args_of_a_get_request():
    request = MockRequest(path_info="/x?q=1&q=2&single=v")
    assert request.args.getlist("q") == ["1", "2"]
    assert request.args.get("single") == "v"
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


# Trac's RequestSendFileTestCase gives the options to the request, its
# RequestDispatcherTestCase sets them in the configuration, which is where
# `send_file` reads them.


@pytest.fixture
def text_file(tmp_path):
    path = tmp_path / "test.txt"
    path.write_bytes(b"contents\n")
    return path


def set_xsendfile(use_xsendfile, xsendfile_header):
    config.set("trac", "use_xsendfile", use_xsendfile)
    config.set("trac", "xsendfile_header", xsendfile_header)
    config.save()


def assert_sent_with_xsendfile(response, path, xsendfile_header):
    assert response.status_code == 200
    assert response["Content-Type"] == "text/plain"
    assert response[xsendfile_header] == str(path)
    if xsendfile_header != "X-Sendfile":
        assert "X-Sendfile" not in response
    assert not response.streaming
    assert response.content == b""


def assert_sent_without_xsendfile(response, xsendfile_header):
    assert response.status_code == 200
    assert response["Content-Type"] == "text/plain"
    assert response["Content-Length"] == str(len(b"contents\n"))
    assert xsendfile_header not in response
    assert "X-Sendfile" not in response
    assert b"".join(response.streaming_content) == b"contents\n"
    response.close()


@pytest.mark.django_db
def test_send_file_with_xsendfile_header(text_file):
    set_xsendfile(True, "X-Accel-Redirect")
    response = send_file(MockRequest(), str(text_file), "text/plain")
    assert_sent_with_xsendfile(response, text_file, "X-Accel-Redirect")


@pytest.mark.django_db
def test_send_file_with_xsendfile_and_empty_header(text_file):
    set_xsendfile(True, "")
    response = send_file(MockRequest(), str(text_file), "text/plain")
    assert_sent_without_xsendfile(response, "X-Sendfile")


@pytest.mark.django_db
def test_set_valid_xsendfile_header(text_file):
    """Send file using xsendfile header."""
    set_xsendfile(True, "X-Accel-Redirect")
    response = send_file(MockRequest(), str(text_file))
    assert_sent_with_xsendfile(response, text_file, "X-Accel-Redirect")


@pytest.mark.django_db
def test_set_invalid_xsendfile_header(text_file):
    """Not sent by xsendfile header because header is invalid."""
    set_xsendfile(True, "(X-SendFile)")
    response = send_file(MockRequest(), str(text_file))
    assert_sent_without_xsendfile(response, "(X-SendFile)")


@pytest.mark.django_db
def test_xsendfile_is_disabled(text_file):
    """Not sent by xsendfile header because xsendfile is disabled."""
    set_xsendfile(False, "X-SendFile")
    response = send_file(MockRequest(), str(text_file))
    assert_sent_without_xsendfile(response, "X-SendFile")
