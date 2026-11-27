"""The scenarios of ``trac/wiki/tests/functional.py``, which drive a
browser through the wiki pages, played with Django's test client.

The browser of Trac's functional tests is `tracjo.web.testing.Browser`:
it loads a page, fills in one of its forms and submits it the way a
browser does, with the CSRF token of the form (the client enforces the
checks), and follows the redirects. The helpers of this module are those
of Trac's ``FunctionalTester``, under their names.

The environment is that of Trac's functional tests: the default pages and
permissions of a new environment, Trac's default permission policies
(less ``DefaultTicketPolicy``, which comes with the ticket pages), and
``admin``, who has ``TRAC_ADMIN``, logged in.

Deviations from Trac's scenarios:

- Django writes ``'`` as ``&#x27;`` in HTML, where Trac writes ``&#39;``.
- In ``RegressionTestTicket8976``, the last edit is refused (403): the
  form posts version 3, which the user may not view. Trac's scenario only
  checks the URL the browser ends on.
- Where a page differs from what Trac's scenario looks for because of
  code outside the wiki pages (`KNOWN_DIFFERENCES`), the scenario is
  marked with `known_difference`, a strict expected failure: there,
  `Browser.find` checks what Tracjo writes in place of Trac's text and
  records the difference, and the scenario ends with
  `Browser.check_differences`, which raises `KnownDifference`. All its
  other checks are made.

``test_attachment_nonexistent_parent`` is ``TestAttachmentNonexistentParent``
of ``trac/tests/functional/testcases.py``, which visits wiki pages. The
tests after it have no counterpart in Trac's scenarios.
"""

import re

import pytest
from django.test import Client
from django.urls import resolve

from tracjo.accounts.models import User
from tracjo.attachments.models import Attachment
from tracjo.contrib.perm.testing import (
    disable_authz_permpolicy,
    enable_authz_permpolicy,
)
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.perm.apps import insert_default_permissions
from tracjo.utils.html import tag
from tracjo.utils.translation import tag_
from tracjo.web.main import RequestDispatcher
from tracjo.web.testing import (
    Browser,
    KnownDifference,
    known_difference,
    random_page,
    random_sentence,
    random_unique_camel,
    random_word,
)
from tracjo.web.views import default_handler
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.api import IWikiPageManipulator
from tracjo.wiki.models import WikiPage
from tracjo.wiki.web_ui import WikiModule

pytestmark = pytest.mark.django_db

#: Trac's default ``[trac] permission_policies``.
PERMISSION_POLICIES = (
    "DefaultWikiPolicy, DefaultTicketPolicy, DefaultPermissionPolicy, "
    "LegacyAttachmentPolicy"
)


# -- what differs because of code outside the wiki pages


def _pygments_escapes_quotes():
    try:
        import pygments
        from pygments.formatters.html import HtmlFormatter
        from pygments.lexers import PythonLexer
    except ImportError:
        return True
    return "&quot;" in pygments.highlight('"x"', PythonLexer(), HtmlFormatter())


PYGMENTS_QUOTES = (
    "the installed Pygments writes the quotes of the highlighted text as they "
    "are, the version of Trac's tests wrote &quot; (as in "
    "tracjo/mimeview/tests/test_pygments.py)"
)

BACKSLASH = (
    "Django's multipart parser removes everything up to the last backslash "
    r"from the name of an uploaded file: '/tmp/back\slash.txt' is stored as "
    "'slash.txt', where Trac keeps 'back\\slash.txt'"
)

#: What Trac's scenarios look for, and what Tracjo's pages have in its
#: place, for the reason given.
KNOWN_DIFFERENCES = {
    "&quot;123&quot;": (r'<span class="s2">"123"</span>', PYGMENTS_QUOTES),
}


# -- the environment and the tester (``FunctionalTester``)


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


def grant_perm(username, action):
    PermissionSystem().grant_permission(username, action)


def revoke_perm(username, action):
    PermissionSystem().revoke_permission(username, action)


def login(client, username):
    client.force_login(User.objects.get_or_create(username=username)[0])


@pytest.fixture(autouse=True)
def environment(settings, tmp_path):
    """A new environment, as Trac's functional tests create it."""
    settings.MEDIA_ROOT = tmp_path / "files"
    insert_default_permissions()
    WikiAdmin().environment_created()
    set_config("trac", "permission_policies", PERMISSION_POLICIES)
    grant_perm("admin", "TRAC_ADMIN")


@pytest.fixture
def tc(request):
    """The browser, logged in as ``admin``."""
    browser = Browser(known_differences=KNOWN_DIFFERENCES)
    marker = request.node.get_closest_marker("xfail")
    browser.allow_differences = bool(
        marker and marker.kwargs.get("raises") is KnownDifference
    )
    login(browser.client, "admin")
    return browser


def go_to_front(tc):
    """Surf to the front page."""
    tc.go("/")


def go_to_wiki(tc, name, version=None):
    """Surf to the wiki page. By default this will be the latest version
    of the page.

    :param name: name of the wiki page.
    :param version: version of the wiki page.
    """
    # Used to go based on a quickjump, but if the wiki pagename isn't
    # camel case, that won't work.
    wiki_url = f"/wiki/{name}"
    if version:
        wiki_url += f"?version={version}"
    tc.go(wiki_url)


def go_to_timeline(tc):
    """Surf to the timeline page."""
    tc.go("/timeline")


