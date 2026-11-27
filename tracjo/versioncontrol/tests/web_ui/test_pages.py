"""Tests of the version control pages on Git repositories, through Django's
test client: what Trac checks only by hand or with its functional tests
(the rendered pages, the downloads, the preferences of the diffs, the
feeds), and what the port adds (the URL configuration, the template tags).

The repositories are `WorkingCopy` instances (see ``conftest.py``),
cached and synchronized on every request.
"""

import io
import json
import re
import zipfile

import pytest
from django.test import Client

import tracjo
from tracjo.accounts.models import User
from tracjo.core.config import config
from tracjo.core.resource import Resource
from tracjo.perm.api import PermissionSystem
from tracjo.versioncontrol.api import DbRepositoryProvider, RepositoryManager
from tracjo.versioncontrol.web_ui.browser import (
    BrowserModule,
    DefaultPropertyRenderer,
    WikiPropertyRenderer,
)
from tracjo.versioncontrol.web_ui.changeset import (
    ChangesetModule,
    DefaultPropertyDiffRenderer,
)
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest
from tracjo.wiki.formatter import format_to_html

from ..conftest import add_git_repository
from ..helpers import set_config

pytestmark = pytest.mark.django_db

XHR = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def links_of(response):
    """The links of the page (``add_link``), once it is rendered."""
    chrome = response.wsgi_request.chrome
    return chrome.get("early_links") or chrome["links"]


def sync(reponame=""):
    """Synchronize the cache of a repository, as a request does."""
    RepositoryManager().get_repository(reponame).sync()


def content_of(response):
    if response.streaming:
        return b"".join(response.streaming_content)
    return response.content


def text_of(response):
    return content_of(response).decode("utf-8")


@pytest.fixture
def client():
    """A client logged in as ``admin``, who has ``TRAC_ADMIN``."""
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    client = Client()
    client.force_login(User.objects.get_or_create(username="admin")[0])
    return client


@pytest.fixture
def history(repository):
    """A history: a directory created, a file added, changed, moved."""
    wc = repository
    revs = {}
    revs["mkdir"] = wc.mkdir(["trunk/dir"], "Create trunk")
    revs["add"] = wc.add("trunk/README.txt", "line 1\nline 2\nline 3\n", "Add README")
    revs["edit"] = wc.add(
        "trunk/README.txt",
        "line 1\nline two\nline 3\nline 4\n",
        "Edit README\n\nsee ''the docs''",
    )
    wc.add("trunk/big.bin", b"\0" * 2000, "Add a binary file")
    wc.write("trunk/small.txt", "small")
    revs["bin"] = wc.head()
    wc.git("mv", "trunk/README.txt", "trunk/dir/README.txt")
    revs["move"] = wc.commit("Move README")
    sync()
    return revs


# -- the URLs


def test_file_redirects_to_the_browser(client, history):
    response = client.get("/file/trunk/README.txt", {"rev": history["edit"]})
    assert response.status_code == 301
    assert response["Location"] == f"/browser/trunk/README.txt?rev={history['edit']}"


def test_export_without_revision_is_not_found(client, history):
    assert client.get("/export/2").status_code == 404


def test_preselected_redirects(client, history):
    response = client.get("/browser", {"preselected": "/browser/trunk"})
    assert response.status_code == 302
    assert response["Location"] == "/browser/trunk"
    # elsewhere: ignored
    response = client.get("/browser", {"preselected": "/wiki/WikiStart"})
    assert response.status_code == 200


def test_alias_redirects(client, history, tmp_path):
    DbRepositoryProvider().add_alias("alias", "(default)")
    response = client.get("/browser/alias/trunk", {"rev": history["edit"]})
    assert response.status_code == 302
    assert response["Location"] == f"/browser/trunk?rev={history['edit']}"
    response = client.get("/log/alias/trunk", {"limit": "2"})
    assert response.status_code == 302
    assert response["Location"] == "/log/trunk?limit=2"
    response = client.get(f"/changeset/{history['edit']}/alias")
    assert response.status_code == 302
    assert response["Location"] == f"/changeset/{history['edit']}"


