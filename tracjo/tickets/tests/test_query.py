"""The custom query (``trac/ticket/tests/query.py``).

Trac's tests call ``QueryModule.process_request`` and look at the template
data it returns; here it returns a response, whose ``context_data`` is that
data. The SQL that `Query.get_sql` writes is compared with Trac's, written
with the dialect helpers of `tracjo.tickets.sql` where Trac's tests use
those of its database connection.
"""
# ruff: noqa: E501, UP031, RUF059 - the expected SQL and the test data are kept
# as they are in Trac

import difflib
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.db import connection

from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.mimeview.api import Mimeview
from tracjo.tickets import sql as db
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import (
    Milestone,
    Severity,
    Ticket,
    Version,
    invalidate_caches,
)
from tracjo.tickets.query import Query, QueryModule, TicketQueryMacro
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import utc
from tracjo.web.api import arg_list_to_args, parse_arg_list
from tracjo.web.chrome import web_context
from tracjo.wiki.formatter import LinkFormatter
from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases

from .helpers import db_query
from .web_ui_helpers import make_request, render

pytestmark = pytest.mark.django_db

N_TICKETS = 10


def prettify_sql(sql):
    """Returns a prettified version of the SQL as a list of lines to help
    in creating a useful diff between two SQL statements."""
    pretty = []
    for line in sql.split("\n"):
        if line.startswith("SELECT "):
            pretty.extend(x + "\n" for x in ",\n".join(line.split(",")).split("\n"))
        else:
            pretty.append(line + "\n")
    return pretty


def assert_equal_sql(sql, correct_sql):
    sql_diff = "".join(
        difflib.unified_diff(prettify_sql(correct_sql), prettify_sql(sql))
    )
    assert sql == correct_sql, f"{sql!r} != {correct_sql!r}\n{sql_diff}"


def config_set(section, name, value):
    """Change the configuration (``env.config.set``) and have the ticket
    fields follow it, as Trac's do."""
    config.set(section, name, value)
    tktsys = TicketSystem()
    tktsys.reset_ticket_fields()
    del tktsys.custom_fields


def _insert_tickets(owner, type, status, priority, milestone, version, keywords):
    when = datetime(2008, 7, 1, 12, 34, 56, 987654, utc)
    ids = []
    for idx in range(N_TICKETS):
        t = insert_ticket(
            summary=f"Summary {idx}",
            owner=owner[idx % len(owner)],
            type=type[idx % len(type)],
            status=status[idx % len(status)],
            priority=priority[idx % len(priority)],
            milestone=milestone[idx % len(milestone)],
            version=version[idx % len(version)],
            keywords=keywords[idx % len(keywords)],
            when=when + timedelta(days=idx * 10),
        )
        ids.append(t.id)
        t.save_changes(comment="...", when=when + timedelta(days=idx * 10 + 1))
    return ids


@pytest.fixture
def env(default_data):
    """Trac's ``QueryTestCase.setUp``: ten tickets, milestones and
    versions with a date, and three severities."""
    tktids = _insert_tickets(
        owner=[None, "", "someone", "someone_else", "none"],
        type=[None, "", "enhancement", "defect", "task"],
        status=[None, "", "new", "assigned", "reopened", "closed"],
        priority=[None, "", "blocker", "critical", "major", "minor", "trivial"],
        milestone=[None, "", "milestone1", "milestone2"],
        version=[None, "", "0.0", "version1", "1.0", "2.0"],
        keywords=[
            None,
            "",
            "foo",
            "bar",
            "baz",
            "foo bar",
            "bar baz",
            "foo baz",
            "foo bar baz",
        ],
    )
    dt = datetime(2008, 7, 1, 12, tzinfo=utc)
    for name in ("milestone1", "milestone2"):
        milestone = Milestone.fetch(name)
        milestone.due = dt
        milestone.update()
    for name in ("1.0", "2.0"):
        version = Version.fetch(name)
        version.time = dt
        version.update()
    for name in ("urgent", "high", "medium"):
        severity = Severity()
        severity.name = name
        severity.insert()
    TicketSystem().reset_ticket_fields()
    return SimpleNamespace(tktids=tktids, req=make_request())


def _update_tickets(env, name, values):
    for idx, tktid in enumerate(env.tktids):
        t = Ticket.fetch(tktid)
        t[name] = values[idx % len(values)]
        t.save_changes()


def _execute_query(env, query):
    tickets = query.execute(env.req)
    assert tickets == query.execute(env.req, cached_ids=[0])
    return tickets


def _process_request(req):
    """Have the query module serve `req` (Trac's ``match_request`` then
    ``process_request``), and return the template name and the data."""
    assert req.path_info == "/query"
    response = QueryModule().process_request(req)
    return response.template_name, response.context_data


def _render_template(req, template, data):
    from django.template.response import TemplateResponse

    return render(TemplateResponse(req, template, data))


def test_all_ordered_by_id(env):
    query = Query(order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert len(tickets) == N_TICKETS
    assert tickets[0]["id"] < tickets[-1]["id"]


def test_all_ordered_by_id_desc(env):
    query = Query(order="id", desc=1)
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0 DESC,t.id DESC""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert len(tickets) == N_TICKETS
    assert tickets[0]["id"] > tickets[-1]["id"]


def test_all_ordered_by_id_verbose(env):
    query = Query(order="id", verbose=1)
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.reporter AS reporter,t.description AS description,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert len(tickets) == N_TICKETS


def test_all_ordered_by_id_from_unicode(env):
    query = Query.from_string("order=id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert len(tickets) == N_TICKETS


def test_all_ordered_by_priority(env):
    query = Query()  # priority is default order
    sql, args = query.get_sql()
    cast_priority = db.cast("priority.value", "int")
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(priority.value,'')='',%(cast_priority)s,t.id"""
        % {"cast_priority": cast_priority},
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["priority"] for t in tickets] == [
        "blocker",
        "blocker",
        "critical",
        "major",
        "minor",
        "trivial",
        "",
        "",
        "",
        "",
    ]


def test_all_ordered_by_priority_desc(env):
    query = Query(desc=1)  # priority is default order
    sql, args = query.get_sql()
    cast_priority = db.cast("priority.value", "int")
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(priority.value,'')='' DESC,%(cast_priority)s DESC,t.id"""
        % {"cast_priority": cast_priority},
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["priority"] for t in tickets] == [
        "",
        "",
        "",
        "",
        "trivial",
        "minor",
        "major",
        "critical",
        "blocker",
        "blocker",
    ]


def test_all_ordered_by_version(env):
    query = Query(order="version")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.version AS version,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
  LEFT OUTER JOIN version ON (version.name=version)
ORDER BY COALESCE(t.version,'')='',COALESCE(version.time,0)=0,version.time,t.version,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["version"] for t in tickets] == [
        "1.0",
        "2.0",
        "0.0",
        "0.0",
        "version1",
        "version1",
        "",
        "",
        "",
        "",
    ]


def test_all_ordered_by_version_desc(env):
    query = Query(order="version", desc=1)
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.version AS version,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
  LEFT OUTER JOIN version ON (version.name=version)
ORDER BY COALESCE(t.version,'')='' DESC,COALESCE(version.time,0)=0 DESC,version.time DESC,t.version DESC,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["version"] for t in tickets] == [
        "",
        "",
        "",
        "",
        "version1",
        "version1",
        "0.0",
        "0.0",
        "2.0",
        "1.0",
    ]


def test_ordered_by_type(env):
    db_query("UPDATE enum SET value=2 WHERE type='ticket_type' AND name='defect'")
    db_query("UPDATE enum SET value=3 WHERE type='ticket_type' AND name='enhancement'")
    db_query("UPDATE enum SET value=1 WHERE type='ticket_type' AND name='task'")
    invalidate_caches()
    casts = {"cast_type_value": db.cast("type.value", "int")}

    query = Query(order="type")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,\
