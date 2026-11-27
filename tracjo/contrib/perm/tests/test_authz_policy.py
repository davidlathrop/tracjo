"""Tests of the authz permission policy (ported from
``tracopt/perm/tests/authz_policy.py``).

Trac's tests enable only ``trac.perm.*``, the policy and the test's
permission requestor; here all of Tracjo's components are enabled, as
usual, which changes nothing to what is checked: ``[trac]
permission_policies`` is ``AuthzPolicy, DefaultPermissionPolicy`` and no
permission is granted in the database. The tests after
``test_parse_authz_duplicated_options_raises`` have no counterpart in
Trac's.
"""

import configparser
import logging
import os
import textwrap

import pytest

from tracjo.contrib.perm.authz_policy import AuthzPolicy
from tracjo.core.components import Component, registry
from tracjo.core.config import ConfigurationError, config
from tracjo.core.resource import Resource
from tracjo.perm.api import IPermissionRequestor, PermissionCache, PermissionSystem
from tracjo.utils import create_file
from tracjo.versioncontrol.api import Repository
from tracjo.versioncontrol.tests.helpers import Mock

pytestmark = pytest.mark.django_db

AUTHZ = """\
# -*- coding: utf-8 -*-
# Unicode user names
[groups]
administrators = éat

[wiki:WikiStart]
änon = WIKI_VIEW
John = WIKI_VIEW
@administrators = WIKI_VIEW
* =

# Unicode page names
[wiki:résumé]
änon =
@administrators = WIKI_VIEW
* =

# Tickets
[ticket:43]
änon = TICKET_VIEW
@administrators =
* =

[ticket:*]
änon =
@administrators = TICKET_VIEW
* =

# Default repository
[repository:@*]
änon =
@administrators = BROWSER_VIEW, FILE_VIEW
* =

# Non-default repository
[repository:bláh@*]
änon = BROWSER_VIEW, FILE_VIEW
@administrators = BROWSER_VIEW, FILE_VIEW
* =

[milestone:milestone1]
anonymous = MILESTONE_VIEW
"""


@pytest.fixture
def authz_file(tmp_path):
    """The environment of Trac's ``AuthzPolicyTestCase``: the authz file,
    the policy first in the chain and a permission requestor defining
    ``TEST_*`` actions."""

    class TestPermissionRequestor(Component, IPermissionRequestor):
        def get_permission_actions(self):
            perms = ["TEST_VIEW", "TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"]
            return [("TEST_ADMIN", perms), *perms]

    registry.enable_component(TestPermissionRequestor)
    registry.enable_component(AuthzPolicy)
    path = str(tmp_path / "trac-authz-policy")
    create_file(path, AUTHZ)
    config.set("trac", "permission_policies", "AuthzPolicy, DefaultPermissionPolicy")
    config.set("authz_policy", "authz_file", path)
    return path


def check_permission(action, user, resource, perm=None):
    authz_policy = AuthzPolicy()
    return authz_policy.check_permission(action, user, resource, perm)


def get_repository(reponame):
    params = {"id": 1, "name": reponame}
    return Mock(Repository, "mock", params, logging.getLogger("tracjo.test"))


def get_perm(username, *args):
    perm = PermissionCache(username)
    if args:
        return perm(*args)
    return perm