def test_browser_as_default_handler(client, history):
    set_config("trac", "default_handler", "BrowserModule")
    response = client.get("/")
    assert response.status_code == 200
    assert response.template_name == "browser.html"
    assert '<div id="content" class="browser">' in text_of(response)


def test_navigation(client, history):
    html = text_of(client.get("/log/trunk"))
    assert re.search(
        r'<li class="active"><a href="/browser">Browse Source</a></li>', html
    )
    # no viewable repository, no navigation item
    anonymous = Client()
    assert "Browse Source" not in text_of(anonymous.get("/wiki"))


# -- the browser


def test_directory_listing(client, history):
    response = client.get("/browser/trunk")
    assert response.status_code == 200
    html = text_of(response)
    data = response.context_data
    assert [entry.name for entry in data["dir"]["entries"]] == [
        "dir",
        "big.bin",
        "small.txt",
    ]
    assert '<table class="listing dirlist" id="dirlist">' in html
    assert '<a class="parent" title="Parent Directory"' in html
    assert '<meta name="ROBOTS" content="NOINDEX" />' in html
    assert "enableExpandDir(null" in html
    assert 'src="/chrome/common/js/expand_dir.js"' in html
    assert '<span title="2000 bytes">2.0 KB</span>' in html
    assert (
        '<a href="/export/HEAD/trunk/big.bin" class="trac-rawlink" title="Download">'
        in html.replace("\n       ", " ")
    )
    assert f"/log/trunk/dir?rev={history['move']}" in html
    assert f'href="/changeset/{history["move"]}/">&nbsp;</a>' in html
    assert re.search(r'<td class="change">\s*Move README\s*</td>', html)
    # Zip archive of the directory, alternate link
    assert (
        f'<link rel="alternate" class="zip" href="/browser/trunk?'
        f'format=zip&amp;rev={history["move"]}" title="Zip Archive" '
        'type="application/zip" />' in html
    )


def test_directory_listing_order(client, history):
    # the directories come first
    data = client.get("/browser/trunk", {"order": "size"}).context_data
    assert [e.name for e in data["dir"]["entries"]] == ["dir", "small.txt", "big.bin"]
    data = client.get("/browser/trunk", {"order": "name", "desc": "1"}).context_data
    assert [e.name for e in data["dir"]["entries"]] == ["dir", "small.txt", "big.bin"]
    data = client.get("/browser/trunk", {"order": "size", "desc": "1"}).context_data
    assert [e.name for e in data["dir"]["entries"]] == ["dir", "big.bin", "small.txt"]
    html = text_of(client.get("/browser/trunk", {"order": "date"}))
    assert '<th class="asc">' in html
    assert (
        'title="Sort by date (descending)"\n     href="/browser/trunk?desc=1&amp;'
        'order=date">' in html
    )


def test_directory_expansion(client, history):
    response = client.get("/browser/trunk", {"range_min_secs": "1"}, **XHR)
    assert response.status_code == 200
    assert response.template_name == "dir_entries.html"
    html = text_of(response)
    assert "<html" not in html
    assert html.count("<tr ") == 3
    assert response.context_data["properties"] is None


def test_repository_index(client, history, tmp_path):
    other = add_git_repository(tmp_path / "other", "other")
    other.add("file.txt", "content", "Add a file in other")
    sync("other")
    DbRepositoryProvider().modify_repository(
        "other", {"description": "The ''other'' one"}
    )
    response = client.get("/browser")
    html = text_of(response)
    assert '<h1 class="repoindex">Repository Index</h1>' in html
    assert '<table class="listing dirlist" id="repoindex">' in html
    assert '<span class="pathentry">Default Repository</span>' in html
    assert 'href="/browser/other">other</a>' in html
    assert "The <em>other</em> one" in html
    assert "Add a file in other" in html
    assert [r[0] for r in response.context_data["repo"]["repositories"]] == ["other"]


