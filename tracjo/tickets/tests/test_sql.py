"""Tests of `tracjo.tickets.sql`, the SQL that the query and report
modules write as Trac's database backends do (ported from the tests of
``trac/db/tests/api.py`` and ``trac/db/tests/util.py`` that apply to it).
"""

import pytest
from django.db import connection

from tracjo.tickets import sql as db
from tracjo.tickets.sql import escape_percent, get_column_names

# -- StringsTestCase


@pytest.mark.django_db
def test_quote():
    with connection.cursor() as cursor:
        name = r'alpha\`\"\'\\beta``gamma""delta'
        cursor.execute("SELECT 1 AS " + db.quote(name))
        assert get_column_names(cursor)[0] == name


@pytest.mark.django_db
def test_quoted_id_with_percent():
    name = """%?`%s"%'%%"""

    with connection.cursor() as cursor:
        db.execute(cursor, "SELECT 1 AS " + db.quote(name))
        assert get_column_names(cursor)[0] == name
        db.execute(cursor, "SELECT %s AS " + db.quote(name), (42,))
        assert get_column_names(cursor)[0] == name
        stmt = "UPDATE {} SET value=%s WHERE 1=(SELECT 0 AS {})".format(
            db.quote("system"), db.quote(name)
        )
        for args in [("42",), ("43",)]:
            db.execute(cursor, stmt, args)


# -- SQLEscapeTestCase (``trac.db.util.sql_escape_percent``)


def test_sql_escape_percent():
    assert escape_percent("%") == "%"
    assert escape_percent("'%'") == "'%%'"
    assert escape_percent("''%''") == "''%''"
    assert escape_percent("'''%'''") == "'''%%'''"
    assert escape_percent("'''%'") == "'''%%'"
    assert escape_percent("%s") == "%s"
    assert escape_percent("% %") == "% %"
    assert escape_percent("%s %i") == "%s %i"
    assert escape_percent("'%s'") == "'%%s'"
    assert escape_percent("'% %'") == "'%% %%'"
    assert escape_percent("'%s %i'") == "'%%s %%i'"

    assert escape_percent("%") == "%"
    assert escape_percent("`%`") == "`%%`"
    assert escape_percent("``%``") == "``%``"
    assert escape_percent("```%```") == "```%%```"
    assert escape_percent("```%`") == "```%%`"
    assert escape_percent("%s") == "%s"
    assert escape_percent("% %") == "% %"
    assert escape_percent("%s %i") == "%s %i"
    assert escape_percent("`%s`") == "`%%s`"
    assert escape_percent("`% %`") == "`%% %%`"
    assert escape_percent("`%s %i`") == "`%%s %%i`"

    assert escape_percent("%") == "%"
    assert escape_percent('"%"') == '"%%"'
    assert escape_percent('""%""') == '""%""'
    assert escape_percent('"""%"""') == '"""%%"""'
    assert escape_percent('"""%"') == '"""%%"'
    assert escape_percent("%s") == "%s"
    assert escape_percent("% %") == "% %"
    assert escape_percent("%s %i") == "%s %i"
    assert escape_percent('"%s"') == '"%%s"'
    assert escape_percent('"% %"') == '"%% %%"'
    assert escape_percent('"%s %i"') == '"%%s %%i"'

    assert escape_percent("""'%?''"%s`%i`%%"%S'""") == """'%%?''"%%s`%%i`%%%%"%%S'"""
    assert escape_percent("""`%?``'%s"%i"%%'%S`""") == """`%%?``'%%s"%%i"%%%%'%%S`"""
    assert escape_percent('''"%?""`%s'%i'%%`%S"''') == '''"%%?""`%%s'%%i'%%%%`%%S"'''
