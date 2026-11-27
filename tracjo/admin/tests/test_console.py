"""The ``[[TracAdminHelp]]`` macro (Trac's ``TracAdminHelpMacro``)."""

import pytest

from tracjo.admin.console import TracAdminHelpMacro
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest
from tracjo.wiki.formatter import MacroError, format_to_html

pytestmark = pytest.mark.django_db


def expand(content):
    return str(TracAdminHelpMacro().expand_macro(None, "TracAdminHelp", content))


def test_help_of_one_command():
    html = expand("wiki export")
    assert html.startswith('<pre class="wiki">wiki export &lt;page&gt; [file]\n')
    assert "Export wiki page to file or stdout" in html
    assert "wiki import" not in html


def test_help_of_a_command_group():
    html = expand("wiki")
    assert "wiki export &lt;page&gt; [file]" in html
    assert "wiki import &lt;page&gt; [file]" in html
    assert "permission list" not in html


def test_help_of_a_console_command():
    # initenv is a command of the console itself, as in trac-admin.
    html = expand("initenv")
    assert html.startswith('<pre class="wiki">initenv [projectname]')
    assert "Create and initialize a new environment" in html


def test_help_of_all_commands():
    html = expand("")
    assert html.startswith('<pre class="wiki">help \n\n    Show documentation\n')
    assert "initenv [projectname]" in html
    assert "permission add &lt;user&gt; &lt;action&gt; [action] [...]" in html


def test_unknown_command():
    with pytest.raises(MacroError, match='Unknown trac-admin command "nosuch"'):
        expand("nosuch")


def test_macro_in_wiki_text():
    # The default page TracAdmin uses it.
    context = web_context(MockRequest(), "wiki", "TracAdmin")
    html = str(format_to_html(context, "[[TracAdminHelp(initenv)]]"))
    assert '<pre class="wiki">initenv [projectname]' in html
    assert "missing" not in html
