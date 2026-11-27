import collections.abc
import doctest
import io

import pytest
from django.http import HttpResponse, StreamingHttpResponse

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource
from tracjo.mimeview import api
from tracjo.mimeview.api import (
    Content,
    IContentConverter,
    IHTMLPreviewAnnotator,
    IHTMLPreviewRenderer,
    ImageRenderer,
    LineNumberAnnotator,
    Mimeview,
    PlainTextRenderer,
    RenderingContext,
    content_to_unicode,
    ct_mimetype,
    detect_unicode,
    get_mimetype,
    is_binary,
)
from tracjo.utils.html import Markup, tag
from tracjo.web import context as web_context_module
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

# -- Trac's GetMimeTypeTestCase


def test_from_suffix_using_MIME_MAP():
    assert get_mimetype("README", None) == "text/plain"
    assert get_mimetype("README.txt", None) == "text/plain"


def test_from_suffix_using_mimetypes():
    accepted = ("image/png", "image/x-png")
    assert get_mimetype("doc/trac_logo.png", None) in accepted


def test_from_content_using_CONTENT_RE():
    assert (
        get_mimetype(
            "xxx",
            """
#!/usr/bin/python
# This is a python script
""",
        )
        == "text/x-python"
    )
    assert (
        get_mimetype(
            "xxx",
            """
#!/usr/bin/env python
# This is a python script
""",
        )
        == "text/x-python"
    )
    assert (
        get_mimetype(
            "xxx",
            """
#!/bin/ksh
# This is a shell script
""",
        )
        == "text/x-ksh"
    )
    assert (
        get_mimetype(
            "xxx",
            """
# -*- Python -*-
# This is a python script
""",
        )
        == "text/x-python"
    )
    assert (
        get_mimetype(
            "xxx",
            """
# -*- mode: ruby -*-
# This is a ruby script
""",
        )
        == "text/x-ruby"
    )
    assert get_mimetype("xxx", " " * 2000 + "# vim: ft=python") == "text/x-python"


def test_from_content_using_is_binary():
    assert get_mimetype("xxx", "abc\0xyz") == "application/octet-stream"


# -- Trac's MimeviewTestCase


@pytest.mark.django_db
def test_get_supported_conversions():
    class Converter0(Component, IContentConverter):
        def get_supported_conversions(self):
            yield "key0", "Format 0", "c0", "text/x-sample", "text/html", 8

        def convert_content(self, req, mimetype, content, key):
            return None

    class Converter2(Component, IContentConverter):
        def get_supported_conversions(self):
            yield "key2", "Format 2", "c2", "text/x-sample", "text/html", 2

        def convert_content(self, req, mimetype, content, key):
            return None

    class Converter1(Component, IContentConverter):
        def get_supported_conversions(self):
            yield "key1", "Format 1", "c1", "text/x-sample", "text/html", 4

        def convert_content(self, req, mimetype, content, key):
            return None

    for cls in (Converter0, Converter1, Converter2):
        registry.enable_component(cls)

    mimeview = Mimeview()
    conversions = mimeview.get_supported_conversions("text/x-sample")
    assert conversions[0].converter == Converter0()
    assert conversions[1].converter == Converter1()
    assert conversions[2].converter == Converter2()


# -- Trac's MimeviewConverterTestCase


@pytest.fixture
def in_mimetype():
    """Enable Trac's ``TestMimeviewConverter`` and return the MIME type
    it converts from."""

    class TestMimeviewConverter(Component, IContentConverter):
        in_mimetype = __name__ + ".TestMimeviewConverter"

        def get_supported_conversions(self):
            yield ("text", self.__module__, "txt", self.in_mimetype, "text/plain", 8)

        def convert_content(self, req, mimetype, content, key):
            if content == "iterable-bytes":

                def fn_bytes():
                    for _idx in range(256):
                        yield b"c" * 256

                return fn_bytes(), "text/plain"
            if content == "iterable-unicode":

                def fn_unicode():
                    for _idx in range(0x10000):
                        yield "ü"

                return fn_unicode(), "text/plain"
            if content == "bytes":
                return b"a" * 0x10000, "text/plain"
            if content == "unicode":
                return "Ü" * 0x10000, "text/plain"

    registry.enable_component(TestMimeviewConverter)
    return TestMimeviewConverter.in_mimetype