t.status AS status,t.priority AS priority,t.milestone AS milestone,\
t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
  LEFT OUTER JOIN enum AS type ON (type.type='ticket_type' AND type.name=t.type)
ORDER BY COALESCE(type.value,'')='',%(cast_type_value)s,t.id"""
        % casts,
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["type"] for t in tickets] == [
        "task",
        "task",
        "defect",
        "defect",
        "enhancement",
        "enhancement",
        "",
        "",
        "",
        "",
    ]


def test_constrained_by_milestone(env):
    query = Query.from_string("milestone=milestone1", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.component AS component,t.time AS time,t.changetime AS changetime,t.milestone AS milestone,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.milestone,'')=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["milestone1"]
    tickets = _execute_query(env, query)
    assert [t["milestone"] for t in tickets] == ["milestone1", "milestone1"]


def test_all_grouped_by_milestone(env):
    query = Query(order="id", group="milestone")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.component AS component,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
  LEFT OUTER JOIN milestone ON (milestone.name=milestone)
ORDER BY COALESCE(t.milestone,'')='',COALESCE(milestone.completed,0)=0,milestone.completed,COALESCE(milestone.due,0)=0,milestone.due,t.milestone,COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["milestone"] for t in tickets] == [
        "milestone1",
        "milestone1",
        "milestone2",
        "milestone2",
        "",
        "",
        "",
        "",
        "",
        "",
    ]


def test_all_grouped_by_milestone_desc(env):
    query = Query(order="id", group="milestone", groupdesc=1)
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.component AS component,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
  LEFT OUTER JOIN milestone ON (milestone.name=milestone)
ORDER BY COALESCE(t.milestone,'')='' DESC,COALESCE(milestone.completed,0)=0 DESC,milestone.completed DESC,COALESCE(milestone.due,0)=0 DESC,milestone.due DESC,t.milestone DESC,COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["milestone"] for t in tickets] == [
        "",
        "",
        "",
        "",
        "",
        "",
        "milestone2",
        "milestone2",
        "milestone1",
        "milestone1",
    ]


def test_grouped_by_priority(env):
    query = Query(group="priority")
    sql, args = query.get_sql()
    cast_priority = db.cast("priority.value", "int")
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.milestone AS milestone,t.component AS component,t.priority AS priority,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(priority.value,'')='',%(cast_priority)s,t.id"""
        % {"cast_priority": cast_priority},
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["priority"] for t in tickets] == [
        "blocker",
        "blocker",
        "critical",
        "major",
        "minor",
        "trivial",
        "",
        "",
        "",
        "",
    ]


def test_constrained_by_milestone_not(env):
    query = Query.from_string("milestone!=milestone1", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.milestone AS milestone,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.milestone,'')!=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["milestone1"]
    tickets = _execute_query(env, query)
    assert [t["milestone"] for t in tickets] == [
        "",
        "",
        "milestone2",
        "",
        "",
        "milestone2",
        "",
        "",
    ]


def test_constrained_by_status(env):
    query = Query.from_string("status=new|assigned|reopened", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.status AS status,t.owner AS owner,t.type AS type,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.status,'') IN (%s,%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["new", "assigned", "reopened"]
    tickets = _execute_query(env, query)
    assert [t["status"] for t in tickets] == [
        "new",
        "assigned",
        "reopened",
        "new",
        "assigned",
    ]


def test_constrained_by_owner_containing(env):
    query = Query.from_string("owner~=someone", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'') %(like)s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%someone%"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "someone",
        "someone_else",
    ]


def test_constrained_by_owner_not_containing(env):
    query = Query.from_string("owner!~=someone", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'') NOT %(like)s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%someone%"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == ["", "", "none", "", "", "none"]


def test_constrained_by_owner_beginswith(env):
    query = Query.from_string("owner^=someone", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'') %(like)s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["someone%"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "someone",
        "someone_else",
    ]


def test_constrained_by_owner_endswith(env):
    query = Query.from_string("owner$=someone", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'') %(like)s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%someone"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == ["someone", "someone"]


def test_constrained_by_custom_field(env):
    config_set("ticket-custom", "foo", "text")
    _update_tickets(env, "foo", [None, "", "something"])
    query = Query.from_string("foo=something", order="id")
    sql, args = query.get_sql()
    foo = db.quote("foo")
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value,%(foo)s.value AS %(foo)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(foo)s ON (%(foo)s.ticket=t.id AND %(foo)s.name='foo')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(%(foo)s.value,'')=%%s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"foo": foo},
    )
    assert args == ["something"]
    tickets = _execute_query(env, query)
    assert [t["foo"] for t in tickets] == ["something"] * 3


