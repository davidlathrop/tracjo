import re
import textwrap
from email.utils import parsedate_to_datetime

import pytest
from django.http import HttpResponseRedirect
from django.template.loader import get_template

from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.core.sysinfo import get_system_info
from tracjo.mimeview.api import Mimeview
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

from .test_patch import load_expected

pygments = pytest.importorskip("pygments")

from tracjo.mimeview.pygments import PygmentsRenderer  # noqa: E402

pytestmark = pytest.mark.django_db

#: As in Trac's tests: the Python 2 lexer has had a MIME type of its own
#: since Pygments 2.5, and the token classes of strings changed in 2.1.
python_mimetype = "text/x-python2"


# -- what the installed Pygments writes differently from the version
#    ``pygments.data`` was recorded with


def _highlight(code):
    from pygments.formatters.html import HtmlFormatter
    from pygments.lexers import get_lexer_by_name

    lexer = get_lexer_by_name("python2", stripnl=False)
    return pygments.highlight(code, lexer, HtmlFormatter(nowrap=True))


#: Whether quotes in the highlighted text are written as ``&quot;`` and
#: ``&#39;``, as in the expected data.
QUOTES_ARE_ESCAPED = "&quot;" in _highlight('"x"')

#: Whether the space after ``def`` is a token of its own,
#: ``<span class="w"> </span>``, and not a plain space as in the
#: expected data.
SPACE_AFTER_DEF_IS_A_TOKEN = '</span><span class="w"> </span>' in _highlight("def f():")

_QUOTES_REASON = (
    f"Pygments {pygments.__version__} writes the quotes of the highlighted text "
    "as they are; pygments.data was recorded with a version writing &quot; and &#39;"
)
_SPACE_REASON = (
    f"Pygments {pygments.__version__} writes the space after 'def' as "
    '<span class="w"> </span>; pygments.data has a plain space'
)


class PygmentsMarkupDiffers(AssertionError):
    """The output is the expected one, apart from what the installed
    Pygments is known to write differently."""


#: The expected data has quotes in the highlighted text.
quotes_differ = pytest.mark.xfail(
    not QUOTES_ARE_ESCAPED,
    reason=_QUOTES_REASON,
    raises=PygmentsMarkupDiffers,
    strict=True,
)
#: The expected data has quotes and a function definition.
quotes_and_def_differ = pytest.mark.xfail(
    not QUOTES_ARE_ESCAPED or SPACE_AFTER_DEF_IS_A_TOKEN,
    reason="; ".join(
        reason
        for differs, reason in (
            (not QUOTES_ARE_ESCAPED, _QUOTES_REASON),
            (SPACE_AFTER_DEF_IS_A_TOKEN, _SPACE_REASON),
        )
        if differs
    ),
    raises=PygmentsMarkupDiffers,
    strict=True,
)


def as_installed_pygments(line):
    """Return a line of expected output as the installed Pygments writes
    its tokens."""
    if not QUOTES_ARE_ESCAPED:
        line = line.replace("&quot;", '"').replace("&#39;", "'")
    if SPACE_AFTER_DEF_IS_A_TOKEN:
        line = line.replace(
            '<span class="k">def</span> ',
            '<span class="k">def</span><span class="w"> </span>',
        )
    return line


@pytest.fixture(scope="module")
def pygments_html():
    return load_expected("pygments.data")


@pytest.fixture
def req():
    return MockRequest()


@pytest.fixture
def context(req):
    return web_context(req)


@pytest.fixture
def renderer():
    return PygmentsRenderer()


@pytest.fixture
def format_to_html():
    """The wiki formatter, which hands code blocks to the renderer."""
    formatter = pytest.importorskip("tracjo.wiki.formatter")
    return formatter.format_to_html