def _test_convert_content(in_mimetype, expected, content, iterable):
    mimeview = Mimeview()
    output = mimeview.convert_content(
        MockRequest(), in_mimetype, content, "text", iterable=iterable
    )
    content, ctype, ext = output
    if iterable:
        assert not isinstance(content, (str, bytes))
        assert isinstance(content, collections.abc.Iterable)
        join = "".join if isinstance(expected, str) else b"".join
        assert join(content) == expected
    else:
        assert type(content) is type(expected)
        assert content == expected
    assert ctype == "text/plain"
    assert ext == "txt"


@pytest.mark.django_db
def test_convert_content_iterable_bytes(in_mimetype):
    _test_convert_content(in_mimetype, b"c" * 0x10000, "iterable-bytes", False)


@pytest.mark.django_db
def test_convert_content_iterable_unicode(in_mimetype):
    _test_convert_content(in_mimetype, "ü" * 0x10000, "iterable-unicode", False)


@pytest.mark.django_db
def test_convert_content_bytes(in_mimetype):
    _test_convert_content(in_mimetype, b"a" * 0x10000, "bytes", False)


@pytest.mark.django_db
def test_convert_content_unicode(in_mimetype):
    _test_convert_content(in_mimetype, "Ü" * 0x10000, "unicode", False)


@pytest.mark.django_db
def test_convert_content_iterable_bytes_iterable(in_mimetype):
    _test_convert_content(in_mimetype, b"c" * 0x10000, "iterable-bytes", True)


@pytest.mark.django_db
def test_convert_content_iterable_unicode_iterable(in_mimetype):
    _test_convert_content(in_mimetype, "ü" * 0x10000, "iterable-unicode", True)


@pytest.mark.django_db
def test_convert_content_bytes_iterable(in_mimetype):
    _test_convert_content(in_mimetype, b"a" * 0x10000, "bytes", True)


@pytest.mark.django_db
def test_convert_content_unicode_iterable(in_mimetype):
    _test_convert_content(in_mimetype, "Ü" * 0x10000, "unicode", True)


def _test_send_converted(in_mimetype, expected, content, use_chunked_encoding):
    """Trac checks what the request sent before ``RequestDone`` was
    raised; here `send_converted` returns the response."""
    config.set(
        "trac", "use_chunked_encoding", "true" if use_chunked_encoding else "false"
    )
    mimeview = Mimeview()
    req = MockRequest()
    response = mimeview.send_converted(req, in_mimetype, content, "text")
    expected_bytes = expected.encode("utf-8") if isinstance(expected, str) else expected
    if use_chunked_encoding:
        assert isinstance(response, StreamingHttpResponse)
        assert "Content-Length" not in response.headers
        sent_bytes = b"".join(response.streaming_content)
    else:
        assert isinstance(response, HttpResponse)
        assert "Content-Length" in response.headers
        assert response.headers["Content-Length"] == str(len(expected_bytes))
        sent_bytes = response.content
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/plain"
    assert response.headers["Content-Disposition"] == "attachment; filename=file.txt"
    assert sent_bytes == expected_bytes


@pytest.mark.django_db
def test_send_converted_iterable_bytes(in_mimetype):
    _test_send_converted(in_mimetype, b"c" * 0x10000, "iterable-bytes", False)


@pytest.mark.django_db
def test_send_converted_iterable_unicode(in_mimetype):
    _test_send_converted(in_mimetype, "ü" * 0x10000, "iterable-unicode", False)


@pytest.mark.django_db
def test_send_converted_bytes(in_mimetype):
    _test_send_converted(in_mimetype, b"a" * 0x10000, "bytes", False)


@pytest.mark.django_db
def test_send_converted_unicode(in_mimetype):
    _test_send_converted(in_mimetype, "Ü" * 0x10000, "unicode", False)


