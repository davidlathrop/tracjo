import textwrap
from xml.etree import ElementTree

import pytest

from tracjo.core.config import config
from tracjo.core.sysinfo import get_system_info
from tracjo.mimeview.api import Mimeview
from tracjo.utils.html import Markup
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

pytest.importorskip("textile")

from tracjo.mimeview.txtl import TextileRenderer

pytestmark = pytest.mark.django_db


@pytest.fixture
def renderer():
    config.set("wiki", "safe_schemes", "https, http, data")
    return TextileRenderer()


@pytest.fixture
def context():
    return web_context(MockRequest())


@pytest.fixture
def render(renderer, context):
    def render(text):
        result = renderer.render(context, "textile", text)
        assert type(result) is Markup
        return result

    return render


def _parse_xml(source):
    return ElementTree.fromstring(source.encode("utf-8"))


# -- Trac's TextileRendererTestCase


def test_system_info(renderer):
    for name, _version in renderer.get_system_info():
        assert name == "Textile"


def test_image(render):
    result = render(
        textwrap.dedent("""\
            !https://example.org/foo.png! uníćode
            !//example.net/foo.png!       uníćode
            !/path/to/foo.png!            uníćode
            !foo.png!                     uníćode
            !data:image/png,foo!          uníćode
            """)
    )
    tree = _parse_xml(result)
    elements = tree.findall("img")
    assert elements[0].get("src") == "https://example.org/foo.png"
    assert elements[0].get("crossorigin") == "anonymous"
    assert elements[1].get("src") == "//example.net/foo.png"
    assert elements[1].get("crossorigin") == "anonymous"
    assert elements[2].get("src") == "/path/to/foo.png"
    assert elements[2].get("crossorigin") is None
    assert elements[3].get("src") == "foo.png"
    assert elements[3].get("crossorigin") is None
    assert elements[4].get("src") in ["data:image/png,foo", "#"]
    assert elements[4].get("crossorigin") is None


def test_style(render):
    result = render(
        textwrap.dedent("""\
            *{background:url(https://example.org/foo.png)}uníćode*
            *{background:url(//example.net/foo.png)      }uníćode*
            *{background:url(/path/to/foo.png)           }uníćode*
            *{background:url(./foo.png)                  }uníćode*
            *{background:url(foo.png)                    }uníćode*
            *{background:url(data:image/png,foo)         }uníćode*
            """)
    )
    assert "url(https://example.org/foo.png)" not in result
    assert "url(//example.net/foo.png)" not in result
    assert "url(/path/to/foo.png)" in result
    assert "url(./foo.png)" in result
    assert "url(foo.png)" in result
    assert "url(data:image/png,foo)" in result


def test_html(render):
    result = render(
        textwrap.dedent("""\
            <a href="ftp://example.org/">unsafe</a>
            <img src="//example.org/foo.png" />
            <span style="background-image:url(http://example.org/foo.png)">unsafe</span>
            """)
    )
    assert 'href="ftp://' not in result
    assert '<img crossorigin="anonymous" src="//example.org/foo.png"' in result
    assert "url(http://example.org/foo.png)" not in result
    assert "<span>unsafe</span>" in result


# -- not covered by Trac's tests


def test_render_through_mimeview(renderer, context):
    mimeview = Mimeview()
    assert mimeview.get_mimetype("notes.txtl") == "text/x-textile; charset=utf-8"
    assert renderer.get_quality_ratio("text/x-textile") == 8
    assert renderer.get_quality_ratio("text/plain") == 0
    rendered = mimeview.render(
        context, "text/x-textile", "h1. Title\n\nSome *bold* text."
    )
    assert type(rendered) is Markup
    assert "<h1>Title</h1>" in rendered
    assert "<p>Some <strong>bold</strong> text.</p>" in rendered


def test_unsafe_content(context):
    text = '<a href="javascript:alert(1)">link</a> <script>alert(2)</script>'
    result = TextileRenderer().render(context, "textile", text)
    assert "<script>" not in result
    assert "javascript:" not in result
    assert "<a>link</a>" in result

    config.set("wiki", "render_unsafe_content", "enabled")
    result = TextileRenderer().render(context, "textile", text)
    assert type(result) is Markup
    assert '<a href="javascript:alert(1)">link</a>' in result
    assert "<script>alert(2)</script>" in result


def test_textile_in_system_info(renderer):
    import textile

    assert list(renderer.get_system_info()) == [("Textile", textile.__version__)]
    assert "Textile" in dict(get_system_info())
