"""The ticket system: fields, custom fields, workflow actions, owners and
resources (``TicketSystemTestCase`` of ``trac/ticket/tests/api.py``)."""

from datetime import timedelta

import pytest
from django.db import transaction

from tracjo.core.config import config
from tracjo.core.resource import Resource
from tracjo.perm.api import PermissionCache, PermissionSystem
from tracjo.tickets import models as model
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import Milestone, Ticket, Version
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def env(default_data):
    """Trac's ``EnvironmentStub(default_data=True)``."""


@pytest.fixture
def perm():
    return PermissionSystem()


@pytest.fixture
def ticket_system():
    return TicketSystem()


@pytest.fixture
def req():
    return MockRequest()


def _get_actions(req, ticket_dict):
    ts = TicketSystem()
    ticket = insert_ticket(**ticket_dict)
    return ts.get_available_actions(req, Ticket.fetch(ticket.id))


def _get_ticket_field(field_name):
    fields = TicketSystem().get_ticket_fields()
    return next(i for i in fields if i["name"] == field_name)


def _log_messages(caplog):
    """The messages logged, as ``(level, message)`` tuples (Trac's
    ``env.log_messages``)."""
    return [(record.levelname, record.getMessage()) for record in caplog.records]


def test_custom_field_text():
    def add_text_field(name, format):
        config.set("ticket-custom", name, "text")
        config.set("ticket-custom", f"{name}.label", "Test")
        config.set("ticket-custom", f"{name}.value", "Foo bar")
        config.set("ticket-custom", f"{name}.format", format)

    add_text_field("test1", "plain")
    add_text_field("test2", "wiki")
    add_text_field("test3", "reference")
    add_text_field("test4", "list")

    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test1",
        "type": "text",
        "label": "Test",
        "value": "Foo bar",
        "max_size": 0,
        "order": 0,
        "format": "plain",
        "custom": True,
    }
    assert fields[1] == {
        "name": "test2",
        "type": "text",
        "label": "Test",
        "value": "Foo bar",
        "max_size": 0,
        "order": 0,
        "format": "wiki",
        "custom": True,
    }
    assert fields[2] == {
        "name": "test3",
        "type": "text",
        "label": "Test",
        "value": "Foo bar",
        "max_size": 0,
        "order": 0,
        "ticketlink_query": None,
        "format": "reference",
        "custom": True,
    }
    assert fields[3] == {
        "name": "test4",
        "type": "text",
        "label": "Test",
        "value": "Foo bar",
        "max_size": 0,
        "order": 0,
        "ticketlink_query": None,
        "format": "list",
        "custom": True,
    }


def test_custom_field_select():
    config.set("ticket-custom", "test", "select")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "1")
    config.set("ticket-custom", "test.options", "option1|option2")
    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test",
        "type": "select",
        "label": "Test",
        "value": "1",
        "options": ["option1", "option2"],
        "order": 0,
        "ticketlink_query": None,
        "custom": True,
    }


def test_custom_field_optional_select():
    config.set("ticket-custom", "test", "select")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "1")
    config.set("ticket-custom", "test.options", "|option1|option2")
    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test",
        "type": "select",
        "label": "Test",
        "value": "1",
        "options": ["option1", "option2"],
        "order": 0,
        "optional": True,
        "ticketlink_query": None,
        "custom": True,
    }


def test_custom_field_select_without_options():
    config.set("ticket-custom", "test", "select")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "1")
    fields = TicketSystem().get_custom_fields()
    assert len(fields) == 0


def test_custom_field_select_with_ticketlink_query():
    config.set("ticket-custom", "test", "select")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "1")
    config.set("ticket-custom", "test.options", "option1|option2")
    config.set("ticket-custom", "test.ticketlink_query", "?status=new")
    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test",
        "type": "select",
        "label": "Test",
        "value": "1",
        "options": ["option1", "option2"],
        "order": 0,
        "ticketlink_query": "?status=new",
        "custom": True,
    }


def test_custom_field_textarea():
    config.set("ticket-custom", "test", "textarea")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "Foo bar")
    config.set("ticket-custom", "test.rows", "4")
    config.set("ticket-custom", "test.format", "wiki")
    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test",
        "type": "textarea",
        "label": "Test",
        "value": "Foo bar",
        "height": 4,
        "order": 0,
        "max_size": 0,
        "format": "wiki",
        "custom": True,
    }


def test_description_field():
    field = _get_ticket_field("description")
    assert field == {
        "name": "description",
        "label": "Description",
        "type": "textarea",
        "format": "wiki",
    }