def create_wiki_page(tc, name=None, content=None, comment=None):
    """Creates a wiki page, with a random unique CamelCase name if none
    is provided, random content if none is provided and a random comment
    if none is provided.  Returns the name of the wiki page.
    """
    if name is None:
        name = random_unique_camel()
    if content is None:
        content = random_page()
    go_to_wiki(tc, name)
    tc.find(f"The page[ \n]+{re.escape(str(tag.strong(name)))}[ \n]+does not exist.")

    edit_wiki_page(tc, name, content, comment)

    # verify the event shows up in the timeline
    go_to_timeline(tc)
    tc.submit(formname="prefs", wiki=True)
    tc.find(re.escape(name) + ".*created")

    go_to_wiki(tc, name)

    return name


def edit_wiki_page(tc, name, content=None, comment=None):
    """Edits a wiki page, with random content is none is provided.
    and a random comment if none is provided. Returns the content.
    """
    if content is None:
        content = random_page()
    if comment is None:
        comment = random_sentence()
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.submit("save", "edit", text=content, comment=comment)
    tc.assert_url(f"/wiki/{name}", regexp=False)

    return content


def attach_file_to_wiki(
    tc, name, data=None, filename=None, description=None, replace=False
):
    """Attaches a file to the given wiki page, with random content if none
    is provided.  Assumes the wiki page exists.
    """
    go_to_wiki(tc, name)
    if data is None:
        data = random_page()
    if description is None:
        description = random_sentence()
    if filename is None:
        filename = random_word()

    tc.submit("attachfilebutton", "attachfile")
    tc.assert_url(f"/attachment/wiki/{name}/?action=new", regexp=False)
    form = tc.form("attachment")
    form.set_file("attachment", filename, data.encode("utf-8"))
    form.set("description", description)
    if replace:
        form.set("replace", True)
    form.submit()
    tc.assert_url(f"/attachment/wiki/{name}/", regexp=False)

    return filename


# -- the scenarios


def test_wiki(tc):
    """Create a wiki page."""
    name = create_wiki_page(tc)
    page = WikiPage.fetch(name)
    assert (page.version, page.author) == (1, "admin")


def test_wiki_edit(tc):
    """Edit a wiki page."""
    pagename = create_wiki_page(tc)
    content = edit_wiki_page(tc, pagename)
    tc.find("Your changes have been saved in version 2")
    tc.find(rf'\(<a href="/wiki/{pagename}\?action=diff&amp;version=2">diff</a>\)')
    assert WikiPage.fetch(pagename).text == content


def test_wiki_delete(tc):
    """Delete a wiki page."""
    # Delete page with single version.
    name = create_wiki_page(tc)
    go_to_wiki(tc, name)
    tc.submit("delete_page")
    tc.find("Are you sure you want to completely delete this page?")
    tc.notfind("The following attachments will also be deleted:")
    tc.submit("delete", "delete-confirm")
    tc.find(f"The page {name} has been deleted.")
    tc.assert_url("/wiki", regexp=False)
    assert not WikiPage.fetch(name).exists

    # Delete page with attachment.
    name = create_wiki_page(tc)
    filename = attach_file_to_wiki(tc, name)
    go_to_wiki(tc, name)
    tc.submit("delete_page")
    tc.find("Are you sure you want to completely delete this page?")
    tc.find("The following attachments will also be deleted:")
    tc.find(filename)
    tc.submit("delete", "delete-confirm")
    tc.find(f"The page {name} has been deleted.")
    tc.assert_url("/wiki", regexp=False)
    assert list(Attachment.select("wiki", name)) == []

    # Delete page with multiple versions.
    name = create_wiki_page(tc, content="Initial content.")
    edit_wiki_page(tc, name, content="Revised content.")
    go_to_wiki(tc, name)
    tc.submit("delete_page")
    tc.find("Are you sure you want to completely delete this page?")
    tc.find(
        rf'Removing all\s+<a href="/wiki/{name}\?action=history&amp;'
        r'version=2">2 versions</a>\s+of the page'
    )
    tc.notfind("The following attachments will also be deleted:")
    tc.submit("delete", "delete-confirm")
    tc.find(f"The page {name} has been deleted.")
    tc.assert_url("/wiki", regexp=False)


def test_wiki_add_attachment(tc):
    """Add attachment to a wiki page. Test that the attachment
    button reads 'Attach file' when no files have been attached, and
    'Attach another file' when there are existing attachments.
    Feature added in https://trac.edgewall.org/ticket/10281"""
    name = create_wiki_page(tc)
    go_to_wiki(tc, name)
    tc.find("Attach file")
    filename = attach_file_to_wiki(tc, name)

    go_to_wiki(tc, name)
    tc.find("Attach another file")
    tc.find(r'Attachments[ \n]+<span class="trac-count">\(1\)</span>')
    tc.find(re.escape(filename))
    tc.find(
        r'Download all attachments as:\s+<a rel="nofollow" '
        rf'href="/zip-attachment/wiki/{name}/">.zip</a>'
    )


