"""The attachment pages (``AttachmentModuleTestCase`` of
``trac/tests/attachment.py``), requested as Trac's tests do: with a mock
request given directly to the view."""

import io
import os
import re
import zipfile
from datetime import datetime
from xml.dom import minidom

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponseNotModified

from tracjo.attachments.api import IAttachmentManipulator
from tracjo.attachments.models import Attachment
from tracjo.attachments.web_ui import AttachmentModule
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.href import Href
from tracjo.core.resource import (
    Resource,
    ResourceNotFound,
    get_resource_name,
    get_resource_shortname,
    get_resource_summary,
    get_resource_url,
    resource_exists,
)
from tracjo.perm.api import IPermissionPolicy, PermissionDenied
from tracjo.utils.datefmt import from_utimestamp, utc
from tracjo.web.api import HTTPBadRequest, HTTPNotFound
from tracjo.web.chrome import web_context
from tracjo.wiki.models import WikiPage

from .helpers import attach, dispatch, make_request, select

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def env(parent_realm):
    """What ``AttachmentModuleTestCase.setUp`` prepares: a realm in which
    ``parent_id`` exists."""


def content_of(response):
    """Return the body of a response, which may be streamed."""
    if response.streaming:
        return b"".join(response.streaming_content)
    return response.content


def page_of(response):
    """Return the page of a response as text, with every run of white
    space reduced to one space."""
    assert response.status_code == 200
    return re.sub(r"\s+", " ", response.render().content.decode())


def render(request):
    """Return the page for a request, as `page_of` does."""
    return page_of(dispatch(request))


def upload(name="foo.txt", content=b"text"):
    return SimpleUploadedFile(name, content)


def test_invalid_post_request_raises_exception():
    path_info = "/attachment/parent_realm/parent_id/attachment_id"
    attachment = Attachment.fetch("parent_realm", "parent_id")
    attachment.insert("attachment_id", io.BytesIO(), 0, 1)
    req = make_request(path_info, method="POST")

    with pytest.raises(HTTPBadRequest):
        dispatch(req)


def test_post_request_without_attachment_raises_exception():
    """TracError is raised for POST request with no file."""
    path_info = "/attachment/parent_realm/parent_id"
    req = make_request(path_info, method="POST", args={"action": "new"})

    with pytest.raises(TracError) as cm:
        dispatch(req)
    assert str(cm.value) == "No file uploaded"


def test_post_request_with_empty_attachment_raises_exception():
    """TracError is raised for POST request with empty file."""
    path_info = "/attachment/parent_realm/parent_id"
    req = make_request(
        path_info,
        method="POST",
        args={"action": "new", "attachment": upload("empty.txt", b"")},
    )

    with pytest.raises(TracError) as cm:
        dispatch(req)
    assert str(cm.value) == "Can't upload empty file"
    assert cm.value.title == "Upload failed for empty.txt"


def test_post_request_exceeding_max_size_raises_exception():
    """TracError is raised for file exceeding max size"""
    config.set("attachment", "max_size", 10)
    module = AttachmentModule()
    path_info = "/attachment/parent_realm/parent_id"
    req = make_request(
        path_info,
        method="POST",
        args={
            "action": "new",
            "attachment": upload(content=b" " * (module.max_size + 1)),
        },
    )

    with pytest.raises(TracError) as cm:
        dispatch(req)
    assert str(cm.value) == "Maximum attachment size: 10 bytes"
    assert select("parent_realm", "parent_id") == []


def test_attachment_parent_realm_raises_exception():
    """TracError is raised when 'attachment' is the resource parent
    realm.
    """
    path_info = "/attachment/attachment/parent_id/attachment_id"
    req = make_request(path_info)

    with pytest.raises(TracError) as cm:
        dispatch(req)
    assert str(cm.value) == "<code>attachment</code> is not a valid parent realm"


def test_resource_doesnt_exist():
    """Non-existent resource returns False from resource_exists."""
    parent = Resource("parent_realm", "parent_id")
    assert resource_exists(parent)
    r = parent.child("attachment", "file.txt")
    assert not resource_exists(r)


def test_download_zip():
    att = Attachment.fetch("parent_realm", "parent_id")
    att.description = "Bláh błah"
    att.insert(
        "föö.txt", io.BytesIO(b"foo"), 3, datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc)
    )
    att = Attachment.fetch("parent_realm", "parent_id")
    att.insert(
        "bar.jpg",
        io.BytesIO(b"bar"),
        3,
        datetime(2016, 12, 14, 23, 56, 30, tzinfo=utc),
    )
    req = make_request("/attachment/parent_realm/parent_id/", args={"format": "zip"})

    response = dispatch(req)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/zip"
    assert response["Content-Disposition"] == (
        "inline; filename=attachments-parent_realm-parent_id.zip"
    )
    z = zipfile.ZipFile(io.BytesIO(content_of(response)), "r")
    assert sorted(i.filename for i in z.infolist()) == ["bar.jpg", "föö.txt"]

    zinfo = z.getinfo("föö.txt")
    assert z.read("föö.txt") == b"foo"
    assert zinfo.file_size == 3
    assert zinfo.date_time == (2016, 9, 23, 12, 34, 56)
    assert zinfo.comment == "Bláh błah".encode()

    zinfo = z.getinfo("bar.jpg")
    assert z.read("bar.jpg") == b"bar"
    assert zinfo.file_size == 3
    assert zinfo.date_time == (2016, 12, 14, 23, 56, 30)
    assert zinfo.comment == b""