def _test(pygments_html, expected_id, result):
    expected = pygments_html[expected_id]
    result = str(result).splitlines()

    def split(s):
        sp = re.split("(>)", s)
        return [a + b for (a, b) in zip(sp[0::2], sp[1::2], strict=False)]

    # What does not depend on the version of Pygments must match in any
    # case: a difference here is a failure, never an expected one.
    for exp, res in zip(expected, result, strict=False):
        assert split(res) == split(as_installed_pygments(exp))
    assert len(result) == len(expected)

    # Trac's comparison, with the expected data as it is.
    for exp, res in zip(expected, result, strict=False):
        if split(res) != split(exp):
            raise PygmentsMarkupDiffers(f"{expected_id}: {res!r} != {exp!r}")


# -- Trac's PygmentsRendererTestCase


@quotes_and_def_differ
def test_python_hello(renderer, context, pygments_html):
    """
    Simple Python highlighting with Pygments (direct)
    """
    result = renderer.render(
        context,
        python_mimetype,
        textwrap.dedent("""\
            def hello():
                    return "Hello World!"
            """),
    )
    assert result
    _test(pygments_html, "python_hello_pygments_2.1plus", result)


@quotes_and_def_differ
def test_python_hello_mimeview(context, pygments_html):
    """
    Simple Python highlighting with Pygments (through Mimeview.render)
    """
    result = Mimeview().render(
        context,
        python_mimetype,
        textwrap.dedent("""
            def hello():
                    return "Hello World!"
            """),
    )
    assert result
    _test(pygments_html, "python_hello_mimeview_pygments_2.1plus", result)


@quotes_differ
def test_python_with_lineno(format_to_html, context, pygments_html):
    result = format_to_html(
        context,
        textwrap.dedent(f"""\
            {{{{{{#!{python_mimetype} lineno
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}}}}
            """),
    )
    assert result
    _test(pygments_html, "python_with_lineno_1_pygments_2.1plus", result)

    result = format_to_html(
        context,
        textwrap.dedent(f"""\
            {{{{{{#!{python_mimetype} lineno=3
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}}}}
            """),
    )
    assert result
    _test(pygments_html, "python_with_lineno_2_pygments_2.1plus", result)


@quotes_differ
def test_python_with_lineno_and_markups(format_to_html, context, pygments_html):
    """Python highlighting with Pygments and lineno annotator"""
    result = format_to_html(
        context,
        textwrap.dedent(f"""\
            {{{{{{#!{python_mimetype} lineno=3 id=b marks=4-5
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}}}}
            """),
    )
    assert result
    _test(pygments_html, "python_with_lineno_and_markups_pygments_2.1plus", result)


@quotes_differ
def test_python_with_invalid_arguments(format_to_html, context, pygments_html):
    result = format_to_html(
        context,
        textwrap.dedent(f"""\
            {{{{{{#!{python_mimetype} lineno=-10
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}}}}
            """),
    )
    assert result
    _test(pygments_html, "python_with_invalid_arguments_1_pygments_2.1plus", result)

    result = format_to_html(
        context,
        textwrap.dedent(f"""\
            {{{{{{#!{python_mimetype} lineno=a id=d marks=a-b
            print 'this is a python sample'
            a = b+3
            z = "this is a string"
            print 'this is the end of the python sample'
            }}}}}}
            """),
    )
    assert result
    _test(pygments_html, "python_with_invalid_arguments_2_pygments_2.1plus", result)


@quotes_differ
def test_pygments_lexer_options(format_to_html, context, pygments_html):
    config.set("pygments-lexer", "php.startinline", True)
    config.set("pygments-lexer", "php.funcnamehighlighting", False)
    result = format_to_html(
        context,
        textwrap.dedent("""
            {{{#!php
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """),
    )
    assert result
    _test(pygments_html, "pygments_lexer_options", result)


@quotes_differ
def test_pygments_lexer_arguments(format_to_html, context, pygments_html):
    result = format_to_html(
        context,
        textwrap.dedent("""
            {{{#!php startinline=True funcnamehighlighting=False
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """),
    )
    assert result
    _test(pygments_html, "pygments_lexer_arguments", result)