def test_file_preview(client, history):
    response = client.get("/browser/trunk/dir/README.txt")
    html = text_of(response)
    assert '<th id="L2"><a href="#L2">2</a></th><td>line two' in html
    assert "Last change</a> on this file was" in html
    assert '<span title="30 bytes">30 bytes</span>' in html
    assert (
        f'<link rel="alternate" href="/export/{history["move"]}/trunk/dir/README.txt"'
        in html
    )
    assert "Blame</a>" in html
    assert "annotate=blame" in html
    assert "enableBlame" not in html


def test_file_preview_at_revision(client, history):
    response = client.get("/browser/trunk/README.txt", {"rev": history["add"]})
    html = text_of(response)
    assert "Last change</a> on this file since" in html
    assert '<th id="L2"><a href="#L2">2</a></th><td>line 2' in html
    links = links_of(response)
    assert links["up"][0]["href"] == "/browser/trunk/README.txt"
    assert links["next"][0]["href"] == (
        f"/browser/trunk/README.txt?rev={history['edit']}"
    )


def test_file_blame(client, history):
    response = client.get("/browser/trunk/dir/README.txt", {"annotate": "blame"})
    html = text_of(response)
    assert '<meta name="ROBOTS" content="NOINDEX, NOFOLLOW" />' in html
    assert 'enableBlame("/changeset/", "", "trunk/dir/README.txt");' in html
    assert '<th class="blame" title="Revision in which the line changed">' in html
    assert f'class="blame r{history["edit"]}"' in html
    assert f">[{history['add'][:7]}]</a>" in html
    assert 'src="/chrome/common/js/blame.js"' in html
    assert "Normal</a>" in html


def test_binary_file(client, history):
    html = text_of(client.get("/browser/trunk/big.bin"))
    assert "<strong>HTML preview not available</strong>" in html
    assert "Plain Text" not in html


def test_raw_download(client, history):
    response = client.get("/browser/trunk/dir/README.txt", {"format": "raw"})
    assert content_of(response) == b"line 1\nline two\nline 3\nline 4\n"
    assert response["Content-Type"] == "text/plain; charset=utf-8"
    assert response["Content-Disposition"] == "attachment"
    assert response["Pragma"] == "no-cache"
    assert response["Cache-Control"] == "no-cache"
    assert response["Expires"] == "Fri, 01 Jan 1999 00:00:00 GMT"
    assert "Last-Modified" in response

    response = client.get(
        "/browser/trunk/dir/README.txt", {"format": "txt", "rev": history["move"]}
    )
    assert response["Content-Type"] == "text/plain"
    assert "Pragma" not in response

    set_config("browser", "render_unsafe_content", "enabled")
    response = client.get("/browser/trunk/dir/README.txt", {"format": "raw"})
    assert "Content-Disposition" not in response


def test_export(client, history):
    response = client.get(f"/export/{history['add']}/trunk/README.txt")
    assert content_of(response) == b"line 1\nline 2\nline 3\n"
    assert response["Content-Disposition"] == "attachment"
    assert "Pragma" not in response


def test_zip_download(client, history):
    response = client.get("/browser/trunk", {"format": "zip"})
    assert response["Content-Type"] == "application/zip"
    assert response["Content-Disposition"] == (
        f"inline; filename=trunk-{history['move']}.zip"
    )
    z = zipfile.ZipFile(io.BytesIO(content_of(response)))
    assert sorted(z.namelist()) == [
        "trunk/big.bin",
        "trunk/dir/",
        "trunk/dir/.keep",
        "trunk/dir/README.txt",
        "trunk/small.txt",
    ]
    assert z.read("trunk/dir/README.txt") == b"line 1\nline two\nline 3\nline 4\n"


def test_zip_download_of_a_path_not_downloadable(client, history):
    response = client.get("/browser/trunk/dir", {"format": "zip"})
    assert response.status_code == 500
    assert "Path not available for download" in text_of(response)


def test_missing_node(client, history):
    response = client.get("/browser/nowhere")
    assert response.status_code == 404
    html = text_of(response)
    assert "No node nowhere at revision" in html
    assert 'href="/log/nowhere?mode=path_history' in html


def test_invalid_revision(client, history):
    response = client.get("/browser/trunk", {"rev": "nosuchrev"})
    assert response.status_code == 404
    assert "Invalid changeset number" in text_of(response)