def test_preview_valid_xhtml():
    def render_attachment(attachment):
        path_info = (
            f"/attachment/{attachment.parent_realm}/{attachment.parent_id}"
            f"/{attachment.filename}"
        )
        response = dispatch(make_request(path_info))
        assert response.status_code == 200
        return response.render().content

    # empty file
    attachment = Attachment.fetch("parent_realm", "parent_id")
    attachment.insert("empty", io.BytesIO(), 0, 1)
    result = render_attachment(attachment)
    assert b"<strong>(The file is empty)</strong>" in result
    minidom.parseString(result)

    # text file
    attachment = Attachment.fetch("parent_realm", "parent_id")
    attachment.insert("foo.txt", io.BytesIO(b"text"), 4, 1)
    result = render_attachment(attachment)
    # Pygments, if it is there, ends the last line.
    assert re.search(
        rb'<tr><th id="L1"><a href="#L1">1</a></th><td>text\s?</td></tr>', result
    )
    minidom.parseString(result)

    # preview unavailable
    attachment = Attachment.fetch("parent_realm", "parent_id")
    attachment.insert("foo.dat", io.BytesIO(b"\x00\x00\x01\xb3"), 4, 1)
    result = render_attachment(attachment)
    assert b"<strong>HTML preview not available</strong>" in result
    minidom.parseString(result)


# -- what Trac's tests leave out: requests


def test_request_without_path():
    with pytest.raises(HTTPBadRequest) as cm:
        dispatch(make_request("/attachment/parent_realm"))
    assert str(cm.value) == "Bad request"
    with pytest.raises(HTTPBadRequest):
        dispatch(make_request("/raw-attachment/parent_realm/"))


def test_nonexistent_parent():
    with pytest.raises(ResourceNotFound) as cm:
        dispatch(make_request("/attachment/parent_realm/other_id/"))
    assert str(cm.value) == "Parent resource parent_realm:other_id doesn't exist"
    # a realm nobody manages
    with pytest.raises(ResourceNotFound):
        dispatch(make_request("/attachment/unknown_realm/parent_id/"))


def test_nonexistent_attachment():
    with pytest.raises(ResourceNotFound) as cm:
        dispatch(make_request("/attachment/parent_realm/parent_id/missing.txt"))
    assert str(cm.value) == (
        "Attachment 'parent_realm:parent_id: missing.txt' does not exist."
    )
    assert cm.value.title == "Invalid Attachment"


def test_active_navigation_item():
    attach("parent_realm", "parent_id", "foo.txt", b"text")
    req = make_request("/attachment/parent_realm/parent_id/foo.txt")
    dispatch(req)
    assert AttachmentModule().get_active_navigation_item(req) == "parent_realm"
    assert AttachmentModule().get_navigation_items(req) == []
    assert req.args["path"] == "parent_id/foo.txt"
    assert "format" not in req.args

    req = make_request("/raw-attachment/parent_realm/parent_id/foo.txt")
    dispatch(req)
    assert req.args["format"] == "raw"


def test_link_to_parent():
    req = make_request("/attachment/parent_realm/parent_id/")
    dispatch(req)
    assert req.chrome["links"]["up"] == [
        {
            "href": "/parent_realm/parent_id",
            "title": "parent_realm:parent_id",
            "type": None,
            "class": None,
        }
    ]
    (back,) = req.chrome["ctxtnav"]
    assert str(back) == (
        '<a href="/parent_realm/parent_id">Back to parent_realm:parent_id</a>'
    )


def test_list():
    attach("parent_realm", "parent_id", "foo.txt", b"text", t=1, author="joe")
    attach(
        "parent_realm", "parent_id", "bar.jpg", b"bar", t=2, description="Some ''bar''"
    )
    req = make_request("/attachment/parent_realm/parent_id/")

    response = dispatch(req)

    assert response.template_name == "attachment.html"
    data = response.context_data
    assert data["mode"] == "list"
    assert data["attachment"] is None
    alist = data["attachments"]
    assert [a.filename for a in alist["attachments"]] == ["foo.txt", "bar.jpg"]
    assert alist["attach_href"] == "/attachment/parent_realm/parent_id/"
    assert alist["download_href"] == "/zip-attachment/parent_realm/parent_id/"
    assert alist["can_create"] is True
    assert alist["parent"] == Resource("parent_realm", "parent_id")

    html = page_of(response)
    assert "parent_realm:parent_id – Attachments" in html
    assert '<h1><a href="/parent_realm/parent_id">parent_realm:parent_id</a></h1>' in (
        html
    )
    assert '<span class="trac-count">(2)</span>' in html
    assert (
        '<dt> <a href="/attachment/parent_realm/parent_id/foo.txt" '
        'title="View attachment">foo.txt</a>'
        '<a href="/raw-attachment/parent_realm/parent_id/foo.txt" '
        'class="trac-rawlink" title="Download">&#8203;</a> '
        '(<span title="4 bytes">4 bytes</span>) - added by '
        '<span class="trac-author">joe</span> <span title="'
    ) in html
    assert "<dd>Some <em>bar</em></dd>" in html
    assert 'href="/zip-attachment/parent_realm/parent_id/">.zip</a>' in html
    assert 'action="/attachment/parent_realm/parent_id/" id="attachfile"' in html
    assert 'value="Attach another file"' in html
    # the list page has no need of the style sheet of the previews
    assert "common/css/code.css" not in html