@pytest.fixture
def page_manipulator():
    """The plugin of ``TestWikiPageManipulator``."""

    class WikiPageManipulator(Component, IWikiPageManipulator):
        def prepare_wiki_page(self, req, page, fields):
            pass

        def validate_wiki_page(self, req, page):
            field = "comment"
            yield (
                None,
                tag_(
                    "The page contains invalid markup at line %(number)s.",
                    number=tag.strong("10"),
                ),
            )
            yield (
                field,
                tag_("The field %(field)s cannot be empty.", field=tag.strong(field)),
            )

    registry.enable_component(WikiPageManipulator)
    return WikiPageManipulator


def test_wiki_page_manipulator(tc, page_manipulator):
    go_to_front(tc)
    tc.follow("Wiki")
    tc.submit(formname="modifypage")
    tc.submit("save", "edit")
    tc.assert_url("/wiki/WikiStart", regexp=False)
    tc.find(
        "Invalid Wiki page: The page contains invalid markup at"
        " line <strong>10</strong>."
    )
    tc.find(
        "The Wiki page field <strong>comment</strong> is invalid:"
        " The field <strong>comment</strong> cannot be empty."
    )
    assert WikiPage.fetch("WikiStart").version == 1


def test_wiki_history(tc):
    """Create wiki page and navigate to page history."""
    pagename = create_wiki_page(tc)
    edit_wiki_page(tc, pagename)
    tc.follow(r"\bHistory\b")
    tc.assert_url(f"/wiki/{pagename}?action=history", regexp=False)
    version_link = (
        r'<td class="version">[ \n]*'
        rf'<a href="/wiki/{pagename}\?version=%(version)s"'
        r'[ \n]*title="View this version">'
        r"%(version)s[ \n]*</a>"
    )
    tc.find(version_link % {"version": 1})
    tc.find(version_link % {"version": 2})
    tc.find(r'<th class="comment">Comment</th>')
    tc.submit(formname="history", old_version="1", version="2")
    tc.assert_url(rf"/wiki/{pagename}\?action=diff&version=2&old_version=1")
    tc.find(rf'<a href="/wiki/{pagename}\?version=1">Version 1</a>')
    tc.find(rf'<a href="/wiki/{pagename}\?version=2">Version 2</a>')
    tc.find(rf'<a href="/wiki/{pagename}">{pagename}</a>')


def test_wiki_edit_comment(tc):
    """Edit wiki page comment from diff and history."""
    initial_comment = "Initial comment"
    pagename = create_wiki_page(tc, comment=initial_comment)
    tc.follow(r"\bHistory\b")
    history_url = f"/wiki/{pagename}?action=history"
    tc.assert_url(history_url, regexp=False)

    # Comment edit from history page
    # (``tc.move_to('#fieldhist tbody tr:first-child')`` shows the button)
    tc.follow(r"\bEdit\b")
    tc.assert_url(f"/wiki/{pagename}?action=edit_comment&version=1", regexp=False)
    tc.find(f"Old comment:[ \t\n]+{initial_comment}")
    first_comment_edit = "First comment edit"
    tc.submit("submit", "edit-comment-form", new_comment=first_comment_edit)
    tc.assert_url(history_url, regexp=False)
    tc.find(rf'<td class="comment">[ \t\n]+{first_comment_edit}')
    assert WikiPage.fetch(pagename).comment == first_comment_edit

    # Comment edit from diff page
    tc.submit(formname="history", version="1")
    tc.assert_url(f"/wiki/{pagename}?action=diff&version=1", regexp=False)
    tc.find(rf"<p>[ \t\n]+{first_comment_edit}[ \t\n]+</p>")
    tc.follow(r"\bEdit\b")
    tc.assert_url(
        f"/wiki/{pagename}?action=edit_comment&redirect_to=diff&version=1",
        regexp=False,
    )
    second_comment_edit = "Second comment edit"
    tc.submit("submit", "edit-comment-form", new_comment=second_comment_edit)
    tc.assert_url(f"/wiki/{pagename}?action=diff&old_version=0&version=1", regexp=False)
    tc.find(rf"<p>[ \t\n]+{second_comment_edit}[ \t\n]+</p>")


def test_wiki_readonly_attribute(tc):
    """Test the wiki readonly attribute, which is enforce when
    DefaultWikiPolicy is in the list of active permission policies."""
    tc.client.logout()
    login(tc.client, "user")
    page_name = create_wiki_page(tc)
    permission_policies = config.get("trac", "permission_policies")
    readonly_checkbox = '<input type="checkbox" name="readonly" id="readonly"/>'
    attach_button = '<input type="submit" id="attachfilebutton" value="Attach.+file"/>'

    # User without WIKI_ADMIN can't set a page read-only
    tc.submit(formname="modifypage")
    tc.notfind(readonly_checkbox)

    # User with WIKI_ADMIN can set a page read-only
    # and still edit that page
    grant_perm("user", "WIKI_ADMIN")
    go_to_wiki(tc, page_name)
    tc.submit(formname="modifypage")
    tc.assert_url(f"/wiki/{page_name}?action=edit", regexp=False)
    tc.find(readonly_checkbox)
    tc.submit("save", "edit", readonly=True)
    assert WikiPage.fetch(page_name).readonly == 1
    tc.go("/attachment/wiki/" + page_name)
    tc.find(attach_button)
    edit_wiki_page(tc, page_name)

    # User without WIKI_ADMIN can't edit a read-only page
    revoke_perm("user", "WIKI_ADMIN")
    go_to_wiki(tc, page_name)
    tc.notfind('<input type="submit" value="Edit this page"')
    tc.go("/attachment/wiki/" + page_name)
    tc.notfind(attach_button)
    response = tc.client.get(f"/wiki/{page_name}?action=edit")
    assert response.status_code == 403

    # Read-only checkbox is not present when DefaultWikiPolicy
    # is not in the list of active permission policies
    pp_list = [p.strip() for p in permission_policies.split(",")]
    pp_list.remove("DefaultWikiPolicy")
    set_config("trac", "permission_policies", ", ".join(pp_list))
    grant_perm("user", "WIKI_ADMIN")
    go_to_wiki(tc, page_name)
    tc.submit(formname="modifypage")
    tc.notfind(readonly_checkbox)