def test_unicode_username(authz_file):
    resource = Resource("wiki", "WikiStart")

    perm = get_perm("anonymous")
    assert not check_permission("WIKI_VIEW", "anonymous", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" not in perm(resource)

    perm = get_perm("änon")
    assert check_permission("WIKI_VIEW", "änon", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" in perm(resource)


def test_case_sensitive_username(authz_file):
    resource = Resource("wiki", "WikiStart")

    perm = get_perm("john")
    assert not check_permission("WIKI_VIEW", "john", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" not in perm(resource)

    perm = get_perm("John")
    assert check_permission("WIKI_VIEW", "John", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" in perm(resource)


def test_unicode_resource_name(authz_file):
    resource = Resource("wiki", "résumé")

    perm = get_perm("anonymous")
    assert not check_permission("WIKI_VIEW", "anonymous", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" not in perm(resource)

    perm = get_perm("änon")
    assert not check_permission("WIKI_VIEW", "änon", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" not in perm(resource)

    perm = get_perm("éat")
    assert check_permission("WIKI_VIEW", "éat", resource, perm)
    assert "WIKI_VIEW" not in perm
    assert "WIKI_VIEW" in perm(resource)


def test_resource_without_id(authz_file):
    perm = get_perm("anonymous")
    assert "TICKET_VIEW" not in perm
    assert "TICKET_VIEW" not in perm("ticket")
    assert "TICKET_VIEW" not in perm("ticket", 42)
    assert "TICKET_VIEW" not in perm("ticket", 43)

    perm = get_perm("änon")
    assert "TICKET_VIEW" not in perm
    assert "TICKET_VIEW" not in perm("ticket")
    assert "TICKET_VIEW" not in perm("ticket", 42)
    assert "TICKET_VIEW" in perm("ticket", 43)

    perm = get_perm("éat")
    assert "TICKET_VIEW" not in perm
    assert "TICKET_VIEW" in perm("ticket")
    assert "TICKET_VIEW" in perm("ticket", 42)
    assert "TICKET_VIEW" not in perm("ticket", 43)


def test_default_repository(authz_file):
    repos = get_repository("")
    assert not repos.is_viewable(get_perm("anonymous"))
    assert not repos.is_viewable(get_perm("änon"))
    assert repos.is_viewable(get_perm("éat"))


def test_non_default_repository(authz_file):
    repos = get_repository("bláh")
    assert not repos.is_viewable(get_perm("anonymous"))
    assert repos.is_viewable(get_perm("änon"))
    assert repos.is_viewable(get_perm("éat"))


def test_case_sensitive_resource(authz_file):
    resource = Resource("WIKI", "wikistart")
    assert check_permission("WIKI_VIEW", "anonymous", resource) is None
    assert check_permission("WIKI_VIEW", "änon", resource) is None


def test_authenticated_inherits_anonymous_permission(authz_file):
    """Metagroup authenticated inherits all permissions granted to
    anonymous.
    """
    resource = Resource("milestone", "milestone1")
    assert check_permission("MILESTONE_VIEW", "anonymous", resource)
    assert check_permission("MILESTONE_VIEW", "authenticated", resource)
    assert "MILESTONE_VIEW" in get_perm("anonymous", resource)
    assert "MILESTONE_VIEW" in get_perm("authenticated", resource)


def test_undefined_action_is_logged(authz_file, caplog):
    """Undefined action is logged at warning level."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [groups]
            administrators = éat
            [wiki:WikiStart]
            änon = UNKNOWN_VIEW, TEST_CREATE, !TEST_MODIFY
            [milestone:milestone1]
            * = UNKNOWN_MODIFY, !TEST_VIEW
            """
        ),
    )
    authz_policy = AuthzPolicy()
    with caplog.at_level(logging.WARNING):
        authz_policy.parse_authz()

    log_messages = [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert len(log_messages) == 2
    assert (
        "WARNING",
        "The action UNKNOWN_VIEW in the [wiki:WikiStart] "
        "section of trac-authz-policy is not a valid action.",
    ) in log_messages
    assert (
        "WARNING",
        "The action UNKNOWN_MODIFY in the [milestone:milestone1] "
        "section of trac-authz-policy is not a valid action.",
    ) in log_messages


def test_get_authz_file(authz_file):
    """get_authz_file should resolve a relative path."""
    authz_policy = AuthzPolicy()
    authz_file = authz_policy.authz_file
    assert os.path.isabs(authz_file)


def test_get_authz_file_notfound_raises(authz_file, tmp_path):
    """ConfigurationError exception should be raised if file not found."""
    authz_file = str(tmp_path / "some-nonexistent-file")
    config.set("authz_policy", "authz_file", authz_file)
    with pytest.raises(ConfigurationError):
        check_permission("WIKI_VIEW", "änon", None, None)


def test_get_authz_file_notdefined_raises(authz_file):
    """ConfigurationError exception should be raised if the option
    `[authz_policy] authz_file` is not specified in trac.ini."""
    config.remove("authz_policy", "authz_file")
    with pytest.raises(ConfigurationError):
        check_permission("WIKI_VIEW", "änon", None, None)


def test_get_authz_file_empty_raises(authz_file):
    """ConfigurationError exception should be raised if the option
    `[authz_policy] authz_file` is empty."""
    config.set("authz_policy", "authz_file", "")
    with pytest.raises(ConfigurationError):
        check_permission("WIKI_VIEW", "änon", None, None)


def test_get_authz_file_removed_raises(authz_file):
    """ConfigurationError exception is raised if file is removed."""
    os.remove(authz_file)
    with pytest.raises(ConfigurationError):
        check_permission("WIKI_VIEW", "änon", None, None)


def test_parse_authz_empty(authz_file):
    """Allow the file to be empty."""
    create_file(authz_file, "")
    authz_policy = AuthzPolicy()
    authz_policy.parse_authz()
    assert authz_policy.authz.sections() == []


def test_parse_authz_no_settings(authz_file):
    """Allow the file to have no settings."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            # [wiki:WikiStart]
            # änon = WIKI_VIEW
            # * =
            """
        ),
    )
    authz_policy = AuthzPolicy()
    authz_policy.parse_authz()
    assert authz_policy.authz.sections() == []


def test_parse_authz_malformed_raises(authz_file):
    """ConfigurationError should be raised if the file is malformed."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            wiki:WikiStart]
            änon = WIKI_VIEW
            * =
            """
        ),
    )
    authz_policy = AuthzPolicy()
    authz_mtime = authz_policy.authz_mtime
    with pytest.raises(ConfigurationError):
        authz_policy.parse_authz()
    assert authz_policy.authz_mtime == authz_mtime


def test_parse_authz_duplicated_sections_raises(authz_file):
    """DuplicateSectionError should be raised if the file has duplicate
    sections."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [wiki:WikiStart]
            änon = WIKI_VIEW

            [wiki:WikiStart]
            änon = WIKI_VIEW
            """
        ),
    )
    authz_policy = AuthzPolicy()
    with pytest.raises(configparser.DuplicateSectionError):
        authz_policy.parse_authz()


