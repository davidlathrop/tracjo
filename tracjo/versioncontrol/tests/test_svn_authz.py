"""Tests of the Subversion authz permission policy (ported from
``trac/versioncontrol/tests/svn_authz.py``)."""

import os
import textwrap

import pytest

from tracjo.core.config import ConfigurationError, config
from tracjo.core.resource import Resource
from tracjo.utils import create_file
from tracjo.versioncontrol.api import RepositoryManager
from tracjo.versioncontrol.svn_authz import AuthzSourcePolicy, parse

from .helpers import Mock

pytestmark = pytest.mark.django_db


# -- AuthzParserTestCase


def test_parse_file(tmp_path):
    authz_file = tmp_path / "trac-authz"
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [groups]
            developers = foo, bar
            users = @developers, &baz

            [aliases]
            baz = CN=Hàröld Hacker,OU=Enginéers,DC=red-bean,DC=com

            # Applies to all repositories
            [/]
            * = r

            [/trunk]
            @developers = rw
            &baz =
            @users = r

            [/branches]
            bar = rw

            ; Applies only to module
            [module:/trunk]
            foo = rw
            &baz = r

            ; Unicode module names
            [module:/c/résumé]
            bar = rw
            Foo = rw
            BAZ = r

            ; Unused module, not parsed
            [unused:/some/path]
            foo = r
            """
        ),
    )
    authz = parse(authz_file, {"", "module"})
    assert authz == {
        "": {
            "/": {
                "*": True,
            },
            "/trunk": {
                "foo": True,
                "bar": True,
                "CN=Hàröld Hacker,OU=Enginéers,DC=red-bean,DC=com": True,
            },
            "/branches": {
                "bar": True,
            },
        },
        "module": {
            "/trunk": {
                "foo": True,
                "CN=Hàröld Hacker,OU=Enginéers,DC=red-bean,DC=com": True,
            },
            "/c/résumé": {
                "bar": True,
                "Foo": True,
                "BAZ": True,
            },
        },
    }


# -- AuthzSourcePolicyTestCase

AUTHZ = """\
[groups]
group1 = user
group2 = @group1

cycle1 = @cycle2
cycle2 = @cycle3
cycle3 = @cycle1, user

alias1 = &jekyll
alias2 = @alias1

[aliases]
jekyll = Mr Hyde

# Read / write permissions
[/readonly]
user = r
[/writeonly]
user = w
[/readwrite]
user = rw
[/empty]
user =

# Trailing slashes
[/trailing_a]
user = r
[/trailing_b/]
user = r

# Sub-paths
[/sub/path]
user = r

# Module usage
[module:/module_a]
user = r
[other:/module_b]
user = r
[/module_c]
user = r
[module:/module_d]
user =
[/module_d]
user = r

# Wildcards
[/wildcard]
* = r

# Special tokens
[/special/anonymous]
$anonymous = r
[/special/authenticated]
$authenticated = r

# Groups
[/groups_a]
@group1 = r
[/groups_b]
@group2 = r
[/cyclic]
@cycle1 = r

# Precedence
[module:/precedence_a]
user =
[/precedence_a]
user = r
[/precedence_b]
user = r
[/precedence_b/sub]
user =
[/precedence_b/sub/test]
user = r
[/precedence_c]
user =
@group1 = r
[/precedence_d]
@group1 = r
user =

# Aliases
[/aliases_a]
&jekyll = r
[/aliases_b]
@alias2 = r

# Scoped repository
[scoped:/scope/dir1]
joe = r
[scoped:/scope/dir2]
Jane = r

# multiple entries
[/multiple]
$authenticated = r
[/multiple/foo]
joe =
$authenticated =
* = r
[/multiple/bar]
* =
john = r
Jane = r
$anonymous = r
[/multiple/baz]
$anonymous = r
* =
Jane = r
[module:/multiple/bar]
joe = r
john =