def test_custom_field_checkbox():
    def add_checkbox_field(name, value):
        config.set("ticket-custom", name, "checkbox")
        config.set("ticket-custom", f"{name}.value", value)

    add_checkbox_field("checkbox0", "true")
    add_checkbox_field("checkbox1", 1)
    add_checkbox_field("checkbox2", "enabled")
    add_checkbox_field("checkbox3", 0)
    add_checkbox_field("checkbox4", "tru")
    add_checkbox_field("checkbox5", "off")

    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "checkbox0",
        "type": "checkbox",
        "label": "Checkbox0",
        "value": "1",
        "order": 0,
        "ticketlink_query": None,
        "custom": True,
    }
    assert fields[1]["value"] == "1"
    assert fields[2]["value"] == "1"
    assert fields[3]["value"] == "0"
    assert fields[4]["value"] == "0"
    assert fields[5]["value"] == "0"


def test_custom_field_checkbox_with_ticketlink_query():
    config.set("ticket-custom", "checkbox0", "checkbox")
    ticketlink_query = "?status=assigned"
    config.set("ticket-custom", "checkbox0.ticketlink_query", ticketlink_query)

    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "checkbox0",
        "type": "checkbox",
        "label": "Checkbox0",
        "value": "0",
        "order": 0,
        "ticketlink_query": ticketlink_query,
        "custom": True,
    }


def test_custom_field_radio():
    def add_radio(name, value=None):
        config.set("ticket-custom", name, "radio")
        if value:
            config.set("ticket-custom", f"{name}.value", value)
        config.set("ticket-custom", f"{name}.options", "1|2|3")

    add_radio("radio0")
    add_radio("radio1", "2")

    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "radio0",
        "type": "radio",
        "label": "Radio0",
        "value": "",
        "options": ["1", "2", "3"],
        "order": 0,
        "ticketlink_query": None,
        "custom": True,
    }
    assert fields[1]["value"] == "2"


def test_custom_field_radio_with_ticketlink_query():
    config.set("ticket-custom", "radio0", "radio")
    config.set("ticket-custom", "radio0.options", "1|2|3")
    ticketlink_query = "?status=assigned"
    config.set("ticket-custom", "radio0.ticketlink_query", ticketlink_query)

    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "radio0",
        "type": "radio",
        "label": "Radio0",
        "value": "",
        "options": ["1", "2", "3"],
        "order": 0,
        "ticketlink_query": ticketlink_query,
        "custom": True,
    }


def test_custom_field_time():
    config.set("ticket-custom", "test", "time")
    config.set("ticket-custom", "test.label", "Test")
    config.set("ticket-custom", "test.value", "")
    fields = TicketSystem().get_custom_fields()
    assert fields[0] == {
        "name": "test",
        "type": "time",
        "label": "Test",
        "value": "",
        "order": 0,
        "format": "datetime",
        "custom": True,
    }


def test_custom_field_with_invalid_name(caplog):
    ticket_custom = config["ticket-custom"]
    ticket_custom.set("_field1", "text")
    ticket_custom.set("2field", "text")
    ticket_custom.set("f3%^&*", "text")
    ticket_custom.set("field4", "text")
    ticket_custom.set("FiEld5", "text")

    ts = TicketSystem()
    custom_fields = ts.custom_fields
    fields = ts.fields

    assert len(custom_fields) == 2
    assert custom_fields.by_name("field4") is not None
    assert custom_fields.by_name("field5") is not None
    assert fields.by_name("field4") is not None
    assert fields.by_name("field5") is not None
    log_messages = _log_messages(caplog)
    assert (
        "WARNING",
        'Invalid name for custom field: "_field1" (ignoring)',
    ) in log_messages
    assert (
        "WARNING",
        'Invalid name for custom field: "2field" (ignoring)',
    ) in log_messages
    assert (
        "WARNING",
        'Invalid name for custom field: "f3%^&*" (ignoring)',
    ) in log_messages


def test_custom_field_with_reserved_name(caplog):
    ticket_custom = config["ticket-custom"]
    ticket_custom.set("owner", "select")
    ticket_custom.set("owner.options", "u1|u2|u3")
    ticket_custom.set("description", "text")

    ts = TicketSystem()
    custom_fields = ts.custom_fields

    log_messages = _log_messages(caplog)
    assert (
        "WARNING",
        'Field name "owner" is a reserved name (ignoring)',
    ) in log_messages
    assert (
        "WARNING",
        'Field name "description" is a reserved name (ignoring)',
    ) in log_messages
    assert ts.fields.by_name("owner") == {
        "name": "owner",
        "label": "Owner",
        "type": "text",
    }
    assert ts.fields.by_name("description") == {
        "name": "description",
        "label": "Description",
        "type": "textarea",
        "format": "wiki",
    }
    assert custom_fields.by_name("owner") is None
    assert custom_fields.by_name("description") is None


