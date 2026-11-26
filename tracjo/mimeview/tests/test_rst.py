import pytest

from tracjo.core.config import config
from tracjo.core.sysinfo import get_system_info
from tracjo.mimeview.api import Mimeview
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

docutils = pytest.importorskip("docutils")

from tracjo.mimeview.rst import ReStructuredTextRenderer  # noqa: E402

pytestmark = pytest.mark.django_db


@pytest.fixture
def context():
    return web_context(MockRequest())


@pytest.fixture
def render(context):
    renderer = ReStructuredTextRenderer()

    def render(text):
        return renderer.render(context, "rst", text)

    return render


# -- Trac's ReStructuredTextRendererTestCase

_rst_text = """
{{{#!rst
`javascript link`_.
`call link`_.
`relative link`_.
`normal link`_.

.. _javascript link: javascript:alert(42)
.. _call link: call:01234567890
.. _relative link: /path/to/index.html
.. _normal link: https://example.org/
}}}
"""


def test_safe_schemes(render):
    result = render(_rst_text)
    assert ' href="javascript:alert(42)"' not in result
    assert ' href="call:01234567890"' not in result
    assert ' href="/path/to/index.html"' in result
    assert ' href="https://example.org/"' in result


def test_call_in_safe_schemes(render):
    config.set("wiki", "safe_schemes", "call")
    result = render(_rst_text)
    assert ' href="javascript:alert(42)"' not in result
    assert ' href="call:01234567890"' in result
    assert ' href="/path/to/index.html"' in result
    assert ' href="https://example.org/"' not in result


def test_render_unsafe_content(render):
    config.set("wiki", "render_unsafe_content", "enabled")
    config.set("wiki", "safe_schemes", "")
    result = render(_rst_text)
    assert ' href="javascript:alert(42)"' in result
    assert ' href="call:01234567890"' in result
    assert ' href="/path/to/index.html"' in result
    assert ' href="https://example.org/"' in result


def test_cross_origin_images(render):
    def test(directive):
        result = render(
            f"""
.. {directive}:: https://example.org/foo.png
   :alt:
.. {directive}:: //example.net/foo.png
   :alt:
.. {directive}:: /path/to/foo.png
   :alt:
.. {directive}:: ./foo.png
   :alt:
.. {directive}:: foo.png
   :alt:
.. {directive}:: data:image/png,foo
   :alt:
"""
        )
        assert (
            '<img crossorigin="anonymous" alt="" src="https://example.org/foo.png" />'
        ) in result
        assert (
            '<img crossorigin="anonymous" alt="" src="//example.net/foo.png" />'
        ) in result
        assert '<img alt="" src="/path/to/foo.png" />' in result
        assert '<img alt="" src="./foo.png" />' in result
        assert '<img alt="" src="foo.png" />' in result
        assert '<img alt="" src="data:image/png,foo" />' in result

    test("image")
    test("figure")


# -- not covered by Trac's tests


def test_render_through_mimeview(context):
    mimeview = Mimeview()
    assert mimeview.get_mimetype("README.rst") == "text/x-rst; charset=utf-8"
    renderer = ReStructuredTextRenderer()
    assert renderer.get_quality_ratio("text/x-rst") == 8
    assert renderer.get_quality_ratio("text/prs.fallenstein.rst") == 8
    assert renderer.get_quality_ratio("text/plain") == 0

    content = b"Title\n=====\n\nSome *emphasis* & <markup>.\n"
    rendered = mimeview.render(context, "text/x-rst; charset=utf-8", content)
    assert hasattr(rendered, "__html__")
    assert '<h1 class="title">Title</h1>' in rendered
    assert "<p>Some <em>emphasis</em> &amp; &lt;markup&gt;.</p>" in rendered


def test_errors_are_unobtrusive_and_raw_content_is_disabled(render):
    result = render(
        "Some `unknown`:role: text.\n\n"
        ".. raw:: html\n\n   <script>alert(1)</script>\n\n"
        ".. include:: /etc/passwd\n"
    )
    assert "<script>" not in result
    assert "root:" not in result
    assert '<span class="system-message"' in result
    assert "Unknown interpreted text role &#34;role&#34;." in result


def test_system_info():
    assert list(ReStructuredTextRenderer().get_system_info()) == [
        ("Docutils", docutils.__version__)
    ]
    assert ("Docutils", docutils.__version__) in get_system_info()


# The roles and directives using the wiki engine


@pytest.fixture
def wiki_render(render):
    pytest.importorskip("tracjo.wiki.formatter")
    return render


def test_trac_role(wiki_render):
    result = wiki_render(
        "See :trac:`http://example.org/`, :trac:`nosuchpage` "
        "and :trac:`nosuchpage that page`."
    )
    assert (
        'See <a class="reference external" href="http://example.org/">'
        "\u200bhttp://example.org/</a>, "
        '<a class="reference external missing" href="/wiki/nosuchpage">nosuchpage</a> '
        'and <a class="reference external missing" href="/wiki/nosuchpage">'
        "that page</a>."
    ) in result


def test_trac_role_with_an_invalid_link(wiki_render):
    # anonymous may not view wiki pages: the link has no target
    result = wiki_render("See :trac:`wiki:Forbidden`.")
    assert ":trac:`wiki:Forbidden` is not a valid TracLink" in result
    assert "<a " not in result


def test_trac_directive(wiki_render):
    result = wiki_render(".. trac:: http://example.org/\n")
    assert (
        '<p><a class="reference external" href="http://example.org/">'
        "\u200bhttp://example.org/</a></p>"
    ) in result

    result = wiki_render(".. trac:: nosuchpage That page\n")
    assert (
        '<p><a class="reference external missing" href="/wiki/nosuchpage">'
        "That page</a></p>"
    ) in result

    # in a substitution definition, the link is not a paragraph
    result = wiki_render("A |link| here.\n\n.. |link| trac:: nosuchpage that page\n")
    assert (
        '<p>A <a class="reference external missing" href="/wiki/nosuchpage">'
        "that page</a> here.</p>"
    ) in result


def test_trac_directive_with_an_invalid_link(wiki_render):
    result = wiki_render(".. trac:: wiki:Forbidden at all\n")
    assert (
        '<span class="system-message" '
        'title="wiki:Forbidden is not a valid TracLink">?</span>'
    ) in result


def test_trac_role_without_context():
    """Outside of the renderer there is no context to resolve the links
    with."""
    from docutils.core import publish_parts

    parts = publish_parts(
        "See :trac:`wiki:WikiStart`.",
        writer="html4css1",
        settings_overrides={"warning_stream": False},
    )
    assert "No trac context active while rendering" in parts["html_body"]


def test_code_block_directive(wiki_render):
    result = wiki_render(".. code-block:: text\n\n   a < b\n")
    assert (
        '<div class="wiki-code"><div class="code"><pre>a &lt; b\n</pre></div></div>'
        in result
    )


def test_code_block_role(wiki_render):
    result = wiki_render("Inline :code-block:`text:a < b` code.\n")
    assert (
        'Inline <div class="wiki-code"><div class="code"><pre>a &lt; b\n'
        "</pre></div></div> code."
    ) in result
