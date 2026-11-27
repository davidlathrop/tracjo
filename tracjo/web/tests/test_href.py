"""Tests of the URL builder `tracjo.core.href.Href` (Trac's
``trac/web/tests/href.py``; its doctests run in
``tracjo/core/tests/test_resource.py``)."""

import pytest
from django.template import Context, Template

from tracjo.core.href import Href


def test_non_empty_base():
    """Build URLs with a non-empty base."""
    href = Href("/base")
    assert href() == "/base"
    assert href("/") == "/base"
    assert href("sub") == "/base/sub"
    assert href("/sub/") == "/base/sub"
    assert href("sub", "other") == "/base/sub/other"
    assert href("sub", None, "other") == "/base/sub/other"
    assert href("sub", "", "other") == "/base/sub/other"
    assert href("sub", "", "", "other") == "/base/sub/other"
    assert href("", "sub", "other") == "/base/sub/other"
    assert href("sub", "other", "") == "/base/sub/other/"
    assert href("with special&chars") == "/base/with%20special%26chars"
    assert href("page", param="value", other="other value", more=None) in [
        "/base/page?param=value&other=other+value",
        "/base/page?other=other+value&param=value",
    ]
    assert href("page", param=["multiple", "values"]) == (
        "/base/page?param=multiple&param=values"
    )

    assert href + "/path/to/file/" == "/base/path/to/file/"
    assert href + "path/to/file" == "/base/path/to/file"
    assert href + "" == "/base"


def test_base_with_trailing_slash():
    """Build URLs with a base with a trailing slash."""
    href = Href("/base/")
    assert href() == "/base"
    assert href("/") == "/base"
    assert href("sub") == "/base/sub"
    assert href("/sub/") == "/base/sub"

    assert href + "/path/to/file/" == "/base/path/to/file/"
    assert href + "path/to/file" == "/base/path/to/file"
    assert href + "" == "/base"


def test_empty_base():
    """Build URLs with an empty base."""
    href = Href("")
    assert href() == "/"
    assert href("/") == "/"
    assert href("sub") == "/sub"
    assert href("/sub/") == "/sub"
    assert href("sub", "other") == "/sub/other"
    assert href("sub", None, "other") == "/sub/other"
    assert href("sub", "", "other") == "/sub/other"
    assert href("sub", "", "", "other") == "/sub/other"
    assert href("", "sub", "other") == "/sub/other"
    assert href("sub", "other", "") == "/sub/other/"
    assert href("with special&chars") == "/with%20special%26chars"
    assert href("page", param="value", other="other value", more=None) in [
        "/page?param=value&other=other+value",
        "/page?other=other+value&param=value",
    ]
    assert href("page", param=["multiple", "values"]) == (
        "/page?param=multiple&param=values"
    )

    assert href + "/path/to/file/" == "/path/to/file/"
    assert href + "path/to/file" == "/path/to/file"
    assert href + "" == "/"
    assert href + "?name=val" == "/?name=val"


def test_params_subclasses():
    """Parameters passed using subclasses of dict, list and tuple."""

    class MyDict(dict):
        pass

    class MyList(list):
        pass

    class MyTuple(tuple):
        pass

    href = Href("/base")
    assert href(param=MyList(["test", "other"])) == "/base?param=test&param=other"
    assert href(param=MyTuple(["test", "other"])) == "/base?param=test&param=other"
    assert href(MyDict(param="value", other="other value")) in [
        "/base?param=value&other=other+value",
        "/base?other=other+value&param=value",
    ]
    assert href(MyList([("param", "value"), ("other", "other value")])) == (
        "/base?param=value&other=other+value"
    )
    assert href(MyTuple([("param", "value"), ("other", "other value")])) == (
        "/base?param=value&other=other+value"
    )


def test_add_unicode():
    href = Href("/base")
    assert href + "/päth/to/ /file/" == "/base/p%C3%A4th/to/%20/file/"
    assert href + "päth/to/ /file" == "/base/p%C3%A4th/to/%20/file"
    assert href + "?type=deféct&or&type=abc def" == (
        "/base?type=def%C3%A9ct&or&type=abc%20def"
    )
    assert href + "/päth/to/file/?type=deféct&or&type=abc def" == (
        "/base/p%C3%A4th/to/file/?type=def%C3%A9ct&or&type=abc%20def"
    )
    assert href + "päth/to/file?type=deféct&or&type=abc def" == (
        "/base/p%C3%A4th/to/file?type=def%C3%A9ct&or&type=abc%20def"
    )


@pytest.mark.django_db
def test_jinja2():
    """Trac's ticket #13244: ``${href()}`` in a template is the base URL.

    Templates are Django's, which call `Href` through the ``href`` and
    ``abs_href`` tags rather than as a variable."""
    from tracjo.web.testing import MockRequest

    request = MockRequest()
    request.abs_href = Href("http://localhost/base")
    context = Context({"request": request})

    template = Template('{% load trac %}<a href="{% abs_href %}">anchor</a>')
    assert template.render(context) == '<a href="http://localhost/base">anchor</a>'
    template = Template("{% load trac %}URL: {% abs_href %}")
    assert template.render(context) == "URL: http://localhost/base"
