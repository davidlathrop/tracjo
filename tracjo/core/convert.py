"""Copying the whole database to another one (ported from
``trac.db.convert``), for the ``convert_db`` command.

Trac copies its tables row by row with SQL; Tracjo copies the rows of every
model through Django's ORM, from one database alias to another, which
converts the values between the backends: the models in dependency order
(the targets of foreign keys first), in batches, with their primary keys,
then the sequences of the new database are reset. ``dumpdata`` is not used:
its JSON truncates the microseconds of datetimes.
"""

import re

from django.apps import apps
from django.core.management.color import no_style
from django.db import connections, transaction

from tracjo.utils.text import console_print

__all__ = ["copy_tables", "get_replace_cast", "models_to_copy"]

#: The SQL types that Trac's abstract types ``text``, ``int`` and ``int64``
#: are cast to, by database vendor (``DatabaseManager.cast`` in Trac,
#: `tracjo.tickets.sql.cast` in Tracjo).
CAST_TYPES = {
    "sqlite": {"text": "text", "int": "integer", "int64": "integer"},
    "postgresql": {"text": "text", "int": "int", "int64": "bigint"},
    "mysql": {"text": "char", "int": "signed", "int64": "signed"},
}

#: Rows read and written at a time.
BATCH_SIZE = 1000


def models_to_copy():
    """Return the models whose rows make up the database, the targets of
    foreign keys before the models referring to them: every concrete
    model of the installed apps, with the intermediate tables of
    many-to-many relations, sorted by table name otherwise."""
    models = sorted(
        (
            model
            for model in apps.get_models(include_auto_created=True)
            if model._meta.managed and not model._meta.proxy
        ),
        key=lambda model: model._meta.db_table,
    )
    remaining = {
        model: {
            field.related_model
            for field in model._meta.concrete_fields
            if field.remote_field is not None
            and field.related_model is not model
            and field.related_model in models
        }
        for model in models
    }
    ordered = []
    while remaining:
        ready = [model for model, deps in remaining.items() if not deps]
        if not ready:  # a cycle: constraints are deferred or disabled anyway
            ready = list(remaining)
        for model in ready:
            ordered.append(model)
            del remaining[model]
        for deps in remaining.values():
            deps.difference_update(ready)
    return ordered


def get_replace_cast(src_vendor, dst_vendor):
    """Return a function rewriting the ``CAST`` clauses of a report query
    written for the source database into the types of the destination
    database, or `None` if there is nothing to rewrite (Trac's
    ``get_replace_cast``)."""
    if src_vendor == dst_vendor:
        return None
    src_types = CAST_TYPES.get(src_vendor)
    dst_types = CAST_TYPES.get(dst_vendor)
    if not src_types or not dst_types:
        return None
    type_maps = dict(
        (src_types[t].lower(), dst_types[t])
        for t in ("text", "int", "int64")
        if src_types[t].lower() != dst_types[t].lower()
    )
    if not type_maps:
        return None

    cast_re = re.compile(
        r"\bCAST\(\s*([^\s)]+)\s+AS\s+({})\s*\)".format("|".join(type_maps)),
        re.IGNORECASE,
    )

    def replace_cast(text):
        def replace(match):
            name, type_ = match.groups()
            return f"CAST({name} AS {type_maps.get(type_.lower(), type_)})"

        return cast_re.sub(replace, text)

    return replace_cast


class _Row:
    """The values of one row, as attributes named after the columns'
    fields: what Django's insert queries read from model instances."""

    def __init__(self, values):
        self.__dict__.update(values)


def _copied_fields(model):
    """The fields whose values are stored in the model's table."""
    return [
        field
        for field in model._meta.concrete_fields
        if field.column is not None and not getattr(field, "generated", False)
    ]


def _insert(model, fields, rows, using):
    """Insert `rows` in the table of `model` as they are."""
    model._base_manager.using(using)._insert(rows, fields=fields, raw=True, using=using)


def copy_tables(src, dst, out, progress=False, batch_size=BATCH_SIZE):
    """Copy the rows of every model from the database alias `src` to the
    database alias `dst`, whose schema must exist; rows already in `dst`
    are deleted first. Print the progress on `out` as Trac does, and
    return the number of rows copied, by table name.

    The values are read with the conversions of the fields only (not with
    the models, whose ``from_db`` may adjust them), and written as they
    are, as ``loaddata`` writes them (``raw``). The copy is one
    transaction of the destination database, with its foreign key checks
    disabled or deferred.
    """
    src_connection = connections[src]
    dst_connection = connections[dst]
    models = models_to_copy()
    replace_cast = get_replace_cast(src_connection.vendor, dst_connection.vendor)
    counts = {}
    console_print(out, "Copying tables:")
    with dst_connection.constraint_checks_disabled(), transaction.atomic(using=dst):
        with dst_connection.cursor() as cursor:
            for model in reversed(models):
                table = dst_connection.ops.quote_name(model._meta.db_table)
                cursor.execute(f"DELETE FROM {table}")
        for model in models:
            table = model._meta.db_table
            fields = _copied_fields(model)
            attnames = [field.attname for field in fields]
            size = max(
                min(
                    batch_size,
                    dst_connection.ops.bulk_batch_size(fields, [None] * batch_size),
                ),
                1,
            )
            console_print(out, f"  {table} table... ", newline=False)
            rows = (
                model._base_manager.using(src)
                .order_by("pk")
                .values_list(*attnames)
                .iterator(chunk_size=batch_size)
            )
            count = 0
            batch = []

            for values in rows:
                row = _Row(zip(attnames, values, strict=True))
                if replace_cast is not None and table == "report" and row.query:
                    row.query = replace_cast(row.query)
                batch.append(row)
                if len(batch) >= size:
                    _insert(model, fields, batch, dst)
                    count += len(batch)
                    batch = []
                    if progress:
                        console_print(
                            out, f"{count} records\r  {table} table... ", newline=False
                        )
            if batch:
                _insert(model, fields, batch, dst)
                count += len(batch)
            counts[table] = count
            console_print(out, f"{count} records.")
        statements = dst_connection.ops.sequence_reset_sql(no_style(), models)
        if statements:
            with dst_connection.cursor() as cursor:
                for sql in statements:
                    cursor.execute(sql)
    return counts
