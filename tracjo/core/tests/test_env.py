"""Tests of what Trac's environment provides (ported from
``trac/tests/env.py``).

A Tracjo site is one Django project (docs/PORTING.md, "Decisions"): there
is no ``Environment`` object to open, and its attributes are elsewhere.
What applies is tested here (default data, known users, system
information, ``initenv``) or in the modules that port the rest: logging in
``test_log.py``, the commands ``deploy``, ``hotcopy``, ``upgrade`` and
``convert_db`` in ``test_env_commands.py``, the default wiki pages in
``tracjo/wiki/tests/test_admin.py``, the known users in
``tracjo/accounts/tests/test_models.py``.

Not ported, because Tracjo has no environment object:

- opening an environment (``EnvironmentTestCase``): the settings give the
  environment directory, and nothing reads its ``VERSION`` file back, so
  there is no unknown or missing version to report; the configuration is
  in the database, not in a ``conf/trac.ini`` that could be missing;
- creating one (``EnvironmentWithoutDataTestCase``): ``initenv`` creates
  the environment directory with its parent directories, before Django
  loads the settings (it holds the secret key), and runs again on an
  existing environment to apply the missing migrations
  (docs/DEPLOYMENT.md, "Creating an environment");
- the attributes of ``Environment``: the component itself, ``db_exc``
  (Django's ``django.db`` exceptions), ``href`` and ``abs_href`` (a
  request's ``request.href`` and ``request.abs_href``, tested in
  ``tracjo/web/tests/test_middleware.py``; outside of a request, URLs are
  built from ``[trac] base_url``);
- the database versions and ``IEnvironmentSetupParticipant`` upgrades
  (``EnvironmentUpgradeTestCase``): migrations replace them;
- the files written from the configuration (``trac.ini``,
  ``trac.ini.sample``) and the ``--config`` option of ``initenv``: options
  live in the database, and Tracjo stores no defaults (``TRACJO_CONFIG``
  and ``TRACJO_CONFIG_FILES`` give site-wide values);
- ``convert_db`` to a new environment (``convert_db <dburi> <new_env>``):
  ``TRACJO_DATABASE`` gives the database, which the command cannot change,
  so it only copies the data to the new database, whose connection string
  is then to be set (see ``tracjo/core/management/commands/convert_db.py``).
"""

import io
import re

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection

from tracjo.accounts.api import get_known_users, invalidate_known_users_cache
from tracjo.core.components import Component, registry
from tracjo.core.signals import environment_created
from tracjo.core.sysinfo import ISystemInfoProvider, get_system_info

pytestmark = pytest.mark.django_db

#: Trac's ``db_default.get_data``, without the reports (see
#: `test_environment_data`).
DEFAULT_DATA = {
    "component": (
        ("name", "owner"),
        (("component1", "somebody"), ("component2", "somebody")),
    ),
    "milestone": (
        ("name", "due", "completed"),
        (
            ("milestone1", 0, 0),
            ("milestone2", 0, 0),
            ("milestone3", 0, 0),
            ("milestone4", 0, 0),
        ),
    ),
    "version": (("name", "time"), (("1.0", 0), ("2.0", 0))),
    "enum": (
        ("type", "name", "value"),
        (
            ("resolution", "fixed", "1"),
            ("resolution", "invalid", "2"),
            ("resolution", "wontfix", "3"),
            ("resolution", "duplicate", "4"),
            ("resolution", "worksforme", "5"),
            ("priority", "blocker", "1"),
            ("priority", "critical", "2"),
            ("priority", "major", "3"),
            ("priority", "minor", "4"),
            ("priority", "trivial", "5"),
            ("ticket_type", "defect", "1"),
            ("ticket_type", "enhancement", "2"),
            ("ticket_type", "task", "3"),
        ),
    ),
    "permission": (
        ("username", "action"),
        (
            ("anonymous", "LOG_VIEW"),
            ("anonymous", "FILE_VIEW"),
            ("anonymous", "WIKI_VIEW"),
            ("authenticated", "WIKI_CREATE"),
            ("authenticated", "WIKI_MODIFY"),
            ("anonymous", "SEARCH_VIEW"),
            ("anonymous", "REPORT_VIEW"),
            ("anonymous", "REPORT_SQL_VIEW"),
            ("anonymous", "TICKET_VIEW"),
            ("authenticated", "TICKET_CREATE"),
            ("authenticated", "TICKET_MODIFY"),
            ("anonymous", "BROWSER_VIEW"),
            ("anonymous", "TIMELINE_VIEW"),
            ("anonymous", "CHANGESET_VIEW"),
            ("anonymous", "ROADMAP_VIEW"),
            ("anonymous", "MILESTONE_VIEW"),
        ),
    ),
    "report": (("author", "title", "query", "description"), ()),
}

