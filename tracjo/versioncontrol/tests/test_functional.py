"""The scenarios of ``trac/versioncontrol/tests/functional.py`` that concern
the "Repositories" administration panel, played with Django's test client
and the form-filling browser of the wiki's functional tests.

Trac's functional environment has Subversion repositories; here the
repositories are Git ones, the Git connector being enabled and the default
repository type.

Deviations from Trac's scenarios:

- Django writes ``"`` as ``&quot;`` in HTML (error messages), where Trac
  writes ``&#34;``.
- ``TestAdminRepositoryAuthorization`` uses a permission policy defined by
  the test in place of ``AuthzPolicy`` (``tracopt.perm.authz_policy`` is
  not ported yet), with the same rules.
- ``RegressionTestTicket11584`` creates an empty Git repository instead of
  a Subversion one. It ends on the repository browser (chunk 12): a strict
  expected failure until then.

The scenarios about the repository browser, the changeset, log and search
pages and the timeline are those of the pages of chunk 12.
"""

import os
import re
import shutil
import subprocess

import pytest
from django.core.management import call_command
from django.test import Client

from tracjo.accounts.models import User
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import IPermissionPolicy, PermissionSystem
from tracjo.versioncontrol.api import RepositoryManager
from tracjo.wiki.tests.test_functional import Browser

from .helpers import set_config

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(shutil.which("git") is None, reason="git not found"),
]

PANEL = "/admin/versioncontrol/repository"

internal_error = "<h1>Oops…</h1>"

_counter = iter(range(1, 1000))


def random_word():
    return f"repos{next(_counter)}"


def random_unique_camel():
    return f"CamelRepos{next(_counter)}"