def test_list_without_trailing_slash():
    attach("parent_realm", "parent_id", "foo.txt", b"text")
    response = dispatch(make_request("/attachment/parent_realm/parent_id"))
    assert response.context_data["mode"] == "list"
    # an action which makes no sense for a list is ignored
    response = dispatch(
        make_request("/attachment/parent_realm/parent_id/", args={"action": "delete"})
    )
    assert response.context_data["mode"] == "list"


def test_empty_list():
    html = render(make_request("/attachment/parent_realm/parent_id/"))
    assert '<span class="trac-count">(0)</span>' in html
    assert "<dl" not in html
    assert "Download all attachments as" not in html
    assert 'value="Attach file"' in html


def test_list_too_big_for_zip():
    config.set("attachment", "max_zip_size", 5)
    attach("parent_realm", "parent_id", "foo.txt", b"text")
    attach("parent_realm", "parent_id", "bar.txt", b"text")

    response = dispatch(make_request("/attachment/parent_realm/parent_id/"))
    assert response.context_data["attachments"]["download_href"] is None
    assert "Download all attachments as" not in page_of(response)

    with pytest.raises(TracError) as cm:
        dispatch(make_request("/zip-attachment/parent_realm/parent_id/"))
    assert str(cm.value) == "Maximum total attachment size: 5 bytes"
    assert cm.value.title == "Download failed"


def test_download_zip_from_zip_url():
    """``/zip-attachment/...`` is what the pages link to."""
    attach("parent_realm", "parent_id", "foo.txt", b"foo")
    missing = attach("parent_realm", "parent_id", "gone.txt", b"gone")
    os.unlink(missing.path)

    response = dispatch(make_request("/zip-attachment/parent_realm/parent_id/"))
    assert int(response["Content-Length"]) > 0
    z = zipfile.ZipFile(io.BytesIO(content_of(response)), "r")
    # the attachment without file is left out
    assert [i.filename for i in z.infolist()] == ["foo.txt"]


def test_download_zip_of_one_attachment():
    attach("parent_realm", "parent_id", "foo.txt", b"foo")
    attach("parent_realm", "parent_id", "bar.txt", b"bar")

    response = dispatch(make_request("/zip-attachment/parent_realm/parent_id/foo.txt"))
    z = zipfile.ZipFile(io.BytesIO(content_of(response)), "r")
    assert [i.filename for i in z.infolist()] == ["foo.txt"]


def test_zip_file_name():
    WikiPage.objects.create(name="Some/Sub:Page", version=1)
    response = dispatch(
        make_request("/attachment/wiki/Some/Sub:Page/", args={"format": "zip"})
    )
    assert response["Content-Disposition"] == (
        "inline; filename=attachments-wiki-Some-Sub-Page.zip"
    )


def test_view():
    attach(
        "parent_realm",
        "parent_id",
        "foo.txt",
        b"line 1\nline 2\n",
        t=datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc),
        author="joe",
        description="A ''wiki'' description",
    )
    req = make_request("/attachment/parent_realm/parent_id/foo.txt")

    response = dispatch(req)

    assert response.template_name == "attachment.html"
    data = response.context_data
    assert data["mode"] == "view"
    assert data["title"] == "Attachment 'foo.txt' in parent_realm:parent_id"
    assert data["attachment"].filename == "foo.txt"
    assert data["preview"]["raw_href"] == (
        "/raw-attachment/parent_realm/parent_id/foo.txt"
    )
    assert data["preview"]["size"] == 14
    assert req.chrome["links"]["alternate"] == [
        {
            "href": "/raw-attachment/parent_realm/parent_id/foo.txt",
            "title": "Original Format",
            "type": "text/plain; charset=utf-8",
            "class": None,
        }
    ]
    assert any(
        link["href"].endswith("common/css/code.css")
        for link in req.chrome["links"]["stylesheet"]
    )

    html = page_of(response)
    assert "foo.txt on parent_realm:parent_id – Attachment" in html
    assert "$('#preview table.code').enableCollapsibleColumns(" in html
    assert (
        '<h1><a href="/parent_realm/parent_id">parent_realm:parent_id</a>: foo.txt</h1>'
    ) in html
    assert (
        'File foo.txt, <span title="14 bytes">14 bytes</span> '
        '(added by <span class="trac-author">joe</span>, <span title="'
    ) in html
    assert "A <em>wiki</em> description" in html
    assert '<div id="preview" class="searchable">' in html
    assert '<th id="L2"><a href="#L2">2</a></th><td>line 2' in html
    assert (
        '<form method="get" action="/attachment/parent_realm/parent_id/foo.txt">'
    ) in html
    assert 'value="Delete attachment"' in html
    assert (
        '<a rel="nofollow" href="/raw-attachment/parent_realm/parent_id/foo.txt">'
    ) in html
    assert "Original Format</a>" in html


