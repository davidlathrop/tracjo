"""The functional scenarios of Trac that enable `AuthzPolicy` (with
``enable_authz_permpolicy``), played with Django's test client through the
browser of `tracjo.web.testing` (real CSRF checks, forms filled in as a
browser does), with the real policy reading a real authz file:

- ``RegressionTestTicket8976`` (``trac/wiki/tests/functional.py``);
- ``RegressionTestTicket11176`` (``trac/ticket/tests/functional/main.py``);
- the ``*Authorization`` scenarios of the administration panels
  (``AuthorizationTestCaseSetup.test_authorization`` in
  ``trac/admin/tests/functional.py``, used there and in
  ``trac/ticket/tests/functional/admin.py`` and
  ``trac/versioncontrol/tests/functional.py``).

The same scenarios are also played, with `AuthzPolicy` too, in the
functional tests of the wiki, the reports and the administration panels;
here they are together, in one environment: that of the ticket scenarios.

The environment is that of Trac's functional tests (see
`setup_functional_environment`); each scenario starts from a new one, and
writes its authz file in its temporary directory.

Deviations from Trac's scenarios:

- In ``RegressionTestTicket8976``, the last edit is refused (403), as it
  is in the wiki tests: the form posts version 3, which the user may not
  view. Trac's scenario only checks the URL the browser ends on.
- ``TestAdminRepositoryAuthorization`` enables the Git connector, where
  Trac's environment has Subversion: the panel needs a connector.
"""

import os
import re

import pytest

