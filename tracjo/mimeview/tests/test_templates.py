"""Tests of the templates of the app and of the ``mimeview`` template
library."""

import io
import re

import pytest
from django.template import TemplateSyntaxError, engines
from django.template.loader import render_to_string

from tracjo.mimeview.api import Mimeview
from tracjo.mimeview.templatetags import mimeview as tags
from tracjo.utils.html import Markup, tag
from tracjo.versioncontrol.diff import diff_blocks, get_diff_options
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

from . import diff_div_reference


def render(source, **data):
    template = engines["django"].from_string("{% load i18n trac mimeview %}" + source)
    return template.render(data)


def squeeze(markup):
    """Reduce every run of whitespace to a space."""
    return " ".join(markup.split())


# -- trimblocks


def test_trimblocks_removes_the_lines_of_block_tags():
    source = (
        "{% trimblocks %}\n"
        "<ul>\n"
        "  {% for item in items %}\n"
        "  {% if item %}\n"
        "  <li>{{ item }}</li>\n"
        "  {% else %}\n"
        "  <li class='empty'></li>\n"
        "  {% endif %}\n"
        "  {% endfor %}\n"
        "</ul>\n"
    )
    assert render(source, items=["a", "", "b"]) == (
        "<ul>\n  <li>a</li>\n  <li class='empty'></li>\n  <li>b</li>\n</ul>"
    )
    # without the tag, each of those lines leaves an empty line
    assert render(source.replace("{% trimblocks %}\n", ""), items=["a"]) == (
        "<ul>\n  \n  \n  <li>a</li>\n  \n  \n</ul>\n"
    )


def test_trimblocks_keeps_blank_lines_and_inline_tags():
    source = (
        "{% trimblocks %}\n"
        "first\n"
        "\n"
        "  {% if yes %}  inline  {% endif %}  \n"
        "a{% if yes %} b{% endif %} c\n"
        "  {{ value }}\n"
        "  {% translate 'text' %}\n"
        "{% if yes %}\n"
        "\n"
        "last{% endif %}\n"
    )
    assert render(source, yes=True, value="v") == (
        "first\n\n  inline    \na b c\n  v\n  text\n\nlast"
    )


def test_trimblocks_comments():
    """A line with a one-line comment gives an empty line (Trac's
    ``##`` comments), a block comment gives nothing."""
    source = (
        "{% trimblocks %}\n"
        "  {# a comment #}\n"
        "a\n"
        "  {% comment %}\n  several\n  lines\n  {% endcomment %}\n"
        "b {# an inline comment #} c\n"
        "  {% if yes %}\n"
        "  {# another comment #}\n"
        "  d\n"
        "  {% endif %}\n"
    )
    assert render(source, yes=True) == "\na\nb  c\n\n  d\n"


def test_trimblocks_tags_storing_their_result():
    source = (
        "{% trimblocks %}\n"
        "  {% with name='x' %}\n"
        "  {% htmlattrs id=name as attrs %}\n"
        "  {% translate 'Text' as label %}\n"
        "  <b{{ attrs }}>{{ label }}</b>\n"
        "  {% setblock link %}<a>{{ name }}</a>{% endsetblock %}\n"
        "  {% blocktranslate trimmed %}\n"
        "  See {{ link }}.\n"
        "  {% endblocktranslate %}\n"
        "  {% endwith %}\n"
    )
    assert render(source) == '  <b id="x">Text</b>\nSee <a>x</a>.'


def test_trimblocks_applies_from_the_tag_on():
    source = (
        "  {% if yes %}\n  a\n  {% endif %}\n"
        "{% trimblocks %}\n"
        "  {% if yes %}\n  b\n  {% endif %}\n"
    )
    assert render(source, yes=True) == "  \n  a\n  \n  b\n"


def test_trimblocks_usage_errors():
    with pytest.raises(TemplateSyntaxError, match="takes no arguments"):
        render("{% trimblocks now %}")
    with pytest.raises(TemplateSyntaxError):
        render("{% if yes %}{% trimblocks %}{% endif %}")


# -- filters and tags


def test_item_at():
    assert tags.item_at(["a", "b"], 1) == "b"
    assert tags.item_at(["a", "b"], "0") == "a"
    assert tags.item_at(["a", "b"], 2) == ""
    assert tags.item_at(["a", "b"], -1) == ""
    assert tags.item_at(None, 0) == ""
    assert tags.item_at(["a"], None) == ""
    assert (
        render(
            "{% for x in a %}{{ b|item_at:forloop.counter0 }}{% endfor %}",
            a="123",
            b="xy",
        )
        == "xy"
    )