@quotes_differ
def test_pygments_lexer_arguments_override_options(
    format_to_html, context, pygments_html
):
    config.set("pygments-lexer", "php.startinline", True)
    config.set("pygments-lexer", "php.funcnamehighlighting", False)
    result = format_to_html(
        context,
        textwrap.dedent("""
            {{{#!php funcnamehighlighting=True
            if (class_exists('MyClass')) {
                $myclass = new MyClass();
            }
            }}}
            """),
    )
    assert result
    _test(pygments_html, "pygments_lexer_arguments_override_options", result)


def test_newline_content(renderer, context):
    """Regression test for newline-stripping behavior in Pygments.

    https://trac.edgewall.org/ticket/7705
    """
    result = renderer.render(context, python_mimetype, "\n\n\n\n")
    assert result
    t = result

    assert t == "\n\n\n\n"


def test_empty_content(renderer, context):
    """
    A '\n' token is generated for an empty file, so we have to bypass
    pygments when rendering empty files.
    """
    result = renderer.render(context, python_mimetype, "")
    assert result is None


def test_extra_mimetypes():
    """
    The text/x-ini mimetype is normally not known by Trac, but
    Pygments supports it.
    """
    mimeview = Mimeview()
    assert mimeview.get_mimetype("file.ini") in (
        "text/x-ini; charset=utf-8",
        "text/inf; charset=utf-8",  # Pygment 2.1+
    )
    assert mimeview.get_mimetype("file.cfg") in (
        "text/x-ini; charset=utf-8",
        "text/inf; charset=utf-8",  # Pygment 2.1+
    )
    assert mimeview.get_mimetype("file.text/x-ini") == "text/x-ini; charset=utf-8"


def test_mimetype_for_c(context):
    """Test for regression of https://trac.edgewall.org/ticket/13483"""
    filename = "foo.c"
    url = "https://localhost/" + filename
    content = b"int main() { return 0; }\n"
    mimeview = Mimeview()
    mimetype = mimeview.get_mimetype(filename, content)
    assert mimetype == "text/x-csrc; charset=utf-8"
    rendered = str(
        mimeview.render(context, mimetype, content, filename=filename, url=url)
    )
    assert "<img " not in rendered
    assert '<div class="code"><pre><span class="kt">int</span>' in rendered


# -- not covered by Trac's tests: rendering


def test_render_adds_the_style_sheet_of_the_user(renderer):
    request = MockRequest(script_name="/trac")
    renderer.render(web_context(request), "text/x-python", "x = 1\n")
    links = request.chrome["links"]["stylesheet"]
    assert links[-1] == {
        "href": "/trac/pygments/trac.css",
        "title": None,
        "type": "text/css",
        "class": None,
    }

    request = MockRequest()
    request.prefs["pygments_style"] = "emacs"
    renderer.render(web_context(request), "text/x-python", "x = 1\n")
    links = request.chrome["links"]["stylesheet"]
    assert links[-1]["href"] == "/pygments/emacs.css"

    config.set("mimeviewer", "pygments_default_style", "default")
    request = MockRequest()
    PygmentsRenderer().render(web_context(request), "text/x-python", "x = 1\n")
    assert request.chrome["links"]["stylesheet"][-1]["href"] == "/pygments/default.css"


def test_render_output_is_markup(renderer, context):
    result = renderer.render(context, "text/x-python; charset=utf-8", "a < b & c\n")
    assert hasattr(result, "__html__")
    assert '<span class="o">&lt;</span>' in result
    assert '<span class="o">&amp;</span>' in result
    assert result.endswith("</span>\n")
    assert Mimeview().render(context, "text/x-python", "a < b\n").__html__() == (
        f'<div class="code"><pre>{renderer.render(context, "text/x-python", "a < b\n")}'
        "</pre></div>"
    )


def test_render_unknown_mimetype(renderer, context):
    assert renderer.get_quality_ratio("text/x-no-such-language") == 0
    assert renderer.get_quality_ratio("text/x-python") == 7
    with pytest.raises(Exception) as excinfo:
        renderer.render(context, "text/x-no-such-language", "content")
    assert str(excinfo.value) == (
        "No Pygments lexer found for mime-type 'text/x-no-such-language'."
    )
    # Mimeview reports it and lets the plain text renderer do the work
    rendered = Mimeview().render(context, "text/x-no-such-language", "content")
    assert str(rendered) == '<div class="code"><pre>content</pre></div>'
    assert context.req.chrome["warnings"] == []