# multiple entries with module and parent directory
[/multiple/1]
user = r
@group1 = r
$authenticated = r
* = r
[module:/multiple/1/user]
user =
[module:/multiple/1/group]
@group1 =
[module:/multiple/1/auth]
$authenticated =
[module:/multiple/1/star]
* =
[/multiple/2]
user =
@group1 =
$authenticated =
* =
[module:/multiple/2/user]
user = r
[module:/multiple/2/group]
@group1 = r
[module:/multiple/2/auth]
$authenticated = r
[module:/multiple/2/star]
* = r
"""


@pytest.fixture
def env_path(tmp_path, settings):
    settings.TRACJO_ENV_DIR = tmp_path
    return tmp_path


@pytest.fixture
def authz_file(env_path, monkeypatch):
    authz_file = os.path.join(env_path, "trac-authz")
    create_file(authz_file, AUTHZ)
    config.set(
        "trac", "permission_policies", "AuthzSourcePolicy, DefaultPermissionPolicy"
    )
    config.set("svn", "authz_file", authz_file)

    # Serve mock repositories
    def get_real_repositories(self):
        return {
            Mock(reponame="module"),
            Mock(reponame="other"),
            Mock(reponame="scoped"),
        }

    def get_repository(self, reponame):
        if reponame == "scoped":

            def get_changeset(rev):
                if rev == 123:

                    def get_changes():
                        yield ("/dir1/file",)

                elif rev == 456:

                    def get_changes():
                        yield ("/dir2/file",)

                else:

                    def get_changes():
                        return iter([])

                return Mock(get_changes=get_changes)

            return Mock(scope="/scope", get_changeset=get_changeset)
        return Mock(scope="/")

    monkeypatch.setattr(
        RepositoryManager, "get_real_repositories", get_real_repositories
    )
    monkeypatch.setattr(RepositoryManager, "get_repository", get_repository)
    return authz_file


def test_get_authz_file_notfound_raises(env_path, authz_file):
    """ConfigurationError exception is raised if file not found."""
    config.set("svn", "authz_file", os.path.join(env_path, "some-nonexistent-file"))
    policy = AuthzSourcePolicy()
    with pytest.raises(ConfigurationError):
        policy.check_permission("BROWSER_VIEW", "user", None, None)


def test_get_authz_file_notdefined_raises(authz_file):
    """ConfigurationError exception is raised if the option
    `[svn] authz_file` is not specified in trac.ini."""
    config.remove("svn", "authz_file")
    policy = AuthzSourcePolicy()
    with pytest.raises(ConfigurationError):
        policy.check_permission("BROWSER_VIEW", "user", None, None)


def test_get_authz_file_empty_raises(authz_file):
    """ConfigurationError exception is raised if the option
    `[svn] authz_file` is empty."""
    config.set("svn", "authz_file", "")
    policy = AuthzSourcePolicy()
    with pytest.raises(ConfigurationError):
        policy.check_permission("BROWSER_VIEW", "user", None, None)


def test_get_authz_file_removed_raises(authz_file):
    """ConfigurationError exception is raised if file is removed."""
    policy = AuthzSourcePolicy()
    os.remove(authz_file)
    with pytest.raises(ConfigurationError):
        policy.check_permission("BROWSER_VIEW", "user", None, None)


def test_parse_error_raises(authz_file):
    """ConfigurationError exception is raised when exception occurs
    parsing the `[svn authz_file`."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [/somepath
            joe = r
            """
        ),
    )
    policy = AuthzSourcePolicy()
    with pytest.raises(ConfigurationError):
        policy.check_permission("BROWSER_VIEW", "user", None, None)


def test_relative_authz_file_is_below_conf(env_path, authz_file):
    """Tracjo: like Trac, a relative path is relative to the ``conf``
    directory of the environment."""
    (env_path / "conf").mkdir()
    os.rename(authz_file, env_path / "conf" / "authz")
    config.set("svn", "authz_file", "authz")
    assert AuthzSourcePolicy().authz_file == os.path.realpath(
        env_path / "conf" / "authz"
    )
    assert_path_perm(True, "user", "", "/readonly")


def assert_path_perm(result, user, reponame=None, path=None):
    """Assert that `user` is granted access `result` to `path` within
    the repository `reponame`.
    """
    policy = AuthzSourcePolicy()
    resource = None
    if reponame is not None:
        resource = Resource("source", path, parent=Resource("repository", reponame))
    for perm in ("BROWSER_VIEW", "FILE_VIEW", "LOG_VIEW"):
        check = policy.check_permission(perm, user, resource, None)
        assert check == result


def assert_rev_perm(result, user, reponame=None, rev=None):
    """Assert that `user` is granted access `result` to `rev` within
    the repository `reponame`.
    """
    policy = AuthzSourcePolicy()
    resource = None
    if reponame is not None:
        resource = Resource("changeset", rev, parent=Resource("repository", reponame))
    check = policy.check_permission("CHANGESET_VIEW", user, resource, None)
    assert check == result


def test_coarse_permissions(authz_file):
    policy = AuthzSourcePolicy()
    # Granted to all due to wildcard
    assert_path_perm(True, "unknown")
    assert_path_perm(True, "joe")
    assert_rev_perm(True, "unknown")
    assert_rev_perm(True, "joe")
    # Granted if at least one fine permission is granted
    policy._mtime = 0
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [/somepath]
            joe = r
            denied =
            [module:/otherpath]
            Jane = r
            $anonymous = r
            [inactive:/not-in-this-instance]
            unknown = r
            """
        ),
    )
    assert_path_perm(None, "unknown")
    assert_rev_perm(None, "unknown")
    assert_path_perm(None, "denied")
    assert_rev_perm(None, "denied")
    assert_path_perm(True, "joe")
    assert_rev_perm(True, "joe")
    assert_path_perm(True, "Jane")
    assert_rev_perm(True, "Jane")
    assert_path_perm(True, "anonymous")
    assert_rev_perm(True, "anonymous")