def test_view_plain_text_link():
    """The plain text version of what is not is offered only when the
    browser is allowed to display the attachments."""
    attach("parent_realm", "parent_id", "page.html", b"<h1>Page</h1>")

    req = make_request("/attachment/parent_realm/parent_id/page.html")
    dispatch(req)
    assert [link["title"] for link in req.chrome["links"]["alternate"]] == [
        "Original Format"
    ]

    config.set("attachment", "render_unsafe_content", True)
    req = make_request("/attachment/parent_realm/parent_id/page.html")
    dispatch(req)
    assert [
        (link["title"], link["href"], link["type"])
        for link in req.chrome["links"]["alternate"]
    ] == [
        (
            "Plain Text",
            "/attachment/parent_realm/parent_id/page.html?format=txt",
            "text/html; charset=utf-8",
        ),
        (
            "Original Format",
            "/raw-attachment/parent_realm/parent_id/page.html",
            "text/html; charset=utf-8",
        ),
    ]


def test_view_not_modified():
    attach("parent_realm", "parent_id", "foo.txt", b"text", t=1)
    req = make_request("/attachment/parent_realm/parent_id/foo.txt")
    dispatch(req)
    etag = req.trac_etag
    assert etag == 'W/"anonymous/Thu, 01 Jan 1970 00:00:01 GMT/True"'

    req = make_request(
        "/attachment/parent_realm/parent_id/foo.txt", headers={"If-None-Match": etag}
    )
    assert isinstance(dispatch(req), HttpResponseNotModified)


def test_view_of_missing_file():
    attachment = attach("parent_realm", "parent_id", "foo.txt", b"text")
    os.unlink(attachment.path)
    with pytest.raises(ResourceNotFound) as cm:
        dispatch(make_request("/attachment/parent_realm/parent_id/foo.txt"))
    assert str(cm.value) == "Attachment 'foo.txt' not found"


@pytest.mark.parametrize(
    ("filename", "content", "path", "args", "content_type"),
    [
        ("foo.txt", b"text", "/raw-attachment", {}, "text/plain; charset=utf-8"),
        (
            "page.html",
            b"<h1>Page</h1>",
            "/raw-attachment",
            {},
            "text/html; charset=utf-8",
        ),
        # the format can also be an argument
        ("page.html", b"<h1>Page</h1>", "/attachment", {"format": "raw"}, "text/html"),
        ("page.html", b"<h1>Page</h1>", "/attachment", {"format": "txt"}, "text/plain"),
        ("foo.dat", b"\x00\x00\x01\xb3", "/raw-attachment", {}, "application/octet-"),
        ("unknown", b"something", "/raw-attachment", {}, "application/octet-stream"),
    ],
)
def test_raw(filename, content, path, args, content_type):
    attach("parent_realm", "parent_id", filename, content)
    req = make_request(f"{path}/parent_realm/parent_id/{filename}", args=args)

    response = dispatch(req)

    assert response.status_code == 200
    assert response["Content-Type"].startswith(content_type)
    assert "charset=" in response["Content-Type"]
    # the browser is told to download the file, not to display it
    assert response["Content-Disposition"] == "attachment"
    assert content_of(response) == content
    assert "Last-Modified" in response


def test_raw_rendered_by_the_browser():
    config.set("attachment", "render_unsafe_content", True)
    attach("parent_realm", "parent_id", "page.html", b"<h1>Page</h1>")

    response = dispatch(
        make_request("/raw-attachment/parent_realm/parent_id/page.html")
    )

    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert "Content-Disposition" not in response
    assert content_of(response) == b"<h1>Page</h1>"


@pytest.mark.parametrize("render_unsafe_content", [False, True])
def test_raw_not_modified(render_unsafe_content):
    config.set("attachment", "render_unsafe_content", render_unsafe_content)
    attach("parent_realm", "parent_id", "page.html", b"<h1>Page</h1>")
    req = make_request(
        "/raw-attachment/parent_realm/parent_id/page.html",
        headers={"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"},
    )

    response = dispatch(req)

    assert isinstance(response, HttpResponseNotModified)


@pytest.mark.parametrize("render_unsafe_content", [False, True])
def test_raw_sent_by_the_web_server(render_unsafe_content):
    config.set("trac", "use_xsendfile", True)
    config.set("attachment", "render_unsafe_content", render_unsafe_content)
    attachment = attach("parent_realm", "parent_id", "page.html", b"<h1>Page</h1>")

    response = dispatch(
        make_request("/raw-attachment/parent_realm/parent_id/page.html")
    )

    assert response.status_code == 200
    assert response["X-Sendfile"] == os.path.abspath(attachment.path)
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert response.get("Content-Disposition") == (
        None if render_unsafe_content else "attachment"
    )
    assert content_of(response) == b""