def test_grouped_by_custom_field(env):
    config_set("ticket-custom", "foo", "text")
    _update_tickets(env, "foo", [None, "", "something"])
    query = Query(group="foo", order="id")
    sql, args = query.get_sql()
    foo = db.quote("foo")
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value,%(foo)s.value AS %(foo)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(foo)s ON (%(foo)s.ticket=t.id AND %(foo)s.name='foo')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(%(foo)s.value,'')='',%(foo)s.value,COALESCE(t.id,0)=0,t.id"""
        % {"foo": foo},
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["foo"] for t in tickets] == ["something"] * 3 + [""] * 7


def test_constrained_by_id_ranges(env):
    query = Query.from_string("id=42,44,51-55&order=id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((t.id BETWEEN %s AND %s OR t.id IN (42,44)))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [51, 55]


def test_constrained_by_id_and_custom_field(env):
    config_set("ticket-custom", "foo", "text")
    ticket = insert_ticket(reporter="joe", summary="Foo", foo="blah")

    query = Query.from_string(f"id={ticket.id:d}-42&foo=blah")
    tickets = _execute_query(env, query)
    assert len(tickets) == 1
    assert tickets[0]["id"] == ticket.id

    query = Query.from_string(f"id={ticket.id:d},42&foo=blah")
    tickets = _execute_query(env, query)
    assert len(tickets) == 1
    assert tickets[0]["id"] == ticket.id

    query = Query.from_string(f"id={ticket.id:d},42,43-84&foo=blah")
    tickets = _execute_query(env, query)
    assert len(tickets) == 1
    assert tickets[0]["id"] == ticket.id


def test_too_many_custom_fields(env):
    fields = [f"col_{i:02d}" for i in range(100)]
    for f in fields:
        config_set("ticket-custom", f, "text")

    ticket = insert_ticket(
        reporter="joe",
        summary="Foo",
        **{f: f"{idx}.{f}" for idx, f in enumerate(fields)},
    )

    string = "col_00=0.col_00&order=id&col=id&col=reporter&col=summary" + "".join(
        "&col=" + f for f in fields
    )
    query = Query.from_string(string)
    tickets = _execute_query(env, query)
    assert tickets[0]["id"] == ticket.id
    assert tickets[0]["reporter"] == "joe"
    assert tickets[0]["summary"] == "Foo"
    assert tickets[0]["col_00"] == "0.col_00"
    assert tickets[0]["col_99"] == "99.col_99"

    query = Query.from_string("col_00=notfound")
    assert query.execute(env.req) == []


def test_constrained_by_multiple_owners(env):
    query = Query.from_string("owner=someone|someone_else", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.owner,'') IN (%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["someone", "someone_else"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "someone",
        "someone_else",
    ]


def test_constrained_by_multiple_owners_not(env):
    query = Query.from_string("owner!=someone|someone_else", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.owner,'') NOT IN (%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["someone", "someone_else"]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == ["", "", "none", "", "", "none"]


def test_constrained_by_multiple_owners_contain(env):
    query = Query.from_string("owner~=someone|someone_else", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert args == ["%someone%", "%someone/_else%"]
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'') %(like)s OR COALESCE(t.owner,'') %(like)s))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "someone",
        "someone_else",
    ]


def test_constrained_by_an_empty_value(env):
    query = Query.from_string("owner=", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'')=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [""]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == ["", "", "", ""]


def test_constrained_by_an_empty_value_not(env):
    query = Query.from_string("owner!=", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'')!=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [""]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "none",
        "someone",
        "someone_else",
        "none",
    ]


def test_constrained_by_empty_values(env):
    query = Query.from_string("owner=|", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.owner,'') IN (%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["", ""]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == ["", "", "", ""]


def test_constrained_by_empty_values_not(env):
    query = Query.from_string("owner!=|", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.owner,'') NOT IN (%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["", ""]
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "someone",
        "someone_else",
        "none",
        "someone",
        "someone_else",
        "none",
    ]


def test_constrained_by_empty_value_contains(env):
    query = Query.from_string("owner~=|", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "",
        "",
        "someone",
        "someone_else",
        "none",
        "",
        "",
        "someone",
        "someone_else",
        "none",
    ]


def test_constrained_by_empty_value_startswith(env):
    query = Query.from_string("owner^=|", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "",
        "",
        "someone",
        "someone_else",
        "none",
        "",
        "",
        "someone",
        "someone_else",
        "none",
    ]


def test_constrained_by_empty_value_endswith(env):
    query = Query.from_string("owner$=|", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == []
    tickets = _execute_query(env, query)
    assert [t["owner"] for t in tickets] == [
        "",
        "",
        "someone",
        "someone_else",
        "none",
        "",
        "",
        "someone",
        "someone_else",
        "none",
    ]


def test_constrained_by_time_range(env):
    query = Query.from_string("created=2008-08-01..2008-09-01", order="id")
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.time AS time,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (((t.time>=%s AND t.time<%s)))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [1217548800000000, 1220227200000000]
    tickets = _execute_query(env, query)
    assert [t["time"].isoformat() for t in tickets] == [
        "2008-08-10T12:34:56.987654+00:00",
        "2008-08-20T12:34:56.987654+00:00",
        "2008-08-30T12:34:56.987654+00:00",
    ]


def test_constrained_by_time_range_exclusion(env):
    query = Query.from_string("created!=2008-08-01..2008-09-01", order="id")
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.time AS time,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((NOT (t.time>=%s AND t.time<%s)))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [1217548800000000, 1220227200000000]
    tickets = _execute_query(env, query)
    assert [t["time"].isoformat() for t in tickets] == [
        "2008-07-01T12:34:56.987654+00:00",
        "2008-07-11T12:34:56.987654+00:00",
        "2008-07-21T12:34:56.987654+00:00",
        "2008-07-31T12:34:56.987654+00:00",
        "2008-09-09T12:34:56.987654+00:00",
        "2008-09-19T12:34:56.987654+00:00",
        "2008-09-29T12:34:56.987654+00:00",
    ]


def test_constrained_by_time_range_open_right(env):
    query = Query.from_string("created=2008-08-01..", order="id")
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.time AS time,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((t.time>=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [1217548800000000]
    tickets = _execute_query(env, query)
    assert [t["time"].isoformat() for t in tickets] == [
        "2008-08-10T12:34:56.987654+00:00",
        "2008-08-20T12:34:56.987654+00:00",
        "2008-08-30T12:34:56.987654+00:00",
        "2008-09-09T12:34:56.987654+00:00",
        "2008-09-19T12:34:56.987654+00:00",
        "2008-09-29T12:34:56.987654+00:00",
    ]


def test_constrained_by_time_range_open_left(env):
    query = Query.from_string("created=..2008-09-01", order="id")
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.time AS time,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((t.time<%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [1220227200000000]
    tickets = _execute_query(env, query)
    assert [t["time"].isoformat() for t in tickets] == [
        "2008-07-01T12:34:56.987654+00:00",
        "2008-07-11T12:34:56.987654+00:00",
        "2008-07-21T12:34:56.987654+00:00",
        "2008-07-31T12:34:56.987654+00:00",
        "2008-08-10T12:34:56.987654+00:00",
        "2008-08-20T12:34:56.987654+00:00",
        "2008-08-30T12:34:56.987654+00:00",
    ]


def test_constrained_by_time_range_modified(env):
    query = Query.from_string("modified=2008-08-01..2008-09-01", order="id")
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.changetime AS changetime,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.time AS time,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (((t.changetime>=%s AND t.changetime<%s)))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == [1217548800000000, 1220227200000000]
    tickets = _execute_query(env, query)
    assert [t["changetime"].isoformat() for t in tickets] == [
        "2008-08-01T12:34:56.987654+00:00",
        "2008-08-11T12:34:56.987654+00:00",
        "2008-08-21T12:34:56.987654+00:00",
        "2008-08-31T12:34:56.987654+00:00",
    ]


def test_constrained_by_keywords(env):
    query = Query.from_string("keywords~=foo -bar baz", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.keywords AS keywords,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (((COALESCE(t.keywords,'') %(like)s AND COALESCE(t.keywords,'') NOT %(like)s AND COALESCE(t.keywords,'') %(like)s)))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%foo%", "%bar%", "%baz%"]
    tickets = _execute_query(env, query)
    assert [t["keywords"] for t in tickets] == ["foo baz"]


def test_constrained_by_keywords_not(env):
    query = Query.from_string("keywords!~=foo -bar baz", order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.keywords AS keywords,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((NOT (COALESCE(t.keywords,'') %(like)s AND COALESCE(t.keywords,'') NOT %(like)s AND COALESCE(t.keywords,'') %(like)s)))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%foo%", "%bar%", "%baz%"]
    tickets = _execute_query(env, query)
    assert [t["keywords"] for t in tickets] == [
        "",
        "",
        "foo",
        "bar",
        "baz",
        "foo bar",
        "bar baz",
        "foo bar baz",
        "",
    ]


def test_constrained_by_keyword_phrase(env):
    query = Query.from_string('keywords~="bar baz" -foo', order="id")
    sql, args = query.get_sql()
    like = db.like()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.keywords AS keywords,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (((COALESCE(t.keywords,'') %(like)s AND COALESCE(t.keywords,'') NOT %(like)s)))
ORDER BY COALESCE(t.id,0)=0,t.id"""
        % {"like": like},
    )
    assert args == ["%bar baz%", "%foo%"]
    tickets = query.execute(env.req)
    assert [t["keywords"] for t in tickets] == ["bar baz"]