def test_default_permission(authz_file):
    # By default, permissions are undecided
    assert_path_perm(None, "joe", "", "/not_defined")
    assert_path_perm(None, "Jane", "repo", "/not/defined/either")


def test_read_write(authz_file):
    # Allow 'r' and 'rw' entries, deny 'w' and empty entries
    assert_path_perm(True, "user", "", "/readonly")
    assert_path_perm(True, "user", "", "/readwrite")
    assert_path_perm(False, "user", "", "/writeonly")
    assert_path_perm(False, "user", "", "/empty")


def test_trailing_slashes(authz_file):
    # Combinations of trailing slashes in the file and in the path
    assert_path_perm(True, "user", "", "/trailing_a")
    assert_path_perm(True, "user", "", "/trailing_a/")
    assert_path_perm(True, "user", "", "/trailing_b")
    assert_path_perm(True, "user", "", "/trailing_b/")


def test_sub_path(authz_file):
    # Permissions are inherited from containing directories
    assert_path_perm(True, "user", "", "/sub/path")
    assert_path_perm(True, "user", "", "/sub/path/test")
    assert_path_perm(True, "user", "", "/sub/path/other/sub")


def test_module_usage(authz_file):
    # If a module name is specified, the rules are specific to the module
    assert_path_perm(True, "user", "module", "/module_a")
    assert_path_perm(None, "user", "module", "/module_b")
    # If a module is specified, but the configuration contains a non-module
    # path, the non-module path can still apply
    assert_path_perm(True, "user", "module", "/module_c")
    # The module-specific rule takes precedence
    assert_path_perm(True, "user", "", "/module_d")
    assert_path_perm(False, "user", "module", "/module_d")