def test_pygments_modes_option(context):
    config.set(
        "mimeviewer",
        "pygments_modes",
        "text/x-sample:python:9, text/x-python:text:2, text/x-broken:nolexer:8",
    )
    renderer = PygmentsRenderer()
    assert renderer.get_quality_ratio("text/x-sample") == 9
    assert renderer.get_quality_ratio("text/x-python") == 2
    result = renderer.render(context, "text/x-sample", "def f(): pass\n")
    assert result.startswith('<span class="k">def</span>')
    assert renderer.render(context, "text/x-python", "def f():\n") == "def f():\n"

    # a mode Pygments doesn't have
    rendered = Mimeview().render(context, "text/x-broken", "content")
    assert str(rendered) == '<div class="code"><pre>content</pre></div>'
    assert context.req.chrome["warnings"] == [
        "HTML preview using PygmentsRenderer failed (Exception: "
        "No Pygments lexer found for mime-type 'text/x-broken'.)"
    ]


def test_lexer_options(context):
    """Lexers are configured by their name, their short names or a
    rendering hint."""
    config.set("pygments-lexer", "php.startinline", "True")
    config.set("pygments-lexer", "PYTHON.stripall", "true")
    config.set("pygments-lexer", "ignored", "true")
    config.set("pygments-lexer", "one.two.three", "true")
    renderer = PygmentsRenderer()
    assert renderer._lexer_options == {
        "php": {"startinline": "True"},
        "python": {"stripall": "true"},
    }
    assert renderer._lexer_alias_to_name("php5") == "php"
    assert renderer._lexer_alias_to_name("py") == "python"
    assert renderer._lexer_alias_to_name("nolexer") == "nolexer"

    inline = renderer.render(context, "text/x-php", "$a = 1;\n")
    assert inline.startswith('<span class="nv">$a</span>')
    context.set_hints(lexer_options={"startinline": False})
    assert renderer.render(context, "text/x-php", "$a = 1;\n") == (
        '<span class="x">$a = 1;</span>\n'
    )


def test_system_info(renderer):
    assert list(renderer.get_system_info()) == [("Pygments", pygments.__version__)]
    assert ("Pygments", pygments.__version__) in get_system_info()


# -- not covered by Trac's tests: the style sheets


def test_style_sheet(client):
    response = client.get("/pygments/trac.css")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/css; charset=utf-8"
    assert response.headers["Content-Length"] == str(len(response.content))
    content = response.content.decode("utf-8")
    assert "div.code pre .k { font-weight: bold }" in content
    assert "table.code td .k { font-weight: bold }" in content
    assert "div.code pre .hll" in content

    # the style sheet is as old as the module of the style
    last_modified = response.headers["Last-Modified"]
    assert parsedate_to_datetime(last_modified)
    response = client.get(
        "/pygments/trac.css", headers={"If-Modified-Since": last_modified}
    )
    assert response.status_code == 304
    assert response.content == b""
    response = client.get(
        "/pygments/trac.css",
        headers={"If-Modified-Since": "Sat, 01 Jan 2000 00:00:00 GMT"},
    )
    assert response.status_code == 200

    other = client.get("/pygments/default.css")
    assert other.status_code == 200
    assert other.content != response.content


def test_style_sheet_of_an_unknown_style(client):
    response = client.get("/pygments/no-such-style.css")
    assert response.status_code == 404
    assert "Could not find style module" in response.content.decode("utf-8")
    assert client.get("/pygments/trac.css.map").status_code == 404
    assert client.get("/pygments/../trac.css").status_code == 404


def test_style_sheet_when_the_renderer_is_disabled(client):
    registry.disable_component(PygmentsRenderer)
    assert client.get("/pygments/trac.css").status_code == 404