def test_raw_of_missing_file():
    attachment = attach("parent_realm", "parent_id", "foo.txt", b"text")
    os.unlink(attachment.path)
    with pytest.raises((ResourceNotFound, HTTPNotFound)):
        dispatch(make_request("/raw-attachment/parent_realm/parent_id/foo.txt"))


def test_new_form():
    config.set("attachment", "max_size", 2048)
    req = make_request("/attachment/parent_realm/parent_id/", args={"action": "new"})

    response = dispatch(req)

    data = response.context_data
    assert data["mode"] == "new"
    assert data["author"] == "anonymous"
    assert data["max_size"] == 2048
    assert data["attachment"].filename is None
    html = page_of(response)
    assert "parent_realm:parent_id – Attachment" in html
    assert (
        '<h1>Add Attachment to <a href="/parent_realm/parent_id">'
        "parent_realm:parent_id</a></h1>"
    ) in html
    assert (
        'enctype="multipart/form-data" action="/attachment/parent_realm/parent_id">'
        in (html)
    )
    assert 'name="csrfmiddlewaretoken"' in html
    assert "(size limit 2.0 KB)" in html
    # anonymous users give their name and cannot replace attachments
    assert 'name="author" class="trac-fullwidth" value="anonymous" />' in html
    assert (
        'E-mail address and name can be saved in the <a href="/prefs" '
        'class="trac-target-new">Preferences</a>.'
    ) in html
    assert 'name="replace"' not in html
    assert 'name="description" value="" />' in html
    assert '<input type="hidden" name="realm" value="parent_realm" />' in html
    assert '<input type="hidden" name="id" value="parent_id" />' in html


def test_new_form_without_size_limit():
    config.set("attachment", "max_size", -1)
    html = render(
        make_request("/attachment/parent_realm/parent_id/", args={"action": "new"})
    )
    assert "<label>File:<br />" in html
    assert "size limit" not in html


def test_new_form_of_authenticated_user(allow_everything):
    req = make_request(
        "/attachment/parent_realm/parent_id/", args={"action": "new"}, authname="joe"
    )
    html = render(req)
    assert 'name="author"' not in html
    assert '<input type="checkbox" name="replace"/>' in html


def test_save():
    req = make_request(
        "/attachment/parent_realm/parent_id",
        method="POST",
        args={
            "action": "new",
            "attachment": upload("C:\\docs\\foo.txt", b"some text"),
            "description": "The text",
            "author": "joe@example.org",
        },
    )

    response = dispatch(req)

    assert response.status_code == 302
    assert response.url == "/attachment/parent_realm/parent_id/"
    (attachment,) = select("parent_realm", "parent_id")
    assert attachment.filename == "foo.txt"
    assert attachment.size == 9
    assert attachment.description == "The text"
    assert attachment.author == "joe@example.org"
    with attachment.open() as fd:
        assert fd.read() == b"some text"


def test_save_cancelled():
    req = make_request(
        "/attachment/parent_realm/parent_id",
        method="POST",
        args={"action": "new", "attachment": upload(), "cancel": "Cancel"},
    )

    response = dispatch(req)

    assert response.status_code == 302
    assert response.url == "/parent_realm/parent_id"
    assert select("parent_realm", "parent_id") == []


def test_save_same_name_twice():
    for _i in range(2):
        req = make_request(
            "/attachment/parent_realm/parent_id",
            method="POST",
            args={"action": "new", "attachment": upload("foo.txt")},
        )
        dispatch(req)
    assert sorted(a.filename for a in select("parent_realm", "parent_id")) == [
        "foo.2.txt",
        "foo.txt",
    ]


def test_save_replacing(allow_everything):
    attach(
        "parent_realm",
        "parent_id",
        "foo.txt",
        b"old",
        author="joe",
        description="The description",
    )

    def replace(description):
        req = make_request(
            "/attachment/parent_realm/parent_id",
            method="POST",
            authname="joe",
            args={
                "action": "new",
                "attachment": upload("foo.txt", b"new text"),
                "description": description,
                "replace": "on",
            },
        )
        assert dispatch(req).status_code == 302
        (attachment,) = select("parent_realm", "parent_id")
        with attachment.open() as fd:
            assert fd.read() == b"new text"
        return attachment

    # the description is kept if no other one is given
    assert replace("  ").description == "The description"
    assert replace("Another description").description == "Another description"


def test_save_replacing_nothing(allow_everything):
    req = make_request(
        "/attachment/parent_realm/parent_id",
        method="POST",
        authname="joe",
        args={"action": "new", "attachment": upload("foo.txt"), "replace": "on"},
    )
    assert dispatch(req).status_code == 302
    assert [a.filename for a in select("parent_realm", "parent_id")] == ["foo.txt"]