def test_constrained_by_milestone_or_version(env):
    query = Query.from_string("milestone=milestone1&or&version=version1", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.component AS component,t.time AS time,t.changetime AS changetime,t.milestone AS milestone,t.version AS version,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.milestone,'')=%s)) OR ((COALESCE(t.version,'')=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["milestone1", "version1"]
    tickets = _execute_query(env, query)
    assert [(t["milestone"], t["version"]) for t in tickets] == [
        ("milestone1", "0.0"),
        ("milestone2", "version1"),
        ("milestone1", ""),
        ("", "version1"),
    ]


def test_equal_in_value(env):
    query = Query.from_string(r"status=this=that&version=version1", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.priority AS priority,t.milestone AS milestone,t.component AS component,t.status AS status,t.time AS time,t.changetime AS changetime,t.version AS version,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.status,'')=%s) AND (COALESCE(t.version,'')=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["this=that", "version1"]
    _execute_query(env, query)


def test_special_character_escape(env):
    query = Query.from_string(r"status=here\&now|maybe\|later|back\slash", order="id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.status AS status,t.owner AS owner,t.type AS type,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(t.status,'') IN (%s,%s,%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["here&now", "maybe|later", "back\\slash"]
    _execute_query(env, query)


def test_repeated_constraint_field(env):
    like_query = Query.from_string("owner!=someone|someone_else", order="id")
    query = Query.from_string("owner!=someone&owner!=someone_else", order="id")
    like_sql, like_args = like_query.get_sql()
    sql, args = query.get_sql()
    assert_equal_sql(sql, like_sql)
    assert args == like_args
    _execute_query(env, query)


def test_priority_value_in_custom_field(env):
    config_set("ticket-custom", "priority_value", "text")
    _update_tickets(env, "priority_value", [None, "foo", "bar", "baz"])
    query = Query.from_string("priority_value=baz&priority_value=foo")
    tickets = query.execute()
    assert {t["priority_value"] for t in tickets} == {"foo", "baz"}
    assert tickets[0]["_priority_value"] in (None, "1", "2", "3", "4", "5")


def test_user_var(env):
    query = Query.from_string("owner=$USER&order=id")
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """SELECT t.id AS id,t.summary AS summary,t.owner AS owner,t.type AS type,t.status AS status,t.priority AS priority,t.milestone AS milestone,t.time AS time,t.changetime AS changetime,priority.value AS _priority_value
FROM ticket AS t
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.owner,'')=%s))
ORDER BY COALESCE(t.id,0)=0,t.id""",
    )
    assert args == ["anonymous"]
    _execute_query(env, query)


def _setup_no_defined_values_and_custom_field(name):
    quoted = {}
    config_set("ticket-custom", name, "text")
    if name in ("milestone", "version"):
        db_query(f"DELETE FROM {name}")
    else:
        db_query(
            "DELETE FROM enum WHERE type=%s",
            (name if name != "type" else "ticket_type",),
        )
    invalidate_caches()
    for value in ("foo", "bar", "baz", "blah"):
        insert_ticket(reporter="joe", summary=f'Summary "{value}"', **{name: value})
    quoted[name] = db.quote(name)
    return quoted


def test_without_priority_enum(env):
    quoted = _setup_no_defined_values_and_custom_field("priority")
    query = Query.from_string(
        "status!=closed&priority=foo&priority=blah&order=priority"
    )
    tickets = _execute_query(env, query)
    assert [t["summary"] for t in tickets] == ['Summary "blah"', 'Summary "foo"']
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,t.owner AS owner,\
t.type AS type,t.milestone AS milestone,t.time AS time,\
t.changetime AS changetime,%(priority)s.value AS %(priority)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(priority)s ON (%(priority)s.ticket=t.id AND %(priority)s.name='priority')
WHERE (COALESCE(%(priority)s.value,'') IN (%%s,%%s) AND (COALESCE(t.status,'')!=%%s))
ORDER BY COALESCE(%(priority)s.value,'')='',%(priority)s.value,t.id"""
        % quoted,
    )
    assert args == ["foo", "blah", "closed"]


def test_without_resolution_enum(env):
    quoted = _setup_no_defined_values_and_custom_field("resolution")
    query = Query.from_string(
        "status!=closed&resolution=foo&resolution=blah&order=resolution"
    )
    tickets = _execute_query(env, query)
    assert [t["summary"] for t in tickets] == ['Summary "blah"', 'Summary "foo"']
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,t.owner AS owner,\
t.type AS type,t.priority AS priority,t.time AS time,\
t.changetime AS changetime,priority.value AS _priority_value,\
%(resolution)s.value AS %(resolution)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(resolution)s ON (%(resolution)s.ticket=t.id AND %(resolution)s.name='resolution')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(%(resolution)s.value,'') IN (%%s,%%s) AND (COALESCE(t.status,'')!=%%s))
ORDER BY COALESCE(%(resolution)s.value,'')='',%(resolution)s.value,t.id"""
        % quoted,
    )
    assert args == ["foo", "blah", "closed"]


def test_without_type_enum(env):
    quoted = _setup_no_defined_values_and_custom_field("type")
    query = Query.from_string("status!=closed&type=foo&type=blah&order=type")
    tickets = _execute_query(env, query)
    assert [t["summary"] for t in tickets] == ['Summary "blah"', 'Summary "foo"']
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,\
t.owner AS owner,t.priority AS priority,t.milestone AS milestone,\
t.time AS time,t.changetime AS changetime,\
priority.value AS _priority_value,%(type)s.value AS %(type)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(type)s ON (%(type)s.ticket=t.id AND %(type)s.name='type')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.status,'')!=%%s) AND COALESCE(%(type)s.value,'') IN (%%s,%%s))
ORDER BY COALESCE(%(type)s.value,'')='',%(type)s.value,t.id"""
        % quoted,
    )
    assert args == ["closed", "foo", "blah"]


def test_without_milestones(env):
    quoted = _setup_no_defined_values_and_custom_field("milestone")
    query = Query.from_string(
        "status!=closed&milestone=foo&milestone=blah&order=milestone"
    )
    tickets = _execute_query(env, query)
    assert [t["summary"] for t in tickets] == ['Summary "blah"', 'Summary "foo"']
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,\
t.owner AS owner,t.type AS type,t.priority AS priority,\
t.time AS time,t.changetime AS changetime,\
priority.value AS _priority_value,%(milestone)s.value AS %(milestone)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(milestone)s ON (%(milestone)s.ticket=t.id AND %(milestone)s.name='milestone')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE (COALESCE(%(milestone)s.value,'') IN (%%s,%%s) AND (COALESCE(t.status,'')!=%%s))
ORDER BY COALESCE(%(milestone)s.value,'')='',%(milestone)s.value,t.id"""
        % quoted,
    )
    assert args == ["foo", "blah", "closed"]


