import pytest
from django.template import engines

from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def render(source, request=None, **context):
    template = engines["django"].from_string("{% load i18n trac %}" + source)
    return template.render(context, request or MockRequest())


def test_href():
    assert render("{% href 'wiki' name action='edit' version=None %}", name="A B") == (
        "/wiki/A%20B?action=edit"
    )
    assert render("{% href 'ticket' 42 as url %}[{{ url }}]") == "[/ticket/42]"
    assert render("{% abs_href 'ticket' 42 %}") == "http://testserver/ticket/42"


def test_setblock_feeds_blocktranslate():
    source = (
        "{% setblock link %}<a href=\"{% href 'about' %}\">{{ label }}</a>"
        "{% endsetblock %}"
        "{% blocktranslate trimmed %}See {{ link }}.{% endblocktranslate %}"
    )
    assert render(source, label="<About>") == (
        'See <a href="/about">&lt;About&gt;</a>.'
    )


def test_class_attr_and_classes():
    assert render("<li{% class_attr first=a last=b %}>", a=True, b=False) == (
        '<li class="first">'
    )
    assert render("<li{% class_attr first=a %}>", a=False) == "<li>"
    assert render("{% classes 'nav' active=a %}", a=True) == "nav active"


def test_htmlattr_and_to_json():
    attrs = {"href": "/x?a=1&b=2", "title": None, "class": "c"}
    assert render("<a{{ attrs|htmlattr }}>", attrs=attrs) == (
        '<a class="c" href="/x?a=1&amp;b=2">'
    )
    assert render("{{ value|to_json }}", value={"a": "</script>"}) == (
        '{"a":"\\u003c/script\\u003e"}'
    )


def test_permission_helpers():
    from tracjo.core.resource import Resource
    from tracjo.web.testing import MockPerm

    request = MockRequest()
    source = (
        "{% if 'X' in perm %}a{% endif %}"
        "{% if 'X' in perm|on:resource %}b{% endif %}"
        "{% has_perm 'X' 'wiki' 'Page' as allowed %}{% if allowed %}c{% endif %}"
    )
    context = {"resource": Resource("wiki", "Page")}
    assert render(source, request, **context) == ""
    request.perm = MockPerm()
    assert render(source, request, **context) == "abc"


def test_sorted_items_and_get():
    assert (
        render(
            "{% for k, v in d|sorted_items %}{{ k }}={{ v }};{% endfor %}",
            d={"b": 2, "a": 1},
        )
        == "a=1;b=2;"
    )
    assert render("{{ d|get:'x.y' }}", d={"x.y": "dotted"}) == "dotted"


def test_wikihelp():
    source = (
        "{% wikihelp 'TracWiki' '#Macros' %}"
        "{% blocktranslate trimmed %}{{ note }} See {{ page }}."
        "{% endblocktranslate %}{% endwikihelp %}"
    )
    assert render(source) == (
        '<div class="trac-help"><strong>Note:</strong> See '
        '<a href="/wiki/TracWiki#Macros">TracWiki</a>.</div>'
    )


def test_date_tags_use_the_functions_of_the_template_data():
    """A request filter (Trac's timeline) can replace the presentation of
    dates by putting functions in the template data."""
    from datetime import UTC, datetime

    from tracjo.utils.html import tag

    def pretty_dateinfo(date, format=None, dateonly=False):
        return tag.a(f"{date.year}|{format}|{dateonly}", href="/timeline")

    def dateinfo(date):
        return tag.em(date.year)

    pretty_dateinfo.do_not_call_in_templates = True
    dateinfo.do_not_call_in_templates = True
    when = datetime(2020, 1, 2, tzinfo=UTC)
    source = "{% pretty_dateinfo when format='date' %} {% dateinfo when %}"
    assert (
        render(source, when=when, pretty_dateinfo=pretty_dateinfo, dateinfo=dateinfo)
        == '<a href="/timeline">2020|date|False</a> <em>2020</em>'
    )
    # without them, the chrome presents the date
    assert render("{% dateinfo when %}", when=when).startswith("<span title=")


# -- requests, resources and rendering contexts