def login(client, username):
    client.force_login(User.objects.get_or_create(username=username)[0])


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    """The Git connector, enabled and the default repository type, and
    ``admin``, who has ``TRAC_ADMIN``."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    registry.enable_component("tracjo.contrib.versioncontrol.git.git_fs.GitConnector")
    set_config("versioncontrol", "default_repository_type", "git")
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    yield
    from tracjo.contrib.versioncontrol.git.PyGIT import StorageFactory

    StorageFactory._clean()


@pytest.fixture
def tc():
    """The browser, logged in as ``admin``."""
    browser = Browser(Client(enforce_csrf_checks=True))
    login(browser.client, "admin")
    return browser


def go_to_admin(tc, panel_label=None):
    tc.go("/admin")
    tc.assert_url("/admin", regexp=False)
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


def go_to_repository_admin(tc):
    go_to_admin(tc)
    tc.follow("\\bRepositories\\b")
    tc.assert_url(PANEL, regexp=False)


@pytest.fixture
def resource_policy():
    """A permission policy granting permissions on resources, as Trac's
    authz policy does in its functional tests: a dict mapping `(realm,
    id)` to `{username: action}`."""
    rules = {}

    class ResourcePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource is not None:
                granted = rules.get((resource.realm, resource.id), {})
                if granted.get(username) == action:
                    return True
            return None

    registry.enable_component(ResourcePolicy)
    set_config("trac", "permission_policies", "ResourcePolicy, DefaultPermissionPolicy")
    return rules


def test_admin_repository_authorization(resource_policy):
    """Check permissions required to access the Version Control
    Repositories panel."""
    href, perm, h2_text = PANEL, "VERSIONCONTROL_ADMIN", "Manage Repositories"
    tc = Browser(Client(enforce_csrf_checks=True))
    login(tc.client, "user")
    h2 = (
        rf"<h2>[ \t\n]*{h2_text}[ \t\n]*"
        r'( <span class="trac-count">\(\d+\)</span>)?[ \t\n]*</h2>'
    )
    ps = PermissionSystem()

    tc.go(href)
    tc.find("No administration panels available")
    ps.grant_permission("user", perm)
    tc.go(href)
    tc.find(h2)
    ps.revoke_permission("user", perm)

    tc.go(href)
    tc.find("No administration panels available")
    resource_policy[("admin", "versioncontrol/repository")] = {"user": perm}
    tc.go(href)
    tc.find(h2)
    resource_policy.clear()
    tc.go(href)
    tc.find("No administration panels available")


def test_admin_invalid_repository(tc):
    """Repository with an invalid path is rendered with an error
    message on the repository admin page.
    """
    go_to_admin(tc, "Repositories")
    tc.submit(formname="trac-addrepos", name="InvalidRepos", dir="/the/invalid/path")
    tc.find('<span class="missing" title="[^"]*">/the/\u200binvalid/\u200bpath</span>')


def test_regression_ticket11186(tc):
    """Test for regression of https://trac.edgewall.org/ticket/11186
    TracError should be raised when repository with name already exists
    """

    def add_repository(name):
        tc.submit(formname="trac-addrepos", name=name, dir=f"/var/svn/{name}")

    # TracError raised if repository already defined in database.
    go_to_repository_admin(tc)
    name1 = random_word()
    add_repository(name1)
    tc.find(rf'The repository "{name1}" has been added\.')
    add_repository(name1)
    tc.find(rf"The repository &quot;{name1}&quot; already exists\.")
    tc.notfind(internal_error)

    # TracError raised if repository already defined in trac.ini.
    name2 = random_word().lower()
    set_config("repositories", f"{name2}.dir", f"/var/svn/{name2}")
    go_to_repository_admin(tc)
    add_repository(name2)
    tc.find(rf"The repository &quot;{name2}&quot; already exists\.")
    tc.notfind(internal_error)


def test_regression_ticket11186_alias(tc):
    """Test for regression of https://trac.edgewall.org/ticket/11186 alias
    TracError should be raised when repository alias with name already
    exists
    """
    go_to_admin(tc)
    tc.follow("\\bRepositories\\b")
    tc.assert_url(PANEL, regexp=False)
    word = random_word()
    target = f"{word}_repos"
    name = f"{word}_alias"
    tc.submit(formname="trac-addrepos", name=target, dir=f"/var/svn/{target}")
    tc.find(f'The repository "{target}" has been added.')

    # Add alias.
    tc.submit(formname="trac-addalias", name=name, alias=target)
    tc.find(f'The alias "{name}" has been added.')

    # sync_per_request checkbox should not be shown on detail page.
    tc.follow(name)
    tc.notfind('<input type="checkbox" name="sync_per_request" value="1"/>')

    # Adding same alias again will raise a TracError.
    tc.follow("\\bRepositories\\b")
    tc.submit(formname="trac-addalias", name=name, alias=target)
    tc.find(f"The alias &quot;{name}&quot; already exists.")
    tc.notfind(internal_error)


def test_regression_ticket11194(tc):
    """Test for regression of https://trac.edgewall.org/ticket/11194
    TracError should be raised when repository with name already exists
    """
    go_to_admin(tc)
    tc.follow("\\bRepositories\\b")
    tc.assert_url(PANEL, regexp=False)

    word = random_word()
    names = [f"{word}_{n}" for n in range(3)]
    tc.submit(formname="trac-addrepos", name=names[0], dir=f"/var/svn/{names[0]}")
    tc.notfind(internal_error)

    tc.submit(formname="trac-addrepos", name=names[1], dir=f"/var/svn/{names[1]}")
    tc.notfind(internal_error)

    tc.follow("\\b" + names[1] + "\\b")
    tc.assert_url(f"{PANEL}/{names[1]}", regexp=False)
    tc.submit("save", formname="edit", name=names[2])
    tc.notfind(internal_error)
    tc.assert_url(PANEL, regexp=False)

    tc.follow("\\b" + names[2] + "\\b")
    tc.assert_url(f"{PANEL}/{names[2]}", regexp=False)
    tc.submit("save", formname="edit", name=names[0])
    tc.find(f"The repository &quot;{names[0]}&quot; already exists.")
    tc.notfind(internal_error)


def test_regression_ticket11355(tc, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/11355
    Save with no changes should redirect back to the repository listing.
    """
    # Add a repository
    go_to_admin(tc, "Repositories")
    name = random_unique_camel()
    dir = os.path.join(tmp_path, name.lower())
    tc.submit("add_repos", formname="trac-addrepos", name=name, dir=dir)
    tc.find(f'The repository "{name}" has been added.')

    # Save unmodified form and redirect back to listing page
    tc.follow(rf"\b{name}\b")
    tc.assert_url(f"{PANEL}/{name}", regexp=False)
    tc.submit("save", formname="edit")
    tc.assert_url(PANEL, regexp=False)
    tc.find("Your changes have been saved.")

    # Warning is added when repository dir is not an absolute path
    tc.follow(rf"\b{name}\b")
    tc.assert_url(f"{PANEL}/{name}", regexp=False)
    tc.submit("save", formname="edit", dir=os.path.basename(dir))
    tc.assert_url(f"{PANEL}/{name}", regexp=False)
    tc.find("The repository directory must be an absolute path.")