@pytest.mark.django_db
def test_send_converted_iterable_bytes_chunked(in_mimetype):
    _test_send_converted(in_mimetype, b"c" * 0x10000, "iterable-bytes", True)


@pytest.mark.django_db
def test_send_converted_iterable_unicode_chunked(in_mimetype):
    _test_send_converted(in_mimetype, "ü" * 0x10000, "iterable-unicode", True)


@pytest.mark.django_db
def test_send_converted_bytes_chunked(in_mimetype):
    _test_send_converted(in_mimetype, b"a" * 0x10000, "bytes", True)


@pytest.mark.django_db
def test_send_converted_unicode_chunked(in_mimetype):
    _test_send_converted(in_mimetype, "Ü" * 0x10000, "unicode", True)


# -- Trac's MimeviewRenderTestCase


@pytest.mark.django_db
def test_plain_text_content():
    """Render simple plain text content."""
    mimeview = Mimeview()
    req = MockRequest()
    context = RenderingContext(Resource("wiki", "readme.txt"))
    context.req = req
    content = io.BytesIO(b"""\
Some text.
""")

    rendered = mimeview.render(context, "text/plain", content)

    assert str(rendered) == '<div class="code"><pre>Some text.\n</pre></div>'


# -- Trac's doctests of the module


@pytest.mark.django_db
def test_content_to_unicode():
    assert content_to_unicode("﻿No BOM! hé !", "") == "No BOM! h\xe9 !"
    assert (
        content_to_unicode(
            bytes([0xEF, 0xBB, 0xBF]) + b"No BOM! h" + bytes([0xC3, 0xA9]) + b" !", ""
        )
        == "No BOM! h\xe9 !"
    )


def test_rendering_context_doctests():
    """The doctests of ``RenderingContext`` (``child``, ``set_hints``,
    ``get_hint``, ``has_hint``), in `tracjo.web.context`."""
    failures, tests = doctest.testmod(web_context_module)
    assert tests > 0
    assert failures == 0


def test_rendering_context_is_reexported():
    from tracjo.web.context import RenderingContext as WebRenderingContext

    assert api.RenderingContext is WebRenderingContext
    assert "RenderingContext" in api.__all__


# -- not covered by Trac's tests: MIME types


@pytest.fixture
def no_pygments():
    """Disable the Pygments renderer, which knows many more MIME types
    and renders plain text too: the tests using this fixture give the
    same results whether or not Pygments is installed."""
    registry.disable_component("tracjo.mimeview.pygments.PygmentsRenderer")


def test_mime_map():
    assert api.MIME_MAP["py"] == api.MIME_MAP["python"] == "text/x-python"
    assert api.MIME_MAP["text/x-python"] == "text/x-python"
    assert api.MIME_MAP["C++"] == "text/x-c++src"
    assert api.MIME_MAP["sql"] == "text/x-sql"
    assert api.KNOWN_MIME_TYPES["text/x-diff"] == ["patch", "diff"]
    assert api.KNOWN_MIME_TYPES["text/x-rst"] == ["rst"]


def test_get_mimetype_from_patterns_and_bytes():
    import re

    patterns = {"text/plain": re.compile(r"README(?!\.rst)|COPYING.*")}
    assert get_mimetype("README.rst", None, mime_map_patterns=patterns) == "text/x-rst"
    assert get_mimetype("COPYING.py", None, mime_map_patterns=patterns) == "text/plain"
    assert get_mimetype("xxx", b"#!/usr/bin/env python\n") == "text/x-python"
    assert get_mimetype("xxx", b"\x00\x01\x02") == "application/octet-stream"
    assert get_mimetype("xxx", "no hint at all") is None
    assert get_mimetype("xxx", None, {"xxx": "text/x-sample"}) == "text/x-sample"


def test_ct_mimetype():
    assert ct_mimetype("text/x-python; charset=utf-8") == "text/x-python"
    assert ct_mimetype("text/plain") == "text/plain"
    assert ct_mimetype(None) == ""


