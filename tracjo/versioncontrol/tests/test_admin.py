"""Tests of the repository administration panel (ported from
``trac/versioncontrol/tests/admin.py``)."""

import pytest
from django.http import HttpResponseRedirect

from tracjo.core.components import Component, registry
from tracjo.core.exceptions import TracError
from tracjo.perm.api import PermissionSystem
from tracjo.versioncontrol.admin import RepositoryAdminPanel, VersionControlAdmin
from tracjo.versioncontrol.api import (
    DbRepositoryProvider,
    InvalidRepository,
    IRepositoryConnector,
    RepositoryManager,
)
from tracjo.versioncontrol.models import RepositoryAttribute
from tracjo.web.testing import MockPerm, MockRequest

from .helpers import set_config

pytestmark = pytest.mark.django_db


def mock_request(**kwargs):
    """A request granted every permission, as Trac's ``MockRequest`` is
    when no user is given."""
    req = MockRequest(**kwargs)
    req.perm = MockPerm()
    return req


@pytest.fixture
def repository_connector():
    class RepositoryConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "RepositoryConnector", 1

        def get_repository(self, repos_type, repos_dir, params):
            raise InvalidRepository("Cannot open " + repos_dir)

    return RepositoryConnector


def render_panel(req, path_info=""):
    return RepositoryAdminPanel().render_admin_panel(
        req, "versioncontrol", "repository", path_info
    )


# -- RepositoryAdminPanelTestCase


def test_panel_not_exists_when_no_repository_connectors(repository_connector):
    """Repositories admin panel is not present when there are
    no repository connectors enabled.
    """
    req = mock_request()
    rap = RepositoryAdminPanel()
    panels = list(rap.get_admin_panels(req))

    assert len(panels) == 0


def test_panel_exists_when_repository_connectors(repository_connector):
    """Repositories admin panel is present when there are
    repository connectors enabled.
    """
    registry.enable_component(repository_connector)
    req = mock_request()
    rap = RepositoryAdminPanel()
    panels = list(rap.get_admin_panels(req))

    assert len(panels) == 1


# -- VersionControlAdminTestCase


def test_render_admin_with_alias_to_default_repos():
    # Add aliases to non-existent default repository
    RepositoryAttribute.objects.bulk_create(
        RepositoryAttribute(id=id, name=name, value=value)
        for id, name, value in [
            (1, "name", ""),
            (1, "dir", None),
            (1, "alias", ""),
            (2, "name", "blah"),
            (2, "dir", None),
            (2, "alias", ""),
        ]
    )

    panel = RepositoryAdminPanel()
    req = mock_request()
    _template, data = panel.render_admin_panel(req, "versioncontrol", "repository", "")
    repositories = data["repositories"]
    assert repositories != {}
    assert repositories[""]["name"] == ""
    assert repositories[""]["alias"] == ""
    assert repositories["blah"]["name"] == "blah"
    assert repositories["blah"]["alias"] == ""


# -- Tracjo: the panel, the permission


def test_versioncontrol_admin_permission():
    assert VersionControlAdmin().get_permission_actions() == [
        (
            "VERSIONCONTROL_ADMIN",
            ["BROWSER_VIEW", "CHANGESET_VIEW", "FILE_VIEW", "LOG_VIEW"],
        )
    ]
    assert "VERSIONCONTROL_ADMIN" in PermissionSystem().get_actions()


def test_panel_requires_versioncontrol_admin(repository_connector):
    registry.enable_component(repository_connector)
    PermissionSystem().grant_permission("joe", "VERSIONCONTROL_ADMIN")
    assert list(RepositoryAdminPanel().get_admin_panels(MockRequest())) == []
    assert list(RepositoryAdminPanel().get_admin_panels(MockRequest(authname="joe")))


def test_list_view(repository_connector):
    registry.enable_component(repository_connector)
    DbRepositoryProvider().add_repository("repos", "/the/repos", "RepositoryConnector")
    set_config("repositories", "conf.dir", "/conf/repos")
    template, data = render_panel(mock_request())

    assert template == "admin_repositories.html"
    assert data["view"] == "list"
    assert data["types"] == ["", "RepositoryConnector"]
    assert data["default_type"] == "svn"
    assert data["can_add_alias"] is True
    repos = data["repositories"]["repos"]
    assert repos["editable"] is True
    assert repos["prettydir"] == "/the/\u200brepos"
    assert str(repos["error"]) == "Cannot open /the/repos"
    assert data["repositories"]["conf"]["editable"] is False


def test_detail_view_unknown_repository():
    with pytest.raises(TracError, match="Repository 'unknown' not found"):
        render_panel(mock_request(), "unknown")


def test_add_repository_checks_allowed_prefixes(repository_connector, settings):
    registry.enable_component(repository_connector)
    settings.TRACJO_ENV_DIR = "/env"
    set_config("versioncontrol", "allowed_repository_dir_prefixes", "repos, /srv/git")
    args = {"add_repos": "1", "name": "r", "type": "", "dir": "/elsewhere/r"}
    req = mock_request(method="POST", args=args)

    response = render_panel(req)

    assert isinstance(response, HttpResponseRedirect)
    assert [str(w) for w in req.chrome["warnings"]] == [
        "The repository directory must be located below one of the "
        "following directories: /env/repos, /srv/git"
    ]
    assert "r" not in RepositoryManager().get_all_repositories()

    req = mock_request(method="POST", args={**args, "dir": "/srv/git/r"})
    render_panel(req)
    assert RepositoryManager().get_all_repositories()["r"]["dir"] == "/srv/git/r"


def test_environment_created_indexes_repositories(capsys):
    """The repositories are indexed when the environment is created."""
    from tracjo.core.signals import environment_created

    synced = []

    class Connector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "synced", 1
            yield "failing", 1

        def get_repository(self, repos_type, repos_dir, params):
            from .helpers import Mock

            def sync(feedback=None, clean=False):
                if repos_type == "failing":
                    raise TracError("cannot sync")
                synced.append(params["name"])
                feedback("1")

            return Mock(
                Repository, repos_dir, params, None, sync=sync, close=lambda: None
            )

    from tracjo.versioncontrol.api import Repository

    registry.enable_component(Connector)
    set_config("repositories", "good.dir", "/good")
    set_config("repositories", "good.type", "synced")
    set_config("repositories", "bad.dir", "/bad")
    set_config("repositories", "bad.type", "failing")

    environment_created.send(sender=None, default_data=True)

    assert synced == ["good"]
    out, err = capsys.readouterr()
    assert out == (
        " Indexing 'bad' repository\n Indexing 'good' repository\n [1]\r\033[K"
    )
    assert " Warning: couldn't index 'bad' repository." in err
    assert "need to check your `bad.type` and `bad.dir` option values" in err
