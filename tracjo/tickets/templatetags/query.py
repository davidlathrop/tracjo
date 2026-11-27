"""Template tags and filters of the custom query, the reports and the batch
modification: ``{% load query %}``.

Trac's ``query.html``, ``query_results.html``, ``report_view.html`` and
``batch_modify.html`` compute what they show with Jinja2 expressions and
macros that Django's template language cannot express (dict literals,
method calls with arguments, variables starting with an underscore). They
are the tags and filters of this library::

    {% query_form as form %}{% for clause in form.clauses %}...{% endfor %}
    <tr class="{% query_row_class result forloop.counter0 %}">
    {% ticket_context context result.id as ticket_context %}
    <tr{% report_row_attrs row cell_group %}>
"""

from django import template
from django.utils.safestring import mark_safe

from tracjo.core.resource import Resource, render_resource_link
from tracjo.utils.html import classes, styles
from tracjo.utils.presentation import htmlattr
from tracjo.utils.translation import gettext
from tracjo.web.chrome import Chrome

register = template.Library()


def _safe(value):
    if hasattr(value, "__html__"):
        return mark_safe(value.__html__())
    return value


# -- the query form (``query.html``)


def _options(field_name, options, selected_value):
    """The options of a select field, as ``(value, name, attrs)`` dicts:
    the options of the owner field are dicts with a name and a value,
    those of the other fields are strings."""
    result = []
    for option in options:
        if field_name == "owner" and isinstance(option, dict):
            name, value = option["name"], option["value"]
        else:
            name = value = option
        result.append(
            {
                "name": name,
                "attrs": {"value": value, "selected": value == selected_value},
            }
        )
    return result


@register.simple_tag(takes_context=True)
def query_form(context):
    """What the form of the query page shows, from the variables of the
    page (``clauses``, ``fields``, ``field_names``, ``modes``, ``query``,
    ``col``, ``row``, ``all_columns``, ``all_textareas``)::

        {% query_form as form %}

    ``form.clauses`` are the clauses of the filters, each with its
    ``filters`` (one per constrained field, with the ``lines`` of its
    values) and the fields that can be added to it (``add_options``);
    ``form.columns``, ``form.group_options`` and ``form.rows`` are the
    choices of columns, of grouping and of rows.
    """
    fields = context["fields"]
    field_names = context["field_names"]
    modes = context["modes"]
    query = context["query"]
    clauses = []
    for clause_num, constraints in enumerate(context.get("clauses") or [{}]):
        clause_pre = f"{clause_num:d}_"
        filters = []
        for field_name in field_names:
            if field_name not in constraints:
                continue
            field = fields[field_name]
            field_type = field.get("type")
            n_field_name = clause_pre + field_name
            constraint = constraints[field_name]
            multiline = field_type in ("select", "text", "textarea", "time")
            lines = []
            for index, value in enumerate(constraint["values"]):
                if not (multiline or index == 0):
                    continue
                line = {"index": index, "first": index == 0, "value": value}
                if field_type == "select":
                    line["options"] = _options(
                        field_name, field.get("options") or (), value
                    )
                    line["optgroups"] = [
                        {
                            "label": ogroup["label"],
                            "options": _options(field_name, ogroup["options"], value),
                        }
                        for ogroup in field.get("optgroups") or ()
                        if ogroup["options"]
                    ]
                elif field_type == "radio":
                    line["options"] = [
                        {
                            "value": option,
                            "label": option or gettext("none"),
                            "attrs": {
                                "name": n_field_name,
                                "value": option,
                                "checked": (constraint["mode"] == "")
                                == (option in constraint["values"]),
                            },
                        }
                        for option in field["options"]
                    ]
                elif field_type == "checkbox":
                    line["on_attrs"] = {
                        "name": n_field_name,
                        "checked": constraint["mode"] != "!" or value == "1",
                    }
                    line["off_attrs"] = {
                        "name": n_field_name,
                        "checked": constraint["mode"] == "!" or value != "1",
                    }
                elif field_type == "time":
                    if ".." in value:
                        start, end = value.split("..", 1)
                    else:
                        start, end = value, ""
                    format = field.get("format", "datetime")
                    line["start"] = start
                    line["end"] = end
                    line["picker"] = "date" if format == "relative" else format
                lines.append(line)
            if field_type in ("radio", "checkbox", "time"):
                mode_options = None
            else:
                mode_options = [
                    {
                        "name": mode["name"],
                        "attrs": {
                            "value": mode["value"],
                            "selected": mode["value"] == constraint["mode"],
                        },
                    }
                    for mode in modes[field_type]
                ]
            filters.append(
                {
                    "name": field_name,
                    "field": field,
                    "n_field_name": n_field_name,
                    "lines": lines,
                    "mode_options": mode_options,
                    "wide": field_type in ("radio", "checkbox", "time"),
                    "or_colspan": 1 if field_type == "time" else 2,
                }
            )
        add_options = [
            {
                "label": fields[name]["label"],
                "attrs": {
                    "value": name,
                    "disabled": fields[name]["type"] in ("radio", "checkbox", "id")
                    and name in constraints
                    and len(constraints[name]),
                },
            }
            for name in field_names
        ]
        clauses.append(
            {
                "num": clause_num,
                "next_num": clause_num + 1,
                "filters": filters,
                "add_options": add_options,
            }
        )

    selected_cols = context.get("col") or ()
    columns = [
        {
            "label": (fields.get(column) or {}).get("label", column or "none"),
            "attrs": {"value": column, "checked": column in selected_cols},
        }
        for column in context.get("all_columns") or ()
    ]
    group_options = [
        {
            "label": fields[name]["label"],
            "attrs": {"selected": name == query.group, "value": name},
        }
        for name in field_names
        if fields[name]["type"] in ("select", "radio") or name in ("owner", "reporter")
    ]
    selected_rows = context.get("row") or ()
    rows = [
        {
            "label": (fields.get(column) or {}).get("label", column or "none"),
            "attrs": {"value": column, "checked": column in selected_rows},
        }
        for column in context.get("all_textareas") or ()
    ]
    return {
        "clauses": clauses,
        "columns": columns,
        "group_options": group_options,
        "rows": rows,
    }