def test_without_versions(env):
    quoted = _setup_no_defined_values_and_custom_field("version")
    query = Query.from_string("status!=closed&version=foo&version=blah&order=version")
    tickets = _execute_query(env, query)
    assert [t["summary"] for t in tickets] == ['Summary "blah"', 'Summary "foo"']
    sql, args = query.get_sql(req=env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,\
t.owner AS owner,t.type AS type,t.priority AS priority,\
t.time AS time,t.changetime AS changetime,priority.value AS _priority_value,\
%(version)s.value AS %(version)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(version)s ON (%(version)s.ticket=t.id AND %(version)s.name='version')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(t.status,'')!=%%s) AND COALESCE(%(version)s.value,'') IN (%%s,%%s))
ORDER BY COALESCE(%(version)s.value,'')='',%(version)s.value,t.id"""
        % quoted,
    )
    assert args == ["closed", "foo", "blah"]


def test_invalid_id_custom_field(env):
    config_set("ticket-custom", "id", "text")
    ticket = Ticket()
    ticket.populate(
        {
            "summary": "test_invalid_id_custom_field",
            "reporter": "anonymous",
            "status": "new",
            "id": "blah",
        }
    )
    ticket.insert()
    query = Query.from_string("summary=test_invalid_id_custom_field&col=id")
    tickets = _execute_query(env, query)
    assert tickets[0]["id"] == ticket.id
    assert tickets[0]["status"] == "new"
    assert tickets[0]["summary"] == "test_invalid_id_custom_field"
    assert len(tickets) == 1


def test_csv_cols_are_labels(env):
    config_set("ticket-custom", "custom1", "text")
    config_set("ticket-custom", "custom1.label", "CustomOne")
    query = SimpleNamespace(
        get_columns=lambda: ["id", "owner", "milestone", "custom1"],
        execute=lambda r: [
            {
                "id": 1,
                "owner": "joe@example.org",
                "milestone": "milestone1",
                "custom1": "val1",
            }
        ],
        fields=TicketSystem().get_ticket_fields(),
        time_fields=["time", "changetime"],
    )
    req = make_request()
    content, mimetype, ext = Mimeview().convert_content(
        req, "trac.ticket.Query", query, "csv"
    )
    assert content.decode("utf-8") == (
        "﻿id,Owner,Milestone,CustomOne\r\n1,joe@example.org,milestone1,val1\r\n"
    )


def test_columns_in_ticket_custom_as_custom_field(env):
    fields = ("ticket", "name", "value")
    for field in fields:
        config_set("ticket-custom", field, "text")
    tktids = []
    for idx in range(3):
        ticket = Ticket()
        ticket.populate(
            {
                "summary": "test_ticket_custom_field",
                "reporter": "anonymous",
                "status": "new",
                "ticket": f"ticket-{idx}",
                "name": f"name-{idx}",
                "value": f"value-{idx}",
            }
        )
        tktid = ticket.insert()
        tktids.append(tktid)
        if idx == 1:
            db_query(
                "DELETE FROM ticket_custom WHERE ticket=%s AND name='name'", (tktid,)
            )
        elif idx == 2:
            db_query(
                "DELETE FROM ticket_custom WHERE ticket=%s AND name='value'", (tktid,)
            )
    quoted = {field: db.quote(field) for field in fields}
    quoted["like"] = db.like()
    query = Query.from_string(
        "ticket=^ticket-&order=ticket&col=summary&col=ticket&col=name&col=value"
    )
    sql, args = query.get_sql(env.req)
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.summary AS summary,t.status AS status,\
t.priority AS priority,t.time AS time,t.changetime AS changetime,\
priority.value AS _priority_value,\
c.%(ticket)s AS %(ticket)s,c.%(name)s AS %(name)s,c.%(value)s AS %(value)s
FROM ticket AS t
  LEFT OUTER JOIN (SELECT
    ticket AS id,
    MAX(CASE WHEN name='ticket' THEN value END) AS %(ticket)s,
    MAX(CASE WHEN name='name' THEN value END) AS %(name)s,
    MAX(CASE WHEN name='value' THEN value END) AS %(value)s
    FROM ticket_custom AS tc
    WHERE name IN ('ticket','name','value')
    GROUP BY tc.ticket) AS c ON c.id=t.id
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE(c.%(ticket)s,'') %(like)s))
ORDER BY COALESCE(c.%(ticket)s,'')='',c.%(ticket)s,t.id"""
        % quoted,
    )
    tickets = _execute_query(env, query)
    assert [t["id"] for t in tickets] == tktids
    assert {t["status"] for t in tickets} == {"new"}
    assert sorted(t["ticket"] for t in tickets) == ["ticket-0", "ticket-1", "ticket-2"]
    assert sorted(t["name"] for t in tickets) == ["", "name-0", "name-2"]
    assert sorted(t["value"] for t in tickets) == ["", "value-0", "value-1"]
    assert {t["summary"] for t in tickets} == {"test_ticket_custom_field"}
    assert len(tickets) == 3


def test_csv_escape(env):
    query = SimpleNamespace(
        get_columns=lambda: ["id", "col1"],
        execute=lambda r: [{"id": 1, "col1": "value, needs escaped"}],
        fields=TicketSystem().get_ticket_fields(),
        time_fields=["time", "changetime"],
    )
    req = make_request()
    content, mimetype, ext = Mimeview().convert_content(
        req, "trac.ticket.Query", query, "csv"
    )
    assert content == b'\xef\xbb\xbfid,col1\r\n1,"value, needs escaped"\r\n'


def test_csv_obfuscation(env):
    query = SimpleNamespace(
        get_columns=lambda: ["id", "owner", "reporter", "cc"],
        execute=lambda r: [
            {
                "id": 1,
                "owner": "joe@example.org",
                "reporter": "foo@example.org",
                "cc": "cc1@example.org, cc2",
            }
        ],
        fields=TicketSystem().get_ticket_fields(),
        time_fields=["time", "changetime"],
    )
    req = make_request(authname="anonymous")
    content, mimetype, ext = Mimeview().convert_content(
        req, "trac.ticket.Query", query, "csv"
    )
    assert content.decode("utf-8") == (
        '﻿id,Owner,Reporter,Cc\r\n1,joe@…,foo@…,"cc1@…, cc2"\r\n'
    )

    req = make_request()
    content, mimetype, ext = Mimeview().convert_content(
        req, "trac.ticket.Query", query, "csv"
    )
    assert content.decode("utf-8") == (
        "﻿id,Owner,Reporter,Cc\r\n"
        '1,joe@example.org,foo@example.org,"cc1@example.org, cc2"\r\n'
    )


def test_template_data(env):
    req = make_request()
    context = web_context(req, "query")

    query = Query.from_string("owner=$USER&order=id")
    tickets = query.execute(req)
    data = query.template_data(context, tickets, req=req)
    assert data["clauses"][0]["owner"]["values"] == ["anonymous"]

    query = Query.from_string("owner=$USER&order=id")
    tickets = query.execute(req)
    data = query.template_data(context, tickets)
    assert data["clauses"][0]["owner"]["values"] == ["$USER"]


def test_properties_script_data(env):
    req = make_request(path_info="/query")
    _process_request(req)
    prop = req.chrome["script_data"]["properties"]["milestone"]
    assert prop["type"] == "select"
    assert prop["label"] == "Milestone"
    assert prop["options"] == []
    assert prop["optgroups"] == [
        {"label": "Open (by due date)", "options": ["milestone1", "milestone2"]},
        {"label": "Open (no due date)", "options": ["milestone3", "milestone4"]},
        {"label": "Closed", "options": []},
    ]


def test_properties_script_data_with_no_milestones(env):
    db_query("DELETE FROM milestone")
    invalidate_caches()
    config_set("ticket-custom", "milestone", "text")
    req = make_request(path_info="/query")
    _process_request(req)
    prop = req.chrome["script_data"]["properties"]["milestone"]
    assert prop == {"label": "Milestone", "type": "text", "format": "plain"}


def test_null_time_and_changetime_with_saved_query_tickets(env):
    n = N_TICKETS // 2
    db_query("UPDATE ticket SET time=NULL WHERE id<%s", (n,))
    db_query("UPDATE ticket SET changetime=NULL WHERE id>%s", (n,))
    req = make_request(path_info="/query", args={"id": "!0"})
    _process_request(req)
    assert req.prefs["query_tickets"] != ""
    _process_request(req)  # TypeError not raised (#12029)


def test_time_fields(env):
    when = datetime(2017, 11, 9, 12, 56, 34, 654321, utc)
    due = datetime(2017, 9, 18, 12, 34, 56, 876543, utc)
    config_set("ticket-custom", "due", "time")
    t1 = Ticket.fetch(1)
    t1["due"] = due
    t1.save_changes(when=when)
    t2 = Ticket.fetch(2)
    t2["due"] = ""  # clear the field
    t2.save_changes(when=when + timedelta(seconds=1))
    req = make_request(
        path_info="/query", args={"id": "1-3", "order": "id", "col": "due"}
    )
    data = _process_request(req)[1]
    tickets = data["tickets"]

    t1 = tickets[0]
    assert t1["time"].isoformat() == "2008-07-01T12:34:56.987654+00:00"
    assert t1["changetime"].isoformat() == "2017-11-09T12:56:34.654321+00:00"
    assert t1["due"].isoformat() == "2017-09-18T12:34:56.876543+00:00"

    t2 = tickets[1]
    assert t2["time"].isoformat() == "2008-07-11T12:34:56.987654+00:00"
    assert t2["changetime"].isoformat() == "2017-11-09T12:56:35.654321+00:00"
    assert t2["due"] is None

    t3 = tickets[2]
    assert t3["time"].isoformat() == "2008-07-21T12:34:56.987654+00:00"
    assert t3["changetime"].isoformat() == "2008-07-22T12:34:56.987654+00:00"
    assert t3["due"] is None


