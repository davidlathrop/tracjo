"""Tests of the subject templates (not in Trac's tests: Trac renders them
with Jinja2). The expected texts are what Jinja2 renders, through Trac's
``_template_from_string``, for the same snippets and data."""

import pytest

from tracjo.notification.snippets import TemplateError, snippet_template

CONTEXT = {
    "prefix": "[Proj]",
    "summary": "the summary of a ticket",
    "ticket": {"id": 42, "status": "new"},
    "changes": {"fields": {"summary": {"old": "old one", "new": "new one"}}},
    "none": None,
    "tags": ["a", "b", "c"],
}


@pytest.mark.parametrize(
    "snippet, expected",
    [
        ("${prefix} #${ticket.id}: ${summary}", "[Proj] #42: the summary of a ticket"),
        ("#${ticket.id}: ${summary}", "#42: the summary of a ticket"),
        (
            "##${prefix}## #${ticket.id}: ${summary}",
            "##[Proj]## #42: the summary of a ticket",
        ),
        (
            "${prefix} (${ticket.status}) #${ticket.id}: ${summary}",
            "[Proj] (new) #42: the summary of a ticket",
        ),
        (
            "${prefix} ${summary|upper} ${summary|lower} ${summary|title}",
            "[Proj] THE SUMMARY OF A TICKET the summary of a ticket "
            "The Summary Of A Ticket",
        ),
        (
            "${summary|truncate(10)}|${summary|truncate(10, true)}"
            "|${summary|truncate(30)}",
            "the...|the sum...|the summary of a ticket",
        ),
        ("${missing}|${missing|default('x')}|${none}|${ticket.missing}", "|x||"),
        (
            "${'a' if ticket.status == 'new' else 'b'} ${ticket['status']} "
            "${changes.fields.summary.new}",
            "a new new one",
        ),
        (
            "${ticket.status in ['new', 'assigned']} ${not changes} ${1 + 2} "
            "${10 // 3} ${'x' * 3}",
            "True False 3 3 xxx",
        ),
        (
            "${missing is defined}|${prefix is defined}|${none is none}"
            "|${missing is undefined}",
            "False|True|True|True",
        ),
        (
            "${summary|replace('s', 'S')}|${summary|length}|${tags|join(', ')}"
            "|${tags|first}|${tags|last}",
            "the Summary of a ticket|23|a, b, c|a|c",
        ),
        ("{# a comment #}${prefix}  ", "[Proj]  "),
        ("${ summary }", "the summary of a ticket"),
        ("${changes.fields['summary']['old']}", "old one"),
        ("${prefix}${tags[0]}${tags[1:]}", "[Proj]a['b', 'c']"),
    ],
)
def test_render(snippet, expected):
    assert snippet_template(snippet).render(**CONTEXT) == expected


def test_multiline_expression():
    snippet = """\
${prefix} (${
   'new' if not changes
   else 'updated'
}) #${ticket.id}"""
    assert snippet_template(snippet).render(**CONTEXT) == "[Proj] (updated) #42"


@pytest.mark.parametrize(
    "snippet",
    [
        "{% if prefix %}x{% endif %}",
        "${prefix ~ summary}",
        "${summary|nosuchfilter}",
        "${prefix",
        "{# unterminated",
    ],
)
def test_unsupported(snippet):
    with pytest.raises(TemplateError):
        snippet_template(snippet).render(**CONTEXT)


def test_undefined_attribute_of_undefined():
    with pytest.raises(TemplateError):
        snippet_template("${missing.attribute}").render(**CONTEXT)


def test_private_and_data_altering_attributes():
    class Model:
        _secret = "secret"

        def delete(self):
            raise AssertionError("called")

        delete.alters_data = True

        def label(self):
            return "label"

    context = {"model": Model()}
    assert snippet_template("${model._secret}").render(context) == ""
    assert snippet_template("${model.label()}").render(context) == "label"
    with pytest.raises(TemplateError):
        snippet_template("${model.delete()}").render(context)