def test_custom_field_order():
    config.set("ticket-custom", "test1", "text")
    config.set("ticket-custom", "test1.order", "2")
    config.set("ticket-custom", "test2", "text")
    config.set("ticket-custom", "test2.order", "1")
    fields = TicketSystem().get_custom_fields()
    assert fields[0]["name"] == "test2"
    assert fields[1]["name"] == "test1"


def test_custom_field_label():
    config.set("ticket-custom", "test_one", "text")
    config.set("ticket-custom", "test_two", "text")
    config.set("ticket-custom", "test_two.label", "test_2")
    fields = TicketSystem().get_custom_fields()
    assert fields[0]["label"] == "Test one"
    assert fields[1]["label"] == "test_2"


def _test_custom_field_with_enum(name, cls):
    instance = cls()
    instance.name = f"{name} 42"
    instance.insert()
    config.set("ticket-custom", name, "text")
    field = _get_ticket_field(name)
    assert not field.get("custom")

    with transaction.atomic():
        instances = list(cls.select())
        if issubclass(cls, model.AbstractEnum):
            # delete from highest to lowest to avoid re-ordering enums
            instances.sort(reverse=True, key=lambda v: int(v.value))
        for instance in instances:
            instance.delete()
    field = _get_ticket_field(name)
    assert field.get("custom")


def test_custom_field_type():
    _test_custom_field_with_enum("type", model.Type)


def test_custom_field_priority():
    _test_custom_field_with_enum("priority", model.Priority)


def test_custom_field_milestone():
    _test_custom_field_with_enum("milestone", Milestone)


def test_custom_field_component():
    _test_custom_field_with_enum("component", model.Component)


def test_custom_field_version():
    _test_custom_field_with_enum("version", Version)


def test_custom_field_severity():
    _test_custom_field_with_enum("severity", model.Severity)


def test_custom_field_resolution():
    _test_custom_field_with_enum("resolution", model.Resolution)


def test_available_actions_full_perms(perm, req):
    perm.grant_permission("anonymous", "TICKET_CREATE")
    perm.grant_permission("anonymous", "TICKET_MODIFY")
    req.perm = PermissionCache()
    assert _get_actions(req, {"status": "new"}) == [
        "leave",
        "resolve",
        "reassign",
        "accept",
    ]
    assert _get_actions(req, {"status": "assigned"}) == [
        "leave",
        "resolve",
        "reassign",
        "accept",
    ]
    assert _get_actions(req, {"status": "accepted"}) == [
        "leave",
        "resolve",
        "reassign",
        "accept",
    ]
    assert _get_actions(req, {"status": "reopened"}) == [
        "leave",
        "resolve",
        "reassign",
        "accept",
    ]
    assert _get_actions(req, {"status": "closed"}) == ["leave", "reopen"]


def test_available_actions_no_perms(req):
    req.perm = PermissionCache()
    assert _get_actions(req, {"status": "new"}) == ["leave"]
    assert _get_actions(req, {"status": "assigned"}) == ["leave"]
    assert _get_actions(req, {"status": "accepted"}) == ["leave"]
    assert _get_actions(req, {"status": "reopened"}) == ["leave"]
    assert _get_actions(req, {"status": "closed"}) == ["leave"]


def test_available_actions_create_only(perm, req):
    perm.grant_permission("anonymous", "TICKET_CREATE")
    req.perm = PermissionCache()
    assert _get_actions(req, {"status": "new"}) == ["leave"]
    assert _get_actions(req, {"status": "assigned"}) == ["leave"]
    assert _get_actions(req, {"status": "accepted"}) == ["leave"]
    assert _get_actions(req, {"status": "reopened"}) == ["leave"]
    assert _get_actions(req, {"status": "closed"}) == ["leave", "reopen"]


def test_available_actions_chgprop_only(perm, req):
    # CHGPROP is not enough for changing a ticket's state (#3289)
    perm.grant_permission("anonymous", "TICKET_CHGPROP")
    req.perm = PermissionCache()
    assert _get_actions(req, {"status": "new"}) == ["leave"]
    assert _get_actions(req, {"status": "assigned"}) == ["leave"]
    assert _get_actions(req, {"status": "accepted"}) == ["leave"]
    assert _get_actions(req, {"status": "reopened"}) == ["leave"]
    assert _get_actions(req, {"status": "closed"}) == ["leave"]


def test_get_allowed_owners_restrict_owner_false(ticket_system):
    config.set("ticket", "restrict_owner", False)
    assert ticket_system.get_allowed_owners() is None