def test_wiki_rename(tc):
    """Test for simple wiki rename"""
    pagename = create_wiki_page(tc)
    attachment = attach_file_to_wiki(tc, pagename)
    page_url = "/wiki/" + pagename

    def click_rename():
        tc.submit(formname="rename")
        tc.assert_url(page_url + "?action=rename", regexp=False)
        tc.find("New name:")

    tc.go(page_url)
    tc.find("Rename page")
    click_rename()
    # attempt to give an empty new name
    tc.submit("submit", "rename-form", new_name="")
    tc.assert_url(page_url, regexp=False)
    tc.find("A new name is mandatory for a rename")
    # attempt to rename the page to an invalid page name
    tc.submit("submit", "rename-form", new_name="../WikiStart")
    tc.assert_url(page_url, regexp=False)
    tc.find("The new name is invalid")
    # attempt to rename the page to the current page name
    tc.submit("submit", "rename-form", new_name=pagename)
    tc.assert_url(page_url, regexp=False)
    tc.find("The new name must be different from the old name")
    # attempt to rename the page to an existing page name
    tc.submit("submit", "rename-form", new_name="WikiStart")
    tc.assert_url(page_url, regexp=False)
    tc.find("The page WikiStart already exists")
    # correct rename to new page name (old page replaced by a redirection)
    tc.go(page_url)
    click_rename()
    newpagename = pagename + "Renamed"
    tc.submit("submit", "rename-form", new_name=newpagename, redirect=True)
    # check redirection page
    tc.assert_url(page_url, regexp=False)
    tc.find("See.*/wiki/" + newpagename)
    tc.find(f"The page {pagename} has been renamed to {newpagename}.")
    tc.find(f"The page {pagename} has been recreated with a redirect to {newpagename}.")
    # check whether attachment exists on the new page but not on old page
    tc.go("/attachment/wiki/" + newpagename + "/" + attachment)
    tc.notfind("Error: Invalid Attachment")
    tc.go("/attachment/wiki/" + pagename + "/" + attachment)
    tc.find("Error: Invalid Attachment")
    # rename again to another new page name (this time, no redirection)
    tc.go(page_url)
    click_rename()
    newpagename = pagename + "RenamedAgain"
    tc.submit("submit", "rename-form", new_name=newpagename, redirect=False)
    tc.assert_url("/wiki/" + newpagename, regexp=False)
    tc.find(f"The page {pagename} has been renamed to {newpagename}.")
    # this time, the original page is gone
    go_to_wiki(tc, pagename)
    tc.find(f"The page[ \n]+{re.escape(str(tag.strong(pagename)))}[ \n]+does not exist")
    assert WikiPage.fetch(newpagename).exists
    assert [a.filename for a in Attachment.select("wiki", pagename + "Renamed")] == [
        attachment
    ]
    tc.check_differences()


def test_regression_ticket4812(tc):
    """Test for regression of https://trac.edgewall.org/ticket/4812"""
    pagename = random_unique_camel() + "/" + random_unique_camel()
    create_wiki_page(tc, pagename)
    attach_file_to_wiki(tc, pagename)
    tc.notfind("does not exist")


def test_restructured_text_wiki(tc):
    """Render reStructured text using a wikiprocessor"""
    pytest.importorskip("docutils")
    pagename = create_wiki_page(
        tc,
        content="""
{{{
#!rst
Hello
=====

.. trac:: wiki:WikiStart Some Link
}}}
                                     """,
    )
    go_to_wiki(tc, pagename)
    tc.find("Some Link")
    tc.find(r"<h1[^>]*>Hello")
    tc.notfind("wiki:WikiStart")
    tc.follow("Some Link")
    tc.assert_url("/wiki/WikiStart", regexp=False)


@known_difference(PYGMENTS_QUOTES, condition=not _pygments_escapes_quotes())
def test_restructured_text_code_block(tc):
    """Render reStructured code block"""
    pytest.importorskip("docutils")
    pagename = create_wiki_page(
        tc,
        content="""
{{{
#!rst
.. code-block:: python

    print("123")
}}}
""",
    )
    go_to_wiki(tc, pagename)
    tc.notfind("code-block")
    tc.find("print")
    tc.find("&quot;123&quot;")
    tc.check_differences()