#: The titles of the reports of Trac's ``db_default.get_reports``.
DEFAULT_REPORTS = [
    "Active Tickets",
    "Active Tickets by Version",
    "Active Tickets by Milestone",
    "Accepted, Active Tickets by Owner",
    "Accepted, Active Tickets by Owner (Full Description)",
    "All Tickets By Milestone  (Including closed)",
    "My Tickets",
    "Active Tickets, Mine first",
]


def select(table, columns):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT {} FROM {}".format(
                ",".join(connection.ops.quote_name(c) for c in columns),
                connection.ops.quote_name(table),
            )
        )
        return cursor.fetchall()


# -- EnvironmentWithoutDataTestCase and EnvironmentDataTestCase


def test_environment_data_without_data():
    environment_created.send(sender=None, default_data=False)
    for table, (columns, _default_data) in DEFAULT_DATA.items():
        assert select(table, columns) == [], table


def test_environment_data():
    environment_created.send(sender=None, default_data=True)
    for table, (columns, default_data) in DEFAULT_DATA.items():
        if table == "report":
            continue
        assert sorted(select(table, columns)) == sorted(default_data), table
    # The queries are written for the database in use (`sql.cast`...).
    reports = select("report", DEFAULT_DATA["report"][0])
    assert [(author, title) for author, title, _q, _d in reports] == [
        (None, title) for title in DEFAULT_REPORTS
    ]
    assert all(query and description for _a, _t, query, description in reports)


# -- KnownUsersTestCase (the other tests are in
#    tracjo/accounts/tests/test_models.py)


def insert_users(users):
    """Insert accounts as Trac's ``EnvironmentStub.insert_users`` inserts
    sessions: in bulk, without the signals that invalidate the cache of
    the known users. Trac's unauthenticated sessions are inactive
    accounts here, which are not known users either."""
    get_user_model().objects.bulk_create(
        get_user_model()(
            username=username,
            name=name or "",
            email=email or "",
            is_active=bool(authenticated),
        )
        for username, name, email, authenticated in users
    )


@pytest.fixture
def known_users():
    users = [
        ("123", None, "a@example.com", 0),
        ("jane", "Jane", None, 1),
        ("joe", None, "joe@example.com", 1),
        ("tom", "Tom", "tom@example.com", 1),
    ]
    insert_users(users)
    invalidate_known_users_cache()
    return [user[:3] for user in users if user[3] == 1]


def test_get_known_users_is_cached(known_users):
    list(get_known_users())
    get_known_users(as_dict=True)
    insert_users([("user4", None, None, 1)])

    users_list = list(get_known_users())
    users_dict = get_known_users(as_dict=True)

    assert users_list == known_users
    assert all(user[0] in users_dict for user in known_users)
    assert len(users_dict) == 3


def test_invalidate_known_users_cache(known_users):
    list(get_known_users())
    get_known_users(as_dict=True)
    user = ("user4", "User Four", "user4@example.net")
    insert_users([(*user, 1)])
    known_users.append(user)

    invalidate_known_users_cache()
    users_list = list(get_known_users())
    users_dict = get_known_users(as_dict=True)

    assert users_list == known_users
    assert all(user[0] in users_dict for user in known_users)
    assert len(users_dict) == 4


# -- SystemInfoTestCase


def test_database_backend_version():
    """Database backend is returned in system_info."""
    connection.close()
    info_before = get_system_info()
    with connection.cursor() as cursor:
        cursor.execute("SELECT 42")  # just connects database
    info_after = get_system_info()

    def get_info(system_info, name):
        for info in system_info:
            if info[0] == name:
                return info[1]
        pytest.fail(f"Missing {name!r}")

    version_re = r"^\d+(\.\d+)+$"
    assert info_before == info_after
    if connection.vendor == "mysql":
        assert re.match(version_re, get_info(info_before, "MySQL"))
    elif connection.vendor == "postgresql":
        assert re.match(version_re, get_info(info_before, "PostgreSQL"))
    else:
        assert re.match(version_re, get_info(info_before, "SQLite"))


# -- SystemInfoProviderTestCase


@pytest.fixture
def system_info_providers():
    class SystemInfoProvider1(Component, ISystemInfoProvider):
        def get_system_info(self):
            yield "pkg1", 1.0
            yield "pkg2", 2.0

    class SystemInfoProvider2(Component, ISystemInfoProvider):
        def get_system_info(self):
            yield "pkg1", 1.0

    registry.enable_component(SystemInfoProvider1)
    registry.enable_component(SystemInfoProvider2)


def test_system_info_property(system_info_providers):
    """`get_system_info` returns a list of all tuples generated by
    `ISystemInfoProvider` implementations.
    """
    system_info = get_system_info()
    assert ("pkg1", 1.0) in system_info
    assert ("pkg2", 2.0) in system_info