def test_time_fields_order(env):
    dt = datetime(2018, 4, 25, 12, 34, 56, 987654, utc)
    config_set("ticket-custom", "due", "time")
    tkt = Ticket.fetch(2)
    tkt["due"] = dt
    tkt.save_changes(when=dt)

    quoted = {"due": db.quote("due")}
    query = Query.from_string("col=due&order=due")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.status AS status,t.priority AS priority,t.time AS time,\
t.changetime AS changetime,priority.value AS _priority_value,\
%(due)s.value AS %(due)s
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS %(due)s ON (%(due)s.ticket=t.id AND %(due)s.name='due')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
ORDER BY COALESCE(%(due)s.value,'')='',%(due)s.value,t.id"""
        % quoted,
    )

    req = make_request(path_info="/query", args={"id": "1-3", "order": "due"})
    data = _process_request(req)[1]
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [2, 1, 3]

    req = make_request(path_info="/query", args={"id": "1-3", "order": "time"})
    data = _process_request(req)[1]
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [1, 2, 3]

    req = make_request(path_info="/query", args={"id": "1-3", "order": "changetime"})
    data = _process_request(req)[1]
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [1, 3, 2]


def test_time_fields_constrained_by_time_range(env):
    config_set("ticket-custom", "due", "time")
    quoted = {"due": db.quote("due")}
    tkt = Ticket.fetch(1)
    tkt["due"] = ""
    tkt.save_changes()
    db_query(
        """INSERT INTO ticket_custom (ticket,name,value)
           VALUES (2,'due','blahblah')"""
    )
    tkt = Ticket.fetch(3)
    tkt["due"] = datetime(2018, 9, 13, 12, 34, 56, 987654, utc)
    tkt.save_changes()
    tkt = Ticket.fetch(4)
    tkt["due"] = datetime(2018, 9, 12, 12, 34, 56, 987654, utc)
    tkt.save_changes()
    tkt = Ticket.fetch(5)
    tkt["due"] = datetime(2018, 9, 11, 12, 34, 56, 987654, utc)
    tkt.save_changes()
    tkt = Ticket.fetch(6)
    tkt["due"] = datetime(2018, 9, 10, 12, 34, 56, 987654, utc)
    tkt.save_changes()

    query = Query.from_string("col=due&due=2018-09-11Z..2018-09-13Z&order=id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.status AS status,t.priority AS priority,t.time AS time,\
t.changetime AS changetime,priority.value AS _priority_value,\
{due}.value AS {due}
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS {due} ON ({due}.ticket=t.id AND {due}.name='due')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((({due}.value>=%s AND {due}.value<%s)))
ORDER BY COALESCE(t.id,0)=0,t.id""".format(**quoted),
    )
    assert args == ["001536624000000000", "001536796800000000"]

    req = make_request(
        path_info="/query",
        args={"due": "2018-09-11Z..2018-09-13Z", "order": "id", "desc": "1"},
    )
    data = _process_request(req)[1]
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [5, 4]


def test_time_fields_constrained_by_empty(env):
    config_set("ticket-custom", "due", "time")
    quoted = {"due": db.quote("due")}
    tkt = Ticket.fetch(1)
    tkt["due"] = ""
    tkt.save_changes()
    for tktid in (2, 4, 6):
        tkt = Ticket.fetch(tktid)
        tkt["due"] = datetime(2018, 9, 8, 12, 34, 56, 987654, utc)
        tkt.save_changes()

    query = Query.from_string("col=due&id=1-6&due=&order=id")
    sql, args = query.get_sql()
    assert_equal_sql(
        sql,
        """\
SELECT t.id AS id,t.status AS status,t.priority AS priority,t.time AS time,\
t.changetime AS changetime,priority.value AS _priority_value,\
{due}.value AS {due}
FROM ticket AS t
  LEFT OUTER JOIN ticket_custom AS {due} ON ({due}.ticket=t.id AND {due}.name='due')
  LEFT OUTER JOIN enum AS priority ON (priority.type='priority' AND priority.name=t.priority)
WHERE ((COALESCE({due}.value,'')=%s) AND (t.id BETWEEN %s AND %s))
ORDER BY COALESCE(t.id,0)=0,t.id""".format(**quoted),
    )
    assert args == ["", 1, 6]

    req = make_request(
        path_info="/query", args={"id": "1-6", "due": "", "order": "id", "desc": "1"}
    )
    data = _process_request(req)[1]
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [5, 3, 1]


def test_get_constraints_keep_req_args(env):
    arg_list = (
        ("0_type", "defect"),
        ("0_type", "task"),
        ("0_type", "enhancement"),
        ("rm_filter_0_type_1", "-"),
        ("1_type", "task"),
    )
    req = make_request(method="POST", path_info="/query", arg_list=arg_list)
    orig_args = arg_list_to_args(arg_list)
    template, data = _process_request(req)
    assert data["query"].constraints == [
        {"type": ["defect", "enhancement"]},
        {"type": ["task"]},
    ]
    assert req.args == orig_args


def test_checkbox_field(env):
    config_set("ticket-custom", "blah", "checkbox")
    tktids = []
    for value in ("1", "0"):
        ticket = Ticket()
        ticket.populate(
            {
                "summary": "test_ticket_custom_field",
                "reporter": "anonymous",
                "status": "new",
                "blah": value,
            }
        )
        tktids.append(ticket.insert())

    id_range = f"{tktids[0]:d}-{tktids[-1]:d}"
    req = make_request(
        path_info="/query", args={"id": id_range, "col": "blah", "order": "id"}
    )
    template, data = _process_request(req)
    tickets = data["tickets"]
    assert tickets[0]["id"] == tktids[0]
    assert tickets[0]["blah"] is True
    assert tickets[1]["id"] == tktids[1]
    assert tickets[1]["blah"] is False
    rendered = _render_template(req, template, data)
    matches = list(re.finditer(r'<td class="blah">\s*([^<\s]*)\s*</td>', rendered))
    assert matches[0].group(1) == "yes"
    assert matches[1].group(1) == "no"
    assert len(matches) == 2

    query = Query.from_string(f"id={id_range}&col=blah&order=id")
    csv, mimetype, ext = Mimeview().convert_content(
        req, "trac.ticket.Query", query, "csv"
    )
    assert csv == b"\xef\xbb\xbfid,Blah\r\n%d,1\r\n%d,0\r\n" % (tktids[0], tktids[1])


def test_rss_feed_for_authenticated_users(env):
    req = make_request(authname="admin", path_info="/query", args={"status": "!closed"})
    _process_request(req)
    alternates = req.chrome["links"]["alternate"]
    for link in alternates:
        if link["type"] == "application/rss+xml":
            break
    else:
        pytest.fail(f"No application/rss+xml in {alternates!r}")
    # Trac's link is ``/login?referer=...``; Tracjo's login page takes
    # ``next``.
    assert "/login?next=%2Fquery%3F" in link["href"]


def test_add_filter_and_clause(env):
    name_re = re.compile(r'\bname="(add_(?:filter|clause)_[^"]*)"')

    def check_names(expected, query_string):
        req = make_request(path_info="/query?" + query_string)
        template, data = _process_request(req)
        rendered = _render_template(req, template, data)
        actual = sorted(m.group(1) for m in name_re.finditer(rendered))
        assert actual == expected

    check_names(["add_clause_1", "add_filter_0"], "status=closed")
    check_names(
        ["add_clause_2", "add_filter_0", "add_filter_1"],
        "status=closed&or&resolution=fixed",
    )
    check_names(
        ["add_clause_3", "add_filter_0", "add_filter_1", "add_filter_2"],
        "status=closed&or&resolution=fixed&or&owner=joe",
    )


# -- QueryLinksTestCase


@pytest.fixture
def links(default_data):
    req = make_request(path_info="/query")
    context = web_context(req)
    return SimpleNamespace(req=req, context=context, formatter=LinkFormatter(context))