def test_is_xhr():
    source = "{% if req|is_xhr %}fragment{% else %}page{% endif %}"
    xhr = MockRequest(headers={"X-Requested-With": "XMLHttpRequest"})
    assert render(source, req=MockRequest()) == "page"
    assert render(source, req=xhr) == "fragment"
    assert render(source, req=None) == "page"


def test_child_context_and_resource_child():
    from tracjo.core.resource import Resource
    from tracjo.web.chrome import web_context

    request = MockRequest()
    source = (
        "{% child_context context 'ticket' 42 as c1 %}"
        "{% child_context context 'source' '/' parent=repos as c2 %}"
        "{% child_context context 'source' '/' parent=missing as c3 %}"
        "{% resource_child repos 'source' 'file' version=3 as r %}"
        "{{ c1.resource.realm }}:{{ c1.resource.id }} in {{ c1.parent.resource.id }}"
        "|{{ c2.resource.id }}@{{ c2.resource.parent.id }}"
        "|{{ c3.resource.parent }}"
        "|{{ r.realm }}:{{ r.id }}@{{ r.version }} in {{ r.parent.id }}"
    )
    context = web_context(request, "wiki", "WikiStart")
    repos = Resource("repository", "repos")
    # an unresolved parent (a missing repository) is no parent
    assert render(source, request, context=context, repos=repos) == (
        "ticket:42 in WikiStart|/@repos|None|source:file@3 in repos"
    )


# -- the chrome, buttons and warnings


def test_chrome_info_script():
    from tracjo.web.chrome import add_script, chrome_info_script

    request = MockRequest()
    add_script(request, "common/js/late.js")
    markup = render("{% chrome_info_script %}", request)
    assert markup == str(chrome_info_script(request))
    assert '<script>jQuery.loadScript("/chrome/common/js/late.js", "")</script>' in (
        markup
    )


def test_captioned_button():
    request = MockRequest()
    source = "<input value=\"{% captioned_button '✎' 'Edit' %}\"/>"
    assert render(source, request) == '<input value="✎ Edit"/>'
    request.prefs["ui.use_symbols"] = "1"
    assert render(source, request) == '<input value="✎"/>'


def test_warnings():
    assert render("{% warnings messages %}", messages=[]) == ""
    assert render("{% warnings messages %}", messages=["<b>one</b>"]) == (
        '<div class="warning system-message" id="warning">'
        '<a class="trac-close-msg" href="#" title="Hide this warning">'
        "<span>close</span></a>"
        "<strong>Warning:</strong> &lt;b&gt;one&lt;/b&gt;</div>"
    )
    source = "{% warnings messages 'trac-preview-warning' close_message=False %}"
    assert render(source, messages=["one", "two"]) == (
        '<div class="warning system-message" id="trac-preview-warning">'
        "<strong>Warning:</strong> <ul><li>one</li><li>two</li></ul></div>"
    )


# -- dates, texts and values


def test_utimestamp():
    from datetime import UTC, datetime

    when = datetime(2020, 1, 2, 0, 0, 0, 7, tzinfo=UTC)
    assert render("{{ when|utimestamp }}", when=when) == "1577923200000007"


def test_capitalize():
    assert render("{{ text|capitalize }}", text="tICKET sTATUS") == "Ticket status"
    assert render("{{ text|capitalize }}", text="<b>") == "&lt;b&gt;"


def test_splitlines():
    source = "{% for line in text|splitlines %}[{{ line }}]{% endfor %}"
    assert render(source, text="one\r\ntwo\nthree") == "[one][two][three]"
    assert render(source, text="") == ""
    assert render(source, text=None) == ""


def test_item():
    source = "{{ row|item:'__color__' }}|{{ row|item:'missing' }}|{{ none|item:'x' }}"
    assert render(source, row={"__color__": 3}, none=None) == "3|None|None"


def test_zip_with():
    source = "{% for a, b in items|zip_with:others %}{{ a }}={{ b }};{% endfor %}"
    assert render(source, items=[1, 2, 3], others=["x", "y"]) == "1=x;2=y;3=None;"
    assert render(source, items=[1], others=None) == "1=None;"
    assert render(source, items=None, others=[1]) == ""


def test_none_if():
    source = "{% href 'browser' order=order|none_if:'name' %}"
    assert render(source, order="name") == "/browser"
    assert render(source, order="size") == "/browser?order=size"