def test_property_renderers():
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "source", "/", parent=Resource("repository", ""))
    renderer = DefaultPropertyRenderer()
    assert renderer.render_property("p", "browser", context, {"p": "a"}) == "a"
    assert (
        str(renderer.render_property("p", "browser", context, {"p": "a\n<b>"}))
        == "<br />a<br />&lt;b&gt;"
    )
    wiki = WikiPropertyRenderer()
    assert wiki.match_property("trac:description", "browser") == 4
    assert wiki.match_property("trac:summary", "browser") == 4
    assert wiki.match_property("other", "browser") == 0
    props = {"trac:description": "''x''", "trac:summary": "'''y'''"}
    assert str(wiki.render_property("trac:description", "browser", context, props)) == (
        "<p>\n<em>x</em>\n</p>\n"
    )
    assert str(wiki.render_property("trac:summary", "browser", context, props)) == (
        "<strong>y</strong>"
    )
    browser = BrowserModule()
    config.set("browser", "hide_properties", "secret")
    assert browser.render_property("secret", "browser", context, {"secret": 1}) is None


def test_custom_colorizer():
    browser = BrowserModule()
    colorizer = browser.get_custom_colorizer()
    assert colorizer(0.0) == (136, 136, 255)
    assert colorizer(1.0) == (255, 136, 136)
    config.set("browser", "intermediate_point", "0.5")
    config.set("browser", "intermediate_color", "(0, 0, 0)")
    colorizer = browser.get_custom_colorizer()
    assert colorizer(0.5) == (0, 0, 0)
    assert colorizer(1.0) == (255, 136, 136)


# -- the changesets


def test_changeset(client, history):
    response = client.get(f"/changeset/{history['edit']}")
    assert response.status_code == 200
    html = text_of(response)
    assert f"Changeset {history['edit'][:7]}" in html
    assert "1 edited" in html
    assert '<a title="Show differences" href="#file0">1 diff</a>' in html
    assert '<table class="trac-diff inline" cellspacing="0">' in html
    assert "<del>2</del>" in html
    assert "<ins>two</ins>" in html
    assert "see <em>the docs</em>" in html
    # Git's revision properties
    assert '<dt class="property">Parents:</dt>' in html
    assert f'title="Add README">{history["add"][:7]}</a>' in html
    links = links_of(response)
    assert links["prev"][0]["href"] == f"/changeset/{history['add']}"
    assert links["next"][0]["href"] == f"/changeset/{history['bin']}"
    assert links["first"][0]["href"] == f"/changeset/{history['mkdir']}"
    assert links["last"][0]["href"] == f"/changeset/{history['move']}"
    assert links["alternate"][0]["href"] == f"?format=diff&new={history['edit']}"
    assert 'src="/chrome/common/js/diff.js"' in html


def test_changeset_side_by_side_and_preferences(client, history):
    url = f"/changeset/{history['edit']}"
    response = client.get(
        url, {"style": "sidebyside", "contextlines": "1", "update": "Update"}
    )
    assert response.status_code == 302
    assert response["Location"] == url
    html = text_of(client.get(url))
    assert '<table class="trac-diff sidebyside" cellspacing="0">' in html
    assert '<dt class="mod"></dt><dd>Modified</dd>' in html
    assert 'value="1"/> lines around each change' in html
    # with the context in full
    response = client.get(url, {"contextall": "1", "update": "Update"})
    assert response["Location"] == url + "?contextall=1"


def test_changeset_ignore_options(client, history):
    url = f"/changeset/{history['edit']}"
    client.get(url, {"ignorecase": "on", "update": "Update"})
    html = text_of(client.get(url))
    assert 'id="ignorecase" name="ignorecase"\n            checked="checked"' in html


def test_changeset_not_modified(client, history):
    url = f"/changeset/{history['edit']}"
    response = client.get(url)
    etag = response["ETag"]
    response = client.get(url, HTTP_IF_NONE_MATCH=etag)
    assert response.status_code == 304