def _links_insert_ticket(**attrs):
    reporter = attrs.pop("reporter", "joe")
    summary = attrs.pop("summary", "Summary")
    status = attrs.pop("status", "new")
    return insert_ticket(reporter=reporter, summary=summary, status=status, **attrs)


def _format_link(links, query, label):
    return str(QueryModule()._format_link(links.formatter, "query", query, label))


def test_empty_query(links):
    assert _format_link(links, "", "label") == (
        '<em class="error">[Error: Query filter requires '
        'field and constraints separated by a "="]</em>'
    )


def _links_process_request(query_string):
    """Have the query module serve ``/query?<query_string>`` (Trac's test
    sets ``req.arg_list`` and ``req.args``)."""
    req = make_request(path_info="/query?" + query_string)
    assert req.args == arg_list_to_args(parse_arg_list(query_string))
    return _process_request(req)[1]


def test_duplicated_order_arguments(links):
    data = _links_process_request("order=priority&order=id")
    assert data["tickets"] == []
    assert data["query"].order == "priority"


def test_duplicated_report_arguments(links):
    data = _links_process_request("report=1&report=2")
    assert data["tickets"] == []
    assert data["query"].id == 1


def test_duplicated_group_arguments(links):
    _links_insert_ticket(status="new")
    _links_insert_ticket(status="assigned")
    data = _links_process_request("group=status&group=status&order=priority")
    assert data["tickets"] != []
    assert {t["status"] for t in data["tickets"]} == {"new", "assigned"}
    assert len(data["tickets"]) == 2
    assert data["groups"] != []
    assert {value for value, tickets in data["groups"]} == {"new", "assigned"}
    assert len(data["groups"]) == 2


def test_max_only_argument(links):
    for _ in range(0, 4):
        _links_insert_ticket(status="new")
    data = _links_process_request("max=3")
    assert data["query"].max == 3
    assert len(data["tickets"]) == 3


def test_parameter_overrides_default_query(links):
    config_set(
        "query",
        "default_anonymous_query",
        "status!=closed&order=milestone"
        "cols=id&cols=summary&cols=status&cols=owner&"
        "group=milestone&max=4&groupdesc=0&desc=1",
    )

    data = _links_process_request(
        "order=status&col=id&col=summary&col=status&col=type&"
        "group=status&max=3&groupdesc=1&desc=0"
    )

    assert data["query"].order == "status"
    assert data["query"].cols == ["id", "summary", "status", "type"]
    assert data["query"].group == "status"
    assert data["query"].max == 3
    assert data["query"].groupdesc
    assert not data["query"].desc


def test_non_numeric_report_argument(links):
    data = _links_process_request("id=0&report=42xx")
    assert data["tickets"] == []
    assert data["query"].id is None


def test_unicode_report_argument(links):
    data = _links_process_request("id=0&report=42%C3%A9%C3%A1")
    assert data["tickets"] == []
    assert data["query"].id is None


# -- TicketQueryMacroTestCase


def assert_query_is(content, query, kwargs, format):
    qs, kw, f = TicketQueryMacro.parse_args(content)
    assert qs == query
    assert kw == kwargs
    assert f == format


def test_owner_and_milestone():
    assert_query_is(
        "owner=joe, milestone=milestone1",
        "milestone=milestone1&owner=joe",
        dict(col="status|summary", max="0", order="id"),
        "list",
    )


def test_owner_or_milestone():
    assert_query_is(
        "owner=joe, or, milestone=milestone1",
        "owner=joe&or&milestone=milestone1",
        dict(col="status|summary", max="0", order="id"),
        "list",
    )


def test_format_arguments():
    assert_query_is(
        "owner=joe, milestone=milestone1, col=component|severity, max=15, order=component, format=compact",
        "milestone=milestone1&owner=joe",
        dict(col="status|summary|component|severity", max="15", order="component"),
        "compact",
    )
    assert_query_is(
        "owner=joe, milestone=milestone1, col=id|summary|component, max=30, order=component, format=table",
        "milestone=milestone1&owner=joe",
        dict(col="id|summary|component", max="30", order="component"),
        "table",
    )


def test_special_char_escaping():
    assert_query_is(
        r"owner=joe|jack, milestone=this\&that\|here\,now",
        r"milestone=this\&that\|here,now&owner=joe|jack",
        dict(col="status|summary", max="0", order="id"),
        "list",
    )


# -- beyond Trac's tests


def test_invalid_page(env):
    with pytest.raises(TracError, match=r"Query page 0 is invalid\."):
        Query(page="0")
    with pytest.raises(TracError, match=r"Query max -1 is invalid\."):
        Query(max="-1")


def test_sql_runs_on_the_database_of_the_site(env):
    """The helpers of `tracjo.tickets.sql` write the SQL of the database
    Django is connected to."""
    assert db.vendor() == connection.vendor
    with connection.cursor() as cursor:
        db.execute(
            cursor,
            "SELECT {} FROM ticket WHERE summary {} AND 'a%b'='a%b'".format(
                db.cast("'42'", "int"), db.like()
            ),
            ["Summary 1%"],
        )
        assert cursor.fetchall() == [(42,)]