@register.simple_tag(takes_context=True)
def report_buttons(context):
    """What the buttons under the results of a query may do with the report
    of the query (``edit``, ``new``, ``delete``), from the permissions on
    it::

        {% report_buttons as buttons %}
    """
    request = context["request"]
    report_resource = context.get("report_resource")
    edit = bool(report_resource) and "REPORT_MODIFY" in request.perm(report_resource)
    new = "REPORT_CREATE" in request.perm("report")
    delete = bool(report_resource) and "REPORT_DELETE" in request.perm(report_resource)
    return {"edit": edit, "new": new, "delete": delete}


# -- the results of a query (``query_results.html``)


@register.simple_tag
def ticket_context(context, id):
    """The rendering context of a ticket, derived from the context of the
    page (Trac's ``context.child('ticket', result.id)``)."""
    return context.child("ticket", id)


@register.simple_tag
def child_context(context, realm, id):
    """The rendering context of a resource, derived from the context of
    the page (Trac's ``context.child(realm, id)``)."""
    return context.child(realm, id)


@register.simple_tag
def query_row_class(result, index):
    """The classes of the row of a ticket in the results: odd or even, the
    priority, and whether the ticket was added, changed or removed since
    the query was first run."""
    return classes(
        "odd" if index % 2 == 0 else "even",
        "prio" + str(result.get("_priority_value") or ""),
        added="_added" in result,
        changed="_changed" in result,
        removed="_removed" in result,
    )


@register.simple_tag
def query_header_class(header, query):
    """The classes of the header of a column: the field, and the direction
    of the order if the results are ordered by it."""
    name = header["name"]
    if query.order == name:
        name += " desc" if query.desc else " asc"
    return name


@register.simple_tag
def query_header_title(header, query):
    """The title of the link of the header of a column, which sorts by
    it."""
    if query.order == header["name"] and not query.desc:
        direction = gettext("(descending)")
    else:
        direction = gettext("(ascending)")
    return gettext(
        "Sort by %(col)s %(direction)s", col=header["label"], direction=direction
    )