def test_is_binary_and_detect_unicode():
    assert is_binary(b"abc\0xyz") is True
    assert is_binary("abc\0xyz") is True
    assert is_binary(b"abc") is False
    assert is_binary("x" * 1000 + "\0") is False  # past the first thousand
    assert is_binary(io.BytesIO(b"\0")) is False
    assert detect_unicode(b"\xff\xfe\x00a") == "utf-16-le"
    assert detect_unicode(b"\xfe\xffa\x00") == "utf-16-be"
    assert detect_unicode(b"\xef\xbb\xbfa") == "utf-8"
    assert detect_unicode(b"abc") is None
    # UTF-16 text is full of zeroes, but has a BOM
    assert is_binary("﻿abc".encode("utf-16-le")) is False


@pytest.mark.django_db
def test_mimeview_get_mimetype_and_charset(no_pygments):
    mimeview = Mimeview()
    assert mimeview.get_mimetype("file.py") == "text/x-python; charset=utf-8"
    assert mimeview.get_mimetype("COPYING") == "text/plain; charset=utf-8"
    assert mimeview.get_mimetype("README.rst") == "text/x-rst; charset=utf-8"
    assert mimeview.get_mimetype("file.ads") == "text/x-ada; charset=utf-8"
    assert mimeview.get_mimetype("file.ice") == "text/x-idl; charset=utf-8"
    assert mimeview.get_mimetype("xxx", "\0") == (
        "application/octet-stream; charset=utf-8"
    )
    assert mimeview.get_mimetype("xxx", "nothing") is None
    bom = "﻿abc".encode("utf-16-le")
    assert mimeview.get_mimetype("file.py", bom) == "text/x-python; charset=utf-16-le"

    assert mimeview.get_charset() == "utf-8"
    assert mimeview.get_charset(b"", "text/plain; charset=iso-8859-15") == "iso-8859-15"
    assert mimeview.get_charset(b"\xfe\xffabc") == "utf-16-be"
    assert mimeview.to_unicode(b"h\xe9", "text/plain; charset=iso-8859-1") == "h\xe9"
    assert mimeview.to_unicode(b"h\xc3\xa9") == "h\xe9"
    assert mimeview.to_unicode(b"h\xe9", charset="iso-8859-15") == "h\xe9"


@pytest.mark.django_db
def test_mimeview_options(no_pygments):
    config.set("trac", "default_charset", "iso-8859-15")
    config.set("mimeviewer", "mime_map", "text/x-sample:smp:sample, broken")
    config.set(
        "mimeviewer",
        "mime_map_patterns",
        r"text/x-sample:Sample.*, broken, text/x-bad:(, text/x-other:.*\.oth",
    )
    config.set("mimeviewer", "treat_as_binary", "text/x-other")
    mimeview = Mimeview()
    assert mimeview.get_mimetype("file.smp") == "text/x-sample; charset=iso-8859-15"
    assert mimeview.get_mimetype("sample") == "text/x-sample; charset=iso-8859-15"
    assert mimeview.get_mimetype("Samplefile.py").startswith("text/x-sample;")
    assert mimeview.get_mimetype("file.oth").startswith("text/x-other;")
    # the defaults of the option are replaced
    assert mimeview.get_mimetype("file.ads") != "text/x-ada; charset=iso-8859-15"
    assert sorted(mimeview.mime_map_patterns) == ["text/x-other", "text/x-sample"]
    assert mimeview.mime_map is mimeview.mime_map

    assert mimeview.is_binary(filename="file.oth") is True
    assert mimeview.is_binary("text/x-other; charset=utf-8") is True
    assert mimeview.is_binary("application/pdf") is False
    assert mimeview.is_binary(filename="file.py", content=b"print()") is False
    assert mimeview.is_binary(content=b"\0") is True
    assert mimeview.is_binary() is False


