"""Template tags and filters for the ticket pages: ``{% load ticket %}``.

Trac's ticket templates compute what they show with Jinja2 expressions
(``ticket[field.name]``, ``fields|groupattr(2, 'type', 'not_equalto',
'textarea')``, ``change.comment_history|max``...) that Django's template
language cannot express. They are the tags and filters of this library::

    {% for row in fields|box_fields|group_fields %}...{% endfor %}
    {% field_value ticket field as value %}
    {% ticket_change_data change as c %}{% if c.show_buttons %}...{% endif %}
"""

from django import template
from django.utils.safestring import mark_safe

from tracjo.core.resource import Resource
from tracjo.utils import as_int, datefmt
from tracjo.utils.html import tag
from tracjo.utils.presentation import captioned_button as _captioned_button
from tracjo.utils.presentation import groupattr, htmlattr
from tracjo.utils.text import empty
from tracjo.utils.translation import gettext
from tracjo.web.chrome import Chrome
from tracjo.web.chrome import chrome_info_script as _chrome_info_script

register = template.Library()


def _safe(value):
    if hasattr(value, "__html__"):
        return mark_safe(value.__html__())
    return value


# -- generic helpers (candidates for ``tracjo/web/templatetags/trac.py``)


@register.filter
def utimestamp(value):
    """Convert a datetime to microseconds since the epoch (Trac's
    ``to_utimestamp``)."""
    return datefmt.to_utimestamp(value)


@register.simple_tag(takes_context=True)
def chrome_info_script(context):
    """Render the scripts loading the style sheets, scripts and script data
    of the request, for a fragment of page loaded by a script (Trac's
    ``chrome_info_script(req)``)."""
    return _safe(_chrome_info_script(context["request"]))


@register.simple_tag(takes_context=True)
def captioned_button(context, symbol, text):
    """The label of a button: the symbol, followed by the translated text
    unless the user prefers symbols only (Trac's ``captioned_button``)."""
    return _captioned_button(context["request"], symbol, gettext(text))


@register.simple_tag
def warnings(messages, id="warning", close_message=True):
    """Render a list of warnings in a box, as Trac's ``jmacros.warnings``:
    ``{% warnings chrome.warnings 'trac-preview-warning' close_message=False %}``.
    """
    if not messages:
        return ""
    if len(messages) == 1:
        content = messages[0]
    else:
        content = tag.ul(tag.li(message) for message in messages)
    return _safe(
        tag.div(
            tag.a(
                tag.span(gettext("close")),
                class_="trac-close-msg",
                href="#",
                title=gettext("Hide this warning"),
            )
            if close_message
            else None,
            tag.strong(gettext("Warning:")),
            " ",
            content,
            id=id,
            class_="warning system-message",
        )
    )


# -- the ticket page


@register.simple_tag(takes_context=True)
def ticket_editor(context, ticket):
    """What the user may do on the ticket page, from the permissions on the
    ticket and the variables ``version`` and ``cnum_edit``::

        {% ticket_editor ticket as editor %}
        {% if editor.has_property_editor %}...{% endif %}

    ``can_append``, ``can_create``, ``can_modify``, ``can_edit``,
    ``only_for_admin`` and ``has_property_editor`` are the variables of
    Trac's template; ``can_attach`` tells whether to offer to attach files
    to a new ticket.
    """
    request = context["request"]
    perm = request.perm(ticket.resource)
    can_append = "TICKET_APPEND" in perm
    can_create = "TICKET_CREATE" in perm and not ticket.exists
    can_modify = "TICKET_CHGPROP" in perm
    can_edit = "TICKET_EDIT_DESCRIPTION" in perm
    version = context.get("version")
    return {
        "can_append": can_append,
        "can_create": can_create,
        "can_modify": can_modify,
        "can_edit": can_edit,
        "only_for_admin": "TICKET_ADMIN" in perm,
        "has_property_editor": not version
        and version != 0
        and not context.get("cnum_edit")
        and (can_append or can_modify or can_edit or can_create),
        "can_attach": not ticket.exists
        and "ATTACHMENT_CREATE" in request.perm(ticket.resource.child("attachment")),
    }


# -- the fields of a ticket


@register.filter
def field(ticket, name):
    """The value of a field of a ticket: ``{{ ticket|field:field.name }}``
    (Trac's ``ticket[field.name]``)."""
    return ticket[name]


@register.simple_tag
def field_value(ticket, field):
    """The value a field of a ticket has in the form: the value of an
    existing ticket, the value or the default value of a new one."""
    if ticket.exists:
        return ticket[field["name"]]
    return ticket.get_value_or_default(field["name"])


@register.filter
def property_fields(fields):
    """The fields of the property editor: those not skipped that are
    editable."""
    return [f for f in fields if not f.get("skip") and f.get("editable")]


@register.filter
def box_fields(fields):
    """The fields of the ticket box: those not skipped, but the type and
    the owner, which the box shows elsewhere."""
    return [
        f for f in fields if not f.get("skip") and f["name"] not in ("type", "owner")
    ]


@register.filter
def group_fields(fields):
    """Group fields two by two, a textarea taking a row of its own (Trac's
    ``fields|groupattr(2, 'type', 'not_equalto', 'textarea')``)."""
    return list(groupattr(fields, 2, "type", lambda t: t != "textarea"))