def test_restricted_changeset(client, history):
    response = client.get(f"/changeset/{history['edit']}/trunk/README.txt")
    html = text_of(response)
    assert "Changeset <a" in html
    assert ">trunk/README.txt</a>" in html
    links = links_of(response)
    assert links["prev"][0]["href"] == (f"/changeset/{history['add']}/trunk/README.txt")
    assert links["prev"][0]["title"] == (
        f"Changeset {history['add'][:7]} for trunk/README.txt"
    )


def test_move_changeset(client, history):
    html = text_of(client.get(f"/changeset/{history['move']}"))
    assert "1 moved" in html
    assert '<span class="comment">(moved)</span>' in html
    assert "(moved from <a" in html.replace("\n", " ").replace("  ", "")


def test_merge_changeset(client, repository):
    wc = repository
    wc.add("a.txt", "a\n", "Add a")
    wc.git("checkout", "-b", "feature")
    feature = wc.add("b.txt", "b\n", "Add b on feature")
    wc.git("checkout", "master")
    master = wc.add("c.txt", "c\n", "Add c on master")
    wc.git("merge", "--no-ff", "-m", "Merge feature", "feature")
    merge = wc.head()
    html = text_of(client.get(f"/changeset/{merge}"))
    assert "Note: this is a <strong>merge</strong> changeset" in html
    assert f"/changeset/{merge}/?old={feature}" in html
    assert f"/changeset/{merge}/?old={master}" in html
    # the log of the root shows the graph
    response = client.get("/log")
    graph = response.context_data["graph"]
    assert graph["columns"] == 2
    assert "var graph=" in text_of(response)


def test_property_change(client, history, repository):
    wc = repository
    wc.git("update-index", "--chmod=+x", "trunk/big.bin")
    rev = wc.commit("Make big.bin executable")
    html = text_of(client.get(f"/changeset/{rev}"))
    assert (
        "Property <strong >mode</strong> changed from <em><code>100644</code></em> "
        "to <em><code>100755</code></em>" in html
    )
    assert "1 prop" in html


def test_property_diff_renderer():
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "source", "/", parent=Resource("repository", ""))
    renderer = DefaultPropertyDiffRenderer()
    options = {"contextlines": 3}
    assert (
        renderer.render_property_diff(
            "p", context, {"p": "a"}, context, {"p": "b"}, options
        )
        is None
    )
    rendered = str(
        renderer.render_property_diff(
            "p", context, {"p": "a\nb"}, context, {"p": "a\nc"}, options
        )
    )
    assert rendered.startswith("<li>Property <strong>p</strong>")
    assert "trac-diff" in rendered


def test_changeset_of_an_annotated_line(client, history):
    response = client.get(
        f"/changeset/{history['edit']}/", {"annotate": "trunk/README.txt"}, **XHR
    )
    assert response.template_name == "changeset_content.html"
    html = text_of(response)
    assert "<html" not in html
    assert f'Changeset <a href="/changeset/{history["edit"]}">' in html
    assert 'id="prefs"' not in html
    assert "trac-help" not in html


def test_changeset_view_not_shown(client, history):
    set_config("changeset", "max_diff_files", "1")
    set_config("changeset", "max_diff_bytes", "10")
    wc_rev = history["move"]
    html = text_of(client.get(f"/changeset/{wc_rev}"))
    assert "trac-diff" not in html
    html = text_of(client.get(f"/changeset/{history['edit']}"))
    # a single file is shown whatever its size
    assert "trac-diff" in html


def test_arbitrary_diff(client, history):
    response = client.get(
        "/changeset",
        {
            "old_path": "/trunk",
            "old": history["add"],
            "new_path": "/trunk",
            "new": history["move"],
        },
    )
    html = text_of(response)
    assert "Changes in <a" in html
    assert f"[{history['add'][:7]}:{history['move'][:7]}]" in html
    assert "Reverse Diff</a>" in html
    assert response.context_data["changeset"] is False
    assert response.context_data["restricted"] is True
    # the log form gives rev@path
    response = client.get(
        "/changeset",
        {
            "old": f"{history['add']}@trunk/README.txt",
            "new": f"{history['edit']}@trunk/README.txt",
        },
    )
    assert response.context_data["title"] == (
        f"Diff [{history['add']}:{history['edit']}] for trunk/README.txt"
    )