def test_wildcard(authz_file):
    # The * wildcard matches all users, including anonymous
    assert_path_perm(True, "anonymous", "", "/wildcard")
    assert_path_perm(True, "joe", "", "/wildcard")
    assert_path_perm(True, "Jane", "", "/wildcard")


def test_special_tokens(authz_file):
    # The $anonymous token matches only anonymous users
    assert_path_perm(True, "anonymous", "", "/special/anonymous")
    assert_path_perm(None, "user", "", "/special/anonymous")
    # The $authenticated token matches all authenticated users
    assert_path_perm(None, "anonymous", "", "/special/authenticated")
    assert_path_perm(True, "joe", "", "/special/authenticated")
    assert_path_perm(True, "Jane", "", "/special/authenticated")


def test_groups(authz_file):
    # Groups are specified in a separate section and used with an @ prefix
    assert_path_perm(True, "user", "", "/groups_a")
    # Groups can also be members of other groups
    assert_path_perm(True, "user", "", "/groups_b")
    # Groups should not be defined cyclically, but they are still handled
    # correctly to avoid infinite loops
    assert_path_perm(True, "user", "", "/cyclic")


def test_precedence(authz_file):
    # Module-specific sections take precedence over non-module sections
    assert_path_perm(False, "user", "module", "/precedence_a")
    # The most specific section applies
    assert_path_perm(True, "user", "", "/precedence_b/sub/test")
    # ... intentional deviation from SVN's rules as we need to
    # make '/precedence_b/sub' browseable so that the user can see
    # '/precedence_b/sub/test':
    assert_path_perm(True, "user", "", "/precedence_b/sub")
    assert_path_perm(True, "user", "", "/precedence_b")
    # Ordering isn't significant; any entry could grant permission
    assert_path_perm(True, "user", "", "/precedence_c")
    assert_path_perm(True, "user", "", "/precedence_d")


def test_aliases(authz_file):
    # Aliases are specified in a separate section and used with an & prefix
    assert_path_perm(True, "Mr Hyde", "", "/aliases_a")
    # Aliases can also be used in groups
    assert_path_perm(True, "Mr Hyde", "", "/aliases_b")


def test_scoped_repository(authz_file):
    # Take repository scope into account
    assert_path_perm(True, "joe", "scoped", "/dir1")
    assert_path_perm(None, "joe", "scoped", "/dir2")
    assert_path_perm(True, "joe", "scoped", "/")
    assert_path_perm(None, "Jane", "scoped", "/dir1")
    assert_path_perm(True, "Jane", "scoped", "/dir2")
    assert_path_perm(True, "Jane", "scoped", "/")


def test_multiple_entries(authz_file):
    assert_path_perm(True, "anonymous", "", "/multiple/foo")
    assert_path_perm(True, "joe", "", "/multiple/foo")
    assert_path_perm(True, "anonymous", "", "/multiple/bar")
    assert_path_perm(False, "joe", "", "/multiple/bar")
    assert_path_perm(True, "john", "", "/multiple/bar")
    assert_path_perm(True, "anonymous", "", "/multiple/baz")
    assert_path_perm(True, "Jane", "", "/multiple/baz")
    assert_path_perm(False, "joe", "", "/multiple/baz")
    assert_path_perm(True, "anonymous", "module", "/multiple/foo")
    assert_path_perm(True, "joe", "module", "/multiple/foo")
    assert_path_perm(True, "anonymous", "module", "/multiple/bar")
    assert_path_perm(True, "joe", "module", "/multiple/bar")
    assert_path_perm(False, "john", "module", "/multiple/bar")
    assert_path_perm(True, "anonymous", "module", "/multiple/baz")
    assert_path_perm(True, "Jane", "module", "/multiple/baz")
    assert_path_perm(False, "joe", "module", "/multiple/baz")