QUERY_TEST_CASES = """

============================== TicketQuery
[[TicketQuery]]
------------------------------
<p>
</p><div>\
<dl class="wiki compact">\
<dt><a class="new" href="/ticket/1" title="This is the summary">#1</a></dt>\
<dd>This is the summary</dd>\
<dt><a class="assigned" href="/ticket/2" title="This is another summary">#2</a></dt>\
<dd>This is another summary</dd>\
<dt><a class="closed" href="/ticket/3" title="This is th third summary">#3</a></dt>\
<dd>This is th third summary</dd>\
</dl>\
</div><p>
</p>
------------------------------
============================== TicketQuery()
[[TicketQuery()]]
------------------------------
<p>
</p><div>\
<dl class="wiki compact">\
<dt><a class="new" href="/ticket/1" title="This is the summary">#1</a></dt>\
<dd>This is the summary</dd>\
<dt><a class="assigned" href="/ticket/2" title="This is another summary">#2</a></dt>\
<dd>This is another summary</dd>\
<dt><a class="closed" href="/ticket/3" title="This is th third summary">#3</a></dt>\
<dd>This is th third summary</dd>\
</dl>\
</div><p>
</p>
------------------------------
============================== TicketQuery(created=...)
[[TicketQuery(created=...)]]
------------------------------
<p>
<div class="system-message"><strong>Macro TicketQuery(created=...) failed</strong><pre>Invalid query constraint value</pre></div>
</p>
------------------------------
============================== TicketQuery(keywords~=x&y)
[[TicketQuery(keywords~=x&y)]]
------------------------------
<p>
<div class="system-message"><strong>Macro TicketQuery(keywords~=x&amp;y) failed</strong><pre>Query filter requires field and constraints separated by a "="</pre></div>
</p>
============================== TicketQuery(format=progress)
[[TicketQuery(format=progress)]]
------------------------------
<p>
</p><div class="trac-progress">
  <table class="progress">
    <tr>
      <td class="closed" style="width: 33%">
        <a href="/query?status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="1/3 closed"></a>
      </td>
      <td class="open" style="width: 67%">
        <a href="/query?status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="2/3 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">33%</p>

  <p class="legend">
    <span class="first interval">
      <a href="/query?max=0&amp;order=id">Total number of tickets: 3</a>
    </span>
    <span class="interval">
      - <a href="/query?status=closed&amp;group=resolution&amp;max=0&amp;order=time">closed: 1</a>
    </span>
    <span class="interval">
      - <a href="/query?status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id">active: 2</a>
    </span>
  </p>
</div><p>
</p>
------------------------------
============================== TicketQuery(reporter=santa, format=progress)
[[TicketQuery(reporter=santa, format=progress)]]
------------------------------
<p>
</p><div class="trac-progress">
  <table class="progress">
    <tr>
      <td class="closed" style="display: none">
        <a href="/query?reporter=santa&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="0/1 closed"></a>
      </td>
      <td class="open" style="width: 100%">
        <a href="/query?reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/1 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">0%</p>

  <p class="legend">
    <span class="first interval">
      <a href="/query?reporter=santa&amp;max=0&amp;order=id">Total number of tickets: 1</a>
    </span>
    <span class="interval">
      - <a href="/query?reporter=santa&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time">closed: 0</a>
    </span>
    <span class="interval">
      - <a href="/query?reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id">active: 1</a>
    </span>
  </p>
</div><p>
</p>
------------------------------
============================== TicketQuery(reporter=santa&or&owner=santa, format=progress)
[[TicketQuery(reporter=santa&or&owner=santa, format=progress)]]
------------------------------
<p>
</p><div class="trac-progress">
  <table class="progress">
    <tr>
      <td class="closed" style="width: 50%">
        <a href="/query?reporter=santa&amp;status=closed&amp;or&amp;owner=santa&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="1/2 closed"></a>
      </td>
      <td class="open" style="width: 50%">
        <a href="/query?reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;or&amp;owner=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/2 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">50%</p>

  <p class="legend">
    <span class="first interval">
      <a href="/query?reporter=santa&amp;or&amp;owner=santa&amp;max=0&amp;order=id">Total number of tickets: 2</a>
    </span>
    <span class="interval">
      - <a href="/query?reporter=santa&amp;status=closed&amp;or&amp;owner=santa&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time">closed: 1</a>
    </span>
    <span class="interval">
      - <a href="/query?reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;or&amp;owner=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id">active: 1</a>
    </span>
  </p>
</div><p>
</p>
------------------------------
============================== TicketQuery(format=progress, group=project)
[[TicketQuery(format=progress, group=project)]]
------------------------------
<p>
</p><div class="trac-groupprogress">
  <table>
    <tr>
      <th scope="row">
        <i><a href="/query?project=&amp;max=0&amp;order=id">(none)</a></i>
      </th>
      <td>

  <table class="progress" style="width: 40%">
    <tr>
      <td class="closed" style="display: none">
        <a href="/query?project=&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="0/1 closed"></a>
      </td>
      <td class="open" style="width: 100%">
        <a href="/query?project=&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/1 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">0 / 1</p>

      </td>
    </tr>
    <tr>
      <th scope="row">
        <a href="/query?project=xmas&amp;max=0&amp;order=id">xmas</a>
      </th>
      <td>

  <table class="progress" style="width: 80%">
    <tr>
      <td class="closed" style="width: 50%">
        <a href="/query?project=xmas&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="1/2 closed"></a>
      </td>
      <td class="open" style="width: 50%">
        <a href="/query?project=xmas&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/2 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">1 / 2</p>

      </td>
    </tr>
  </table></div><p>
</p>
------------------------------
============================== TicketQuery(format=progress, group=project, groupdesc=1)
[[TicketQuery(format=progress, group=project, groupdesc=1)]]
------------------------------
<p>
</p><div class="trac-groupprogress">
  <table>
    <tr>
      <th scope="row">
        <a href="/query?project=xmas&amp;max=0&amp;order=id">xmas</a>
      </th>
      <td>

  <table class="progress" style="width: 80%">
    <tr>
      <td class="closed" style="width: 50%">
        <a href="/query?project=xmas&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="1/2 closed"></a>
      </td>
      <td class="open" style="width: 50%">
        <a href="/query?project=xmas&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/2 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">1 / 2</p>

      </td>
    </tr>
    <tr>
      <th scope="row">
        <i><a href="/query?project=&amp;max=0&amp;order=id">(none)</a></i>
      </th>
      <td>

  <table class="progress" style="width: 40%">
    <tr>
      <td class="closed" style="display: none">
        <a href="/query?project=&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="0/1 closed"></a>
      </td>
      <td class="open" style="width: 100%">
        <a href="/query?project=&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/1 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">0 / 1</p>

      </td>
    </tr>
  </table></div><p>
</p>
------------------------------
============================== TicketQuery(reporter=santa, format=progress, group=project)
[[TicketQuery(reporter=santa, format=progress, group=project)]]
------------------------------
<p>
</p><div class="trac-groupprogress">
  <table>
    <tr>
      <th scope="row">
        <a href="/query?project=xmas&amp;reporter=santa&amp;max=0&amp;order=id">xmas</a>
      </th>
      <td>

  <table class="progress" style="width: 80%">
    <tr>
      <td class="closed" style="display: none">
        <a href="/query?project=xmas&amp;reporter=santa&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="0/1 closed"></a>
      </td>
      <td class="open" style="width: 100%">
        <a href="/query?project=xmas&amp;reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/1 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">0 / 1</p>

      </td>
    </tr>
  </table></div><p>
</p>
------------------------------
============================== TicketQuery(reporter=santa&or&owner=santa, format=progress, group=project)
[[TicketQuery(reporter=santa&or&owner=santa, format=progress, group=project)]]
------------------------------
<p>
</p><div class="trac-groupprogress">
  <table>
    <tr>
      <th scope="row">
        <a href="/query?project=xmas&amp;reporter=santa&amp;or&amp;owner=santa&amp;project=xmas&amp;max=0&amp;order=id">xmas</a>
      </th>
      <td>

  <table class="progress" style="width: 80%">
    <tr>
      <td class="closed" style="width: 50%">
        <a href="/query?project=xmas&amp;reporter=santa&amp;status=closed&amp;or&amp;owner=santa&amp;project=xmas&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="1/2 closed"></a>
      </td>
      <td class="open" style="width: 50%">
        <a href="/query?project=xmas&amp;reporter=santa&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;or&amp;owner=santa&amp;project=xmas&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="1/2 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">1 / 2</p>

      </td>
    </tr>
  </table></div><p>
</p>
------------------------------
============================== TicketQuery(format=progress)]] with no matched tickets
[[TicketQuery(id=0, format=progress)]]
------------------------------
<p>
</p><div class="trac-progress">
  <table class="progress">
    <tr>
      <td class="closed" style="display: none">
        <a href="/query?id=0&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time" title="0/0 closed"></a>
      </td>
      <td class="open" style="display: none">
        <a href="/query?id=0&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id" title="0/0 active"></a>
      </td>
    </tr>
  </table>

  <p class="percent">0%</p>

  <p class="legend">
    <span class="first interval">
      <a href="/query?id=0&amp;max=0&amp;order=id">Total number of tickets: 0</a>
    </span>
    <span class="interval">
      - <a href="/query?id=0&amp;status=closed&amp;group=resolution&amp;max=0&amp;order=time">closed: 0</a>
    </span>
    <span class="interval">
      - <a href="/query?id=0&amp;status=accepted&amp;status=assigned&amp;status=new&amp;status=reopened&amp;max=0&amp;order=id">active: 0</a>
    </span>
  </p>
</div><p>
</p>
------------------------------
"""


def ticket_setup(tc):
    config_set("ticket-custom", "project", "text")
    insert_ticket(
        reporter="santa", summary="This is the summary", status="new", project="xmas"
    )
    insert_ticket(owner="elf", summary="This is another summary", status="assigned")
    insert_ticket(
        owner="santa",
        status="closed",
        summary="This is th third summary",
        project="xmas",
    )

    config_set("milestone-groups", "closed.status", "closed")
    config_set("milestone-groups", "closed.query_args", "group=resolution,order=time")
    config_set("milestone-groups", "closed.overall_completion", "true")
    config_set("milestone-groups", "active.status", "*")
    config_set("milestone-groups", "active.css_class", "open")


@pytest.mark.parametrize(
    "case", wikisyntax_test_cases(QUERY_TEST_CASES, ticket_setup, __file__)
)
def test_query_wikisyntax(case):
    run_wikisyntax_test(case)