def test_unified_diff(client, history):
    response = client.get(f"/changeset/{history['edit']}", {"format": "diff"})
    assert response["Content-Type"] == "text/x-patch;charset=utf-8"
    assert response["Content-Disposition"] == (
        f"attachment; filename=changeset_{history['edit']}.diff"
    )
    assert content_of(response).decode() == (
        "Index: trunk/README.txt\r\n"
        + "=" * 67
        + "\r\n"
        + f"--- trunk/README.txt\t(revision {history['add']})\r\n"
        + f"+++ trunk/README.txt\t(revision {history['edit']})\r\n"
        + "@@ -1,3 +1,4 @@\r\n line 1\r\n-line 2\r\n+line two\r\n line 3\r\n"
        + "+line 4\r\n"
    )
    set_config("trac", "use_chunked_encoding", "disabled")
    response = client.get(f"/changeset/{history['edit']}", {"format": "diff"})
    assert not response.streaming
    assert int(response["Content-Length"]) == len(response.content)


def test_zip_of_changeset(client, history):
    response = client.get(
        "/changeset",
        {
            "old_path": "/trunk",
            "old": history["mkdir"],
            "new_path": "/trunk",
            "new": history["edit"],
            "format": "zip",
        },
    )
    assert response["Content-Disposition"] == (
        f"inline; filename=diff-trunk-from-{history['mkdir']}-to-{history['edit']}.zip"
    )
    z = zipfile.ZipFile(io.BytesIO(content_of(response)))
    assert z.namelist() == ["trunk/README.txt"]


def test_changeset_of_empty_repository(client, repository):
    response = client.get("/changeset")
    assert response.status_code == 404
    assert "Error: No such changeset" in text_of(response)


def test_changeset_requires_changeset_view(history):
    assert Client().get(f"/changeset/{history['edit']}").status_code == 403


def test_diff_form(client, history):
    response = client.get(
        "/diff",
        {
            "new_path": "/trunk",
            "new_rev": history["edit"][:7],
            "old_path": "/trunk",
            "old_rev": "",
        },
    )
    html = text_of(response)
    assert "<h1>Prepare Diff</h1>" in html
    assert f'name="new" value="{history["edit"]}"' in html
    assert f'name="old" value="{history["move"]}"' in html
    assert 'src="/chrome/common/js/jquery-ui.js"' in html


def test_diff_form_completion(client, history, tmp_path):
    add_git_repository(tmp_path / "other", "other").add("x.txt", "x")
    response = client.get("/diff", {"term": "/tr"}, **XHR)
    assert response["Content-Type"] == "application/json;charset=utf-8"
    assert response["Cache-Control"] == "must-revalidate"
    assert json.loads(response.content) == [
        {"label": "/trunk/", "value": "/trunk", "isdir": True}
    ]
    response = client.get("/diff", {"term": "/"}, **XHR)
    assert [p["value"] for p in json.loads(response.content)] == [
        "/",
        "/other",
        "/trunk",
    ]


def test_changeset_links(history):
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "wiki", "WikiStart")
    rev = history["edit"]
    html = str(format_to_html(context, f"[{rev[:8]}] changeset:{rev[:8]}/trunk"))
    assert (
        f'<a class="changeset" href="/changeset/{rev[:8]}" title="Edit README\n\n'
        f"see ''the docs''\">[{rev[:8]}]</a>" in html
    )
    assert f'href="/changeset/{rev[:8]}/trunk"' in html


# -- the log


def test_log(client, history):
    response = client.get("/log/trunk")
    html = text_of(response)
    assert response.context_data["items"][0]["rev"] == history["move"]
    assert "<title>trunk\n      (log)" in html
    assert f"@{history['move'][:7]}" in html
    assert "Stop on copy" in html
    assert 'class="trac-graph"' not in html
    links = links_of(response)
    assert links["alternate"][0]["href"] == (
        "/login?next=%2Flog%2Ftrunk%3Fformat%3Drss%26limit%3D100%26mode%3Dstop_on_copy"
    )
    assert links["alternate"][1]["href"] == (
        "/log/trunk?format=changelog&limit=100&mode=stop_on_copy"
    )