def test_multiple_entries_with_module_and_parent_directory(authz_file):
    assert_path_perm(True, "anonymous", "", "/multiple/1")
    assert_path_perm(True, "user", "", "/multiple/1")
    assert_path_perm(True, "someone", "", "/multiple/1")
    assert_path_perm(True, "anonymous", "module", "/multiple/1")
    assert_path_perm(True, "user", "module", "/multiple/1")
    assert_path_perm(True, "someone", "module", "/multiple/1")
    assert_path_perm(True, "anonymous", "module", "/multiple/1/user")
    assert_path_perm(False, "user", "module", "/multiple/1/user")
    assert_path_perm(True, "someone", "module", "/multiple/1/user")
    assert_path_perm(True, "anonymous", "module", "/multiple/1/group")
    assert_path_perm(False, "user", "module", "/multiple/1/group")
    assert_path_perm(True, "someone", "module", "/multiple/1/group")
    assert_path_perm(True, "anonymous", "module", "/multiple/1/auth")
    assert_path_perm(False, "user", "module", "/multiple/1/auth")
    assert_path_perm(False, "someone", "module", "/multiple/1/auth")
    assert_path_perm(False, "anonymous", "module", "/multiple/1/star")
    assert_path_perm(False, "user", "module", "/multiple/1/star")
    assert_path_perm(False, "someone", "module", "/multiple/1/star")

    assert_path_perm(False, "anonymous", "", "/multiple/2")
    assert_path_perm(False, "user", "", "/multiple/2")
    assert_path_perm(False, "someone", "", "/multiple/2")
    assert_path_perm(True, "anonymous", "module", "/multiple/2")
    assert_path_perm(True, "user", "module", "/multiple/2")
    assert_path_perm(True, "someone", "module", "/multiple/2")
    assert_path_perm(False, "anonymous", "module", "/multiple/2/user")
    assert_path_perm(True, "user", "module", "/multiple/2/user")
    assert_path_perm(False, "someone", "module", "/multiple/2/user")
    assert_path_perm(False, "anonymous", "module", "/multiple/2/group")
    assert_path_perm(True, "user", "module", "/multiple/2/group")
    assert_path_perm(False, "someone", "module", "/multiple/2/group")
    assert_path_perm(False, "anonymous", "module", "/multiple/2/auth")
    assert_path_perm(True, "user", "module", "/multiple/2/auth")
    assert_path_perm(True, "someone", "module", "/multiple/2/auth")
    assert_path_perm(True, "anonymous", "module", "/multiple/2/star")
    assert_path_perm(True, "user", "module", "/multiple/2/star")
    assert_path_perm(True, "someone", "module", "/multiple/2/star")


def test_changesets(authz_file):
    # Changesets are allowed if at least one changed path is allowed, or
    # if the changeset is empty
    assert_rev_perm(True, "joe", "scoped", 123)
    assert_rev_perm(None, "joe", "scoped", 456)
    assert_rev_perm(True, "joe", "scoped", 789)
    assert_rev_perm(None, "Jane", "scoped", 123)
    assert_rev_perm(True, "Jane", "scoped", 456)
    assert_rev_perm(True, "Jane", "scoped", 789)
    assert_rev_perm(None, "user", "scoped", 123)
    assert_rev_perm(None, "user", "scoped", 456)
    assert_rev_perm(True, "user", "scoped", 789)


def test_policy_used_by_the_permission_system(authz_file):
    """Tracjo: added to the policies, it decides fine-grained checks."""
    from tracjo.perm.api import PermissionCache

    perm = PermissionCache("user")
    readonly = Resource("source", "/readonly", parent=Resource("repository", ""))
    empty = Resource("source", "/empty", parent=Resource("repository", ""))
    assert "FILE_VIEW" in perm(readonly)
    assert "FILE_VIEW" not in perm(empty)


def test_not_a_default_policy():
    from tracjo.perm.api import PermissionSystem

    assert "AuthzSourcePolicy" not in config.get("trac", "permission_policies")
    assert not any(
        isinstance(policy, AuthzSourcePolicy) for policy in PermissionSystem().policies
    )