@pytest.mark.xfail(
    strict=True, reason="needs the repository browser (/browser), chunk 12"
)
def test_regression_ticket11584(tc, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/11584
    don't raise NoSuchChangeset for empty repository if no "rev" parameter
    """
    repo_path = tmp_path / "repo-t11584"
    subprocess.run(
        ["git", "init", "--bare", str(repo_path)], check=True, capture_output=True
    )

    go_to_admin(tc)
    tc.follow("\\bRepositories\\b")
    tc.assert_url(PANEL, regexp=False)

    tc.submit(formname="trac-addrepos", name="t11584", dir=str(repo_path))
    tc.notfind(internal_error)
    call_command("repository", "sync", "t11584", stdout=open(os.devnull, "w"))  # noqa: SIM115

    tc.go("/browser/t11584")
    assert tc.status_code == 200
    tc.notfind("Error: No such changeset")


def test_regression_ticket11618(tc, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/11618
    fix for malformed `readonly="True"` attribute in repository admin.
    """
    set_config("repositories", "t11618.dir", str(tmp_path))
    try:
        go_to_admin(tc)
        tc.follow(r"\bRepositories\b")
        tc.assert_url(PANEL, regexp=False)
        tc.follow(r"\bt11618\b")
        tc.assert_url(f"{PANEL}/t11618", regexp=False)
        tc.notfind(' readonly="True"')
        tc.find(' readonly="readonly"')
    finally:
        config.remove("repositories", "t11618.dir")
        config.save()


# -- Tracjo: more of the panel


def test_panel_page(tc):
    go_to_admin(tc, "Repositories")
    html = tc.html
    assert "<title>Administration: Repositories" in html
    assert re.search(
        r'<li class="active">\s+Version Control\s+<ul>\s+<li class="active">\s+'
        rf'<a href="{PANEL}">Repositories</a>',
        html,
    )
    assert re.search(
        r'<h2>\s+Manage Repositories <span class="trac-count">\(0\)</span>\s+</h2>',
        html,
    )
    assert 'name="csrfmiddlewaretoken"' in html
    assert '<option value="">(default)</option>' in html
    assert '<option value="git">git</option>' in html
    assert "Default: git" in html
    # no repository: neither aliases nor the table
    assert 'id="trac-addalias"' not in html
    assert 'id="trac-reposlist"' not in html
    assert '<a href="/wiki/TracRepositoryAdmin">TracRepositoryAdmin</a>' in html


def test_add_modify_and_remove_repository(tc, tmp_path):
    repos_path = tmp_path / "repos"
    subprocess.run(["git", "init", "--bare", str(repos_path)], check=True,
                   capture_output=True)  # fmt: skip
    go_to_admin(tc, "Repositories")
    tc.submit(formname="trac-addrepos", name="repos", dir=str(repos_path))
    tc.find(
        'You should now run <code>tracjo-admin repository resync "repos"</code> '
        "to synchronize Trac with the repository."
    )
    tc.find(
        "You should also set up a post-commit hook on the repository to call "
        '<code>tracjo-admin changeset added "repos" \\$REV</code> for '
        'each committed changeset. See the <a href="/wiki/TracRepositoryAdmin'
        '#Synchronization">documentation</a> for more information.'
    )
    tc.find(r'<span class="trac-count">\(1\)</span>')
    tc.find(f'<a href="{PANEL}/repos">repos</a>')
    tc.find(f"{repos_path}".replace("/", "/\u200b").replace("/\u200b", "/", 1))

    tc.follow(r"\brepos\b")
    tc.find("<legend>Modify Repository:</legend>")
    tc.find('<option selected="selected" value="">\\(default\\)</option>')
    tc.submit(
        "save",
        formname="edit",
        name="renamed",
        description="The ''main'' repository",
        hidden=True,
    )
    tc.assert_url(PANEL, regexp=False)
    tc.find("Your changes have been saved.")
    tc.find(
        "You will need to update your post-commit hook to call "
        '<code>tracjo-admin changeset added "renamed" \\$REV</code> '
        "with the new repository name."
    )
    info = RepositoryManager().get_all_repositories()["renamed"]
    assert info["description"] == "The ''main'' repository"
    assert info["hidden"] == "1"

    tc.follow(r"\brenamed\b")
    tc.find('<input type="checkbox" name="hidden" value="1" checked="checked"/>')
    tc.submit("cancel", formname="edit")
    tc.assert_url(PANEL, regexp=False)

    tc.submit("remove", formname="trac-repository_table")
    tc.find("No repositories were selected.")
    tc.submit("remove", formname="trac-repository_table", sel="renamed")
    tc.find("The selected repositories have been removed.")
    assert "renamed" not in RepositoryManager().get_all_repositories()


def test_missing_arguments(tc):
    go_to_admin(tc, "Repositories")
    tc.submit(formname="trac-addrepos", name="repos", dir="")
    tc.find("Missing arguments to add a repository.")


def test_repository_defined_in_configuration_is_read_only(tc, tmp_path):
    set_config("repositories", "conf.dir", str(tmp_path))
    set_config("repositories", "conf.description", "From the <configuration>")
    go_to_admin(tc, "Repositories")
    tc.follow(r"\bconf\b")
    tc.find("<legend>View Repository:</legend>")
    tc.find(
        "<strong>Note:</strong> This repository is not defined in the "
        "database and cannot be edited on this page."
    )
    tc.find("From the &lt;configuration&gt;</textarea>")
    tc.notfind('name="save"')
    assert 'name="sync_per_request" value="1" disabled="disabled"' in tc.html