def test_log_limit_and_older_revisions(client, history):
    response = client.get("/log/trunk", {"limit": "2"})
    html = text_of(response)
    assert len(response.context_data["items"]) == 3
    assert "Older Revisions</a> &rarr;" in html
    links = links_of(response)
    assert links["next"][0]["href"] == (
        f"/log/trunk?limit=2&mode=stop_on_copy&rev={history['edit']}"
    )


def test_log_verbose_and_stop_rev(client, history):
    response = client.get("/log/trunk", {"verbose": "on", "stop_rev": history["edit"]})
    html = text_of(response)
    assert [item["rev"] for item in response.context_data["items"]] == [
        history["move"],
        history["bin"],
        history["edit"],
    ]
    assert '<td class="log" colspan="4">' in html
    assert "see <em>the docs</em>" in html


def test_log_path_history(client, history):
    # Git has no such history: Trac's error
    response = client.get("/log/trunk/README.txt", {"mode": "path_history"})
    assert response.status_code == 500
    assert "Unsupported &quot;Show only adds and deletes&quot;" in text_of(response)


def test_log_of_nonexistent_path(client, history):
    response = client.get("/log/nowhere")
    assert response.status_code == 404


def test_log_rss(client, history):
    response = client.get("/log/trunk", {"format": "rss"})
    assert response["Content-Type"] == "application/rss+xml;charset=utf-8"
    xml = text_of(response)
    assert xml.startswith('<?xml version="1.0"?>\n')
    assert "<title>Revisions of trunk</title>" in xml
    assert f"<title>Revision {history['move'][:7]}: Move README</title>" in xml
    assert f"<link>http://testserver/changeset/{history['move']}/trunk</link>" in xml
    assert "<author>admin &lt;admin@example.org&gt;</author>" in xml
    assert "see &lt;em&gt;the docs&lt;/em&gt;" in xml


def test_log_changelog(client, history):
    response = client.get("/log/trunk", {"format": "changelog", "limit": "2"})
    assert response["Content-Type"] == "text/plain;charset=utf-8"
    text = text_of(response)
    lines = text.split("\n")
    assert lines[:4] == [
        "#",
        "# ChangeLog for trunk",
        "#",
        f"# Generated by Tracjo {tracjo.__version__}",
    ]
    assert lines[5] == ""
    assert lines[6].endswith(f" admin <admin@example.org> [{history['move'][:7]}]")
    # As Trac's output: one empty line between the files and the message,
    # two after the message.
    assert lines[7:13] == [
        "\t* trunk/dir/README.txt (moved)",
        "\t* trunk/small.txt (added)",
        "",
        "\tMove README",
        "",
        "",
    ]
    assert lines[13].endswith(f" admin <admin@example.org> [{history['bin'][:7]}]")
    assert lines[14:] == [
        "\t* trunk/big.bin (added)",
        "",
        "\tAdd a binary file",
        "",
        "",
        "",
    ]


def test_log_requires_log_view(history):
    assert Client().get("/log").status_code == 403


def test_log_links(history):
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "wiki", "WikiStart")
    a, b = history["add"][:7], history["edit"][:7]
    html = str(format_to_html(context, f"log:trunk@{a}:{b} log:@{a}"))
    assert f'href="/log/trunk?revs={a}%3A{b}"' in html
    assert f'href="/log/?rev={a}"' in html


# -- the timeline and the search


def test_timeline(client, history, tmp_path):
    response = client.get("/timeline")
    html = text_of(response)
    assert "Changeset <em>[" in html
    assert "Move README" in html
    assert ("changeset", "Repository changesets") in [
        (f["name"], f["label"]) for f in response.context_data["filters"]
    ]
    add_git_repository(tmp_path / "other", "other").add("x.txt", "x", "Other x")
    response = client.get("/timeline")
    filters = [
        (f["name"], f["label"])
        for f in response.context_data["filters"]
        if f["name"] == "changeset" or f["name"].startswith("repo-")
    ]
    assert filters == [
        ("changeset", "Changesets in all repositories"),
        ("repo-", "\xa0\xa0-\xa0(default)"),
        ("repo-other", "\xa0\xa0-\xa0other"),
    ]
    html = text_of(client.get("/timeline", {"repo-other": "on"}))
    assert "Other x" in html
    assert "Move README" not in html


