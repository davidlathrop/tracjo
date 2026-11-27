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
