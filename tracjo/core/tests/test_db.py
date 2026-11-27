"""What remains of Trac's database layer (ported from ``trac/db/tests``).

Django's database layer replaces ``trac.db`` (docs/PORTING.md, "How Trac
maps onto Tracjo"): the connection wrappers, the schema and its SQL for
each backend (migrations create the tables), the database versions
(migrations), the connection pool. What Trac's tests check of it that
still applies is here:

- the database connection strings of ``[trac] database``, which
  ``TRACJO_DATABASE`` takes (`tracjo.conf.database.parse_database_url`,
  also tested in ``tracjo/conf/tests/test_conf.py``);
- prefix matching (``db.prefix_match()``), which is Django's
  ``startswith`` lookup, made case-sensitive on SQLite as Trac's is
  (`tracjo.core.lookups`);
- the system information about the database (``_version_tuple``).

The SQL that the query and report modules write as Trac's backends do
(quoting, ``%`` escaping) is tested in ``tracjo/tickets/tests/
test_sql.py``; backups and database conversion in ``test_env_commands.py``.

Not ported: the checks of Trac's SQLite connector on the database file
(``DatabaseFileTestCase``: missing file, no write permission). Django's
SQLite backend opens the file itself, creating it when it is missing;
``tracjo-admin console`` then reports that the environment is not
initialized.
"""

import os

import pytest
from django.core.exceptions import ImproperlyConfigured

from tracjo.conf.database import parse_database_url
from tracjo.core.lookups import glob_escape
from tracjo.core.models import System
from tracjo.core.sysinfo import _version_tuple

# -- ParseConnectionStringTestCase


def test_sqlite_windows_path(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "name", "nt")
    db = parse_database_url("sqlite:C|/project/db/trac.db", tmp_path)
    assert db["NAME"] == "C:/project/db/trac.db"


def test_empty_string(tmp_path):
    with pytest.raises(ImproperlyConfigured):
        parse_database_url("", tmp_path)


def test_invalid_port(tmp_path):
    with pytest.raises(ImproperlyConfigured):
        parse_database_url("postgres://localhost:42:42", tmp_path)


def test_no_path(tmp_path):
    with pytest.raises(ImproperlyConfigured):
        parse_database_url("sqlite:", tmp_path)


def test_invalid_query_string(tmp_path):
    with pytest.raises(ImproperlyConfigured):
        parse_database_url("postgres://localhost/schema?name", tmp_path)


# -- StringsTestCase: prefix matching


@pytest.mark.django_db
def test_prefix_match_case_sensitive():
    for name in ("blahblah", "BlahBlah", "BLAHBLAH", "BlähBlah", "BlahBläh"):
        System.objects.create(name=name, value="1")

    names = sorted(
        System.objects.filter(name__startswith="Blah").values_list("name", flat=True)
    )
    assert names[0] == "BlahBlah"
    assert names[1] == "BlahBläh"
    assert len(names) == 2


@pytest.mark.django_db
def test_prefix_match_metachars():
    def do_query(prefix):
        return list(
            System.objects.filter(name__startswith=prefix)
            .order_by("name")
            .values_list("name", flat=True)
        )

    values = [
        "foo*bar",
        "foo*bar!",
        "foo?bar",
        "foo?bar!",
        "foo[bar",
        "foo[bar!",
        "foo]bar",
        "foo]bar!",
        "foo%bar",
        "foo%bar!",
        "foo_bar",
        "foo_bar!",
        "foo/bar",
        "foo/bar!",
        "fo*ob?ar[fo]ob%ar_fo/obar",
    ]
    System.objects.bulk_create(System(name=value, value="1") for value in values)

    assert do_query("foo*") == ["foo*bar", "foo*bar!"]
    assert do_query("foo?") == ["foo?bar", "foo?bar!"]
    assert do_query("foo[") == ["foo[bar", "foo[bar!"]
    assert do_query("foo]") == ["foo]bar", "foo]bar!"]
    assert do_query("foo%") == ["foo%bar", "foo%bar!"]
    assert do_query("foo_") == ["foo_bar", "foo_bar!"]
    assert do_query("foo/") == ["foo/bar", "foo/bar!"]
    assert do_query("fo*") == ["fo*ob?ar[fo]ob%ar_fo/obar"]
    assert do_query("fo*ob?ar[fo]ob%ar_fo/obar") == ["fo*ob?ar[fo]ob%ar_fo/obar"]


@pytest.mark.django_db
def test_prefix_match_other_lookups():
    """``istartswith`` stays case-insensitive, and ``startswith`` compares
    with another column case-sensitively (not in Trac's tests)."""
    from django.db.models import F

    for name, value in (("BlahBlah", "Blah"), ("blahblah", "Blah"), ("Bl", "Blah")):
        System.objects.create(name=name, value=value)
    assert sorted(
        System.objects.filter(name__istartswith="blah").values_list("name", flat=True)
    ) == ["BlahBlah", "blahblah"]
    assert list(
        System.objects.filter(name__startswith=F("value")).values_list(
            "name", flat=True
        )
    ) == ["BlahBlah"]
    assert System.objects.filter(name__startswith="").count() == 3
    assert glob_escape("a*b?c[d]e") == "a[*]b[?]c[[]d]e"


# -- PostgresTableCreationSQLTest: the version of the server


def test_version_tuple():
    assert _version_tuple(90000) == (9, 0, 0)
    assert _version_tuple(90123) == (9, 1, 23)
    assert _version_tuple(99897) == (9, 98, 97)
    assert _version_tuple(100000) == (10, 0)
    assert _version_tuple(100004) == (10, 4)
    assert _version_tuple(109999) == (10, 9999)
    assert _version_tuple(110000) == (11, 0)