@pytest.mark.django_db
def test_mimeview_default_options():
    mimeview = Mimeview()
    assert mimeview.default_charset == "utf-8"
    assert mimeview.tab_width == 8
    assert mimeview.max_preview_size == 262144
    assert mimeview.treat_as_binary == [
        "application/octet-stream",
        "application/pdf",
        "application/postscript",
        "application/msword",
        "application/rtf",
    ]
    assert config.getlist("mimeviewer", "mime_map") == [
        "text/x-dylan:dylan",
        "text/x-idl:ice",
        "text/x-ada:ads:adb",
    ]
    assert config.getlist("mimeviewer", "mime_map_patterns") == [
        r"text/plain:README(?!\.rst)|INSTALL(?!\.rst)|COPYING.*"
    ]
    assert mimeview.is_binary("application/pdf") is True


@pytest.mark.django_db
def test_configured_modes_mapping(caplog):
    config.set(
        "mimeviewer",
        "sample_modes",
        "text/x-a:a:3, , text/x-b:b:high, text/x-c:c, text/x-d:d:9",
    )
    assert Mimeview().configured_modes_mapping("sample") == {
        "text/x-a": ("a", 3),
        "text/x-d": ("d", 9),
    }
    assert "Invalid mapping 'text/x-b:b:high'" in caplog.text
    assert "Invalid mapping 'text/x-c:c'" in caplog.text
    assert Mimeview().configured_modes_mapping("other") == {}


# -- not covered by Trac's tests: conversions


@pytest.mark.django_db
def test_convert_content_edge_cases(in_mimetype):
    mimeview = Mimeview()
    req = MockRequest()
    assert mimeview.convert_content(req, in_mimetype, "", "text") == (
        "",
        "text/plain;charset=utf-8",
        ".txt",
    )
    # the output MIME type selects the conversion as well as its key
    content, _ctype, ext = mimeview.convert_content(
        req, in_mimetype, "bytes", "text/plain"
    )
    assert (len(content), ext) == (0x10000, "txt")
    with pytest.raises(TracError) as excinfo:
        mimeview.convert_content(req, in_mimetype, "bytes", "pdf")
    assert str(excinfo.value) == (
        f"No available MIME conversions from {in_mimetype} to pdf"
    )
    # no converter can handle the content
    with pytest.raises(TracError):
        mimeview.convert_content(req, in_mimetype, "something else", "text")
    with pytest.raises(TracError):
        mimeview.convert_content(req, "text/x-unknown", "bytes", "text")


@pytest.mark.django_db
def test_convert_content_empty_iterable():
    class EmptyConverter(Component, IContentConverter):
        def get_supported_conversions(self):
            yield "empty", "Empty", "txt", "text/x-empty", "text/plain", 1
            yield "none", "Useless", "txt", "text/x-empty", "text/plain", 0

        def convert_content(self, req, mimetype, content, key):
            return iter(()), "text/plain"

    registry.enable_component(EmptyConverter)
    mimeview = Mimeview()
    assert [c.key for c in mimeview.get_supported_conversions("text/x-empty")] == [
        "empty"
    ]
    output = mimeview.convert_content(MockRequest(), "text/x-empty", "x", "empty")
    assert output == (b"", "text/plain", "txt")


@pytest.mark.django_db
def test_send_converted_filename(in_mimetype):
    mimeview = Mimeview()
    req = MockRequest()
    response = mimeview.send_converted(req, in_mimetype, "bytes", "text", "report é")
    assert response.headers["Content-Disposition"] == (
        "attachment; filename=report%20%C3%A9.txt"
    )
    response = mimeview.send_converted(req, in_mimetype, "bytes", "text", None)
    assert "Content-Disposition" not in response.headers


# -- not covered by Trac's tests: rendering


@pytest.fixture
def context(no_pygments):
    return web_context(MockRequest(), "wiki", "readme.txt")


@pytest.mark.django_db
def test_render_nothing(context):
    assert Mimeview().render(context, "text/plain", "") == ""
    assert Mimeview().render(context, "text/plain", None) == ""


@pytest.mark.django_db
def test_render_plain_text_is_escaped_and_tabs_are_expanded(context):
    rendered = Mimeview().render(context, "text/plain", "a\t<b> & 'c' \"d\"\n")
    assert str(rendered) == (
        '<div class="code"><pre>a       &lt;b&gt; &amp; \'c\' "d"\n</pre></div>'
    )
    config.set("mimeviewer", "tab_width", "2")
    rendered = Mimeview().render(context, "text/plain", b"a\tb")
    assert str(rendered) == '<div class="code"><pre>a b</pre></div>'