def test_parse_authz_duplicated_options_raises(authz_file):
    """DuplicateOptionError should be raised if a section has duplicate
    options."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [wiki:WikiStart]
            änon = WIKI_VIEW
            änon = WIKI_ADMIN
            """
        ),
    )
    authz_policy = AuthzPolicy()
    with pytest.raises(configparser.DuplicateOptionError):
        authz_policy.parse_authz()


# -- Not in Trac's tests


def test_relative_authz_file(authz_file, settings, tmp_path):
    """A relative path is relative to the ``conf`` directory of the
    environment (``TRACJO_ENV_DIR``)."""
    settings.TRACJO_ENV_DIR = tmp_path / "env"
    conf_dir = tmp_path / "env" / "conf"
    conf_dir.mkdir(parents=True)
    create_file(str(conf_dir / "authzpolicy.conf"), AUTHZ)
    config.set("authz_policy", "authz_file", "authzpolicy.conf")
    authz_policy = AuthzPolicy()
    assert authz_policy.authz_file == os.path.normcase(
        os.path.realpath(conf_dir / "authzpolicy.conf")
    )
    assert check_permission("WIKI_VIEW", "John", Resource("wiki", "WikiStart"))


def test_authz_file_reloaded_when_changed(authz_file):
    """The file is parsed again when its modification time changes, and
    only then."""
    resource = Resource("wiki", "WikiStart")
    assert check_permission("WIKI_VIEW", "John", resource) is True
    mtime = os.path.getmtime(authz_file)
    create_file(authz_file, "[wiki:WikiStart]\nJohn = !WIKI_VIEW\n")
    os.utime(authz_file, (mtime, mtime))
    assert check_permission("WIKI_VIEW", "John", resource) is True
    os.utime(authz_file, (mtime + 1, mtime + 1))
    assert check_permission("WIKI_VIEW", "John", resource) is False


def test_groups_and_meta_permissions(authz_file):
    """Groups may contain groups, a meta permission grants the actions it
    stands for, and the runs of granted and denied actions of a line are
    checked in their order."""
    create_file(
        authz_file,
        textwrap.dedent(
            """\
            [groups]
            developers = alice, @testers
            testers = bob

            [wiki:Private]
            @developers = !TEST_DELETE, TEST_ADMIN
            * = !TEST_VIEW

            [wiki:*]
            bob = TEST_VIEW, !TEST_MODIFY
            """
        ),
    )
    private = Resource("wiki", "Private")
    assert check_permission("TEST_VIEW", "alice", private) is True
    assert check_permission("TEST_VIEW", "bob", private) is True
    assert check_permission("TEST_DELETE", "bob", private) is False
    assert check_permission("TEST_VIEW", "carol", private) is False
    assert check_permission("TEST_CREATE", "carol", private) is None
    other = Resource("wiki", "Other")
    assert check_permission("TEST_VIEW", "bob", other) is True
    assert check_permission("TEST_MODIFY", "bob", other) is False
    assert check_permission("TEST_CREATE", "bob", other) is None
    assert check_permission("TEST_VIEW", "alice", other) is None


def test_child_resource(authz_file):
    """The descriptor of a resource names its parents; the version is
    ``*`` unless given."""
    authz_policy = AuthzPolicy()
    page = Resource("wiki", "WikiStart", 117)
    attachment = page.child("attachment", "FOO.JPG")
    assert authz_policy.normalise_resource(attachment) == (
        "wiki:WikiStart@117/attachment:FOO.JPG@*"
    )
    assert authz_policy.normalise_resource(Resource("ticket", 1, 10)) == ("ticket:1@10")
    assert authz_policy.normalise_resource(None) == "*:*@*"


def test_permission_system_uses_policy(authz_file):
    """Checks made through the permission system and the request's cache
    give the policy's decisions."""
    PermissionSystem().grant_permission("John", "WIKI_VIEW")
    assert "WIKI_VIEW" in get_perm("John")
    assert "WIKI_VIEW" in get_perm("John", "wiki", "WikiStart")
    # Denied by "* =" in [wiki:résumé], whatever the database says.
    assert "WIKI_VIEW" not in get_perm("John", "wiki", "résumé")