def test_first_last_and_htmlattrs():
    source = (
        "{% for line in lines %}"
        "<tr{% htmlattrs class=forloop.counter0|first_last:lines %}>"
        "{% endfor %}"
    )
    assert (
        render(source, lines="abc")
        == '<tr class="first"><tr class=""><tr class="last">'
    )
    assert render(source, lines="a") == '<tr class="first last">'
    assert render(
        "<a{% htmlattrs href=href title=title id=None %}>",
        href="/a?b=1&c=2",
        title='"x"',
    ) == ('<a href="/a?b=1&amp;c=2" title="&#34;x&#34;">')
    assert render("<a{% htmlattrs href=None %}>") == "<a>"


def test_diff_link_attrs():
    new = {"href": "/new", "title": "New"}
    assert tags.diff_link_attrs({}, new) == ' href="/new" title="New"'
    assert tags.diff_link_attrs({"href": "/item"}, new) == ' href="/item" title="New"'
    assert tags.diff_link_attrs({"href": None, "title": "<Item>"}, new) == (
        ' title="&lt;Item&gt;"'
    )
    assert tags.diff_link_attrs({}, {}) == ""
    assert tags.diff_link_attrs(None, "") == ""


class RenderedProperty:
    def __init__(self, name=None, name_attributes=None, content=None):
        self.name = name
        self.name_attributes = name_attributes
        self.content = content


def test_property_name_and_render_property():
    prop = {"name": "svn:<eol>", "old": {"value": "native"}, "new": None}
    assert tags.property_name(prop) == "<strong >svn:&lt;eol&gt;</strong>"
    rendered = RenderedProperty(
        tag.em("eol"), [("class", "trac-prop"), ("title", "End of line")], tag.b("LF")
    )
    prop = {"name": "svn:eol", "old": None, "new": {"rendered": rendered}}
    assert tags.property_name(prop) == (
        '<strong  class="trac-prop" title="End of line"><em>eol</em></strong>'
    )

    assert str(tags.render_property({"value": "<native>"})) == (
        "<em><code>&lt;native&gt;</code></em>"
    )
    assert tags.render_property({"value": Markup("<i>x</i>")}) == "<i>x</i>"
    assert str(tags.render_property({"value": tag.i("x")})) == "<i>x</i>"
    assert tags.render_property({"value": 42}) == 42
    assert tags.render_property({"value": None}) == ""
    assert str(tags.render_property({"rendered": rendered})) == "<b>LF</b>"
    assert tags.render_property(None) == ""


# -- diff_div.html


def load_reference():
    """Read ``diff_div.data``: the output of each case follows a
    ``# name`` line."""
    text = diff_div_reference.DATA_FILE.read_text(encoding="utf-8")
    parts = re.split(r"^# (\w+)\n", text, flags=re.MULTILINE)
    # each output is followed by the end of line closing it in the file
    return {
        name: output[:-1] for name, output in zip(parts[1::2], parts[2::2], strict=True)
    }


@pytest.mark.parametrize("name, data", list(diff_div_reference.cases()))
def test_diff_div_is_rendered_as_by_trac(name, data):
    expected = load_reference()[name]
    result = render_to_string("diff_div.html", data)
    assert result.splitlines() == expected.splitlines()
    assert result == expected


def test_diff_div_included_in_a_page():
    """The whitespace handling of the template ends with it."""
    data = {"changes": [], "diff": {"style": "inline"}}
    source = (
        "<form>\n"
        "  {% if yes %}\n"
        "  {% include 'diff_div.html' %}\n"
        "  {% endif %}\n"
        "</form>"
    )
    assert render(source, yes=True, **data) == (
        "<form>\n  \n  \n"
        '<div class="diff">\n\n  <ul class="entries">\n  </ul>\n</div>'
        "\n  \n</form>"
    )


def test_diff_div_reference_is_complete():
    assert list(load_reference()) == [
        name for name, _data in diff_div_reference.cases()
    ]