@pytest.mark.django_db
def test_render_infers_the_mimetype(context):
    mimeview = Mimeview()
    rendered = mimeview.render(context, None, io.BytesIO(b"text"), "README")
    assert str(rendered) == '<div class="code"><pre>text</pre></div>'
    # unknown content falls back to plain text
    rendered = mimeview.render(context, None, "text", "xxx")
    assert str(rendered) == '<div class="code"><pre>text</pre></div>'


@pytest.mark.django_db
def test_render_binary_content(context):
    mimeview = Mimeview()
    assert mimeview.render(context, "text/plain", b"a\0b") is None
    assert mimeview.render(context, "application/pdf", b"%PDF") is None
    assert mimeview.render(context, None, b"a\0b", "xxx") is None
    assert context.req.chrome["warnings"] == []


@pytest.mark.django_db
def test_render_image(context):
    mimeview = Mimeview()
    rendered = mimeview.render(
        context, "image/png", b"\x89PNG", "logo.png", "/raw/logo.png"
    )
    assert rendered == (
        '<div class="image-file"><img alt="logo.png" src="/raw/logo.png" /></div>'
    )
    assert isinstance(rendered, Markup)
    # an image without URL cannot be shown, and is no text either
    assert mimeview.render(context, "image/png", b"\x89PNG\0", "logo.png") is None
    # ... unless the source is asked for
    rendered = mimeview.render(
        context,
        "image/svg+xml",
        "<svg/>",
        "logo.svg",
        "/raw/logo.svg",
        force_source=True,
    )
    assert str(rendered) == '<div class="code"><pre>&lt;svg/&gt;</pre></div>'
    assert ImageRenderer().get_quality_ratio("text/plain") == 0


@pytest.mark.django_db
def test_render_wiki_text(context):
    pytest.importorskip("tracjo.wiki.formatter")
    rendered = Mimeview().render(context, "text/x-trac-wiki", b"'''bold''' text")
    assert str(rendered).strip() == "<p>\n<strong>bold</strong> text\n</p>"


@pytest.fixture
def renderers():
    """Renderers of the made-up MIME types ``text/x-sample-*``."""

    class FailingRenderer(Component, IHTMLPreviewRenderer):
        def get_quality_ratio(self, mimetype):
            return 9 if mimetype == "text/x-sample-failing" else 0

        def render(self, context, mimetype, content, filename=None, url=None):
            raise ValueError("no <preview> for you")

    class LinesRenderer(Component, IHTMLPreviewRenderer):
        returns_source = True

        def get_extra_mimetypes(self):
            yield "text/x-sample-lines", ["smplines"]

        def get_quality_ratio(self, mimetype):
            return 9 if mimetype == "text/x-sample-lines" else 0

        def render(self, context, mimetype, content, filename=None, url=None):
            return [Markup("<b>one</b>"), "<two> & 'three'"]

    class EmptyRenderer(Component, IHTMLPreviewRenderer):
        def get_quality_ratio(self, mimetype):
            return 8 if mimetype.startswith("text/x-sample-") else 0

        def render(self, context, mimetype, content, filename=None, url=None):
            return None

    class DirectRenderer(Component, IHTMLPreviewRenderer):
        def get_quality_ratio(self, mimetype):
            return 9 if mimetype.startswith("text/x-sample-direct") else 0

        def render(self, context, mimetype, content, filename=None, url=None):
            if mimetype == "text/x-sample-direct-fragment":
                return tag.p(content)
            if mimetype == "text/x-sample-direct-other":
                return 42
            return f"<p>{content}</p>"

    classes = (FailingRenderer, LinesRenderer, EmptyRenderer, DirectRenderer)
    for cls in classes:
        registry.enable_component(cls)
    return classes