def test_save_replacing_requires_permission(permissions):
    """One can only replace one's own attachments without
    ATTACHMENT_DELETE."""
    permissions["kate"] = {"ATTACHMENT_VIEW", "ATTACHMENT_CREATE"}
    attach("parent_realm", "parent_id", "foo.txt", b"old", author="joe")
    req = make_request(
        "/attachment/parent_realm/parent_id",
        method="POST",
        authname="kate",
        args={"action": "new", "attachment": upload("foo.txt"), "replace": "on"},
    )

    with pytest.raises(PermissionDenied) as cm:
        dispatch(req)
    assert str(cm.value) == (
        "You don't have permission to replace the attachment foo.txt. You can "
        "only replace your own attachments. Replacing other's attachments "
        "requires ATTACHMENT_DELETE permission."
    )
    (attachment,) = select("parent_realm", "parent_id")
    with attachment.open() as fd:
        assert fd.read() == b"old"


def test_save_rejected_by_manipulator():
    class Manipulator(Component, IAttachmentManipulator):
        def validate_attachment(self, req, attachment):
            assert attachment.filename == "foo.txt"
            assert attachment.author == "kate"
            if "spam" in attachment.description:
                yield "description", "it looks like spam"
                yield None, "we want none of <it>"

    registry.enable_component(Manipulator)
    args = {
        "action": "new",
        "attachment": upload("foo.txt"),
        "description": "buy spam",
        "author": "kate",
        "replace": "on",
    }
    req = make_request("/attachment/parent_realm/parent_id", method="POST", args=args)

    response = dispatch(req)

    assert select("parent_realm", "parent_id") == []
    assert req.chrome["warnings"] == [
        "Attachment field <strong>description</strong> is invalid: it looks like spam",
        "Invalid attachment: we want none of &lt;it&gt;",
        "Note: File must be selected again.",
    ]
    # the form is shown again with what was entered
    data = response.context_data
    assert data["mode"] == "new"
    assert data["is_replace"] == "on"
    html = page_of(response)
    assert 'name="description" value="buy spam" />' in html
    assert 'value="kate" />' in html

    args["description"] = "the notes"
    args["attachment"] = upload("foo.txt")
    req = make_request("/attachment/parent_realm/parent_id", method="POST", args=args)
    assert dispatch(req).status_code == 302
    assert len(select("parent_realm", "parent_id")) == 1


def test_confirm_delete():
    attach("parent_realm", "parent_id", "foo.txt", b"text")
    req = make_request(
        "/attachment/parent_realm/parent_id/foo.txt", args={"action": "delete"}
    )

    response = dispatch(req)

    data = response.context_data
    assert data["mode"] == "delete"
    assert data["title"] == ("Attachment 'foo.txt' in parent_realm:parent_id (delete)")
    html = page_of(response)
    assert "foo.txt on parent_realm:parent_id – Attachment" in html
    assert "Are you sure you want to delete this attachment?" in html
    assert (
        '<form method="post" action="/attachment/parent_realm/parent_id/foo.txt">'
    ) in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert len(select("parent_realm", "parent_id")) == 1


def test_delete():
    attachment = attach("parent_realm", "parent_id", "foo.txt", b"text")
    path = attachment.path
    req = make_request(
        "/attachment/parent_realm/parent_id/foo.txt",
        method="POST",
        args={"action": "delete"},
    )

    response = dispatch(req)

    assert response.status_code == 302
    assert response.url == "/parent_realm/parent_id"
    assert select("parent_realm", "parent_id") == []
    assert not os.path.exists(path)


def test_delete_cancelled():
    attach("parent_realm", "parent_id", "foo.txt", b"text")
    req = make_request(
        "/attachment/parent_realm/parent_id/foo.txt",
        method="POST",
        args={"action": "delete", "cancel": "Cancel"},
    )

    response = dispatch(req)

    assert response.status_code == 302
    assert response.url == "/parent_realm/parent_id"
    assert len(select("parent_realm", "parent_id")) == 1


# -- permissions