@register.simple_tag
def format_emails_in(context, value):
    """Format a list of e-mail addresses in the rendering context of a
    resource (Trac's ``format_emails(ticket_context, value)``)."""
    return Chrome().format_emails(context, value)


@register.simple_tag(takes_context=True)
def realm_link(context, realm, id, format="default"):
    """Render a link to the resource of `realm` and `id` (Trac's
    ``resource_link(context, Resource(realm, id), format)``)."""
    return _safe(
        render_resource_link(context.get("context"), Resource(realm, id), format)
    )


@register.filter
def splitlines(value):
    """The lines of a text (Python's ``str.splitlines``)."""
    return value.splitlines() if value else []


@register.filter
def item(mapping, key):
    """Look up a key of a dict, which may start with an underscore and
    not be a valid template variable: ``{{ row|item:'__color__' }}``."""
    try:
        return mapping[key]
    except KeyError, TypeError:
        return None


# -- the batch modification form (``batch_modify.html``)


@register.simple_tag(takes_context=True)
def batch_fields(context):
    """The fields the batch modification may change, as ``(name, label)``
    pairs: neither the fields of the workflow nor the text areas, nor the
    reporter but for ``TICKET_ADMIN``."""
    request = context["request"]
    fields = context["fields"]
    non_modifiable_fields = (
        "id",
        "resolution",
        "status",
        "owner",
        "time",
        "changetime",
        "summary",
        "description",
    ) + (("reporter",) if "TICKET_ADMIN" not in request.perm else ())
    return [
        (name, fields[name]["label"])
        for name in context["field_names"]
        if name not in non_modifiable_fields and fields[name]["type"] != "textarea"
    ]


# -- the reports (``report_view.html``)


@register.filter
def visible_headers(header_group):
    """The headers of a group that are not hidden (Trac's ``for header in
    header_group if not header.hidden``)."""
    return [header for header in header_group if not header["hidden"]]


@register.simple_tag
def report_header_attrs(header, last):
    """The attributes of the header of a column of a report."""
    if header["asc"]:
        css_class = "asc"
    elif header["asc"] is not None:
        css_class = "desc"
    else:
        css_class = None
    return mark_safe(htmlattr({"colspan": "100" if last else None, "class": css_class}))


@register.simple_tag
def report_row_attrs(row, cell_group):
    """The attributes of a row of a report: its color, its class and its
    style, from the ``__color__``, ``__class__``, ``__style__``,
    ``__bgcolor__`` and ``__fgcolor__`` columns."""
    fullrow = len(cell_group) == 1
    color = "color" + row["__color__"] + "-" if "__color__" in row else ""
    return mark_safe(
        htmlattr(
            {
                "class": [
                    color + ("odd" if row["__idx__"] % 2 else "even"),
                    row.get("__class__"),
                ],
                "style": styles(
                    row.get("__style__"),
                    "border: none; padding: 0" if fullrow else None,
                    background=row.get("__bgcolor__"),
                    color=row.get("__fgcolor__"),
                ),
            }
        )
    )


@register.simple_tag
def report_cell(cell, cell_group):
    """What a cell of a report shows: its column without the leading and
    trailing underscores (``col``), whether it fills a row (``fullrow``)
    and the attributes of its ``td``::

        {% report_cell cell cell_group as c %}
    """
    fullrow = len(cell_group) == 1
    col = cell["header"]["col"].strip("_")
    if col == "report":
        css_class = col
    elif col in ("ticket", "id"):
        css_class = "ticket"
    elif col in ("created", "modified", "time", "date", "datetime"):
        css_class = "date"
    else:
        css_class = col
    attrs = {
        "class": ["fullrow" if fullrow else None, css_class],
        "colspan": 100 if fullrow else None,
    }
    return {"col": col, "fullrow": fullrow, "attrs": mark_safe(htmlattr(attrs))}


@register.filter
def utimestamp_datetime(value):
    """The `datetime` of a timestamp in microseconds given as text, as
    ``from_utimestamp(value|int)`` in Trac's templates."""
    from tracjo.utils.datefmt import from_utimestamp

    try:
        return from_utimestamp(int(value))
    except TypeError, ValueError:
        return from_utimestamp(0)
