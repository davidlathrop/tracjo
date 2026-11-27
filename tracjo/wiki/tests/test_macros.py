"""The base class of the wiki macros and the macros that come with the
wiki (``trac/wiki/tests/macros.py``)."""

import importlib.util
import io
import re
import sys
import types
from datetime import datetime, timedelta

import pytest

from tracjo.core.components import Component, registry
from tracjo.core.config import (
    BoolOption,
    ConfigSection,
    IntOption,
    ListOption,
    Option,
    config,
)
from tracjo.perm.api import IPermissionPolicy
from tracjo.utils.datefmt import datetime_now, format_date, utc
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.formatter import MacroError, format_to_html
from tracjo.wiki.macros import WikiMacroBase
from tracjo.wiki.models import WikiPage
from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

pytestmark = pytest.mark.django_db


@pytest.fixture
def context():
    return web_context(MockRequest(), "wiki", "WikiStart")


def test_base_class_is_not_a_macro():
    assert WikiMacroBase not in registry.components
    assert "WikiBase" not in [
        name
        for provider in WikiSystem().macro_providers
        for name in provider.get_macros()
    ]


def test_macro_name():
    class GreetingMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            return "Hello"

    class Salutation(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            return "Good day"

    assert list(GreetingMacro().get_macros()) == ["Greeting"]
    assert list(Salutation().get_macros()) == ["Salutation"]


def test_macro_description():
    class DocumentedMacro(WikiMacroBase):
        """Insert something.

        Takes no arguments.
        """

    class UndocumentedMacro(WikiMacroBase):
        pass

    class DescribedMacro(WikiMacroBase):
        """Not the description."""

        _description = "Insert something else."

    class TranslatedMacro(WikiMacroBase):
        _domain = "messages"
        _description = "Insert something."

    class HiddenMacro(WikiMacroBase):
        """Insert something secret."""

        hide_from_macro_index = True

    assert DocumentedMacro().get_macro_description("Documented") == (
        "Insert something.\n\nTakes no arguments."
    )
    assert UndocumentedMacro().get_macro_description("Undocumented") == ""
    assert DescribedMacro().get_macro_description("Described") == (
        "Insert something else."
    )
    assert TranslatedMacro().get_macro_description("Translated") == (
        "messages",
        "Insert something.",
    )
    assert HiddenMacro().get_macro_description("Hidden") is None


def test_macro_is_expanded(context):
    class GreetingMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            if not content:
                raise MacroError("Nobody to greet")
            return f"Hello {content}!"

    registry.enable_component(GreetingMacro)
    assert format_to_html(context, "[[Greeting(World)]]") == (
        "<p>\nHello World!\n</p>\n"
    )
    assert format_to_html(context, "[[Greeting]]") == (
        '<p>\n<div class="system-message"><strong>Macro Greeting(None) failed'
        "</strong><pre>Nobody to greet</pre></div>\n</p>\n"
    )


def test_macro_without_expansion(context):
    class LazyMacro(WikiMacroBase):
        pass

    registry.enable_component(LazyMacro)
    html = format_to_html(context, "[[Lazy(x)]]")
    assert "<strong>Error: Macro Lazy(x) failed</strong>" in html
    assert "pre-0.11 Wiki macro Lazy by provider" in html
    with pytest.raises(NotImplementedError):
        LazyMacro().parse_macro(None, "Lazy", "x")


# -- the macros that come with the wiki (``trac/wiki/tests/macros.py``)
#
# The cases of ``[[InterTrac]]`` and ``[[InterWiki]]`` are in
# ``test_intertrac.py`` and ``test_interwiki.py``.


def add_pages(tc, names):
    now = datetime_now(utc)
    for name in names:
        w = WikiPage.fetch(name)
        w.text = "--"
        w.save_changes("joe", "the page " + name, now)


def add_attachment(tc, realm, id, file):
    from tracjo.attachments.models import Attachment

    attachment = Attachment.fetch(realm, id)
    attachment.description = f"image in {id}"
    attachment.insert(file, io.BytesIO(), 0, 2)


def macro_test_cases(data, setup=None, teardown=None, context=None):
    return wikisyntax_test_cases(data, setup, __file__, teardown, context)


@pytest.fixture
def mock_context():
    """The rendering context of the golden tests: the start page, seen by
    somebody who is allowed everything."""
    req = MockRequest()
    req.perm = MockPerm()
    return web_context(req, "wiki", "WikiStart")


# == [[Image]]


@pytest.fixture
def media_root(settings, tmp_path):
    """The directory of the attachments, in place of the environment
    directory that Trac's test makes for them."""
    settings.MEDIA_ROOT = tmp_path / "files"


@pytest.fixture
def browser_module(monkeypatch):
    """The repository browser, which tells ``[[Image]]`` that ``source:``
    and the like name files of the repository.

    Until it is ported, a stand-in gives the names of its link resolvers,
    which is all the macro asks.
    """
    name = "tracjo.versioncontrol.web_ui"
    if importlib.util.find_spec(name) is not None:
        return

    class BrowserModule:
        def get_link_resolvers(self):
            return [(ns, None) for ns in ("repos", "export", "source", "browser")]

    module = types.ModuleType(name)
    module.BrowserModule = BrowserModule
    monkeypatch.setitem(sys.modules, name, module)


def image_setup(tc):
    add_pages(tc, ["page:fr", "page"])
    add_attachment(tc, "wiki", "page:fr", "img.png")
    add_attachment(tc, "wiki", "page", "img.png")
    add_attachment(tc, "wiki", "page", "][img.png")
    config.set("interwiki", "shields", "https://img.shields.io/")
    config.set("interwiki", "travis", "https://travis-ci.org/$1?branch=$2")
    htdocs_location = "http://assets.example.org/common"
    tc.context.req.chrome["htdocs_location"] = htdocs_location
    config.set("trac", "htdocs_location", htdocs_location)


# Note: using `« test »` string in the following tests for checking
#       unicode robustness and whitespace support (first space is
#       normal ASCII SPACE, second is Unicode NO-BREAK SPACE).

IMAGE_MACRO_TEST_CASES = """
============================== Image, no arguments
[[Image]]
------------------------------

============================== Image, no arguments
[[Image()]]
------------------------------

============================== Image, multiple no arguments
[[Image(,)]]
------------------------------

============================== Image, whitespace argument
[[Image( )]]
------------------------------

============================== Image, ZWSP argument
[[Image(​)]]
------------------------------

============================== source: Image, no other arguments
[[Image(source:« test ».png)]]
------------------------------
<p>
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB.png" style="padding:0; border:none"><img alt="source:« test ».png" src="/browser/%C2%AB%20test%C2%A0%C2%BB.png?format=raw" title="source:« test ».png" /></a>
</p>
------------------------------
[[Image(...)]]
============================== source: Image, inline
[[Image(source:« test ».png, inline)]]
------------------------------
<p>
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB.png" style="padding:0; border:none"><img alt="source:« test ».png" src="/browser/%C2%AB%20test%C2%A0%C2%BB.png?format=raw" title="source:« test ».png" /></a>
</p>
------------------------------
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB.png" style="padding:0; border:none"><img alt="source:« test ».png" src="/browser/%C2%AB%20test%C2%A0%C2%BB.png?format=raw" title="source:« test ».png" /></a>
============================== intertrac:source: Image, no other arguments
[[Image(trac:source:/trunk/doc/images/bkgnd_pattern_« test ».png)]]
------------------------------
<p>
<a href="https://trac.edgewall.org/intertrac/source%3A/trunk/doc/images/bkgnd_pattern_%C2%AB%20test%C2%A0%C2%BB.png" style="padding:0; border:none"><img alt="source:/trunk/doc/images/bkgnd_pattern_« test ».png in The Trac Project" crossorigin="anonymous" src="https://trac.edgewall.org/intertrac/source%3A/trunk/doc/images/bkgnd_pattern_%C2%AB%20test%C2%A0%C2%BB.png%3Fformat%3Draw" title="source:/trunk/doc/images/bkgnd_pattern_« test ».png in The Trac Project" /></a>
</p>
============================== source: Image, nolink
[[Image(source:« test », nolink)]]
------------------------------
<p>
<img alt="source:« test »" src="/browser/%C2%AB%20test%C2%A0%C2%BB?format=raw" title="source:« test »" />
</p>
============================== source: Image, normal args
[[Image(source:« test », align=left, title=Test)]]
------------------------------
<p>
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB" style="padding:0; border:none"><img alt="source:« test »" src="/browser/%C2%AB%20test%C2%A0%C2%BB?format=raw" style="float:left" title="Test" /></a>
</p>
============================== source: Image, size arg
[[Image(source:« test », 30%)]]
------------------------------
<p>
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB" style="padding:0; border:none"><img alt="source:« test »" src="/browser/%C2%AB%20test%C2%A0%C2%BB?format=raw" title="source:« test »" width="30%" /></a>
</p>
============================== source: Image, size arg (integer)
[[Image(page:img.png, 42, nolink)]]
[[Image(page:img.png, width=84, nolink)]]
[[Image(page:img.png, height=26, nolink)]]
------------------------------
<p>
<img alt="image in page" src="/raw-attachment/wiki/page/img.png" title="image in page" width="42" />
<img alt="image in page" src="/raw-attachment/wiki/page/img.png" title="image in page" width="84" />
<img alt="image in page" height="26" src="/raw-attachment/wiki/page/img.png" title="image in page" />
</p>
============================== source: Image, size arg (length units)
[[Image(page:img.png, 42ch, nolink, alt="", title="")]]
[[Image(page:img.png, 4.2ex, nolink, alt="", title="")]]
[[Image(page:img.png, 0.42ic, nolink, alt="", title="")]]
[[Image(page:img.png, .42rem, nolink, alt="", title="")]]
[[Image(page:img.png, 42.0vb, nolink, alt="", title="")]]
[[Image(page:img.png, width=42vw, nolink, alt="", title="")]]
[[Image(page:img.png, height=42vh, nolink, alt="", title="")]]
[[Image(page:img.png, width=42vmax, height=42vmin, nolink, alt="", title="")]]
[[Image(page:img.png, 42vi, height=21vi, nolink, alt="", title="")]]
------------------------------
<p>
<img src="/raw-attachment/wiki/page/img.png" style="width:42ch" />
<img src="/raw-attachment/wiki/page/img.png" style="width:4.2ex" />
<img src="/raw-attachment/wiki/page/img.png" style="width:0.42ic" />
<img src="/raw-attachment/wiki/page/img.png" style="width:.42rem" />
<img src="/raw-attachment/wiki/page/img.png" style="width:42.0vb" />
<img src="/raw-attachment/wiki/page/img.png" style="width:42vw" />
<img src="/raw-attachment/wiki/page/img.png" style="height:42vh" />
<img src="/raw-attachment/wiki/page/img.png" style="height:42vmin; width:42vmax" />
<img src="/raw-attachment/wiki/page/img.png" style="height:21vi; width:42vi" />
</p>
============================== source: Image, size arg (invalid)
[[Image(page:img.png, 42xx, nolink, alt="", title=foo)]]
[[Image(page:img.png, "42px;display:block", nolink, alt="", title=bar)]]
[[Image(page:img.png, width="42px;display:block", height=84, nolink, alt="", title=baz)]]
[[Image(page:img.png, width=84, height="42px;display:block", nolink, alt="", title=qux)]]
------------------------------
<p>
<img src="/raw-attachment/wiki/page/img.png" title="foo" />
<img src="/raw-attachment/wiki/page/img.png" title="bar" />
<img height="84" src="/raw-attachment/wiki/page/img.png" title="baz" />
<img src="/raw-attachment/wiki/page/img.png" title="qux" width="84" />
</p>
============================== No attachment, margins and border with lengths
[[Image(page:img.png, margin=1.2%, nolink, alt="", title="")]]
[[Image(page:img.png, margin-top=2.3ch, nolink, alt="", title="")]]
[[Image(page:img.png, margin-right=3.4em, nolink, alt="", title="")]]
[[Image(page:img.png, margin-bottom=4.5ex, nolink, alt="", title="")]]
[[Image(page:img.png, margin-left=5.6ic, nolink, alt="", title="")]]
[[Image(page:img.png, border=6.7rem, nolink, alt="", title="")]]
------------------------------
<p>
<img src="/raw-attachment/wiki/page/img.png" style="margin:1.2%" />
<img src="/raw-attachment/wiki/page/img.png" style="margin-top:2.3ch" />
<img src="/raw-attachment/wiki/page/img.png" style="margin-right:3.4em" />
<img src="/raw-attachment/wiki/page/img.png" style="margin-bottom:4.5ex" />
<img src="/raw-attachment/wiki/page/img.png" style="margin-left:5.6ic" />
<img src="/raw-attachment/wiki/page/img.png" style="border:6.7rem solid" />
</p>
============================== source: Image, keyword alignment
[[Image(source:« test », right)]]
------------------------------
<p>
<a href="/browser/%C2%AB%20test%C2%A0%C2%BB" style="padding:0; border:none"><img alt="source:« test »" src="/browser/%C2%AB%20test%C2%A0%C2%BB?format=raw" style="float:right" title="source:« test »" /></a>
</p>
============================== http: Image, nolink
[[Image(http://www.edgewall.com/gfx/shredder_« test ».png, nolink)]]
------------------------------
<p>
<img alt="http://www.edgewall.com/gfx/shredder_« test ».png" crossorigin="anonymous" src="http://www.edgewall.com/gfx/shredder_« test ».png" title="http://www.edgewall.com/gfx/shredder_« test ».png" />
</p>
============================== http: Image, absolute, many ':'
[[Image(http://chart.apis.google.com:80/chart?cht=p3&chd=s:hW&chs=250x100&chl=Héllo|Wôrld, title=Google & Charting, link=)]]
------------------------------
<p>
<img alt="http://chart.apis.google.com:80/chart" crossorigin="anonymous" src="http://chart.apis.google.com:80/chart?cht=p3&amp;chd=s:hW&amp;chs=250x100&amp;chl=Héllo|Wôrld" title="Google &amp; Charting" />
</p>
============================== // Image, server-relative
[[Image(//browser/« test »?format=raw, link=)]]
------------------------------
<p>
<img alt="/browser/« test »" src="/browser/« test »?format=raw" title="/browser/« test »" />
</p>
============================== / Image, project-relative, link to WikiStart
[[Image(/browser/« test »?format=raw, link=wiki:WikiStart)]]
------------------------------
<p>
<a href="/wiki/WikiStart" style="padding:0; border:none"><img alt="/browser/« test »" src="/browser/%C2%AB%20test%C2%A0%C2%BB?format=raw" title="/browser/« test »" /></a>
</p>
============================== Strip unicode white-spaces and ZWSPs (#10668)
[[Image(  ​source:« test ».png　 ​, nolink, 100%　 ​)]]
------------------------------
<p>
<img alt="source:« test ».png" src="/browser/%C2%AB%20test%C2%A0%C2%BB.png?format=raw" title="source:« test ».png" width="100%" />
</p>
============================== Attachments on page with ':' characters (#10562)
[[Image("page:fr":img.png​,nolink)]]
------------------------------
<p>
<img alt="image in page:fr" src="/raw-attachment/wiki/page%3Afr/img.png" title="image in page:fr" />
</p>
============================== htdocs: Image, nolink
[[Image(htdocs:trac_logo.png, nolink)]]
------------------------------
<p>
<img alt="trac_logo.png" src="/chrome/site/trac_logo.png" title="trac_logo.png" />
</p>
============================== shared: Image, nolink
[[Image(shared:trac_logo.png, nolink)]]
------------------------------
<p>
<img alt="trac_logo.png" src="/chrome/shared/trac_logo.png" title="trac_logo.png" />
</p>
==============================
[[Image("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=")]]
------------------------------
<p>
<a href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" style="padding:0; border:none"><img alt="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" title="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" /></a>
</p>
==============================
[[Image("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=", nolink)]]
------------------------------
<p>
<img alt="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" title="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACgAAAAoAQMAAAC2MCouAAAAA1BMVEXLQ0MOAUiXAAAAC0lEQVQIHWMYYQAAAPAAASEIRrcAAAAASUVORK5CYII=" />
</p>
============================== InterWiki
[[Image(shields:travis/edgewall/trac.svg, link=trac:source:/trunk)]]
[[Image(travis:edgewall/trac.svg:1.0-stable, link=trac:source:/branches/1.0-stable)]]
------------------------------
<p>
<a href="https://trac.edgewall.org/intertrac/source%3A/trunk" style="padding:0; border:none"><img alt="travis/edgewall/trac.svg in shields" crossorigin="anonymous" src="https://img.shields.io/travis/edgewall/trac.svg" title="travis/edgewall/trac.svg in shields" /></a>
<a href="https://trac.edgewall.org/intertrac/source%3A/branches/1.0-stable" style="padding:0; border:none"><img alt="edgewall/trac.svg:1.0-stable in travis" crossorigin="anonymous" src="https://travis-ci.org/edgewall/trac.svg?branch=1.0-stable" title="edgewall/trac.svg:1.0-stable in travis" /></a>
</p>
============================== InterWiki, nolink
[[Image(shields:pypi/dm/trac.svg, nolink)]]
------------------------------
<p>
<img alt="pypi/dm/trac.svg in shields" crossorigin="anonymous" src="https://img.shields.io/pypi/dm/trac.svg" title="pypi/dm/trac.svg in shields" />
</p>
============================== No attachment, nolink
[[Image(notfound.png, nolink)]]
------------------------------
<p>
<img alt="No image &#34;notfound.png&#34; attached to WikiStart" crossorigin="anonymous" src="http://assets.example.org/common/attachment.png" title="No image &#34;notfound.png&#34; attached to WikiStart" />
</p>
============================== No attachment, correct CSS
[[Image(img.png, margin-bottom=-1)]]
------------------------------
<p>
<img alt="No image &#34;img.png&#34; attached to WikiStart" crossorigin="anonymous" src="http://assets.example.org/common/attachment.png" style="margin-bottom:1px" title="No image &#34;img.png&#34; attached to WikiStart" />
</p>
============================== No attachment, invalid arg
[[Image(img.png, margin-bottom=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, margin-bottom=--) failed</strong><pre>Invalid macro argument <code>margin-bottom=--</code></pre></div>
</p>
============================== No attachment, invalid arg 2
[[Image(img.png, margin-top=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, margin-top=--) failed</strong><pre>Invalid macro argument <code>margin-top=--</code></pre></div>
</p>
============================== No attachment, invalid arg 3
[[Image(img.png, margin=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, margin=--) failed</strong><pre>Invalid macro argument <code>margin=--</code></pre></div>
</p>
============================== No attachment, invalid arg 3
[[Image(img.png, margin-left=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, margin-left=--) failed</strong><pre>Invalid macro argument <code>margin-left=--</code></pre></div>
</p>
============================== No attachment, invalid arg 4
[[Image(img.png, margin-right=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, margin-right=--) failed</strong><pre>Invalid macro argument <code>margin-right=--</code></pre></div>
</p>
============================== No attachment, invalid arg 5
[[Image(img.png, border=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro Image(img.png, border=--) failed</strong><pre>Invalid macro argument <code>border=--</code></pre></div>
</p>
==============================  # Regression test for #12333
= [[Image]]
------------------------------
<h1 class="section" id="Image">[[Image]]</h1>
==============================  Invalid use of attachment TracLink
[[Image(attachment:img.png:wiki:page)]]
------------------------------
<p>
</p><div class="system-message"><strong>No filespec given</strong></div><p>
</p>
==============================  Non-existent attachment
[[Image(wiki:page:img2.png)]]
------------------------------
<p>
<img alt="No image &#34;img2.png&#34; attached to page" crossorigin="anonymous" src="http://assets.example.org/common/attachment.png" title="No image &#34;img2.png&#34; attached to page" />
</p>
==============================  "[" and "]" characters - 1 (#12762)
[[Image(wiki:page:][img.png,nolink)]]
------------------------------
<p>
<img alt="image in page" src="/raw-attachment/wiki/page/%5D%5Bimg.png" title="image in page" />
</p>
==============================  "[" and "]" characters - 2 (#12762)
[[Image(][img.png,nolink)]]
------------------------------
<p>
<img alt="No image &#34;][img.png&#34; attached to WikiStart" crossorigin="anonymous" src="http://assets.example.org/common/attachment.png" title="No image &#34;][img.png&#34; attached to WikiStart" />
</p>
"""  # noqa: E501
# Note: in the <img> src attribute above, the Unicode characters
#       within the URI sometimes come out as %-encoded, sometimes raw
#       (server-relative case). Both forms are valid (at least
#       according to the W3C XHTML validator).


@pytest.mark.parametrize("case", macro_test_cases(IMAGE_MACRO_TEST_CASES, image_setup))
def test_image_macro(case, wiki_test_components, media_root, browser_module):
    run_wikisyntax_test(case)


def test_image_macro_without_the_repository_browser(mock_context, media_root):
    """``source`` is the name of a wiki page, then."""
    if importlib.util.find_spec("tracjo.versioncontrol.web_ui") is not None:
        pytest.skip("the repository browser is there")
    WikiPage.objects.create(name="source", version=1, text="--")
    Attachment = pytest.importorskip("tracjo.attachments.models").Attachment
    attachment = Attachment.fetch("wiki", "source")
    attachment.description = "the diagram"
    attachment.insert("diagram.png", io.BytesIO(), 0)
    assert format_to_html(mock_context, "[[Image(source:diagram.png, nolink)]]") == (
        '<p>\n<img alt="the diagram" src="/raw-attachment/wiki/source/diagram.png" '
        'title="the diagram" />\n</p>\n'
    )


def test_image_macro_is_inline_on_request():
    from tracjo.wiki.macros import ImageMacro

    macro = ImageMacro()
    assert list(macro.get_macros()) == ["Image"]
    assert macro.is_inline("photo.jpg, inline")
    assert macro.is_inline(' "a,b.jpg" , inline ')
    assert not macro.is_inline("photo.jpg, nolink")
    assert not macro.is_inline(None)


def test_image_macro_checks_the_permission_to_view_the_attachment(media_root):
    """Without it, the image is described but not shown."""
    Attachment = pytest.importorskip("tracjo.attachments.models").Attachment
    WikiPage.objects.create(name="WikiStart", version=1, text="--")
    attachment = Attachment.fetch("wiki", "WikiStart")
    attachment.description = "the diagram"
    attachment.insert("diagram.png", io.BytesIO(), 0)

    # an anonymous visitor without permissions
    context = web_context(MockRequest(), "wiki", "WikiStart")
    html = format_to_html(context, "[[Image(diagram.png)]]")
    assert 'alt="the diagram"' in html
    assert "raw-attachment" not in html


# == [[TitleIndex]]

TITLEINDEX1_MACRO_TEST_CASES = """
============================== TitleIndex, default format
[[TitleIndex()]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
[[TitleIndex]]
============================== TitleIndex, compact format
[[TitleIndex(format=compact)]]
------------------------------
<p>
<a href="/wiki/WikiStart">WikiStart</a>
</p>
------------------------------
[[TitleIndex(...)]]
==============================
[[TitleIndex(min=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro TitleIndex(min=--) failed</strong><pre>Invalid macro argument <code>min=--</code></pre></div>
</p>
==============================
[[TitleIndex(depth=--)]]
------------------------------
<p>
<div class="system-message"><strong>Macro TitleIndex(depth=--) failed</strong><pre>Invalid macro argument <code>depth=--</code></pre></div>
</p>
------------------------------
"""  # noqa: E501
TITLEINDEX2_MACRO_TEST_CASES = """
============================== TitleIndex, default format
[[TitleIndex()]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
[[TitleIndex]]
============================== TitleIndex, compact format
[[TitleIndex(format=compact)]]
------------------------------
<p>
<a href="/wiki/WikiEnd">WikiEnd</a>, <a href="/wiki/WikiStart">WikiStart</a>
</p>
------------------------------
[[TitleIndex(...)]]
============================== TitleIndex, default format with prefix
[[TitleIndex(Wiki)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
[[TitleIndex(...)]]
============================== TitleIndex, compact format with prefix
[[TitleIndex(Wiki,format=compact)]]
------------------------------
<p>
<a href="/wiki/WikiEnd">WikiEnd</a>, <a href="/wiki/WikiStart">WikiStart</a>
</p>
------------------------------
[[TitleIndex(...)]]
============================== TitleIndex, default format with prefix hidden
[[TitleIndex(Wiki,hideprefix)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiEnd">End</a></li><li><a href="/wiki/WikiStart">Start</a></li></ul></div><p>
</p>
------------------------------
[[TitleIndex(...)]]
============================== TitleIndex, compact format with prefix hidden
[[TitleIndex(Wiki,hideprefix,format=compact)]]
------------------------------
<p>
<a href="/wiki/WikiEnd">End</a>, <a href="/wiki/WikiStart">Start</a>
</p>
------------------------------
[[TitleIndex(...)]]
"""  # noqa: E501


def titleindex2_setup(tc):
    add_pages(tc, ["WikiEnd"])


TITLEINDEX3_MACRO_TEST_CASES = """
============================== TitleIndex, group format
[[TitleIndex(Wiki,format=group)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><strong>Wiki</strong><ul><li><strong>End</strong><ul><li><a href="/wiki/WikiEnd/First">WikiEnd/First</a></li><li><a href="/wiki/WikiEnd/Second">WikiEnd/Second</a></li></ul></li><li><strong>Start</strong><ul><li><a href="/wiki/WikiStart">WikiStart</a></li><li><a href="/wiki/WikiStart/First">WikiStart/First</a></li><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li><li><a href="/wiki/WikiStart/Third">WikiStart/Third</a></li></ul></li></ul></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, hierarchy format
[[TitleIndex(WikiStart/, format=hierarchy)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li>WikiStart<ul><li><a href="/wiki/WikiStart/First">First</a></li><li><a href="/wiki/WikiStart/Second">Second</a></li><li><a href="/wiki/WikiStart/Third">Third</a></li></ul></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, group format, prefix hidden
[[TitleIndex(Wiki,hideprefix,format=group)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><strong>End</strong><ul><li><a href="/wiki/WikiEnd/First">End/First</a></li><li><a href="/wiki/WikiEnd/Second">End/Second</a></li></ul></li><li><strong>Start</strong><ul><li><a href="/wiki/WikiStart">Start</a></li><li><a href="/wiki/WikiStart/First">Start/First</a></li><li><a href="/wiki/WikiStart/Second">Start/Second</a></li><li><a href="/wiki/WikiStart/Third">Start/Third</a></li></ul></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, hierarchy format, prefix hidden
[[TitleIndex(WikiStart/,hideprefix,format=hierarchy)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart/First">First</a></li><li><a href="/wiki/WikiStart/Second">Second</a></li><li><a href="/wiki/WikiStart/Third">Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix
[[TitleIndex(../../WikiStart)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart">WikiStart</a></li><li><a href="/wiki/WikiStart/First">WikiStart/First</a></li><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li><li><a href="/wiki/WikiStart/Third">WikiStart/Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix with trailing slash
[[TitleIndex(../../WikiStart/)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart/First">WikiStart/First</a></li><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li><li><a href="/wiki/WikiStart/Third">WikiStart/Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix ..
[[TitleIndex(..)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart">WikiStart</a></li><li><a href="/wiki/WikiStart/First">WikiStart/First</a></li><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li><li><a href="/wiki/WikiStart/Third">WikiStart/Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix ../
[[TitleIndex(../)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart/First">WikiStart/First</a></li><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li><li><a href="/wiki/WikiStart/Third">WikiStart/Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix .
[[TitleIndex(.)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart/Second">WikiStart/Second</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative prefix ./
[[TitleIndex(./)]]
------------------------------
<p>
</p><div class="titleindex"><ul></ul></div><p>
</p>
------------------------------
============================== TitleIndex, relative hidden prefix ../
[[TitleIndex(../,hideprefix)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart/First">First</a></li><li><a href="/wiki/WikiStart/Second">Second</a></li><li><a href="/wiki/WikiStart/Third">Third</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, top-level pages only
[[TitleIndex(depth=0)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
"""  # noqa: E501


def titleindex3_setup(tc):
    add_pages(
        tc,
        [
            "WikiStart/First",
            "WikiStart/Second",
            "WikiStart/Third",
            "WikiEnd/First",
            "WikiEnd/Second",
        ],
    )


TITLEINDEX4_MACRO_TEST_CASES = """
============================== TitleIndex group and page with numbers (#7919)
[[TitleIndex(format=group)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><strong>0.11</strong><ul><li><strong>Group</strong><ul><li><a href="/wiki/0.11/GroupOne">0.11/GroupOne</a></li><li><a href="/wiki/0.11/GroupTwo">0.11/GroupTwo</a></li></ul></li><li><a href="/wiki/0.11/Test">0.11/Test</a></li></ul></li><li><strong>Test</strong><ul><li><strong>0.11</strong><ul><li><a href="/wiki/Test0.11/Abc">Test0.11/Abc</a></li><li><a href="/wiki/Test0.11Abc">Test0.11Abc</a></li></ul></li><li><strong>0.12</strong><ul><li><a href="/wiki/Test0.12Def">Test0.12Def</a></li><li><a href="/wiki/Test0.12Ijk">Test0.12Ijk</a></li></ul></li><li><strong>0.13</strong><ul><li><a href="/wiki/Test0.13alpha">Test0.13alpha</a></li><li><a href="/wiki/Test0.13beta">Test0.13beta</a></li></ul></li><li><a href="/wiki/Test0.131">Test0.131</a></li><li><a href="/wiki/Test2">Test2</a></li><li><a href="/wiki/TestTest">TestTest</a></li><li><a href="/wiki/TestThing">TestThing</a></li></ul></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, compact format with prefix hidden, including Test0.13*
[[TitleIndex(Test,format=compact,include=*0.13*)]]
------------------------------
<p>
<a href="/wiki/Test0.131">Test0.131</a>, <a href="/wiki/Test0.13alpha">Test0.13alpha</a>, <a href="/wiki/Test0.13beta">Test0.13beta</a>
</p>
------------------------------
============================== TitleIndex, compact format with prefix hidden, including Test0.13* but excluding Test0.131
[[TitleIndex(Test,format=compact,include=*0.13*,exclude=*1)]]
------------------------------
<p>
<a href="/wiki/Test0.13alpha">Test0.13alpha</a>, <a href="/wiki/Test0.13beta">Test0.13beta</a>
</p>
------------------------------
============================== TitleIndex, compact format, excluding various topics
[[TitleIndex(Test,format=compact,exclude=Test0.13*:*0.11*:Test2:Test*i*)]]
------------------------------
<p>
<a href="/wiki/Test0.12Def">Test0.12Def</a>, <a href="/wiki/Test0.12Ijk">Test0.12Ijk</a>, <a href="/wiki/TestTest">TestTest</a>
</p>
------------------------------
============================== TitleIndex, compact format, including and excluding various topics
[[TitleIndex(format=compact,include=*Group*:test2,exclude=*One)]]
------------------------------
<p>
<a href="/wiki/0.11/GroupTwo">0.11/GroupTwo</a>
</p>
------------------------------
"""  # noqa: E501


def titleindex4_setup(tc):
    add_pages(
        tc,
        [
            "TestTest",
            "TestThing",
            "Test2",
            "Test0.11Abc",
            "Test0.11/Abc",
            "Test0.12Def",
            "Test0.12Ijk",
            "Test0.13alpha",
            "Test0.13beta",
            "Test0.131",
            "0.11/Test",
            "0.11/GroupOne",
            "0.11/GroupTwo",
        ],
    )


TITLEINDEX5_MACRO_TEST_CASES = """
============================== TitleIndex, hierarchy format with complex hierarchy
[[TitleIndex(format=hierarchy)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/TracDev">TracDev</a><ul><li><a href="/wiki/TracDev/ApiChanges">ApiChanges</a><ul><li><a href="/wiki/TracDev/ApiChanges/0.10">0.10</a></li><li><a href="/wiki/TracDev/ApiChanges/0.11">0.11</a></li><li><a href="/wiki/TracDev/ApiChanges/0.12">0.12</a><ul><li>Missing<ul><li><a href="/wiki/TracDev/ApiChanges/0.12/Missing/Exists">Exists</a></li></ul></li></ul></li></ul></li></ul></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, hierarchy format with complex hierarchy (and min=5)
[[TitleIndex(format=hierarchy,min=5)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><a href="/wiki/TracDev">TracDev</a><ul><li><a href="/wiki/TracDev/ApiChanges">ApiChanges</a></li><li><a href="/wiki/TracDev/ApiChanges/0.10">ApiChanges/0.10</a></li><li><a href="/wiki/TracDev/ApiChanges/0.11">ApiChanges/0.11</a></li><li><a href="/wiki/TracDev/ApiChanges/0.12">ApiChanges/0.12</a></li><li><a href="/wiki/TracDev/ApiChanges/0.12/Missing/Exists">ApiChanges/0.12/Missing/Exists</a></li></ul></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
============================== TitleIndex, group format with complex hierarchy
[[TitleIndex(format=group)]]
------------------------------
<p>
</p><div class="titleindex"><ul><li><strong>TracDev</strong><ul><li><a href="/wiki/TracDev">TracDev</a></li><li><strong>ApiChanges</strong><ul><li><a href="/wiki/TracDev/ApiChanges">TracDev/ApiChanges</a></li><li><a href="/wiki/TracDev/ApiChanges/0.10">TracDev/ApiChanges/0.10</a></li><li><a href="/wiki/TracDev/ApiChanges/0.11">TracDev/ApiChanges/0.11</a></li><li><strong>0.12</strong><ul><li><a href="/wiki/TracDev/ApiChanges/0.12">TracDev/ApiChanges/0.12</a></li><li><a href="/wiki/TracDev/ApiChanges/0.12/Missing/Exists">TracDev/ApiChanges/0.12/Missing/Exists</a></li></ul></li></ul></li></ul></li><li><a href="/wiki/WikiStart">WikiStart</a></li></ul></div><p>
</p>
------------------------------
"""  # noqa: E501


def titleindex5_setup(tc):
    add_pages(
        tc,
        [
            "TracDev",
            "TracDev/ApiChanges",
            "TracDev/ApiChanges/0.10",
            "TracDev/ApiChanges/0.11",
            "TracDev/ApiChanges/0.12",
            "TracDev/ApiChanges/0.12/Missing/Exists",
        ],
    )


@pytest.mark.parametrize(
    "case",
    [
        *macro_test_cases(TITLEINDEX1_MACRO_TEST_CASES),
        *macro_test_cases(TITLEINDEX2_MACRO_TEST_CASES, titleindex2_setup),
        *macro_test_cases(
            TITLEINDEX3_MACRO_TEST_CASES,
            titleindex3_setup,
            context=("wiki", "WikiStart/Second"),
        ),
        *macro_test_cases(TITLEINDEX4_MACRO_TEST_CASES, titleindex4_setup),
        *macro_test_cases(TITLEINDEX5_MACRO_TEST_CASES, titleindex5_setup),
    ],
)
def test_titleindex_macro(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_titleindex_macro_lists_the_pages_that_may_be_viewed(wiki_permissions):
    for name in ("WikiStart", "Public", "Private"):
        WikiPage.objects.create(name=name, version=1, text="--")

    class HidePrivate(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource and resource.id == "Private":
                return False
            return None

    registry.enable_component(HidePrivate)
    config.set("trac", "permission_policies", "HidePrivate, DefaultPermissionPolicy")
    context = web_context(MockRequest(), "wiki", "WikiStart")
    assert format_to_html(context, "[[TitleIndex(format=compact)]]") == (
        '<p>\n<a href="/wiki/Public">Public</a>, '
        '<a href="/wiki/WikiStart">WikiStart</a>\n</p>\n'
    )


# == [[RecentChanges]]

RECENTCHANGES_MACRO_TEST_CASES = """"
============================== RecentChanges, group option
[[RecentChanges()]]
[[RecentChanges(group=date)]]
[[RecentChanges(group=none)]]
[[RecentChanges(,2,group=none)]]
[[RecentChanges(Wiki,group=none)]]
[[RecentChanges(Wiki,1,group=none)]]
------------------------------
<p>
</p><div class="wikipage"><h3 class="section">%(date)s</h3><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li><li><a href="/wiki/WikiMid">WikiMid</a>
</li><li><a href="/wiki/WikiStart">WikiStart</a>
</li></ul></div><p>
</p><div class="wikipage"><h3 class="section">%(date)s</h3><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li><li><a href="/wiki/WikiMid">WikiMid</a>
</li><li><a href="/wiki/WikiStart">WikiStart</a>
</li></ul></div><p>
</p><div class="wikipage"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li><li><a href="/wiki/WikiMid">WikiMid</a>
</li><li><a href="/wiki/WikiStart">WikiStart</a>
</li></ul></div><p>
</p><div class="wikipage"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li><li><a href="/wiki/WikiMid">WikiMid</a>
</li></ul></div><p>
</p><div class="wikipage"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li><li><a href="/wiki/WikiMid">WikiMid</a>
</li><li><a href="/wiki/WikiStart">WikiStart</a>
</li></ul></div><p>
</p><div class="wikipage"><ul><li><a href="/wiki/WikiEnd">WikiEnd</a>
</li></ul></div><p>
</p>
==============================
[[RecentChanges(Trac, --)]]
------------------------------
<p>
<div class="system-message"><strong>Macro RecentChanges(Trac, --) failed</strong><pre>Invalid macro argument <code>--</code></pre></div>
</p>
------------------------------
"""  # noqa: E501


def recentchanges_setup(tc):
    def add_pages(tc, names):
        for name in names:
            now = datetime_now(utc)
            w = WikiPage.fetch(name)
            w.text = "--"
            w.save_changes("joe", "the page " + name, now)

    add_pages(
        tc,
        [
            "WikiMid",
            "WikiEnd",
        ],
    )
    tc.expected = tc.expected % {"date": format_date(tzinfo=utc, locale="en")}


@pytest.mark.parametrize(
    "case", macro_test_cases(RECENTCHANGES_MACRO_TEST_CASES, recentchanges_setup)
)
def test_recentchanges_macro(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_recentchanges_macro_links_to_the_last_change(mock_context):
    """A page with several versions has a link to the differences, and the
    pages are grouped by the day of their last change."""
    day = datetime(2020, 5, 17, 12, 0, tzinfo=utc)
    for name, days_ago in (("FirstPage", 2), ("SecondPage", 2), ("ThirdPage", 0)):
        page = WikiPage.fetch(name)
        page.text = "one"
        page.save_changes("joe", "", day - timedelta(days=days_ago, hours=1))
    page = WikiPage.fetch("FirstPage")
    page.text = "two"
    page.save_changes("joe", "", day - timedelta(days=2))

    assert format_to_html(mock_context, "[[RecentChanges]]") == (
        '<p>\n</p><div class="wikipage">'
        '<h3 class="section">05/17/2020</h3>'
        '<ul><li><a href="/wiki/ThirdPage">ThirdPage</a>\n</li></ul>'
        '<h3 class="section">05/15/2020</h3>'
        '<ul><li><a href="/wiki/FirstPage">FirstPage</a>'
        '<small> (<a href="/wiki/FirstPage?action=diff&amp;version=2">diff</a>)'
        "</small>\n</li>"
        '<li><a href="/wiki/SecondPage">SecondPage</a>\n</li></ul>'
        "</div><p>\n</p>\n"
    )
    # the prefix is matched with regard to case, whatever the database does
    assert format_to_html(mock_context, "[[RecentChanges(first)]]") == (
        '<p>\n</p><div class="wikipage"></div><p>\n</p>\n'
    )
    assert format_to_html(mock_context, "[[RecentChanges(Fi,5,group=none)]]") == (
        '<p>\n</p><div class="wikipage"><ul>'
        '<li><a href="/wiki/FirstPage">FirstPage</a>'
        '<small> (<a href="/wiki/FirstPage?action=diff&amp;version=2">diff</a>)'
        "</small>\n</li></ul></div><p>\n</p>\n"
    )


# == [[PageOutline]]

PAGEOUTLINE_MACRO_TEST_CASES = """"
==============================
[[PageOutline(a)]]
------------------------------
<p>
<div class="system-message"><strong>Macro PageOutline(a) failed</strong><pre>Invalid macro argument <code>a</code></pre></div>
</p>
==============================
[[PageOutline(a-b)]]
------------------------------
<p>
<div class="system-message"><strong>Macro PageOutline(a-b) failed</strong><pre>Invalid macro argument <code>a</code></pre></div>
</p>
==============================
[[PageOutline(0)]]
= Heading Level 1
== Heading Level 2
------------------------------
<p>
</p><div class="wiki-toc">
<ol>
  <li>
    <a href="#HeadingLevel1">Heading Level 1</a>
  </li>
</ol>
</div><p>
</p>
<h1 class="section" id="HeadingLevel1">Heading Level 1</h1>
<h2 class="section" id="HeadingLevel2">Heading Level 2</h2>
==============================
[[PageOutline(7)]]
===== Heading Level 5
====== Heading Level 6
------------------------------
<p>
</p><div class="wiki-toc">
                    <ol>
                      <li>
                        <a href="#HeadingLevel6">Heading Level 6</a>
                      </li>
                    </ol>
</div><p>
</p>
<h5 class="section" id="HeadingLevel5">Heading Level 5</h5>
<h6 class="section" id="HeadingLevel6">Heading Level 6</h6>
==============================
[[PageOutline(0-7)]]
= Heading Level 1
== Heading Level 2
=== Heading Level 3
==== Heading Level 4
===== Heading Level 5
====== Heading Level 6
------------------------------
<p>
</p><div class="wiki-toc">
<ol>
  <li>
    <a href="#HeadingLevel1">Heading Level 1</a>
    <ol>
      <li>
        <a href="#HeadingLevel2">Heading Level 2</a>
        <ol>
          <li>
            <a href="#HeadingLevel3">Heading Level 3</a>
            <ol>
              <li>
                <a href="#HeadingLevel4">Heading Level 4</a>
                <ol>
                  <li>
                    <a href="#HeadingLevel5">Heading Level 5</a>
                    <ol>
                      <li>
                        <a href="#HeadingLevel6">Heading Level 6</a>
                      </li>
                    </ol>
                  </li>
                </ol>
              </li>
            </ol>
          </li>
        </ol>
      </li>
    </ol>
  </li>
</ol>
</div><p>
</p>
<h1 class="section" id="HeadingLevel1">Heading Level 1</h1>
<h2 class="section" id="HeadingLevel2">Heading Level 2</h2>
<h3 class="section" id="HeadingLevel3">Heading Level 3</h3>
<h4 class="section" id="HeadingLevel4">Heading Level 4</h4>
<h5 class="section" id="HeadingLevel5">Heading Level 5</h5>
<h6 class="section" id="HeadingLevel6">Heading Level 6</h6>
"""  # noqa: E501


@pytest.mark.parametrize("case", macro_test_cases(PAGEOUTLINE_MACRO_TEST_CASES))
def test_pageoutline_macro(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_pageoutline_macro_styles(context):
    text = "[[PageOutline(%s)]]\n= One =\n== Two ==\n"

    pullout = format_to_html(context, text % "1-2, Contents")
    assert '<div class="wiki-toc"><h4 class="section">Contents</h4>' in pullout
    assert '<a href="#Two">Two</a>' in pullout

    inline = format_to_html(context, text % "2-2, , inline")
    assert "wiki-toc" not in inline
    assert '<a href="#One">One</a>' not in inline
    assert '<ol>\n      <li>\n        <a href="#Two">Two</a>' in inline

    unnumbered = format_to_html(context, text % "1, Contents, inline, unnumbered")
    assert '<div class="wiki-toc-un"><h4 class="section">Contents</h4>' in unnumbered


# == [[TracIni]]

TRACINI_MACRO_TEST_CASES = """\
============================== TracIni, option with empty doc (#10940)
[[TracIni(section-42)]]
------------------------------
<p>
</p><div class="tracini"><h3 id="section-42-section"><code>[section-42]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-42-option1-option">\
<td><a class="tracini-option" href="#section-42-option1-option"><code>option1</code></a></td><td></td>\
<td class="default"><code>value</code></td></tr>\
<tr class="odd" id="section-42-option2-option">\
<td><a class="tracini-option" href="#section-42-option2-option"><code>option2</code></a></td><td><p>
blah
</p>
</td><td class="default"><code>value</code></td></tr>\
<tr class="even" id="section-42-option3-option">\
<td><a class="tracini-option" href="#section-42-option3-option"><code>option3</code></a></td><td><p>
Doc for option3
</p>
</td><td class="default"><code>value</code></td></tr></tbody></table></div><p>
</p>
------------------------------
============================== TracIni, list option with sep=| (#11074)
[[TracIni(section-list)]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-list-section"><code>[section-list]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-list-option1-option">\
<td><a class="tracini-option" href="#section-list-option1-option"><code>option1</code></a></td><td></td>\
<td class="default"><code>4.2|42|42||0|enabled</code></td></tr>\
</tbody></table>\
</div><p>
</p>
------------------------------
============================== TracIni, option with "false" value as default
[[TracIni(section-def)]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-def-section"><code>[section-def]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-def-option1-option">\
<td><a class="tracini-option" href="#section-def-option1-option"><code>option1</code></a></td><td>\
</td><td class="nodefault">(no default)</td></tr>\
<tr class="odd" id="section-def-option2-option">\
<td><a class="tracini-option" href="#section-def-option2-option"><code>option2</code></a></td><td></td>\
<td class="nodefault">(no default)</td></tr>\
<tr class="even" id="section-def-option3-option">\
<td><a class="tracini-option" href="#section-def-option3-option"><code>option3</code></a></td><td></td>\
<td class="default"><code>0</code></td></tr>\
<tr class="odd" id="section-def-option4-option">\
<td><a class="tracini-option" href="#section-def-option4-option"><code>option4</code></a></td><td></td>\
<td class="default"><code>disabled</code></td></tr>\
<tr class="even" id="section-def-option5-option">\
<td><a class="tracini-option" href="#section-def-option5-option"><code>option5</code></a></td><td></td>\
<td class="nodefault">(no default)</td></tr>\
</tbody></table>\
</div><p>
</p>
------------------------------
============================== TracIni, option argument
[[TracIni(,option5)]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-def-section"><code>[section-def]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-def-option5-option">\
<td><a class="tracini-option" href="#section-def-option5-option"><code>option5</code></a></td><td></td>\
<td class="nodefault">(no default)</td></tr>\
</tbody></table>\
</div><p>
</p>
------------------------------
============================== TracIni, option named argument
[[TracIni(option=opt?o*[24])]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-42-section"><code>[section-42]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-42-option2-option">\
<td><a class="tracini-option" href="#section-42-option2-option"><code>option2</code></a></td><td><p>
blah
</p>
</td><td class="default"><code>value</code></td></tr></tbody></table>\
<h3 id="section-def-section"><code>[section-def]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-def-option2-option">\
<td><a class="tracini-option" href="#section-def-option2-option"><code>option2</code></a></td><td></td>\
<td class="nodefault">(no default)</td></tr>\
<tr class="odd" id="section-def-option4-option">\
<td><a class="tracini-option" href="#section-def-option4-option"><code>option4</code></a></td><td></td>\
<td class="default"><code>disabled</code></td></tr>\
</tbody></table>\
</div><p>
</p>
------------------------------
============================== TracIni, section and option named argument
[[TracIni(section=section-*,option=opt*[13])]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-42-section"><code>[section-42]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-42-option1-option">\
<td><a class="tracini-option" href="#section-42-option1-option"><code>option1</code></a></td><td></td>\
<td class="default"><code>value</code></td></tr>\
<tr class="odd" id="section-42-option3-option">\
<td><a class="tracini-option" href="#section-42-option3-option"><code>option3</code></a></td>\
<td><p>
Doc for option3
</p>
</td><td class="default"><code>value</code></td></tr>\
</tbody></table>\
<h3 id="section-def-section"><code>[section-def]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-def-option1-option">\
<td><a class="tracini-option" href="#section-def-option1-option"><code>option1</code></a></td><td></td>\
<td class="nodefault">(no default)</td></tr>\
<tr class="odd" id="section-def-option3-option">\
<td><a class="tracini-option" href="#section-def-option3-option"><code>option3</code></a></td><td></td>\
<td class="default"><code>0</code></td></tr>\
</tbody></table>\
<h3 id="section-list-section"><code>[section-list]</code></h3>\
<table class="wiki"><tbody>\
<tr class="even" id="section-list-option1-option">\
<td><a class="tracini-option" href="#section-list-option1-option"><code>option1</code></a></td><td></td>\
<td class="default"><code>4.2|42|42||0|enabled</code></td></tr>\
</tbody></table>\
</div><p>
</p>
------------------------------
============================== TracIni, section with no options
[[TracIni(section=section-no-options)]]
------------------------------
<p>
</p><div class="tracini">\
<h3 id="section-no-options-section"><code>[section-no-options]</code></h3>\
<p>
No options
</p>
</div><p>
</p>
------------------------------
============================== TracIni, ordered arguments don't glob
[[TracIni(section*,option*)]]
------------------------------
<p>
</p><div class="tracini"></div><p>
</p>
------------------------------
"""  # noqa: E501


def tracini_setup(tc):
    tc._orig_registries = dict(ConfigSection.registry), dict(Option.registry)

    class Foo:
        section = ConfigSection("section-no-options", doc="No options")
        option_a1 = Option("section-42", "option1", "value", doc="")
        option_a2 = Option("section-42", "option2", "value", doc="blah")
        option_a3 = Option(
            "section-42",
            "option3",
            "value",
            doc="Doc for %(name)s",
            doc_args={"name": "option3"},
        )
        option_l1 = ListOption(
            "section-list",
            "option1",
            [4.2, "42", 42, None, 0, True],
            sep="|",
            keep_empty=True,
        )
        option_d1 = Option("section-def", "option1", None)
        option_d2 = Option("section-def", "option2", "")
        option_d3 = IntOption("section-def", "option3", 0)
        option_d4 = BoolOption("section-def", "option4", False)
        option_d5 = ListOption("section-def", "option5", [])


def tracini_teardown(tc):
    # Trac's test puts back the registries it has just added to. Here the
    # options of the test are really gone afterwards.
    sections, options = tc._orig_registries
    ConfigSection.registry.clear()
    ConfigSection.registry.update(sections)
    Option.registry.clear()
    Option.registry.update(options)


@pytest.mark.parametrize(
    "case",
    macro_test_cases(TRACINI_MACRO_TEST_CASES, tracini_setup, tracini_teardown),
)
def test_tracini_macro(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_tracini_macro_documents_the_options_of_tracjo(context):
    html = format_to_html(context, "[[TracIni(wiki)]]")
    assert '<h3 id="wiki-section"><code>[wiki]</code></h3>' in html
    assert (
        '<tr class="even" id="wiki-max_size-option"><td>'
        '<a class="tracini-option" href="#wiki-max_size-option">'
        "<code>max_size</code></a></td><td><p>\n"
        "Maximum allowed wiki page size in characters.\n</p>\n</td>"
        '<td class="default"><code>262144</code></td></tr>'
    ) in html
    assert 'id="wiki-default_edit_area_height-option"' in html
    assert 'id="wiki-safe_schemes-option"' in html
    assert "trac-section" not in html

    # the documentation of a section
    html = format_to_html(context, "[[TracIni(section=mainnav)]]")
    assert '<h3 id="mainnav-section"><code>[mainnav]</code></h3><p>\n' in html
    assert "Configures the main navigation bar" in html

    # the options of the components that are disabled are left out
    assert 'id="wiki-max_size-option"' in format_to_html(
        context, "[[TracIni(wiki,max)]]"
    )
    registry.disable_component("tracjo.wiki.web_ui.WikiModule")
    assert 'id="wiki-max_size-option"' not in format_to_html(
        context, "[[TracIni(wiki,max)]]"
    )


# == [[MacroList]]


def macrolist_setup(tc):
    pass


MACROLIST_MACRO_TEST_CASES = """
==============================
[[MacroList(HelloWorld)]]
------------------------------
<p>
</p><div class="trac-macrolist"><h3 id="HelloWorld-macro"><code>[[HelloWorld]]</code></h3><p>
A dummy macro used by the unit test.
</p>
</div><p>
</p>
------------------------------
==============================
[[MacroList(NoDescription)]]
------------------------------
<p>
</p><div class="trac-macrolist"><h3 id="NoDescription-macro"><code>[[NoDescription]]</code></h3><em>No documentation found</em></div><p>
</p>
------------------------------
==============================
[[MacroList(ProviderMacro)]]
------------------------------
<p>
</p><div class="trac-macrolist"><h3 id="ProviderMacro1-macro"><code>[[ProviderMacro1]]</code></h3><p>
ProviderMacro1 description
</p>
</div><p>
</p>
------------------------------
"""  # noqa: E501


@pytest.mark.parametrize(
    "case", macro_test_cases(MACROLIST_MACRO_TEST_CASES, macrolist_setup)
)
def test_macrolist_macro(case, wiki_test_components):
    run_wikisyntax_test(case)


def test_macrolist_macro_lists_the_macros_of_the_wiki(mock_context):
    html = format_to_html(mock_context, "[[MacroList]]")
    names = re.findall(
        r'<h3 id="([^"]+)-macro"><code>\[\[([^\]]+)\]\]</code></h3>', html
    )
    assert all(id == name for id, name in names)
    names = [name for id, name in names]
    assert names == sorted(names)
    assert {
        "Image",
        "InterTrac",
        "InterWiki",
        "KnownMimeTypes",
        "MacroList",
        "PageOutline",
        "RecentChanges",
        "TitleIndex",
        "TracGuideToc",
        "TracIni",
    } <= set(names)
    assert "Display a list of all installed Wiki macros" in html

    # in short: one line each
    html = format_to_html(mock_context, "[[MacroList(*)]]")
    assert (
        '<h3 id="KnownMimeTypes-macro"><code>[[KnownMimeTypes]]</code></h3>'
        "List all known mime-types which can be used as "
        '<a class="missing wiki" href="/wiki/WikiProcessors" rel="nofollow">'
        "WikiProcessors</a>."
    ) in html

    # the macros with a name starting with the argument
    html = format_to_html(mock_context, "[[MacroList(Trac)]]")
    assert re.findall(r'<h3 id="([^"]+)-macro">', html) == [
        "TracAdminHelp",
        "TracGuideToc",
        "TracIni",
    ]


def test_macrolist_macro_with_aliases_and_errors(context):
    class TwoNamesMacro(WikiMacroBase):
        """Insert something."""

        def get_macros(self):
            return ["TwoNames", "OtherName"]

    class FailingMacro(WikiMacroBase):
        def get_macro_description(self, name):
            raise ValueError("no description, sorry")

    registry.enable_component(TwoNamesMacro)
    registry.enable_component(FailingMacro)
    assert format_to_html(context, "[[MacroList(TwoNames)]]") == (
        '<p>\n</p><div class="trac-macrolist">'
        '<h3 id="TwoNames-macro"><code>[[TwoNames]]</code></h3>'
        "<p><strong>Aliases:</strong><code> [[OtherName]]</code></p>"
        "<p>\nInsert something.\n</p>\n"
        "</div><p>\n</p>\n"
    )
    assert format_to_html(context, "[[MacroList(Failing)]]") == (
        '<p>\n</p><div class="trac-macrolist">'
        '<h3 id="Failing-macro"><code>[[Failing]]</code></h3>'
        '<div class="system-message"><strong>Error: Can\'t get description for '
        "macro Failing</strong><pre>no description, sorry</pre></div>"
        "</div><p>\n</p>\n"
    )


# == [[KnownMimeTypes]]


def test_knownmimetypes_macro(context):
    html = format_to_html(context, "[[KnownMimeTypes]]")
    assert html.startswith(
        '<p>\n</p><div class="mimetypes"><table class="wiki"><thead><tr>'
        '<th>MIME Types</th><th><a href="/wiki/WikiProcessors">WikiProcessors</a>'
        "</th></tr></thead><tbody>"
    )
    assert (
        '<tr><th style="text-align: left"><code>text/x-trac-wiki</code></th>'
        "<td><code>moin trac-wiki</code></td></tr>"
    ) in html
    mime_types = re.findall(r"<tr><th[^>]*><code>([^<]+)</code></th>", html)
    assert mime_types == sorted(mime_types)
    assert "image/svg+xml" in mime_types

    # with a filter
    html = format_to_html(context, "[[KnownMimeTypes(image/*)]]")
    mime_types = re.findall(r"<tr><th[^>]*><code>([^<]+)</code></th>", html)
    assert mime_types
    assert all(mime_type.startswith("image/") for mime_type in mime_types)


# == [[TracGuideToc]]


def test_tracguidetoc_macro(context):
    from tracjo.wiki.macros import TracGuideTocMacro

    WikiPage.objects.create(name="TracInstall", version=1, text="--")
    context = web_context(context.req, "wiki", "TracGuide")
    html = format_to_html(context, "[[TracGuideToc]]")
    assert html.startswith(
        '<p>\n</p><div class="wiki-toc"><h4>Table of Contents</h4><ul>'
        '<li class="active"><a class="missing" href="/wiki/TracGuide">Index</a></li>'
        '<li><a href="/wiki/TracInstall">Installation</a></li>'
        '<li><a class="missing" href="/wiki/TracInterfaceCustomization">'
        "Customization</a></li>"
    )
    assert html.count("<li") == len(TracGuideTocMacro.TOC) == 24

    # scoped: the guide of a translation or of a version
    WikiPage.objects.create(name="0.11/TracGuide", version=1, text="--")
    context = web_context(context.req, "wiki", "0.11/TracInstall")
    html = format_to_html(context, "[[TracGuideToc]]")
    assert (
        '<li><a href="/wiki/0.11/TracGuide">Index</a></li>'
        '<li class="active"><a class="missing" href="/wiki/0.11/TracInstall">'
        "Installation</a></li>"
    ) in html
