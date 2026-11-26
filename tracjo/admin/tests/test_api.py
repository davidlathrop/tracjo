import os
from functools import partial

import pytest
from django.template import Context, Template

from tracjo.admin import api
from tracjo.admin.api import (
    AdminCommandError,
    IAdminPanelProvider,
    PathList,
    PrefixList,
    get_console_locale,
    get_dir_list,
)
from tracjo.core.components import Component, Interface
from tracjo.core.config import config
from tracjo.core.href import Href
from tracjo.core.management import base


def test_admin_command_error_is_the_one_of_management_commands():
    assert AdminCommandError is base.AdminCommandError


def test_console_formats():
    assert api.console_date_format == "%Y-%m-%d"
    assert api.console_datetime_format == "%Y-%m-%d %H:%M:%S"
    assert api.console_date_format_hint == "YYYY-MM-DD"


@pytest.mark.django_db
def test_admin_panel_provider_interface():
    assert issubclass(IAdminPanelProvider, Interface)

    class Incomplete(Component, IAdminPanelProvider):
        def get_admin_panels(self, request):
            return []

    with pytest.raises(TypeError):
        Incomplete()


def test_prefix_list():
    prefixes = PrefixList(["wiki", "wikistart", "ticket"])
    assert sorted(prefixes.complete("wi")) == ["wiki", "wikistart"]
    assert prefixes.complete("x") == []


def test_get_dir_list(tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "inner.txt").write_text("")
    (tmp_path / "file.txt").write_text("")
    (tmp_path / "other.ini").write_text("")
    monkeypatch.chdir(tmp_path)

    paths = get_dir_list("")
    assert isinstance(paths, PathList)
    assert sorted(paths) == ["file.txt", "other.ini", os.path.join("sub", "")]
    assert get_dir_list("", dirs_only=True) == [os.path.join("sub", "")]
    assert get_dir_list(os.path.join("sub", "in")) == [os.path.join("sub", "inner.txt")]
    assert get_dir_list(os.path.join("missing", "x")) == []

    # A file that is the only match is complete: a space follows it.
    assert paths.complete("fi") == ["file.txt "]
    assert paths.complete("su") == [os.path.join("sub", "")]
    assert sorted(paths.complete("")) == sorted(paths)


@pytest.fixture
def no_locale(monkeypatch):
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)


def test_get_console_locale(no_locale, monkeypatch):
    assert get_console_locale(use_config=False) is None
    assert get_console_locale("fr", use_config=False) == "fr"
    assert get_console_locale("pt_BR", use_config=False) == "pt-br"
    assert get_console_locale("xx", use_config=False) is None

    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert get_console_locale(use_config=False) == "de"
    monkeypatch.setenv("LC_MESSAGES", "C")
    assert get_console_locale(use_config=False) == "de"
    monkeypatch.setenv("LC_ALL", "es_AR.UTF-8@euro")
    assert get_console_locale(use_config=False) == "es-ar"
    monkeypatch.setenv("LANGUAGE", "it:fr")
    assert get_console_locale(use_config=False) == "it"
    # the language asked for goes first
    assert get_console_locale("ja", use_config=False) == "ja"
    assert get_console_locale(categories=("LANG",), use_config=False) == "de"


@pytest.mark.django_db
def test_get_console_locale_from_configuration(no_locale, monkeypatch):
    assert get_console_locale() is None
    config.set("trac", "default_language", "pt_BR")
    assert get_console_locale() == "pt-br"
    assert get_console_locale(use_config=False) is None
    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    assert get_console_locale() == "fr"


# -- the template tags


def render(template, **context):
    return Template("{% load trac_admin %}" + template).render(Context(context))


def test_panel_href_tag():
    panel_href = partial(Href("/trac"), "admin", "ticket", "versions")
    assert render("{% panel_href %}", panel_href=panel_href) == (
        "/trac/admin/ticket/versions"
    )
    assert render(
        "{% panel_href name order='asc' %}", panel_href=panel_href, name="1.0 beta"
    ) == ("/trac/admin/ticket/versions/1.0%20beta?order=asc")
    # the function is also usable as it is
    assert render("{{ panel_href }}", panel_href=panel_href) == (
        "/trac/admin/ticket/versions"
    )


def test_sorted_items_filter():
    mapping = {"b": 1, "A": 2, "a": 3, "C": 4}
    template = "{% for k, v in mapping|sorted_items %}{{ k }}{{ v }} {% endfor %}"
    assert render(template, mapping=mapping) == "A2 a3 b1 C4 "
    template = "{% for k, v in mapping|sorted_items:True %}{{ k }}{{ v }} {% endfor %}"
    assert render(template, mapping=mapping) == "A2 C4 a3 b1 "
    assert render(template, mapping=None) == ""
    # a key is not mistaken for the method of the dict
    template = "{% for k, v in mapping|sorted_items %}{{ k }} {% endfor %}"
    assert render(template, mapping={"items": 1, "keys": 2}) == "items keys "


def test_unicode_to_base64_filter():
    assert render("{{ subject|unicode_to_base64 }}", subject="admin") == "YWRtaW4="
    assert render("{{ subject|unicode_to_base64 }}", subject="üser") == "w7xzZXI="


@pytest.mark.django_db
def test_safe_wiki_to_html_tag():
    from tracjo.web.chrome import web_context
    from tracjo.web.testing import MockRequest

    context = web_context(MockRequest())
    html = render(
        "{% safe_wiki_to_html context text %}", context=context, text="Some ''text''"
    )
    assert html.strip() == "<p>\nSome <em>text</em>\n</p>"
    assert (
        render("{% safe_wiki_to_html context text %}", context=context, text="") == ""
    )