def test_diff_div_added_and_removed_lines():
    """The rows of added and removed lines are marked as first and last
    in the inline style only."""
    changes = [
        {
            "diffs": diff_blocks(["a", "b", "c", "d"], ["a", "d", "e", "f", "g"]),
            "props": [],
            "old": {"path": "x", "rev": "1", "shortrev": "1"},
            "new": {"path": "x", "rev": "2", "shortrev": "2"},
        }
    ]
    data = {
        "changes": changes,
        "diff": {"style": "inline"},
        "longcol": "",
        "shortcol": "",
    }
    result = render_to_string("diff_div.html", data)
    assert (
        '          <tr class="first">\n'
        '            <th>2</th><th>&nbsp;</th><td class="l"><del>b</del></td>\n'
        "          </tr>\n"
        '          <tr class="last">\n'
        '            <th>3</th><th>&nbsp;</th><td class="l"><del>c</del></td>\n'
    ) in result
    assert (
        '          <tr class="first">\n'
        '            <th>&nbsp;</th><th>3</th><td class="r"><ins>e</ins></td>\n'
        "          </tr>\n"
        '          <tr class="">\n'
        '            <th>&nbsp;</th><th>4</th><td class="r"><ins>f</ins></td>\n'
        "          </tr>\n"
        '          <tr class="last">\n'
        '            <th>&nbsp;</th><th>5</th><td class="r"><ins>g</ins></td>\n'
    ) in result

    data["diff"] = {"style": "sidebyside"}
    result = render_to_string("diff_div.html", data)
    assert (
        "          <tr>\n"
        '            <th>2</th><td class="l"><del>b</del></td>\n'
        '            <th>&nbsp;</th><td class="r"></td>\n'
    ) in result
    assert (
        "          <tr>\n"
        '            <th>&nbsp;</th><td class="l"></td>\n'
        '            <th>4</th><td class="r"><ins>f</ins></td>\n'
    ) in result
    assert "<tr class=" not in result


def test_diff_div_escapes_text():
    changes = [
        {
            "diffs": [
                [
                    {
                        "type": "unmod",
                        "base": {"offset": 0, "lines": ["<plain> & text"]},
                        "changed": {"offset": 0, "lines": [Markup("<b>markup</b>")]},
                    }
                ]
            ],
            "diffs_title": ["<title>"],
            "props": [],
            "comments": "<comment>",
            "old": {"path": "<x>", "rev": "<1>", "shortrev": "<a>"},
            "new": {
                "path": "<x>",
                "rev": "<2>",
                "shortrev": "<b>",
                "href": "/x?a=1&b=2",
            },
        }
    ]
    for style in ("inline", "sidebyside"):
        data = {
            "changes": changes,
            "diff": {"style": style},
            "longcol": "<File>",
            "shortcol": "<r>",
        }
        result = render_to_string("diff_div.html", data)
        assert '<a href="/x?a=1&amp;b=2">&lt;x&gt;</a>' in result
        assert "<pre>&lt;comment&gt;</pre>" in result
        assert "<span>&lt;plain&gt; &amp; text</span>" in result
        assert "&lt;File&gt; &lt;1&gt;" in result
        for unescaped in (
            "<plain>",
            "<comment>",
            "<x>",
            "<1>",
            "<2>",
            "<File>",
            "<r>",
            "<title>",
        ):
            assert unescaped not in result
    assert (
        '<a title=""\n'
        '                 href="/x?a=1&amp;b=2#L1"\n'
        "                 >&lt;r&gt;&lt;b&gt;</a>"
        in render_to_string(
            "diff_div.html",
            {
                "changes": changes,
                "diff": {"style": "inline"},
                "longcol": "",
                "shortcol": "<r>",
            },
        )
    )
    assert '<td class="r"><span><b>markup</b></span></td>' in result


def test_diff_div_properties():
    rendered = RenderedProperty(
        "svn:mergeinfo", {"class": "trac-prop"}, tag.ul(tag.li("/trunk:1-5"))
    )
    changes = [
        {
            "diffs": [],
            "old": {"path": "trunk", "rev": "1", "shortrev": "1"},
            "new": {"path": "trunk", "rev": "2", "shortrev": "2"},
            "props": [
                {
                    "name": "svn:eol-style",
                    "old": {"name": "svn:eol-style", "value": "<LF>", "rendered": None},
                    "new": {
                        "name": "svn:eol-style",
                        "value": "native",
                        "rendered": None,
                    },
                },
                {
                    "name": "svn:mergeinfo",
                    "diff": tag.li("Merged ", tag.em("/trunk"), class_="diff"),
                    "old": None,
                    "new": {
                        "name": "svn:mergeinfo",
                        "value": "/trunk:1-5",
                        "rendered": rendered,
                    },
                },
                {
                    "name": "svn:executable",
                    "old": {"name": "svn:executable", "value": Markup("<i>*</i>")},
                    "new": None,
                },
                {"name": "ignored", "old": None, "new": None},
            ],
        }
    ]
    data = {
        "changes": changes,
        "diff": {"style": "inline"},
        "longcol": "",
        "shortcol": "",
    }
    result = render_to_string("diff_div.html", data)
    assert (
        '      <ul class="props">\n'
        "        <li>\n"
        "Property <strong >svn:eol-style</strong> changed from "
        "<em><code>&lt;LF&gt;</code></em> to <em><code>native</code></em>"
        "        </li>\n"
        '        <li class="diff">Merged <em>/trunk</em></li>\n'
        "        <li>\n"
        'Property <strong  class="trac-prop">svn:mergeinfo</strong> set to '
        "<ul><li>/trunk:1-5</li></ul>"
        "        </li>\n"
        "        <li>\n"
        "Property <strong >svn:executable</strong> deleted"
        "        </li>\n"
        "      </ul>\n"
        "    </li>\n"
    ) in result
    assert "<table" not in result
    assert "ignored" not in result