@pytest.fixture
def permissions():
    """A policy granting the users the ATTACHMENT_* actions listed for
    them in the dict that the fixture returns."""
    granted = {}

    class AttachmentPermissions(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if action.startswith("ATTACHMENT_"):
                return action in granted.get(username, ())
            return None

    registry.enable_component(AttachmentPermissions)
    config.set(
        "trac",
        "permission_policies",
        "LegacyAttachmentPolicy, AttachmentPermissions, DefaultPermissionPolicy",
    )
    return granted


@pytest.fixture
def allow_everything(permissions):
    """Joe has all the ATTACHMENT_* actions."""
    permissions["joe"] = {"ATTACHMENT_VIEW", "ATTACHMENT_CREATE", "ATTACHMENT_DELETE"}


def test_permissions_required(permissions):
    attach("parent_realm", "parent_id", "foo.txt", b"text", author="joe")
    base = "/attachment/parent_realm/parent_id/"

    def request(path="", method="GET", authname="kate", **args):
        return make_request(base + path, method=method, authname=authname, args=args)

    def denied(req, action):
        with pytest.raises(PermissionDenied) as cm:
            dispatch(req)
        assert cm.value.action == action

    denied(request("foo.txt"), "ATTACHMENT_VIEW")
    denied(request("foo.txt", format="raw"), "ATTACHMENT_VIEW")
    denied(request(action="new"), "ATTACHMENT_CREATE")
    denied(request(method="POST", action="new"), "ATTACHMENT_CREATE")
    denied(request("foo.txt", action="delete"), "ATTACHMENT_DELETE")
    denied(request("foo.txt", method="POST", action="delete"), "ATTACHMENT_DELETE")
    assert len(select("parent_realm", "parent_id")) == 1

    # The list shows what the user may see, and nothing otherwise.
    data = dispatch(request()).context_data["attachments"]
    assert (data["attachments"], data["can_create"]) == ([], False)
    html = render(request())
    assert 'id="attachments"' not in html
    content = content_of(dispatch(request(format="zip")))
    assert zipfile.ZipFile(io.BytesIO(content)).namelist() == []

    permissions["kate"] = {"ATTACHMENT_VIEW"}
    html = render(request())
    assert "foo.txt</a>" in html
    assert 'id="attachfile"' not in html
    html = render(request("foo.txt"))
    assert "Delete attachment" not in html

    # The author of an attachment may delete it (LegacyAttachmentPolicy).
    permissions["joe"] = {"ATTACHMENT_VIEW"}
    html = render(request("foo.txt", authname="joe"))
    assert "Delete attachment" in html
    response = dispatch(
        request("foo.txt", method="POST", authname="joe", action="delete")
    )
    assert response.status_code == 302
    assert select("parent_realm", "parent_id") == []


# -- the resource manager


def test_resource_url():
    parent = Resource("parent_realm", "parent_id")
    attachment = parent.child("attachment", "föö bar.txt")
    href = Href("/trac")
    assert get_resource_url(attachment, href) == (
        "/trac/attachment/parent_realm/parent_id/f%C3%B6%C3%B6%20bar.txt"
    )
    assert get_resource_url(attachment, href, format="raw") == (
        "/trac/raw-attachment/parent_realm/parent_id/f%C3%B6%C3%B6%20bar.txt"
    )
    assert get_resource_url(attachment, href, format="zip") == (
        "/trac/zip-attachment/parent_realm/parent_id/f%C3%B6%C3%B6%20bar.txt"
    )
    assert get_resource_url(attachment, href, format="txt") == (
        "/trac/attachment/parent_realm/parent_id/f%C3%B6%C3%B6%20bar.txt?format=txt"
    )
    # The attachments of a resource: their list ends with a slash.
    attachments = parent.child("attachment")
    assert get_resource_url(attachments, href) == (
        "/trac/attachment/parent_realm/parent_id/"
    )
    assert get_resource_url(attachments, href, action="new") == (
        "/trac/attachment/parent_realm/parent_id/?action=new"
    )
    # The version of the parent is not part of it.
    versioned = Resource("wiki", "Some Page/Sub", 3).child("attachment", "foo.txt")
    assert get_resource_url(versioned, href) == (
        "/trac/attachment/wiki/Some%20Page/Sub/foo.txt"
    )
    assert get_resource_url(Resource("attachment", "foo.txt"), href) is None


def test_resource_description():
    attach("parent_realm", "parent_id", "foo.txt", description="The description")
    parent = Resource("parent_realm", "parent_id")
    attachment = parent.child("attachment", "foo.txt")
    assert get_resource_name(attachment) == (
        "Attachment 'foo.txt' in parent_realm:parent_id"
    )
    assert get_resource_shortname(attachment) == "foo.txt (parent_realm:parent_id)"
    assert get_resource_summary(attachment) == "The description"
    assert get_resource_name(parent.child("attachment")) == (
        "Attachments of parent_realm:parent_id"
    )
    assert get_resource_name(Resource("attachment", "foo.txt")) == (
        "Unparented attachment foo.txt"
    )


def test_resource_exists_needs_the_file():
    attachment = attach("parent_realm", "parent_id", "foo.txt")
    assert resource_exists(attachment.resource) is True
    os.unlink(attachment.path)
    assert resource_exists(attachment.resource) is False
    assert resource_exists(Resource("attachment", "foo.txt")) is False


def test_resource_realms():
    assert list(AttachmentModule().get_resource_realms()) == ["attachment"]
    assert AttachmentModule.is_valid_default_handler is False


# -- what the modules of the parent resources use


def test_viewable_attachments(permissions):
    foo = attach("parent_realm", "parent_id", "foo.txt", b"text", t=1)
    bar = attach("parent_realm", "parent_id", "bar.txt", b"text", t=2)
    WikiPage.objects.create(name="parent_id", version=1)
    attach("wiki", "parent_id", "other.txt")
    module = AttachmentModule()

    req = make_request("/", authname="kate")
    context = web_context(req, "parent_realm", "parent_id")
    assert module.viewable_attachments(context) == []
    assert module.attachment_data(context) == {
        "attach_href": "/attachment/parent_realm/parent_id/",
        "download_href": "/zip-attachment/parent_realm/parent_id/",
        "can_create": False,
        "attachments": [],
        "parent": Resource("parent_realm", "parent_id"),
    }

    permissions["kate"] = {"ATTACHMENT_VIEW", "ATTACHMENT_CREATE"}
    req = make_request("/", authname="kate")
    context = web_context(req, "parent_realm", "parent_id")
    assert module.viewable_attachments(context) == [foo, bar]
    data = module.attachment_data(context)
    assert data["attachments"] == [foo, bar]
    assert data["can_create"] is True


def test_get_history():
    module = AttachmentModule()
    t1 = datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc)
    t2 = datetime(2016, 12, 14, 23, 56, 30, tzinfo=utc)
    attach("parent_realm", "parent_id", "foo.txt", t=t1, author="joe")
    attach("parent_realm", "parent_id", "bar.txt", t=t2, description="Bar")
    WikiPage.objects.create(name="WikiStart", version=1)
    attach("wiki", "WikiStart", "other.txt", t=t1)

    start = datetime(2016, 1, 1, tzinfo=utc)
    stop = datetime(2017, 1, 1, tzinfo=utc)
    assert sorted(module.get_history(start, stop, "parent_realm")) == [
        ("created", "parent_realm", "parent_id", "bar.txt", t2, "Bar", None),
        ("created", "parent_realm", "parent_id", "foo.txt", t1, None, "joe"),
    ]
    # the bounds are not part of the period
    assert list(module.get_history(t1, t2, "parent_realm")) == []
    assert [h[3] for h in module.get_history(start, t2, "parent_realm")] == ["foo.txt"]
    assert list(module.get_history(start, stop, "milestone")) == []


