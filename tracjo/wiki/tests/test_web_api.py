"""The wiki text renderer of the automatic preview
(``trac/wiki/tests/web_api.py``)."""

import textwrap

import pytest
from django.test import Client
from django.urls import resolve

from tracjo.accounts.models import User
from tracjo.core.components import registry
from tracjo.web.testing import MockRequest
from tracjo.wiki.web_api import WikiRenderer, wiki_render

pytestmark = pytest.mark.django_db


def test_load_stylesheet():
    text = textwrap.dedent("""\
        {{{#!text/x-diff
        --- a/file.txt  2014-11-13 01:16:06 +0000
        +++ b/file.txt  2014-11-13 01:16:06 +0000
        @@ -1 +1 @@
        -old line
        +new line
        }}}
        """)
    req = MockRequest(
        method="POST",
        path_info="/wiki_render",
        args={"id": "WikiStart", "text": text},
    )

    assert resolve(req.path_info).func is wiki_render
    response = wiki_render(req)
    assert response.status_code == 200
    output = response.content
    assert b'<div class="wiki-code">' in output
    assert b'<table class="trac-diff inline"' in output
    assert b'jQuery.loadStyleSheet("/chrome/common/css/diff.css"' in output


def test_render(client):
    response = client.post("/wiki_render", {"text": "Some '''wiki''' text"})
    assert response.status_code == 200
    assert response["Content-Type"] == "text/html;charset=utf-8"
    assert response["Cache-Control"] == "must-revalidate"
    assert response["Expires"] == "Fri, 01 Jan 1999 00:00:00 GMT"
    html = response.content.decode()
    assert html.startswith("<p>\nSome <strong>wiki</strong> text\n</p>\n")
    # followed by what the page needs to load for the rendered text
    assert "<script" in html


def test_render_flavor_and_options(client):
    text = "Some '''wiki''' text\nand a second line " + "word " * 20

    html = client.post("/wiki_render", {"text": text, "flavor": "oneliner"})
    assert html.content.decode().startswith(
        "Some <strong>wiki</strong> text\nand a second line word"
    )
    assert b"<p>" not in html.content

    html = client.post(
        "/wiki_render", {"text": text, "flavor": "oneliner", "shorten": "1"}
    )
    assert "\u2026<script" in html.content.decode()

    html = client.post("/wiki_render", {"text": "a\nb", "escape_newlines": "true"})
    assert html.content.decode().startswith("<p>\na<br />\nb<br />\n</p>\n")
    html = client.post("/wiki_render", {"text": "a\nb", "escape_newlines": "false"})
    assert html.content.decode().startswith("<p>\na\nb\n</p>\n")


def test_render_in_the_context_of_a_resource(client, wiki_permissions):
    # relative links are resolved from the resource given
    response = client.post(
        "/wiki_render",
        {"realm": "wiki", "id": "Main/Sub", "version": "3", "text": "[..] [.]"},
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert '<a class="missing wiki">..</a>' in html
    wiki_permissions.grant_permission("anonymous", "WIKI_CREATE")
    response = client.post(
        "/wiki_render",
        {"realm": "wiki", "id": "Main/Sub", "version": "3", "text": "[..] [.]"},
    )
    html = response.content.decode()
    assert '<a class="missing wiki" href="/wiki/Main" rel="nofollow">..</a>' in html
    assert 'href="/wiki/Main/Sub" rel="nofollow">.</a>' in html
    # the default realm is the wiki
    response = client.post("/wiki_render", {"id": "Main/Sub", "text": "[..]"})
    assert 'href="/wiki/Main"' in response.content.decode()
    response = client.post("/wiki_render", {"realm": "ticket", "id": "1", "text": "x"})
    assert response.content.startswith(b"<p>\nx\n</p>\n")


def test_render_nothing(client):
    response = client.post("/wiki_render")
    assert response.status_code == 200
    assert not response.content.startswith(b"<p>")


def test_invalid_arguments(client):
    response = client.post("/wiki_render", {"text": "x", "version": "abc"})
    assert response.status_code == 400
    response = client.post("/wiki_render", {"text": "x", "shorten": "maybe"})
    assert response.status_code == 400


def test_get_is_for_administrators(client):
    assert client.get("/wiki_render", {"text": "x"}).status_code == 403
    client.force_login(User.objects.create(username="joe"))
    assert client.get("/wiki_render", {"text": "x"}).status_code == 403
    client.force_login(User.objects.create(username="root", is_superuser=True))
    response = client.get("/wiki_render", {"text": "x"})
    assert response.status_code == 200
    assert response.content.startswith(b"<p>\nx\n</p>\n")


def test_post_needs_the_csrf_token():
    client = Client(enforce_csrf_checks=True)
    assert client.post("/wiki_render", {"text": "x"}).status_code == 403


def test_disabled_component(client):
    registry.disable_component(WikiRenderer)
    assert client.post("/wiki_render", {"text": "x"}).status_code == 404


def test_not_a_default_handler():
    from tracjo.web.api import is_valid_default_handler

    assert not is_valid_default_handler(WikiRenderer())