# -- diff_options.html


@pytest.mark.django_db
def test_diff_options_defaults():
    _style, _options, diff = get_diff_options(MockRequest())
    html = squeeze(render_to_string("diff_options.html", {"diff": diff}))
    assert '<label for="style">View differences</label>' in html
    assert '<option selected="selected" value="inline">inline</option>' in html
    assert '<option value="sidebyside">side by side</option>' in html
    assert (
        '<label><input type="radio" name="contextall" value="0" checked="checked"/> '
        'Show</label> <label><input type="text" name="contextlines" id="contextlines" '
        'size="2" maxlength="3" value="2"/> lines around each change</label>'
    ) in html
    assert (
        '<label><input type="radio" name="contextall" value="1" /> '
        "Show the changes in full context</label>"
    ) in html
    assert "<legend>Ignore:</legend>" in html
    for name, label in (
        ("ignoreblanklines", "Blank lines"),
        ("ignorecase", "Case changes"),
        ("ignorewhitespace", "White space changes"),
    ):
        assert (
            f'<input type="checkbox" id="{name}" name="{name}" /> '
            f'<label for="{name}">{label}</label>'
        ) in html
    assert '<input type="submit" name="update" value="Update" />' in html


@pytest.mark.django_db
def test_diff_options_from_the_request():
    request = MockRequest(
        args={"style": "sidebyside", "contextall": "1", "contextlines": "-1"}
    )
    request.prefs["diff_ignorecase"] = "1"
    _style, _options, diff = get_diff_options(request)
    html = squeeze(render_to_string("diff_options.html", {"diff": diff}))
    assert '<option value="inline">inline</option>' in html
    assert (
        '<option selected="selected" value="sidebyside">side by side</option>' in html
    )
    assert '<input type="radio" name="contextall" value="0" />' in html
    assert '<input type="radio" name="contextall" value="1" checked="checked"/>' in html
    assert 'maxlength="3" value="all"/>' in html
    assert (
        '<input type="checkbox" id="ignorecase" name="ignorecase" checked="checked" />'
    ) in html
    assert (
        '<input type="checkbox" id="ignoreblanklines" name="ignoreblanklines" />'
    ) in html


# -- preview_file.html


@pytest.mark.django_db
def test_preview_file():
    context = web_context(MockRequest())
    mimeview = Mimeview()

    def preview(content, length, mimetype="text/plain"):
        data = mimeview.preview_data(
            context, io.BytesIO(content), length, mimetype, "file", "/raw/<file>"
        )
        return squeeze(render_to_string("preview_file.html", {"preview": data}))

    html = preview(b"some <text>\n", 12)
    assert html == '<div class="code"><pre>some &lt;text&gt; </pre></div>'

    html = preview(b"", 0)
    assert html == "<p> <strong>(The file is empty)</strong> </p>"

    html = preview(b"a\0b", 3, "application/octet-stream")
    assert html == (
        "<p> <strong>HTML preview not available</strong>, since no preview "
        'renderer could handle it. Try <a href="/raw/&lt;file&gt;">downloading</a> '
        "the file instead. </p>"
    )

    html = preview(b"x" * 10, 262144)
    assert html == (
        "<p> <strong>HTML preview not available</strong>, since the file size "
        'exceeds 256.0 KB. Try <a href="/raw/&lt;file&gt;">downloading</a> '
        "the file instead. </p>"
    )


def test_preview_file_without_download_link():
    preview = {"rendered": None, "size": 3, "raw_href": None}
    html = squeeze(render_to_string("preview_file.html", {"preview": preview}))
    assert 'Try <a href="">downloading</a>' in html
    assert "None" not in html


def test_templates_compile():
    """``prefs_pygments.html`` extends the template of the preferences
    pages, which is not there yet: at least it compiles."""
    for name in (
        "diff_div.html",
        "diff_options.html",
        "preview_file.html",
        "prefs_pygments.html",
    ):
        assert engines["django"].get_template(name)