def test_regression_ticket8976(tc, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/8976
    Test fine grained permissions policy on wiki for specific page
    versions."""
    name = create_wiki_page(tc)
    edit_wiki_page(tc, name)
    edit_wiki_page(tc, name)
    tc.client.logout()
    login(tc.client, "user")
    try:
        go_to_wiki(tc, name, 1)
        tc.notfind(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 2)
        tc.notfind(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 3)
        tc.notfind(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 4)
        tc.find(r"\bTrac Error\b")
        go_to_wiki(tc, name)
        tc.notfind(r"\bError: Forbidden\b")
        enable_authz_permpolicy(
            f"""
            [wiki:{name}@1]
            * = !WIKI_VIEW
            [wiki:{name}@2]
            * = WIKI_VIEW
            [wiki:{name}@3]
            * = !WIKI_VIEW
            [wiki:{name}]
            * = WIKI_VIEW
            """,
            directory=tmp_path,
        )
        go_to_wiki(tc, name, 1)
        tc.find(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 2)
        tc.notfind(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 3)
        tc.find(r"\bError: Forbidden\b")
        go_to_wiki(tc, name, 4)
        tc.find(r"\bTrac Error\b")
        go_to_wiki(tc, name)
        tc.notfind(r"\bError: Forbidden\b")
        edit_wiki_page(tc, name)
        # As with Trac's code, the change is refused: the form posts
        # version 3, which the user may not view. Trac's scenario only
        # checks the URL.
        assert tc.status_code == 403
        assert WikiPage.fetch(name).version == 3
    finally:
        tc.client.logout()
        login(tc.client, "admin")
        disable_authz_permpolicy()
    tc.check_differences()


def test_regression_ticket10274(tc):
    """Test for regression of https://trac.edgewall.org/ticket/10274"""

    def fetch(url):
        # The test client doesn't normalize the path either.
        response = tc.client.get(url)
        return response.status_code, response.content

    status, content = fetch("/wiki/WikiStart/..")
    assert b"Invalid Wiki page name &#x27;WikiStart/..&#x27;" in content
    status, content = fetch("/wiki/../WikiStart")
    assert b"Invalid Wiki page name &#x27;../WikiStart&#x27;" in content
    status, content = fetch("/wiki/WikiStart/./SubPage")
    assert b"Invalid Wiki page name &#x27;WikiStart/./SubPage&#x27;" in content
    # a TracError: Trac answers 500 Internal Server Error, as Tracjo does
    assert status == 500


@known_difference(BACKSLASH)
def test_regression_ticket10850(tc):
    """Test for regression of https://trac.edgewall.org/ticket/10850"""
    pagename = create_wiki_page(tc)
    # colon characters
    attach_file_to_wiki(tc, pagename, filename="2012-09-11_15:36:40-test.tbz2")
    tc.go("/attachment/wiki/" + pagename + "/2012-09-11_15:36:40-test.tbz2")
    tc.notfind("Error: Invalid Attachment")
    # backslash characters
    attach_file_to_wiki(tc, pagename, filename=r"/tmp/back\slash.txt")
    tc.go("/attachment/wiki/" + pagename + r"/back\slash.txt")
    names = [a.filename for a in Attachment.select("wiki", pagename)]
    if "slash.txt" in names and tc.status_code == 404:
        tc.known_difference(BACKSLASH)
    else:
        tc.notfind("Error: Invalid Attachment")
    # Windows full path
    attach_file_to_wiki(tc, pagename, filename=r"z:\tmp\windows:path.txt")
    tc.go("/attachment/wiki/" + pagename + r"/windows:path.txt")
    tc.notfind("Error: Invalid Attachment")
    # Windows share folder path
    attach_file_to_wiki(tc, pagename, filename=r"\\server\share\file:name.txt")
    tc.go("/attachment/wiki/" + pagename + r"/file:name.txt")
    tc.notfind("Error: Invalid Attachment")
    tc.check_differences()


def test_regression_ticket10957(tc):
    """Test for regression of https://trac.edgewall.org/ticket/10957"""
    go_to_front(tc)
    tc.client.logout()

    # Check that page can't be created without WIKI_CREATE
    page_name = random_unique_camel()
    go_to_wiki(tc, page_name)
    tc.find("Trac Error")
    tc.find(f"Page {page_name} not found")
    tc.notfind("Create this page")
    tc.go(f"/wiki/{page_name}?action=edit")
    tc.find("Error: Forbidden")
    tc.find(
        r"WIKI_CREATE privileges are required to perform this "
        rf"operation on {page_name}\. You don&#x27;t have the required "
        r"permissions\."
    )

    # Check that page can be created when user has WIKI_CREATE
    grant_perm("anonymous", "WIKI_CREATE")
    content_v1 = random_sentence()
    create_wiki_page(tc, page_name, content_v1)
    tc.find(content_v1)

    # Check that page can't be edited without WIKI_MODIFY
    tc.notfind("Edit this page")
    tc.notfind("Attach file")
    tc.go(f"/wiki/{page_name}?action=edit")
    tc.find("Error: Forbidden")
    tc.find(
        r"WIKI_MODIFY privileges are required to perform this "
        rf"operation on {page_name}\. You don&#x27;t have the required "
        r"permissions\."
    )

    # Check that page can be edited when user has WIKI_MODIFY
    grant_perm("anonymous", "WIKI_MODIFY")
    go_to_wiki(tc, page_name)
    tc.find("Edit this page")
    tc.find("Attach file")
    content_v2 = random_sentence()
    edit_wiki_page(tc, page_name, content_v2)
    tc.find(content_v2)

    # Check that page can be reverted to a previous revision
    tc.go(f"/wiki/{page_name}?version=1")
    tc.find("Revert to this version")
    tc.submit(formname="modifypage")
    tc.find(content_v1)

    # Check that page can't be reverted without WIKI_MODIFY
    edit_wiki_page(tc, page_name)
    revoke_perm("anonymous", "WIKI_MODIFY")
    tc.go(f"/wiki/{page_name}?version=1")
    tc.notfind("Revert to this version")
    tc.go(f"/wiki/{page_name}?action=edit&version=1")
    tc.find(
        r"WIKI_MODIFY privileges are required to perform this "
        rf"operation on {page_name}\. You don&#x27;t have the required "
        r"permissions\."
    )
    tc.check_differences()


def test_regression_ticket11302(tc):
    """Test for regression of https://trac.edgewall.org/ticket/11302"""
    pagename = create_wiki_page(tc)
    attach_file_to_wiki(tc, pagename, description="illustrates [./@1#point1]")
    go_to_wiki(tc, pagename + "?action=edit")
    tc.find(
        r'illustrates <a class="wiki"'
        rf' href="/wiki/{pagename}\?version=1#point1">@1</a>'
    )


def test_attachment_nonexistent_parent(tc):
    """TracError should be raised when navigating to the attachment
    page for a nonexistent resource."""
    go_to_wiki(tc, "NonexistentPage")
    tc.find(
        r"The page[ \n]+<strong>NonexistentPage</strong>[ \n]+"
        r"does not exist. You can create it here."
    )
    tc.find(r"\bCreate this page\b")

    tc.go("/attachment/wiki/NonexistentPage")
    tc.find(
        r'<h1>Trac Error</h1>\s+<p class="message">'
        r"Parent resource NonexistentPage doesn&#x27;t exist</p>"
    )


# -- beyond Trac's scenarios: the start page


def test_start_page(tc):
    """``[trac] default_handler`` is ``WikiModule``: the base URL shows
    ``WikiStart``, through the site's URLs."""
    assert config.get("trac", "default_handler") == "WikiModule"
    assert RequestDispatcher().default_handler is WikiModule()
    assert resolve("/").func is default_handler
    go_to_front(tc)
    assert tc.status_code == 200
    assert tc.response.templates[0].name == "wiki_view.html"
    assert tc.response.context["page"].name == "WikiStart"
    tc.find(r"<title>\s*My Project\s*</title>")
    tc.find(r'<h1[^>]* id="WelcometoTrac">Welcome to Trac</h1>')
    tc.find(r'<li class="[^"]*\bactive\b[^"]*"><a href="/wiki">Wiki</a></li>')
    # the start page has no path: it is the project's home
    go_to_wiki(tc, "WikiStart")
    assert tc.status_code == 200
    tc.find(r'<div id="pagepath" class="noprint">')


def test_start_page_for_anonymous_visitors():
    client = Client()
    response = client.get("/")
    assert response.status_code == 200
    assert response.context["page"].name == "WikiStart"
    html = response.content.decode()
    assert 'id="modifypage"' not in html  # anonymous may not edit it

    # without WIKI_VIEW, the start page is forbidden like any other page
    revoke_perm("anonymous", "WIKI_VIEW")
    response = client.get("/")
    assert response.status_code == 403


def test_start_page_follows_the_page(tc):
    edit_wiki_page(tc, "WikiStart", content="= Our project =\nWelcome aboard.")
    go_to_front(tc)
    tc.find(r'<h1[^>]* id="Ourproject">Our project</h1>')
    tc.find("Welcome aboard.")
    tc.notfind("Welcome to Trac")


def test_start_page_follows_the_default_handler(tc):
    """The option names the component serving the base URL; a user's
    preference takes precedence."""
    set_config("trac", "default_handler", "AboutModule")
    go_to_front(tc)
    assert tc.response.templates[0].name == "about.html"
    set_config("trac", "default_handler", "WikiModule")
    go_to_front(tc)
    assert tc.response.context["page"].name == "WikiStart"

    User.objects.get(username="admin").preferences.create(
        name="default_handler", value="AboutModule"
    )
    go_to_front(tc)
    assert tc.response.templates[0].name == "about.html"


# -- beyond Trac's scenarios: what the editor and the page views do


def test_edit_collision_and_merge(tc):
    """A page changed by somebody else since the editor was opened can't
    be saved: the editor offers to merge the changes."""
    name = create_wiki_page(tc, content="First version.")
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    editor = tc.form("edit")

    # meanwhile, somebody else saves version 2
    page = WikiPage.fetch(name)
    page.text = "Second version, by somebody else."
    page.save_changes("joe", "")

    editor.set("text", "My version.")
    editor.set("comment", "My comment")
    editor.submit("save")
    tc.assert_url(f"/wiki/{name}", regexp=False)
    tc.find(
        r"Sorry, this page has been modified by somebody else since you\s+"
        r"started editing. Your changes cannot be saved."
    )
    tc.find(r'<input type="submit" name="save" value="Submit changes"\s+disabled')
    assert tc.form("edit").field("text")["value"] == "My version."
    assert WikiPage.fetch(name).version == 2

    tc.submit("merge", "edit")
    tc.find(r"Someone else has modified that page since you started your\s+edits.")
    tc.find(r"<h2>\s+Review Changes\s+</h2>")
    # the changes of the other version show as deletions
    tc.find(r'<td class="l"><span><del>Second version, by somebody else</del>.')
    tc.find(r'<td class="r"><span><ins>My version</ins>.')
    assert tc.form("edit").field("comment")["value"] == "My comment"

    tc.submit("save", "edit")
    tc.assert_url(f"/wiki/{name}", regexp=False)
    tc.find("Your changes have been saved in version 3")
    page = WikiPage.fetch(name)
    assert (page.version, page.text, page.comment) == (3, "My version.", "My comment")


def test_edit_preview_review_and_cancel(tc):
    name = create_wiki_page(tc, content="Some ''text''.")
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.notfind(r"<h2>\s+Preview\s+</h2>")

    tc.submit("preview", "edit", text="Other '''text'''.", comment="A //comment//")
    tc.find(r"<h2>\s+Preview\s+</h2>")
    tc.find(r"Change information for future version 2 \(modified\s+by admin\):")
    tc.find(r"<em>comment</em>")
    tc.find(
        r'<div class="trac-content trac-draft">\s+<p>\nOther <strong>text</strong>.'
    )
    assert tc.form("edit").field("text")["value"] == "Other '''text'''."

    tc.submit("diff", "edit")
    tc.find(r"<h2>\s+Review Changes\s+</h2>")
    tc.find(r'<table class="trac-diff inline"')

    tc.submit("cancel", "edit")
    tc.assert_url(f"/wiki/{name}", regexp=False)
    assert WikiPage.fetch(name).version == 1

    # reviewing unchanged text shows that there's nothing to review
    tc.submit(formname="modifypage")
    tc.submit("diff", "edit")
    tc.find(r"<h2>\s+No changes\s+</h2>")


def test_edit_page_too_long(tc):
    set_config("wiki", "max_size", "20")
    name = create_wiki_page(tc, content="Short.")
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.submit("save", "edit", text="Much longer than twenty characters.")
    tc.find(r"The wiki page is too long \(must be less than 20 characters\)")
    assert WikiPage.fetch(name).text == "Short."


def test_edit_side_by_side_preference(tc):
    name = create_wiki_page(tc, content="Line\n" * 30)
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.find(r'<fieldset>\s+<input type="hidden" name="csrfmiddlewaretoken"')
    tc.find(r'<select size="1" name="editrows"')

    # checking the box and previewing enters the two-column mode
    tc.submit("preview", "edit", sidebyside=True)
    tc.find(r'<fieldset class="sidebyside">')
    tc.find(r'<div class="sidebyside preview-right">')
    tc.notfind(r'<select size="1" name="editrows"')
    # the text area is as high as the text
    tc.find(
        r'<textarea id="text"\s+class="wikitext trac-autofocus trac-fullwidth"'
        r'\s+name="text" cols="80" rows="31">'
    )
    assert (
        User.objects.get(username="admin").preferences.get(name="wiki_sidebyside").value
        == "1"
    )

    # it is remembered
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.find(r'<fieldset class="sidebyside">')
    tc.find(r'<input type="checkbox" name="sidebyside" id="sidebyside" checked')

    # and left by unchecking the box
    tc.submit("preview", "edit", sidebyside=False)
    tc.find(r"<fieldset>")
    assert (
        not User.objects.get(username="admin")
        .preferences.filter(name="wiki_sidebyside")
        .exists()
    )


def test_edit_rows_preference_and_scroll_position(tc):
    name = create_wiki_page(tc)
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.find(r'<option selected="selected" value="20">20</option>')
    tc.find(r'name="text" cols="80" rows="20">')

    tc.submit("preview", "edit", editrows="32", scroll_bar_pos="123")
    tc.find(r'<option selected="selected" value="32">32</option>')
    tc.find(r'name="text" cols="80" rows="32">')
    tc.find(r'id="scroll_bar_pos" name="scroll_bar_pos"\s+value="123"')
    assert (
        User.objects.get(username="admin").preferences.get(name="wiki_editrows").value
        == "32"
    )

    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.find(r'name="text" cols="80" rows="32">')
    tc.find(r'id="scroll_bar_pos" name="scroll_bar_pos"\s+value=""')

    # the default height is an option
    tc.submit("preview", "edit", editrows="20")
    assert (
        not User.objects.get(username="admin")
        .preferences.filter(name="wiki_editrows")
        .exists()
    )
    set_config("wiki", "default_edit_area_height", "12")
    go_to_wiki(tc, name)
    tc.submit(formname="modifypage")
    tc.find(r'name="text" cols="80" rows="12">')


def test_page_templates(tc):
    for name, text in (
        ("PageTemplates/Meeting", "= Meeting =\n"),
        ("PageTemplates/DefaultPage", "= New page =\n"),
    ):
        page = WikiPage.fetch(name)
        page.text = text
        page.save_changes("admin", "")
    go_to_wiki(tc, "NewPage")
    tc.find(r'<label for="template">using the template:</label>')
    tc.find(
        r'<option\s+value="">\(blank page\)</option>\s+'
        r'<option value="DefaultPage" selected="selected">DefaultPage</option>\s+'
        r'<option value="Meeting">Meeting</option>'
    )
    tc.submit(formname="modifypage")
    assert tc.form("edit").field("text")["value"] == "= New page =\n"
    tc.go("/wiki/NewPage")
    tc.submit(formname="modifypage", template="Meeting")
    assert tc.form("edit").field("text")["value"] == "= Meeting =\n"
    tc.go("/wiki/NewPage")
    tc.submit(formname="modifypage", template="")
    assert tc.form("edit").field("text")["value"] == ""

    # without a DefaultPage, the blank page is chosen
    WikiPage.fetch("PageTemplates/DefaultPage").remove()
    go_to_wiki(tc, "NewPage")
    tc.find(r'<option selected="selected"\s+value="">\(blank page\)</option>')


def test_page_that_does_not_exist(tc):
    """Somebody who may create it is offered to, with the pages higher in
    the hierarchy and those with a similar name."""
    go_to_wiki(tc, "Some/Deep/SandBox")
    assert tc.status_code == 200
    tc.find(r'<div id="content" class="wiki create narrow">')
    tc.find(r"You could also create the same page higher in the hierarchy:")
    tc.find(r'<li><a class="missing wiki" href="/wiki/Some/SandBox"')
    tc.notfind(r'href="/wiki/SandBox"[^>]*>SandBox\?</a>')
    tc.find(r"The following pages have a name similar to this page")
    tc.find(r'<li><a class="wiki" href="/wiki/SandBox">SandBox</a></li>')
    tc.find(r'<input type="submit" value="Create this page"')


def test_version_navigation(tc):
    name = "Parent/" + random_unique_camel()
    create_wiki_page(tc, name)
    edit_wiki_page(tc, name)
    edit_wiki_page(tc, name)

    go_to_wiki(tc, name, 2)
    tc.find(rf'<link rel="prev" href="/wiki/{name}\?version=1" title="Version 1"')
    tc.find(rf'<link rel="up" href="/wiki/{name}" title="View latest version"')
    tc.find(rf'<link rel="next" href="/wiki/{name}\?version=3" title="Version 3"')
    tc.find(r"Previous Version")
    tc.find(r"View Latest Version")
    tc.find(r"Next Version")
    tc.find(r"Version 2 \(modified by")
    tc.find(r'<meta name="ROBOTS" content="NOINDEX, NOFOLLOW" />')
    tc.find(r'<input type="submit" value="Revert to this version"/>')
    tc.find(
        rf'<link rel="alternate" type="application/x-wiki"\s+'
        rf'href="/wiki/{name}\?action=edit&amp;version=2"\s+'
        r'title="Revert page to this version"/>'
    )
    tc.find(
        rf'<link rel="alternate" href="/wiki/{name}\?format=txt&amp;version=2"'
        r' title="Plain Text" type="text/x-trac-wiki"'
    )
    assert tc.response.context["version"] == 2

    # the latest version of a subpage links to its parent
    go_to_wiki(tc, name)
    tc.find(r'<link rel="up" href="/wiki/Parent" title="View parent page"')
    tc.notfind(r'<link rel="next"')
    tc.notfind(r'<link rel="prev"')
    tc.follow(r"^Up$")
    tc.assert_url("/wiki/Parent", regexp=False)
    go_to_wiki(tc, name)
    tc.find(
        rf'<link rel="alternate" type="application/x-wiki"\s+'
        rf'href="/wiki/{name}\?action=edit"\s+title="Edit this page"/>'
    )

    # the plain text of a version
    tc.go(f"/wiki/{name}?format=txt&version=1")
    assert tc.response["Content-Type"] == "text/plain;charset=utf-8"
    assert tc.html == WikiPage.fetch(name, 1).text


def test_revert_to_a_version(tc):
    name = create_wiki_page(tc, content="First.")
    edit_wiki_page(tc, name, content="Second.")
    go_to_wiki(tc, name, 1)
    tc.submit(formname="modifypage")
    tc.assert_url(f"/wiki/{name}?action=edit&version=1", regexp=False)
    form = tc.form("edit")
    assert form.field("text")["value"] == "First."
    assert form.field("comment")["value"] == "Reverted to version 1."
    form.submit("save")
    page = WikiPage.fetch(name)
    assert (page.version, page.text, page.comment) == (
        3,
        "First.",
        "Reverted to version 1.",
    )


def test_delete_versions(tc):
    name = create_wiki_page(tc)
    for _ in range(3):
        edit_wiki_page(tc, name)

    # the latest version, from the page
    go_to_wiki(tc, name)
    tc.submit("delete_version", "delete")
    tc.find(
        r"Are you sure you want to delete\s+<a href=[^>]*>version 4</a>\s+of this page"
    )
    tc.submit("delete", "delete-confirm")
    tc.assert_url(f"/wiki/{name}", regexp=False)
    tc.find(f"The version 4 of the page {name} has been deleted.")
    assert WikiPage.fetch(name).version == 3

    # a range of versions, from the differences
    tc.go(f"/wiki/{name}?action=diff&version=3&old_version=1")
    tc.submit("delete_version")
    tc.find(r"Delete versions 2 to 3 of")
    tc.submit("delete", "delete-confirm")
    tc.find(f"The versions 2 to 3 of the page {name} have been deleted.")
    assert [v for v, *_ in WikiPage.fetch(name).get_history()] == [1]


def test_page_manipulator_prepares_the_page(tc):
    class UpperCaseManipulator(Component, IWikiPageManipulator):
        def prepare_wiki_page(self, req, page, fields):
            fields["text"] = fields["text"].upper()

        def validate_wiki_page(self, req, page):
            return []

    registry.enable_component(UpperCaseManipulator)
    name = create_wiki_page(tc, content="shouting")
    go_to_wiki(tc, name)
    tc.find("SHOUTING")
    assert WikiPage.fetch(name).text == "shouting"