def test_duplicate_entries_are_removed(system_info_providers):
    """Duplicate entries are removed."""
    system_info = get_system_info()
    assert ("pkg1", 1.0) in system_info
    assert len(system_info) == len(set(system_info))


# -- TracAdminInitenvTestCase


@pytest.fixture
def env_dir(tmp_path, settings):
    settings.TRACJO_ENV_DIR = tmp_path / "trac"
    return settings.TRACJO_ENV_DIR


def run(*args):
    """The output of a command, without trailing spaces (as Trac's
    ``TracAdminTestCaseBase.execute`` gives it)."""
    out = io.StringIO()
    call_command(*args, stdout=out)
    return "\n".join(line.rstrip() for line in out.getvalue().split("\n"))


PERMISSION_LIST = """
User           Action
------------------------------
anonymous      BROWSER_VIEW
anonymous      CHANGESET_VIEW
anonymous      FILE_VIEW
anonymous      LOG_VIEW
anonymous      MILESTONE_VIEW
anonymous      REPORT_SQL_VIEW
anonymous      REPORT_VIEW
anonymous      ROADMAP_VIEW
anonymous      SEARCH_VIEW
anonymous      TICKET_VIEW
anonymous      TIMELINE_VIEW
anonymous      WIKI_VIEW
authenticated  TICKET_CREATE
authenticated  TICKET_MODIFY
authenticated  WIKI_CREATE
authenticated  WIKI_MODIFY

"""

AVAILABLE_ACTIONS = """
Available actions:
 BROWSER_VIEW, CHANGESET_VIEW, CONFIG_VIEW, EMAIL_VIEW, FILE_VIEW,
 LOG_VIEW, MCP_ACCESS, MILESTONE_ADMIN, MILESTONE_CREATE, MILESTONE_DELETE,
 MILESTONE_MODIFY, MILESTONE_VIEW, PERMISSION_ADMIN, PERMISSION_GRANT,
 PERMISSION_REVOKE, REPORT_ADMIN, REPORT_CREATE, REPORT_DELETE,
 REPORT_MODIFY, REPORT_SQL_VIEW, REPORT_VIEW, ROADMAP_ADMIN, ROADMAP_VIEW,
 SEARCH_VIEW, TICKET_ADMIN, TICKET_APPEND, TICKET_BATCH_MODIFY,
 TICKET_CHGPROP, TICKET_CREATE, TICKET_EDIT_CC, TICKET_EDIT_COMMENT,
 TICKET_EDIT_DESCRIPTION, TICKET_MODIFY, TICKET_VIEW, TIMELINE_VIEW,
 TRAC_ADMIN, VERSIONCONTROL_ADMIN, WIKI_ADMIN, WIKI_CREATE, WIKI_DELETE,
 WIKI_MODIFY, WIKI_RENAME, WIKI_VIEW

"""


def test_default_values(env_dir):
    output = run("initenv", "project1")
    assert f"Environment created in {env_dir}." in output

    assert run("component", "list") == (
        "\n"
        "Name        Owner\n"
        "--------------------\n"
        "component1  somebody\n"
        "component2  somebody\n"
        "\n"
    )
    assert run("milestone", "list") == (
        "\n"
        "Name        Due  Completed\n"
        "--------------------------\n"
        "milestone1\n"
        "milestone2\n"
        "milestone3\n"
        "milestone4\n"
        "\n"
    )
    assert run("version", "list") == "\nName  Time\n----------\n2.0\n1.0\n\n"
    assert run("resolution", "list") == (
        "\n"
        "Possible Values\n"
        "---------------\n"
        "fixed\n"
        "invalid\n"
        "wontfix\n"
        "duplicate\n"
        "worksforme\n"
        "\n"
    )
    assert run("priority", "list") == (
        "\n"
        "Possible Values\n"
        "---------------\n"
        "blocker\n"
        "critical\n"
        "major\n"
        "minor\n"
        "trivial\n"
        "\n"
    )
    assert run("ticket_type", "list") == (
        "\nPossible Values\n---------------\ndefect\nenhancement\ntask\n\n"
    )
    assert run("permission", "list") == PERMISSION_LIST + AVAILABLE_ACTIONS


def test_no_default_data_argument(env_dir):
    output = run("initenv", "project1", "--no-default-data")
    assert f"Environment created in {env_dir}." in output

    assert run("component", "list") == "\nName  Owner\n-----------\n\n"
    assert (
        run("milestone", "list") == "\nName  Due  Completed\n--------------------\n\n"
    )
    assert run("version", "list") == "\nName  Time\n----------\n\n"
    for enum in ("resolution", "priority", "ticket_type"):
        assert run(enum, "list") == "\nPossible Values\n---------------\n\n", enum
    assert run("permission", "list") == (
        "\nUser  Action\n------------\n\n" + AVAILABLE_ACTIONS
    )