@pytest.mark.django_db
def test_render_failure_adds_a_warning(context, renderers):
    rendered = Mimeview().render(context, "text/x-sample-failing", "content")
    # the next renderers got their chance
    assert str(rendered) == '<div class="code"><pre>content</pre></div>'
    assert context.req.chrome["warnings"] == [
        "HTML preview using FailingRenderer failed "
        "(ValueError: no &lt;preview&gt; for you)"
    ]


@pytest.mark.django_db
def test_render_failure_without_warning(context, renderers):
    context.set_hints(disable_warnings=True)
    Mimeview().render(context, "text/x-sample-failing", "content")
    assert context.req.chrome["warnings"] == []

    # a context which has no request
    context = RenderingContext(Resource("wiki", "readme.txt"))
    rendered = Mimeview().render(context, "text/x-sample-failing", "content")
    assert str(rendered) == '<div class="code"><pre>content</pre></div>'


@pytest.mark.django_db
def test_render_direct(context, renderers):
    mimeview = Mimeview()
    rendered = mimeview.render(context, "text/x-sample-direct", "a")
    assert rendered == "<p>a</p>"
    assert isinstance(rendered, Markup)
    rendered = mimeview.render(context, "text/x-sample-direct-fragment", "<a>")
    assert rendered == "<p>&lt;a&gt;</p>"
    assert isinstance(rendered, Markup)
    assert mimeview.render(context, "text/x-sample-direct-other", "a") == 42
    # asking for the source skips the renderers which don't give it
    rendered = mimeview.render(context, "text/x-sample-direct", "a", force_source=True)
    assert str(rendered) == '<div class="code"><pre>a</pre></div>'


@pytest.mark.django_db
def test_render_lines(context, renderers):
    mimeview = Mimeview()
    rendered = mimeview.render(context, "text/x-sample-lines", "content")
    assert str(rendered) == (
        '<div class="code"><pre><b>one</b>\n'
        "&lt;two&gt; &amp; &#39;three&#39;</pre></div>"
    )
    assert mimeview.get_mimetype("file.smplines") == (
        "text/x-sample-lines; charset=utf-8"
    )


@pytest.mark.django_db
def test_render_with_line_numbers(context, renderers):
    mimeview = Mimeview()
    rendered = mimeview.render(
        context, "text/plain", "one\n<two>\n", annotations=["lineno"]
    )
    assert str(rendered) == (
        '<table class="code"><thead><tr>'
        '<th class="lineno" title="Line numbers">Line</th>'
        '<th class="content">\xa0</th></tr></thead>'
        '<tbody><tr><th id="L1"><a href="#L1">1</a></th><td>one\n</td></tr>'
        '<tr><th id="L2"><a href="#L2">2</a></th><td>&lt;two&gt;\n</td></tr>'
        "</tbody></table>"
    )

    # a list of lines, with unknown annotations and rendering hints
    context.set_hints(id="b-", lineno=10, marks="11-12")
    rendered = mimeview.render(
        context, "text/x-sample-lines", "content", annotations=["unknown", "lineno"]
    )
    assert str(rendered) == (
        '<table class="code"><thead><tr>'
        '<th class="lineno" title="Line numbers">Line</th>'
        '<th class="content">\xa0</th></tr></thead>'
        '<tbody><tr><th id="b-L10"><a href="#b-L10">10</a></th>'
        "<td><b>one</b></td></tr>"
        '<tr class="hilite"><th id="b-L11"><a href="#b-L11">11</a></th>'
        "<td>&lt;two&gt; &amp; 'three'</td></tr>"
        "</tbody></table>"
    )


@pytest.mark.django_db
def test_render_marks_request_argument(no_pygments):
    request = MockRequest(args={"marks": "2"})
    context = web_context(request)
    rendered = Mimeview().render(
        context, "text/plain", "a\nb\n", annotations=["lineno"]
    )
    assert context.get_hint("marks") == "2"
    assert '<tr class="hilite"><th id="L2">' in str(rendered)
    assert '<tr><th id="L1">' in str(rendered)