def test_timeline_events(permissions):
    module = AttachmentModule()
    t = datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc)
    attach(
        "parent_realm",
        "parent_id",
        "foo.txt",
        t=t,
        author="joe",
        description="Some ''foo''",
    )
    start = datetime(2016, 1, 1, tzinfo=utc)
    stop = datetime(2017, 1, 1, tzinfo=utc)
    realm = Resource("parent_realm")

    req = make_request("/timeline", authname="kate")
    assert list(module.get_timeline_events(req, realm, start, stop)) == []

    permissions["kate"] = {"ATTACHMENT_VIEW"}
    req = make_request("/timeline", authname="kate")
    (event,) = module.get_timeline_events(req, realm, start, stop)
    resource = Resource("parent_realm", "parent_id").child("attachment", "foo.txt")
    assert event == ("attachment", t, "joe", (resource, "Some ''foo''"), module)

    context = web_context(req)
    assert module.render_timeline_event(context, "url", event) == (
        "/attachment/parent_realm/parent_id/foo.txt"
    )
    assert str(module.render_timeline_event(context, "title", event)) == (
        "<em>foo.txt</em> attached to "
        '<em class="trac-parent-resource" title="parent_realm:parent_id at '
        'version None">parent_realm:parent_id</em>'
    )
    assert str(module.render_timeline_event(context, "description", event)) == (
        "<p>\nSome <em>foo</em>\n</p>\n"
    )


def test_search_results(permissions):
    module = AttachmentModule()
    t = datetime(2016, 9, 23, 12, 34, 56, tzinfo=utc)
    attach("parent_realm", "parent_id", "foo.txt", t=t, author="joe")
    attach(
        "parent_realm", "parent_id", "bar.txt", t=t, description="The Foo of the bar"
    )
    attach("parent_realm", "parent_id", "baz.txt", t=t, author="foolish")
    attach("parent_realm", "parent_id", "other.txt", t=t, description="Nothing")
    WikiPage.objects.create(name="WikiStart", version=1)
    attach("wiki", "WikiStart", "foo.txt", t=t)
    realm = Resource("parent_realm")

    req = make_request("/search", authname="kate")
    assert list(module.get_search_results(req, realm, ["foo"])) == []

    permissions["kate"] = {"ATTACHMENT_VIEW"}
    req = make_request("/search", authname="kate")
    results = sorted(module.get_search_results(req, realm, ["foo"]))
    assert results == [
        (
            "/attachment/parent_realm/parent_id/bar.txt",
            "bar.txt (parent_realm:parent_id)",
            t,
            None,
            "The Foo of the bar",
        ),
        (
            "/attachment/parent_realm/parent_id/baz.txt",
            "baz.txt (parent_realm:parent_id)",
            t,
            "foolish",
            "",
        ),
        (
            "/attachment/parent_realm/parent_id/foo.txt",
            "foo.txt (parent_realm:parent_id)",
            t,
            "joe",
            "",
        ),
    ]
    # every term must be found
    results = list(module.get_search_results(req, realm, ["foo", "bar"]))
    assert [result[0] for result in results] == [
        "/attachment/parent_realm/parent_id/bar.txt"
    ]


def test_history_and_search_of_row_without_time():
    # As Trac reads such a row (of an old or imported database): at the
    # epoch.
    Attachment.objects.create(
        parent_realm="parent_realm",
        parent_id="parent_id",
        filename="foo.txt",
        description="The foo",
    )
    module = AttachmentModule()
    epoch = from_utimestamp(0)

    req = make_request("/search")
    ((_url, _title, time, _author, _excerpt),) = module.get_search_results(
        req, Resource("parent_realm"), ["foo"]
    )
    assert time == epoch
    # The history leaves it out: a missing time is in no period.
    start = datetime(1960, 1, 1, tzinfo=utc)
    stop = datetime(2017, 1, 1, tzinfo=utc)
    assert list(module.get_history(start, stop, "parent_realm")) == []