@register.simple_tag
def rendered_or(fields, name, default):
    """The rendering of the field `name` if there's one, otherwise
    `default` (Trac's ``'status' in fields and
    fields.by_name('status').rendered or ticket.status``)."""
    rendered = name in fields and fields.by_name(name).get("rendered")
    value = rendered or default
    return "" if value is None else _safe(value)


@register.simple_tag
def box_header_attrs(field, ticket):
    """The attributes of the header of a field in the ticket box."""
    return mark_safe(
        htmlattr(
            {
                "id": "h_" + field["name"] if field else None,
                "class": {
                    "missing": not field
                    or ("rendered" in field and not field["rendered"])
                    or not ticket[field["name"]]
                },
            }
        )
    )


@register.simple_tag(takes_context=True)
def box_people(context, ticket):
    """The reporter and the owner of the ticket in the ticket box: their
    links to queries (``reporter_link``, ``owner_link``) when they are not
    obfuscated, otherwise their names (no owner, no name)."""
    request = context["request"]
    chrome = Chrome()
    reporter = context.get("reporter_link") or chrome.authorinfo(
        request, ticket["reporter"]
    )
    owner = None
    if ticket["owner"]:
        owner = context.get("owner_link") or chrome.authorinfo(request, ticket["owner"])
    return {"reporter": _safe(reporter), "owner": _safe(owner) if owner else ""}


@register.simple_tag
def box_cell_attrs(field, row):
    """The attributes of the cell of a field in the ticket box, in a row
    of one or two fields."""
    fullrow = len(row) == 1
    return mark_safe(
        htmlattr(
            {
                "headers": "h_" + field["name"] if field else None,
                "class": "searchable"
                if field and field["name"] in ("cc", "keywords")
                else None,
                "colspan": 3 if fullrow else None,
            }
        )
    )


@register.simple_tag(takes_context=True)
def field_dateinfo(context, value, field):
    """Present the value of a time field (Trac's ``pretty_dateinfo(value,
    field.format, dateonly=field.format != 'relative')``)."""
    format = field.get("format")
    return _safe(
        Chrome().pretty_dateinfo(
            context["request"], value, format, dateonly=format != "relative"
        )
    )


# -- the changes of a ticket


@register.simple_tag
def change_attrs(change, start_time):
    """The attributes of the element holding a change in the change
    history: ``trac-new`` if the change was made after `start_time`, and
    the id of a numbered change."""
    history = change.get("comment_history") or {}
    change_date = history[max(history)]["date"] if history else None
    new = (
        change_date is not None
        and start_time is not None
        and change_date > start_time
        and "attachment" not in change["fields"]
    )
    attrs = {"class": ["change", "trac-new" if new else None]}
    if "cnum" in change:
        cnum = change["cnum"]
        attrs["id"] = f"trac-change-{cnum:d}-{datefmt.to_utimestamp(change['date'])}"
    return mark_safe(htmlattr(attrs))


@register.simple_tag(takes_context=True)
def ticket_change_data(context, change):
    """What ``ticket_change.html`` shows of a change, given the variables
    of the page (``ticket``, ``cnum_edit``, ``cnum_hist``, ``cversion``,
    ``hide_buttons``, ``edited_comment``, ``replies``)::

        {% ticket_change_data change as c %}
    """
    request = context["request"]
    ticket = context["ticket"]
    cnum = str(change.get("cnum"))
    has_cnum = "cnum" in change
    cnum_edit = context.get("cnum_edit", "")
    cnum_hist = context.get("cnum_hist", "")
    hide_buttons = context.get("hide_buttons", False)
    comment_resource = Resource("comment", cnum, parent=ticket.resource)
    can_edit_comment = "TICKET_EDIT_COMMENT" in request.perm(comment_resource)
    show_editor = can_edit_comment and cnum == cnum_edit
    show_history = cnum == cnum_hist
    history = change.get("comment_history") or {}
    max_version = max(history, default=0)
    if show_history:
        comment_version = as_int(context.get("cversion"), max_version, 0, max_version)
    else:
        comment_version = max_version
    edited_comment = context.get("edited_comment")
    replies = context.get("replies") or {}
    return {
        "cnum": cnum,
        "has_cnum": has_cnum,
        "replies": replies.get(cnum, []) if has_cnum else [],
        "can_edit_comment": can_edit_comment,
        "show_editor": show_editor,
        "show_history": show_history,
        "show_buttons": not hide_buttons
        and not show_editor
        and comment_version == max_version,
        "max_version": max_version,
        "comment_version": comment_version,
        "previous_version": comment_version - 1,
        "next_version": comment_version + 1,
        "shade": comment_version != max_version,
        "version": history.get(comment_version, {}),
        "editing": cnum == cnum_edit,
        "edit_text": edited_comment
        if edited_comment is not None
        else change.get("comment"),
        "edited": not show_editor and len(history) > 1,
        "fields": sorted(
            change.get("fields", {}).items(), key=lambda item: item[1]["label"]
        ),
    }


@register.simple_tag
def revert_value(ticket, name, field):
    """The value a field changed by the user goes back to when the change
    is reverted (the text of the "revert" button)."""
    if "cc_update" in field:
        return "0"
    old = field.get("old")
    return ticket.get_default(name) if old is empty else old


@register.filter
def em(value):
    """``<em>value</em>`` as plain text, to be escaped as a whole (Trac's
    ``'<em>%s</em>'|format(value)``)."""
    return f"<em>{value}</em>"