def test_not_a_default_handler(renderer):
    from tracjo.web.api import is_valid_default_handler

    assert not is_valid_default_handler(renderer)


# -- not covered by Trac's tests: the preference panel


def test_get_preference_panels(renderer, req):
    assert list(renderer.get_preference_panels(req)) == [
        ("pygments", "Syntax Highlighting")
    ]


def test_render_preference_panel(renderer, req):
    req.prefs["pygments_style"] = "emacs"
    template, data = renderer.render_preference_panel(req, "pygments")
    assert template == "prefs_pygments.html"
    assert data["selection"] == "emacs"
    assert data["default_style"] == "trac"
    assert data["styles"] == sorted(data["styles"])
    assert {"trac", "default", "emacs"} <= set(data["styles"])
    assert hasattr(data["output"], "__html__")
    assert data["output"].startswith('<span class="cp">&lt;!DOCTYPE html&gt;</span>')

    # the style sheets of all styles are there for the preview
    links = [link for link in req.chrome["links"]["stylesheet"] if link["title"]]
    assert len(links) == len(data["styles"])
    assert {"href": "/pygments/trac.css", "title": "Trac"}.items() <= links[
        data["styles"].index("trac")
    ].items()
    assert req.chrome["script_data"]["default_style"] == "Trac"


def test_render_preference_panel_saves_the_style(renderer):
    req = MockRequest(method="POST", args={"style": "emacs"})
    response = renderer.render_preference_panel(req, "pygments")
    assert isinstance(response, HttpResponseRedirect)
    assert response.url == "/prefs/pygments"
    assert req.prefs["pygments_style"] == "emacs"
    assert req.chrome["notices"] == ["Your preferences have been saved."]

    # an unknown style is ignored
    req = MockRequest(method="POST", args={"style": "no-such-style"})
    req.prefs["pygments_style"] = "emacs"
    renderer.render_preference_panel(req, "pygments")
    assert req.prefs["pygments_style"] == "emacs"

    # no style: back to the default one
    req = MockRequest(method="POST", args={"style": ""})
    req.prefs["pygments_style"] = "emacs"
    response = renderer.render_preference_panel(req, None)
    assert response.url == "/prefs"
    assert "pygments_style" not in req.prefs


@pytest.fixture
def prefs_template(settings):
    """A stand-in for ``prefs.html``, the template of the preferences
    pages, which ``prefs_pygments.html`` extends."""
    settings.TEMPLATES = [
        {
            **settings.TEMPLATES[0],
            "APP_DIRS": False,
            "OPTIONS": {
                **settings.TEMPLATES[0]["OPTIONS"],
                "loaders": [
                    (
                        "django.template.loaders.locmem.Loader",
                        {
                            "prefs.html": (
                                "<title>{% block preftitle %}{% endblock %}</title>"
                                "{% block head %}<head/>{% endblock %}"
                                "<form>{% block prefpanel %}{% endblock %}</form>"
                                "{% block prefpanelhelp %}{% endblock %}"
                            )
                        },
                    ),
                    "django.template.loaders.filesystem.Loader",
                    "django.template.loaders.app_directories.Loader",
                ],
            },
        }
    ]


def test_preference_panel_template(renderer, req, prefs_template):
    req.prefs["pygments_style"] = "emacs"
    template, data = renderer.render_preference_panel(req, "pygments")
    html = get_template(template).render(data, req)
    assert "<title>Syntax Highlighting</title>" in html
    assert "<head/>" in html
    assert "window.switchStyleSheet = function(title) {" in html
    assert '<option value="">Default: Trac</option>' in html
    assert '<option value="emacs" selected="selected">Emacs</option>' in html
    assert '<option value="trac">Trac</option>' in html
    assert html.count("<option") == len(data["styles"]) + 1
    assert (
        '<div class="code"><pre><span class="cp">&lt;!DOCTYPE html&gt;</span>'
    ) in html
    assert (
        "<strong>Note:</strong> See "
        '<a href="/wiki/TracSyntaxColoring">TracSyntaxColoring</a> '
        "for help on using syntax coloring."
    ) in html