@pytest.mark.django_db
def test_line_number_annotator_with_invalid_marks(context):
    context.set_hints(marks="a-b")
    annotator = LineNumberAnnotator()
    assert annotator.get_annotation_type() == ("lineno", "Line", "Line numbers")
    assert annotator.get_annotation_data(context) == {
        "id": "L%s",
        "marks": None,
        "offset": 0,
    }
    assert ("lineno", "Line", "Line numbers") in Mimeview().get_annotation_types()


@pytest.mark.django_db
def test_render_with_a_failing_annotator(context):
    class BrokenAnnotator(Component, IHTMLPreviewAnnotator):
        def get_annotation_type(self):
            return "broken", "Broken", "Broken annotator"

        def get_annotation_data(self, context):
            raise TracError("no <data>")

        def annotate_row(self, context, row, number, line, data):
            raise AssertionError("not used")

    registry.enable_component(BrokenAnnotator)
    rendered = Mimeview().render(
        context, "text/plain", "a\n", annotations=["broken", "lineno"]
    )
    assert str(rendered) == (
        '<table class="code"><thead><tr>'
        '<th class="broken" title="Broken annotator">Broken</th>'
        '<th class="lineno" title="Line numbers">Line</th>'
        '<th class="content">\xa0</th></tr></thead>'
        '<tbody><tr><td></td><th id="L1"><a href="#L1">1</a></th><td>a\n</td></tr>'
        "</tbody></table>"
    )
    assert context.req.chrome["warnings"] == [
        "<strong>Can't use <em>broken</em> annotator: "
        "<pre>no &lt;data&gt;</pre></strong>"
    ]


@pytest.mark.django_db
def test_content_is_read_once_and_only_if_needed(context, renderers):
    class Source:
        reads = 0

        def read(self, size=-1):
            self.reads += 1
            return b"content"[:size]

    source = Source()
    content = Content(source, 4)
    assert content.read(0) == ""
    assert source.reads == 0
    assert content.read() == b"cont"
    assert content.read() == b""
    content.reset()
    assert content.read(2) == b"co"
    assert source.reads == 1

    # every renderer gets the content from its start
    source = Source()
    rendered = Mimeview().render(context, "text/x-sample-failing", source)
    assert str(rendered) == '<div class="code"><pre>content</pre></div>'
    assert source.reads == 1

    # the image renderer doesn't need it
    source = Source()
    Mimeview().render(context, "image/png", source, "x.png", "/raw/x.png")
    assert source.reads == 0


@pytest.mark.django_db
def test_content_to_unicode_reads_at_most_max_preview_size():
    config.set("mimeviewer", "max_preview_size", "5")
    assert content_to_unicode(io.BytesIO(b"0123456789"), "text/plain") == "01234"
    assert content_to_unicode(b"h\xe9", "text/plain; charset=iso-8859-1") == "h\xe9"


@pytest.mark.django_db
def test_preview_data(context):
    mimeview = Mimeview()
    data = mimeview.preview_data(
        context, io.BytesIO(b"text"), 4, "text/plain", "file.txt", "/raw/file.txt"
    )
    assert str(data.pop("rendered")) == '<div class="code"><pre>text</pre></div>'
    assert data == {
        "raw_href": "/raw/file.txt",
        "size": 4,
        "max_file_size": 262144,
        "max_file_size_reached": False,
    }

    data = mimeview.preview_data(
        context, io.BytesIO(b"a\nb"), 3, "text/plain", "x", annotations=["lineno"]
    )
    assert str(data["rendered"]).startswith('<table class="code">')

    config.set("mimeviewer", "max_preview_size", "4")
    data = Mimeview().preview_data(
        context, io.BytesIO(b"text"), 4, "text/plain", "file.txt", "/raw/file.txt"
    )
    assert data == {
        "raw_href": "/raw/file.txt",
        "size": 4,
        "max_file_size": 4,
        "max_file_size_reached": True,
        "rendered": None,
    }


@pytest.mark.django_db
def test_plain_text_renderer_quality_ratio():
    renderer = PlainTextRenderer()
    assert renderer.get_quality_ratio("text/x-anything") == 1
    assert renderer.get_quality_ratio("application/pdf") == 0