from tracjo.contrib.perm.testing import (
    disable_authz_permpolicy,
    enable_authz_permpolicy,
)
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.default_workflow import load_workflow_config_snippet
from tracjo.tickets.tests.web_ui_helpers import (
    FunctionalTester,
    setup_functional_environment,
)
from tracjo.utils import create_file
from tracjo.web.testing import Browser
from tracjo.wiki.models import WikiPage
from tracjo.wiki.tests.test_functional import (
    create_wiki_page,
    edit_wiki_page,
    go_to_wiki,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def environment(settings, tmp_path):
    """A new environment, as Trac's functional tests create it."""
    load_workflow_config_snippet(config, "basic-workflow.ini")
    setup_functional_environment(settings, tmp_path)


@pytest.fixture
def tester():
    """The tester, with its browser logged in as ``admin``."""
    tester = FunctionalTester(Browser())
    tester.login("admin")
    return tester


@pytest.fixture
def tc(tester):
    return tester.tc


@pytest.fixture
def authz_dir(tmp_path):
    path = tmp_path / "conf"
    path.mkdir()
    return path


# -- trac/wiki/tests/functional.py


def test_regression_ticket8976(tester, tc, authz_dir):
    """Test for regression of https://trac.edgewall.org/ticket/8976
    Test fine grained permissions policy on wiki for specific page
    versions."""
    name = create_wiki_page(tc)
    edit_wiki_page(tc, name)
    edit_wiki_page(tc, name)
    tester.logout()
    tester.login("user")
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
            directory=authz_dir,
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
        assert tc.status_code == 403
        assert WikiPage.fetch(name).version == 3
    finally:
        tester.logout()
        tester.login("admin")
        disable_authz_permpolicy()


# -- trac/ticket/tests/functional/main.py


def test_regression_ticket11176(tester, tc, authz_dir):
    """Test for regression of https://trac.edgewall.org/ticket/11176
    Fine-grained permission checks should be enforced on the Report list
    page, the report pages and query pages."""
    from tracjo.tickets.report import insert_default_reports

    insert_default_reports()
    enable_authz_permpolicy(
        """
        [ticket:*]
        anonymous = TICKET_VIEW
        [report:-1]
        anonymous = REPORT_VIEW
        [report:1]
        anonymous = REPORT_VIEW
        [report:2]
        anonymous = REPORT_VIEW
        [report:*]
        anonymous =
        """,
        directory=authz_dir,
    )
    tester.go_to_front()
    tester.logout()
    # go_to_view_tickets()
    tester.go_to_front()
    tc.follow(r"\bView Tickets\b")
    tc.assert_url("/report", regexp=False)
    try:
        # Check that permissions are enforced on the report list page
        tc.find(r'<a title="View report" href="/report/1">[ \n]*<em>\{1\}</em>')
        tc.find(r'<a title="View report" href="/report/2">[ \n]*<em>\{2\}</em>')
        for report_num in range(3, 9):
            tc.notfind(
                r'<a title="View report" '
                rf'href="/report/{report_num}">[ \n]*'
                rf"<em>\{{{report_num}\}}</em>"
            )
        # Check that permissions are enforced on the report pages
        tc.go("/report/1")
        tc.find(
            r"<h1>\{1\} Active Tickets[ \n]*"
            r'(<span class="numrows">\(\d+ matches\)</span>)?'
            r"[ \n]*</h1>"
        )
        tc.go("/report/2")
        tc.find(
            r"<h1>\{2\} Active Tickets by Version[ \n]*"
            r'(<span class="numrows">\(\d+ matches\)</span>)?'
            r"[ \n]*</h1>"
        )
        for report_num in range(3, 9):
            tc.go(f"/report/{report_num}")
            tc.find(r"<h1>Error: Forbidden</h1>")
        # Check that permissions are enforced on the query pages
        tc.go("/query?report=1")
        tc.find(r'<h1>Active Tickets <span class="numrows">\(\d+ matches\)</span></h1>')
        tc.go("/query?report=2")
        tc.find(
            r"<h1>Active Tickets by Version "
            r'<span class="numrows">\(\d+ matches\)</span></h1>'
        )
        for report_num in range(3, 9):
            tc.go(f"/query?report={report_num}")
            tc.find(r"<h1>Error: Forbidden</h1>")
    finally:
        tester.login("admin")
        disable_authz_permpolicy()


# -- AuthorizationTestCaseSetup.test_authorization


def check_authorization(tester, authz_dir, href, perms, h2_text):
    """Check permissions required to access an administration panel.

    :param href: the relative href of the administration panel
    :param perms: list or tuple of permissions required to access
                  the administration panel
    :param h2_text: the body of the h2 heading on the administration
                    panel"""
    tc = tester.tc
    tester.go_to_front()
    tester.logout()
    tester.login("user")
    if isinstance(perms, str):
        perms = (perms,)
    ps = PermissionSystem()

    h2 = (
        r"<h2>[ \t\n]*%s[ \t\n]*"
        r'( <span class="trac-count">\(\d+\)</span>)?[ \t\n]*</h2>'
    )
    try:
        for perm in perms:
            try:
                tc.go(href)
                tc.find("No administration panels available")
                ps.grant_permission("user", perm)
                tc.go(href)
                tc.find(h2 % h2_text)
            finally:
                ps.revoke_permission("user", perm)
            try:
                tc.go(href)
                tc.find("No administration panels available")
                enable_authz_permpolicy(
                    {href.strip("/").replace("/", ":", 1): {"user": perm}},
                    directory=authz_dir,
                )
                tc.go(href)
                tc.find(h2 % h2_text)
            finally:
                disable_authz_permpolicy()
    finally:
        tester.go_to_front()
        tester.logout()
        tester.login("admin")


AUTHORIZATION_SCENARIOS = [
    # trac/admin/tests/functional.py
    ("TestBasicSettingsAuthorization", "/admin/general/basics", "TRAC_ADMIN",
     "Basic Settings"),
    ("TestLoggingAuthorization", "/admin/general/logging", "TRAC_ADMIN",
     "Logging"),
    ("TestPermissionsAuthorization", "/admin/general/perm",
     ("PERMISSION_GRANT", "PERMISSION_REVOKE"), "Manage Permissions and Groups"),
    ("TestPluginsAuthorization", "/admin/general/plugin", "TRAC_ADMIN",
     "Manage Plugins"),
    # trac/versioncontrol/tests/functional.py
    ("TestAdminRepositoryAuthorization", "/admin/versioncontrol/repository",
     "VERSIONCONTROL_ADMIN", "Manage Repositories"),
    # trac/ticket/tests/functional/admin.py
    ("TestAdminComponentAuthorization", "/admin/ticket/components",
     "TICKET_ADMIN", "Manage Components"),
    ("TestAdminMilestoneAuthorization", "/admin/ticket/milestones",
     "TICKET_ADMIN", "Manage Milestones"),
    ("TestAdminPriorityAuthorization", "/admin/ticket/priority", "TICKET_ADMIN",
     "Manage Priorities"),
    ("TestAdminResolutionAuthorization", "/admin/ticket/resolution",
     "TICKET_ADMIN", "Manage Resolutions"),
    ("TestAdminSeverityAuthorization", "/admin/ticket/severity", "TICKET_ADMIN",
     "Manage Severities"),
    ("TestAdminTypeAuthorization", "/admin/ticket/type", "TICKET_ADMIN",
     "Manage Ticket Types"),
    ("TestAdminVersionAuthorization", "/admin/ticket/versions", "TICKET_ADMIN",
     "Manage Versions"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("href", "perms", "h2_text"),
    [pytest.param(*args, id=name) for name, *args in AUTHORIZATION_SCENARIOS],
)
def test_authorization(tester, authz_dir, href, perms, h2_text):
    """Check permissions required to access an administration panel."""
    if href.startswith("/admin/versioncontrol/"):
        # The panel needs a repository connector: Trac's environment has
        # Subversion, here it is Git.
        registry.enable_component(
            "tracjo.contrib.versioncontrol.git.git_fs.GitConnector"
        )
    check_authorization(tester, authz_dir, href, perms, h2_text)


# -- Not in Trac's scenarios


def test_authz_file_changed(tester, tc, authz_dir):
    """A change of the authz file is seen by the next request, without a
    change of the configuration."""
    page = "PrivatePage"
    create_wiki_page(tc, page)
    tester.logout()
    authz_file = enable_authz_permpolicy(
        f"[wiki:{page}]\n* = !WIKI_VIEW\n", directory=authz_dir
    )
    go_to_wiki(tc, page)
    assert tc.status_code == 403
    mtime = os.path.getmtime(authz_file)
    create_file(authz_file, f"[wiki:{page}]\nanonymous = WIKI_VIEW\n")
    os.utime(authz_file, (mtime + 1, mtime + 1))
    go_to_wiki(tc, page)
    assert tc.status_code == 200
    tc.find(re.escape(page))


def test_relative_authz_file(tester, tc, settings, tmp_path):
    """``[authz_policy] authz_file`` is relative to the ``conf`` directory
    of the environment."""
    settings.TRACJO_ENV_DIR = tmp_path / "env"
    create_wiki_page(tc, "PrivatePage")
    enable_authz_permpolicy(
        "[wiki:PrivatePage]\n* = !WIKI_VIEW\n", filename="authzpolicy.conf"
    )
    assert (tmp_path / "env" / "conf" / "authzpolicy.conf").is_file()
    config.set("authz_policy", "authz_file", "authzpolicy.conf")
    config.save()
    go_to_wiki(tc, "PrivatePage")
    assert tc.status_code == 403