def test_get_allowed_owners_restrict_owner_true(ticket_system, perm, insert_users):
    config.set("ticket", "restrict_owner", True)
    insert_users([("user3", None, None), ("user1", None, None)])
    perm.grant_permission("user4", "TICKET_MODIFY")
    perm.grant_permission("user3", "TICKET_MODIFY")
    perm.grant_permission("user2", "TICKET_VIEW")
    perm.grant_permission("user1", "TICKET_MODIFY")
    assert ticket_system.get_allowed_owners() == ["user1", "user3"]


def test_get_ticket_fields_version_rename(ticket_system):
    """Cached ticket fields are updated when version is renamed."""
    fields = ticket_system.get_ticket_fields()
    version_field = _get_ticket_field("version")
    v2 = Version.fetch("2.0")
    v2.name = "0.0"
    v2.update()
    updated_fields = ticket_system.get_ticket_fields()
    updated_version_field = _get_ticket_field("version")

    assert fields != updated_fields
    assert version_field["options"] == ["2.0", "1.0"]
    assert updated_version_field["options"] == ["1.0", "0.0"]


def test_get_ticket_fields_version_update_time(ticket_system):
    """Cached ticket fields are updated when version release time
    is changed.
    """
    fields = ticket_system.get_ticket_fields()
    version_field = _get_ticket_field("version")
    v1 = Version.fetch("1.0")
    v1.time = datetime_now(utc)
    v2 = Version.fetch("2.0")
    v2.time = v1.time - timedelta(seconds=1)

    v1.update()
    v2.update()
    updated_fields = ticket_system.get_ticket_fields()
    updated_version_field = _get_ticket_field("version")

    assert fields != updated_fields
    assert version_field["options"] == ["2.0", "1.0"]
    assert updated_version_field["options"] == ["1.0", "2.0"]


def test_get_ticket_fields_milestone_rename(ticket_system):
    """Cached ticket fields are updated when milestone is renamed."""
    fields = ticket_system.get_ticket_fields()
    milestone_field = _get_ticket_field("milestone")
    m2 = Milestone.fetch("milestone2")
    m2.name = "milestone5"

    m2.update()
    updated_fields = ticket_system.get_ticket_fields()
    updated_milestone_field = _get_ticket_field("milestone")

    assert fields != updated_fields
    assert milestone_field["options"] == [
        "milestone1",
        "milestone2",
        "milestone3",
        "milestone4",
    ]
    assert updated_milestone_field["options"] == [
        "milestone1",
        "milestone3",
        "milestone4",
        "milestone5",
    ]


def test_get_ticket_fields_milestone_update_completed(ticket_system):
    """Cached ticket fields are updated when milestone is completed
    date is changed.
    """
    fields = ticket_system.get_ticket_fields()
    milestone_field = _get_ticket_field("milestone")
    m2 = Milestone.fetch("milestone2")
    m2.completed = datetime_now(utc)

    m2.update()
    updated_fields = ticket_system.get_ticket_fields()
    updated_milestone_field = _get_ticket_field("milestone")

    assert fields != updated_fields
    assert milestone_field["options"] == [
        "milestone1",
        "milestone2",
        "milestone3",
        "milestone4",
    ]
    assert updated_milestone_field["options"] == [
        "milestone2",
        "milestone1",
        "milestone3",
        "milestone4",
    ]


def test_get_ticket_fields_milestone_update_due(ticket_system):
    """Cached ticket fields are updated when milestone due date is
    changed.
    """
    fields = ticket_system.get_ticket_fields()
    milestone_field = _get_ticket_field("milestone")
    m2 = Milestone.fetch("milestone2")
    m2.due = datetime_now(utc)

    m2.update()
    updated_fields = ticket_system.get_ticket_fields()
    updated_milestone_field = _get_ticket_field("milestone")

    assert fields != updated_fields
    assert milestone_field["options"] == [
        "milestone1",
        "milestone2",
        "milestone3",
        "milestone4",
    ]
    assert updated_milestone_field["options"] == [
        "milestone2",
        "milestone1",
        "milestone3",
        "milestone4",
    ]


def test_resource_exists_valid_resource_id(ticket_system):
    insert_ticket()
    r1 = Resource("ticket", 1)
    r2 = Resource("ticket", 2)

    assert ticket_system.resource_exists(r1) is True
    assert ticket_system.resource_exists(r2) is False


def test_resource_exists_invalid_resource_id(ticket_system):
    """Exception is trapped from resource with invalid id."""
    r1 = Resource("ticket", None)
    r2 = Resource("ticket", "abc")
    r3 = Resource("ticket", "2.")
    r4 = Resource("ticket", r2)

    assert ticket_system.resource_exists(r1) is False
    assert ticket_system.resource_exists(r2) is False
    assert ticket_system.resource_exists(r3) is False
    assert ticket_system.resource_exists(r4) is False