def test_timeline_show_files(client, history):
    set_config("timeline", "changeset_show_files", "location")
    html = text_of(client.get("/timeline"))
    assert '<ul class="changes"><li><div class="edit"></div>' in html
    set_config("timeline", "changeset_show_files", "-1")
    html = text_of(client.get("/timeline"))
    assert '<li><div class="move"></div>trunk/dir/README.txt</li>' in html


def test_timeline_collapse(client, repository):
    for i in range(3):
        repository.add(f"f{i}.txt", "x", "Same message")
    set_config("timeline", "changeset_collapse_events", "enabled")
    html = text_of(client.get("/timeline"))
    assert "Changesets <em>[" in html
    assert html.count("Same message") == 1


def test_search(client, history):
    response = client.get(
        "/search", {"q": "README", "changeset": "on", "noquickjump": "1"}
    )
    html = text_of(response)
    assert f'href="/changeset/{history["edit"]}"' in html
    assert f">[{history['edit'][:7]}]: Edit README" in html


def test_changeset_search_filter():
    req = MockRequest()
    req.perm = MockPerm()
    assert list(ChangesetModule().get_search_filters(req)) == [
        ("changeset", "Changesets")
    ]


# -- the [[RepositoryIndex]] macro


def test_repository_index_macro(history, tmp_path):
    add_git_repository(tmp_path / "other", "other").add("x.txt", "x", "Other x")
    sync("other")
    DbRepositoryProvider().modify_repository("other", {"description": "Other one"})
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "wiki", "WikiStart")
    html = str(format_to_html(context, "[[RepositoryIndex]]"))
    assert (
        '<a href="/browser" title="View repository (default)">(default)</a>, '
        '<a href="/browser/other" title="View repository other">other</a>' in html
    )
    html = str(format_to_html(context, "[[RepositoryIndex(format=list,desc=1)]]"))
    assert html.index(">other</a>") < html.index(">(default)</a>")
    assert "<dd>Other one</dd>" in html
    html = str(format_to_html(context, "[[RepositoryIndex(format=table,glob=o*)]]"))
    assert '<table class="listing dirlist">' in html
    assert "Other x" in html


# -- permissions


def test_permission_actions():
    actions = PermissionSystem().get_actions()
    for action in ("BROWSER_VIEW", "FILE_VIEW", "CHANGESET_VIEW", "LOG_VIEW"):
        assert action in actions
    assert PermissionSystem().expand_actions(["VERSIONCONTROL_ADMIN"]) == [
        "BROWSER_VIEW",
        "CHANGESET_VIEW",
        "FILE_VIEW",
        "LOG_VIEW",
        "VERSIONCONTROL_ADMIN",
    ]


def test_repository_manager_closes_repositories(history):
    # what the fixtures rely on: the repositories are reopened
    rm = RepositoryManager()
    assert rm.get_repository("") is not None


def test_committer_and_author(client, repository):
    wc = repository
    wc.write("a.txt", "a")
    wc.date = wc.date.replace(hour=12, minute=0, second=0)
    wc.git.commit("-m", "By Joe", "--author=Joe <joe@example.org>", date=wc.date)
    rev = wc.head()
    set_config("trac", "default_date_format", "iso8601")
    html = text_of(client.get(f"/changeset/{rev}"))
    assert '<dt class="property">git-author:</dt>' in html
    assert (
        f"<dd>Joe &lt;joe@example.org&gt; ({wc.date:%Y-%m-%dT%H:%M:%S}Z)</dd>" in html
    )
    assert '<dt class="property">git-committer:</dt>' in html
    assert "<dd>admin &lt;admin@example.org&gt; (" in html
