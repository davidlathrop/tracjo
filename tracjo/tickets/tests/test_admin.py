"""The administration panels of the ticket system
(``trac/ticket/tests/admin.py``).

Where Trac's panels raise ``RequestDone`` after a redirect, Tracjo's return
the redirect. The tests after ``test_remove_default_version`` have no
counterpart in Trac's.
"""

import pytest
from django.http import HttpResponseRedirect

from tracjo.admin.web_ui import AdminModule
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceExistsError, ResourceNotFound
from tracjo.perm.api import PermissionDenied, PermissionSystem
from tracjo.tickets.admin import (
    ComponentAdminPanel,
    MilestoneAdminPanel,
    PriorityAdminPanel,
    ResolutionAdminPanel,
    SeverityAdminPanel,
    TicketTypeAdminPanel,
    VersionAdminPanel,
)
from tracjo.tickets.models import (
    Component,
    Milestone,
    Priority,
    Resolution,
    Severity,
    Ticket,
    Type,
    Version,
)
from tracjo.tickets.testing import insert_ticket
from tracjo.web.testing import MockPerm, MockRequest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("default_data")]


def notices(req):
    return [str(notice) for notice in req.chrome["notices"]]


def warnings(req):
    return [str(warning) for warning in req.chrome["warnings"]]


def mock_request(**kwargs):
    """A request of an anonymous user who has every permission, as Trac's
    ``MockRequest`` is without ``authname``."""
    req = MockRequest(**kwargs)
    req.perm = MockPerm()
    return req


def assert_redirect(response):
    assert isinstance(response, HttpResponseRedirect)
    return response


# -- ComponentAdminPanelTestCase


def test_add_component():
    cap = ComponentAdminPanel()
    name, owner = "component3", "user3"
    req = mock_request(method="POST", args={"name": name, "owner": owner, "add": True})

    with pytest.raises(ResourceNotFound):
        Component.fetch(name)
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    component = Component.fetch(name)
    assert component.name == name
    assert component.owner == owner

    req = mock_request(
        method="POST", args={"name": " component3 ", "owner": owner, "add": True}
    )
    with pytest.raises(ResourceExistsError) as cm:
        cap.render_admin_panel(req, "ticket", "component", None)
    assert 'Component "component3" already exists' in str(cm.value)


def test_add_component_with_spaces():
    cap = ComponentAdminPanel()
    name = "comp on ent 4"
    with pytest.raises(ResourceNotFound):
        Component.fetch(name)
    req = mock_request(
        method="POST",
        args={"name": " comp \t on \t ent \t 4 ", "owner": "user4", "add": True},
    )
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    assert 'The component "comp on ent 4" has been added.' in notices(req)
    component = Component.fetch(name)
    assert component.name == name
    with pytest.raises(ResourceExistsError) as cm:
        cap.render_admin_panel(req, "ticket", "component", None)
    assert 'Component "comp on ent 4" already exists' in str(cm.value)


def test_save_component():
    cap = ComponentAdminPanel()
    old_name = "component2"
    old_owner = "somebody"
    new_name = "comp on ent 2"
    new_owner = "user2"
    component = Component.fetch(old_name)
    assert component.name == old_name
    assert component.owner == old_owner

    req = mock_request(
        method="POST", args={"name": " component1 ", "owner": "somebody", "save": True}
    )
    with pytest.raises(ResourceExistsError) as cm:
        cap.render_admin_panel(req, "ticket", "component", old_name)
    assert 'Component "component1" already exists' in str(cm.value)

    req = mock_request(
        method="POST",
        args={"name": " comp \t on \t ent \t 2 ", "owner": new_owner, "save": True},
    )
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", old_name))
    assert "Your changes have been saved." in notices(req)

    component = Component.fetch(new_name)
    assert component.name == new_name
    assert component.owner == new_owner
    with pytest.raises(ResourceNotFound):
        cap.render_admin_panel(req, "ticket", "component", old_name)
    with pytest.raises(ResourceNotFound):
        Component.fetch(old_name)


def test_remove_component():
    cap = ComponentAdminPanel()
    name = "component2"
    req = mock_request(method="POST", args={"sel": name, "remove": True})

    component = Component.fetch(name)
    assert component.name == name
    assert component.owner == "somebody"
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    with pytest.raises(ResourceNotFound):
        Component.fetch(name)


def test_remove_multiple_components():
    cap = ComponentAdminPanel()
    names = ["component1", "component2"]
    req = mock_request(method="POST", args={"sel": names, "remove": True})

    for name in names:
        component = Component.fetch(name)
        assert component.name == name
        assert component.owner == "somebody"
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    for name in names:
        with pytest.raises(ResourceNotFound):
            Component.fetch(name)


def test_set_default_component():
    name = "component2"
    config_key = "default_component"
    cap = ComponentAdminPanel()

    req = mock_request(method="POST", args={"default": name, "apply": True})
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", config_key) == name


def test_remove_default_component():
    name = "component2"
    cap = ComponentAdminPanel()
    config_key = "default_component"
    config.set("ticket", config_key, name)

    req = mock_request(method="POST", args={"sel": name, "remove": True})
    assert_redirect(cap.render_admin_panel(req, "ticket", "component", None))
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", config_key) == ""


# -- MilestoneAdminPanelTestCase


def test_add_milestone():
    name = "milestone5"
    map = MilestoneAdminPanel()
    req = mock_request(method="POST", args={"name": name, "add": True})

    with pytest.raises(ResourceNotFound):
        Milestone.fetch(name)
    assert_redirect(map.render_admin_panel(req, "ticket", "milestone", None))
    milestone = Milestone.fetch(name)
    assert milestone.name == name


def test_add_milestone_with_spaces():
    name = "mile stone 5"
    map = MilestoneAdminPanel()
    req = mock_request(
        method="POST", args={"name": " mile \t stone \t 5 ", "add": True}
    )

    with pytest.raises(ResourceNotFound):
        Milestone.fetch(name)
    assert_redirect(map.render_admin_panel(req, "ticket", "milestone", None))
    assert 'The milestone "mile stone 5" has been added.' in notices(req)
    milestone = Milestone.fetch(name)
    assert milestone.name == name

    with pytest.raises(ResourceExistsError) as cm:
        map.render_admin_panel(req, "ticket", "milestone", None)
    assert 'Milestone "mile stone 5" already exists' in str(cm.value)


def test_save_milestone():
    map = MilestoneAdminPanel()
    old_name = "milestone2"
    new_name = "mile stone 6"
    milestone = Milestone.fetch(old_name)
    assert milestone.name == old_name

    req = mock_request(method="POST", args={"name": " milestone1 ", "save": True})
    with pytest.raises(ResourceExistsError) as cm:
        map.render_admin_panel(req, "ticket", "milestone", old_name)
    assert 'Milestone "milestone1" already exists' in str(cm.value)

    req = mock_request(
        method="POST", args={"name": " mile \t stone \t 6 ", "save": True}
    )
    assert_redirect(map.render_admin_panel(req, "ticket", "milestone", old_name))
    assert "Your changes have been saved." in notices(req)

    milestone = Milestone.fetch(new_name)
    assert milestone.name == new_name
    with pytest.raises(ResourceNotFound):
        map.render_admin_panel(req, "ticket", "milestone", old_name)
    with pytest.raises(ResourceNotFound):
        Milestone.fetch(old_name)


def test_set_default_milestone():
    """Set default milestone."""
    name = "milestone2"
    config_key = "default_milestone"
    PermissionSystem().grant_permission("user1", "TICKET_ADMIN")
    req = MockRequest(
        authname="user1", method="POST", args={"ticket_default": name, "apply": True}
    )

    assert config.get("ticket", config_key) == ""
    assert_redirect(
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestone", None)
    )
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", config_key) == name


def test_set_default_milestone_requires_ticket_admin():
    """Setting default milestone requires TICKET_ADMIN."""
    PermissionSystem().grant_permission("user1", "MILESTONE_ADMIN")
    req = MockRequest(
        authname="user1",
        method="POST",
        args={"ticket_default": "milestone1", "apply": True},
    )

    assert "TICKET_ADMIN" not in req.perm
    with pytest.raises(PermissionDenied):
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestone", None)


def test_set_default_retarget_to():
    """Set default retarget milestone."""
    name = "milestone2"
    config_key = "default_retarget_to"
    PermissionSystem().grant_permission("user1", "TICKET_ADMIN")
    req = MockRequest(
        authname="user1", method="POST", args={"retarget_default": name, "apply": True}
    )

    assert config.get("ticket", config_key) == ""
    assert_redirect(
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestone", None)
    )
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("milestone", config_key) == name


def test_set_default_retarget_to_requires_ticket_admin():
    """Setting default retarget milestone requires TICKET_ADMIN."""
    PermissionSystem().grant_permission("user1", "MILESTONE_ADMIN")
    req = MockRequest(
        authname="user1",
        method="POST",
        args={"retarget_to": "milestone1", "apply": True},
    )

    assert "TICKET_ADMIN" not in req.perm
    with pytest.raises(PermissionDenied):
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestone", None)


def test_remove_default_milestone():
    name = "milestone2"
    map = MilestoneAdminPanel()
    config.set("ticket", "default_milestone", "milestone2")
    config.set("milestone", "default_retarget_to", "milestone2")

    req = mock_request(method="POST", args={"sel": name, "remove": True})
    assert_redirect(map.render_admin_panel(req, "ticket", "milestone", None))

    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", "default_milestone") == ""
    assert config.get("milestone", "default_retarget_to") == ""


def test_default_view():
    panel = MilestoneAdminPanel()
    req = mock_request()
    template, data = panel.render_admin_panel(req, "ticket", "milestone", None)
    assert template == "admin_milestones.html"
    assert data["view"] == "list"
    assert data["query_href"]("blah") == "/query?group=status&milestone=blah"


def test_user_with_milestone_admin_can_view():
    """User with MILESTONE_ADMIN can view."""
    PermissionSystem().grant_permission("user1", "MILESTONE_ADMIN")
    req = MockRequest(authname="user1")
    rv = MilestoneAdminPanel().get_admin_panels(req)
    assert list(rv) == [("ticket", "Ticket System", "milestones", "Milestones")]


def test_user_with_ticket_admin_can_view():
    """User with MILESTONE_VIEW and TICKET_ADMIN can view."""
    PermissionSystem().grant_permission("user1", "TICKET_ADMIN")
    req = MockRequest(authname="user1")
    rv = MilestoneAdminPanel().get_admin_panels(req)
    assert list(rv) == [("ticket", "Ticket System", "milestones", "Milestones")]


def test_user_without_milestone_or_ticket_admin_cannot_view():
    """User without MILESTONE_ADMIN or TICKET_ADMIN cannot view."""
    req = MockRequest(authname="user1")
    rv = MilestoneAdminPanel().get_admin_panels(req)
    assert list(rv) == []


def test_complete_milestone_no_retarget():
    name = "milestone1"
    insert_ticket(summary="Ticket 1", milestone=name)
    insert_ticket(summary="Ticket 2", milestone=name)
    ps = PermissionSystem()
    ps.grant_permission("user1", "TICKET_ADMIN")
    ps.grant_permission("user1", "MILESTONE_MODIFY")
    req = MockRequest(
        authname="user1",
        method="POST",
        path_info=f"/admin/ticket/milestones/{name}",
        args=dict(
            action="edit",
            save="Submit changes",
            name=name,
            description="",
            comment="",
            completed="on",
            completeddate="May 20, 2020, 9:07:52 PM",
        ),
    )

    response = AdminModule().process_request(req, "ticket", "milestones", name)

    assert notices(req) == ["Your changes have been saved."]
    assert warnings(req) == []
    assert_redirect(response)
    assert response.url == "/admin/ticket/milestones"
    assert Milestone.fetch(name).is_completed
    assert Ticket.fetch(1)["milestone"] == name
    assert Ticket.fetch(2)["milestone"] == name


def test_complete_milestone_retarget_tickets():
    name = "milestone1"
    target = "milestone2"
    insert_ticket(summary="Ticket 1", milestone=name)
    insert_ticket(summary="Ticket 2", milestone=name)
    ps = PermissionSystem()
    ps.grant_permission("user1", "TICKET_ADMIN")
    ps.grant_permission("user1", "MILESTONE_MODIFY")
    req = MockRequest(
        authname="user1",
        method="POST",
        path_info=f"/admin/ticket/milestones/{name}",
        args=dict(
            action="edit",
            save="Submit changes",
            name=name,
            description="",
            retarget="on",
            target=target,
            comment="",
            completed="on",
            completeddate="May 20, 2020, 9:07:52 PM",
        ),
    )

    response = AdminModule().process_request(req, "ticket", "milestones", name)

    assert notices(req) == [
        'The open tickets associated with milestone "milestone1" '
        'have been retargeted to milestone "milestone2".',
        "Your changes have been saved.",
    ]
    assert warnings(req) == []
    assert_redirect(response)
    assert response.url == "/admin/ticket/milestones"
    assert Milestone.fetch(name).is_completed
    assert Ticket.fetch(1)["milestone"] == target
    assert Ticket.fetch(2)["milestone"] == target


# -- AbstractEnumTestCase


class EnumPanelTester:
    """What Trac's ``AbstractEnumTestCase`` does, for one enum panel."""

    def __init__(self, admin, type, type_name, cls):
        self.admin = admin
        self.type = type
        self.type_name = type_name
        self.cls = cls

    def add(self, name, norm_name=None):
        if norm_name is None:
            norm_name = name
        req = mock_request(method="POST", args={"name": name, "add": True})

        with pytest.raises(ResourceNotFound):
            self.cls.fetch(norm_name)
        assert_redirect(self.admin.render_admin_panel(req, "ticket", self.type, None))
        assert f'The {self.type_name} value "{norm_name}" has been added.' in notices(
            req
        )
        item = self.cls.fetch(norm_name)
        assert item.name == norm_name

    def add_non_unique(self, name, norm_name=None):
        if norm_name is None:
            norm_name = name
        req = mock_request(method="POST", args={"name": name, "add": True})

        with pytest.raises(ResourceExistsError) as cm:
            self.admin.render_admin_panel(req, "ticket", self.type, None)
        assert f'{self.type_name} value "{norm_name}" already exists' in str(cm.value)

    def save(self, old_name, name, norm_name=None):
        if norm_name is None:
            norm_name = name
        req = mock_request(method="POST", args={"name": name, "save": True})

        assert_redirect(
            self.admin.render_admin_panel(req, "ticket", self.type, old_name)
        )
        item = self.cls.fetch(norm_name)
        assert item.name == norm_name

    def save_non_unique(self, old_name, name, norm_name=None):
        if norm_name is None:
            norm_name = name
        req = mock_request(method="POST", args={"name": name, "save": True})
        with pytest.raises(ResourceExistsError) as cm:
            self.admin.render_admin_panel(req, "ticket", self.type, old_name)
        assert f'value "{norm_name}" already exists' in str(cm.value)

    def set_default(self, name):
        config_key = "default_" + self.type
        args = {"default": name, "apply": True}
        for item in self.cls.select():
            args["value_" + str(item.value)] = str(item.value)
        req = mock_request(method="POST", args=args)

        assert_redirect(self.admin.render_admin_panel(req, "ticket", self.type, None))
        assert "Your changes have been saved." in notices(req)
        assert warnings(req) == []
        assert config.get("ticket", config_key) == name

    def remove_default(self, name):
        config_key = "default_" + self.type
        config.set("ticket", config_key, name)

        req = mock_request(method="POST", args={"sel": name, "remove": True})

        assert_redirect(self.admin.render_admin_panel(req, "ticket", self.type, None))
        assert f"The selected {self.type_name} values have been removed." in notices(
            req
        )
        assert warnings(req) == []
        assert config.get("ticket", config_key) == ""

    def edit_description(self, name):
        description = "the edit"
        req = mock_request(
            method="POST",
            path_info=f"/admin/ticket/{self.type}/{name}",
            args={"name": name, "description": description, "save": True},
        )

        assert len(list(self.admin.get_admin_panels(req))) == 1
        assert_redirect(self.admin.render_admin_panel(req, "ticket", self.type, name))

        assert "Your changes have been saved" in str(notices(req))
        assert self.cls.fetch(name).description == description


def insert_severity(name):
    s = Severity()
    s.name = name
    s.insert()


# -- PriorityAdminPanelTestCase


@pytest.fixture
def priority():
    return EnumPanelTester(PriorityAdminPanel(), "priority", "Priority", Priority)


def test_add_priority(priority):
    priority.add("priority 1")
    priority.add(" prio \t rity \t 2 ", "prio rity 2")
    priority.add_non_unique("critical")
    priority.add_non_unique(" priority \t 1 ", "priority 1")


def test_save_priority(priority):
    priority.save("critical", "critical!!")
    priority.save("critical!!", " crit \t ical ", "crit ical")
    priority.save_non_unique("crit ical", "blocker")
    priority.save_non_unique("blocker", " crit \t ical ", "crit ical")


def test_set_default_priority(priority):
    priority.set_default("critical")


def test_remove_default_priority(priority):
    priority.remove_default("critical")


def test_priority_edit_description(priority):
    """``test_edit_description`` of ``PriorityAdminPanelTestCase``."""
    priority.edit_description("critical")


# -- ResolutionAdminPanelTestCase


@pytest.fixture
def resolution():
    return EnumPanelTester(
        ResolutionAdminPanel(), "resolution", "Resolution", Resolution
    )


def test_add_resolution(resolution):
    resolution.add("resolution 1")
    resolution.add(" resol \t ution 2 ", "resol ution 2")
    resolution.add_non_unique("fixed")
    resolution.add_non_unique(" resolution \t 1 ", "resolution 1")


def test_save_resolution(resolution):
    resolution.save("invalid", "invalid!!")
    resolution.save("invalid!!", " in \t valid ", "in valid")
    resolution.save_non_unique("wontfix", "fixed")
    resolution.save_non_unique("wontfix", " in \t valid ", "in valid")


def test_set_default_resolution(resolution):
    resolution.set_default("invalid")


def test_remove_default_resolution(resolution):
    resolution.remove_default("invalid")


def test_resolution_edit_description(resolution):
    """``test_edit_description`` of ``ResolutionAdminPanelTestCase``."""
    resolution.edit_description("invalid")


# -- SeverityAdminPanelTestCase


@pytest.fixture
def severity():
    return EnumPanelTester(SeverityAdminPanel(), "severity", "Severity", Severity)


def test_save_severity(severity):
    insert_severity("severity 1")
    insert_severity("severity 2")
    insert_severity("severity 3")
    insert_severity("severity 4")
    severity.save("severity 1", "severity 42")
    severity.save("severity 2", " severity \t z ", "severity z")
    severity.save_non_unique("severity 3", "severity 4")
    severity.save_non_unique("severity 4", " severity \t 3 ", "severity 3")


def test_add_severity(severity):
    """Trac's class defines ``test_add_severity`` twice: the second
    definition, which is this one, replaces the first."""
    severity.add("severity 1")


def test_set_default_severity(severity):
    insert_severity("severity 1")
    severity.set_default("severity 1")


def test_remove_default_severity(severity):
    insert_severity("severity 1")
    severity.remove_default("severity 1")


def test_severity_edit_description(severity):
    """``test_edit_description`` of ``SeverityAdminPanelTestCase``."""
    insert_severity("severity 1")
    severity.edit_description("severity 1")


# -- TicketTypeAdminPanelTestCase


@pytest.fixture
def ticket_type():
    return EnumPanelTester(TicketTypeAdminPanel(), "type", "Ticket Type", Type)


def test_add_type(ticket_type):
    ticket_type.add("improvement")
    ticket_type.add(" new \t feature ", "new feature")
    ticket_type.add_non_unique("task")
    ticket_type.add_non_unique(" new \t feature ", "new feature")


def test_save_type(ticket_type):
    """``test_save_severity`` of ``TicketTypeAdminPanelTestCase``."""
    ticket_type.save("defect", "bug")
    ticket_type.save("task", " new \t task ", "new task")
    ticket_type.save_non_unique("bug", "enhancement")
    ticket_type.save_non_unique("bug", " new \t task ", "new task")


def test_set_default_type(ticket_type):
    ticket_type.set_default("task")


def test_remove_default_type(ticket_type):
    ticket_type.remove_default("task")


def test_type_edit_description(ticket_type):
    """``test_edit_description`` of ``TicketTypeAdminPanelTestCase``."""
    ticket_type.edit_description("task")


# -- VersionAdminPanelTestCase


def test_add_version():
    name = "3.0"
    ap = VersionAdminPanel()
    req = mock_request(method="POST", args={"name": name, "add": True})

    with pytest.raises(ResourceNotFound):
        Version.fetch(name)
    assert_redirect(ap.render_admin_panel(req, "ticket", "version", None))
    version = Version.fetch(name)
    assert version.name == name


def test_add_version_with_spaces():
    name = "4.0 dev"
    ap = VersionAdminPanel()
    req = mock_request(method="POST", args={"name": " 4.0 \t dev ", "add": True})

    with pytest.raises(ResourceNotFound):
        Version.fetch(name)
    assert_redirect(ap.render_admin_panel(req, "ticket", "version", None))
    assert 'The version "4.0 dev" has been added.' in notices(req)
    version = Version.fetch(name)
    assert version.name == name

    with pytest.raises(ResourceExistsError) as cm:
        ap.render_admin_panel(req, "ticket", "version", None)
    assert 'Version "4.0 dev" already exists' in str(cm.value)


def test_save_version():
    ap = VersionAdminPanel()
    old_name = "2.0"
    new_name = "4.0 dev"
    version = Version.fetch(old_name)
    assert version.name == old_name

    req = mock_request(method="POST", args={"name": " 1.0 ", "save": True})
    with pytest.raises(ResourceExistsError) as cm:
        ap.render_admin_panel(req, "ticket", "version", old_name)
    assert 'Version "1.0" already exists' in str(cm.value)

    req = mock_request(method="POST", args={"name": " 4.0 \t dev ", "save": True})
    assert_redirect(ap.render_admin_panel(req, "ticket", "version", old_name))
    assert "Your changes have been saved." in notices(req)

    version = Version.fetch(new_name)
    assert version.name == new_name
    with pytest.raises(ResourceNotFound):
        ap.render_admin_panel(req, "ticket", "version", old_name)
    with pytest.raises(ResourceNotFound):
        Version.fetch(old_name)


def test_set_default_version():
    name = "1.0"
    ap = VersionAdminPanel()
    config_key = "default_version"
    req = mock_request(method="POST", args={"default": name, "apply": True})

    assert_redirect(ap.render_admin_panel(req, "ticket", "version", None))
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", config_key) == name


def test_remove_default_version():
    name = "1.0"
    ap = VersionAdminPanel()
    config_key = "default_version"
    config.set("ticket", config_key, name)

    req = mock_request(method="POST", args={"sel": name, "remove": True})
    assert_redirect(ap.render_admin_panel(req, "ticket", "version", None))
    assert "Your changes have been saved." in notices(req)
    assert warnings(req) == []
    assert config.get("ticket", config_key) == ""


# -- beyond Trac's tests


def test_panels_of_the_ticket_system():
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    req = MockRequest(authname="admin")
    panels, _providers = AdminModule()._get_panels(req)
    # in the order of the tabs: the one of the page ids
    panels.sort(key=lambda panel: panel[::2])
    assert [panel for panel in panels if panel[0] == "ticket"] == [
        ("ticket", "Ticket System", "components", "Components"),
        ("ticket", "Ticket System", "milestones", "Milestones"),
        ("ticket", "Ticket System", "priority", "Priorities"),
        ("ticket", "Ticket System", "resolution", "Resolutions"),
        ("ticket", "Ticket System", "severity", "Severities"),
        ("ticket", "Ticket System", "type", "Ticket Types"),
        ("ticket", "Ticket System", "versions", "Versions"),
    ]


def test_remove_no_selected_item():
    for panel, message in (
        (ComponentAdminPanel(), "No component selected"),
        (MilestoneAdminPanel(), "No milestone selected"),
        (VersionAdminPanel(), "No version selected"),
        (PriorityAdminPanel(), "No priority selected"),
    ):
        req = mock_request(method="POST", args={"remove": True})
        with pytest.raises(TracError, match=message):
            panel.render_admin_panel(req, "ticket", panel._type, None)


def test_renumber_enums():
    req = mock_request(
        method="POST",
        args={"apply": True, "value_1": "2", "value_2": "1", "value_3": "3"}
        | {"value_4": "4", "value_5": "5"},
    )
    assert_redirect(
        PriorityAdminPanel().render_admin_panel(req, "ticket", "priority", None)
    )
    assert notices(req) == ["Your changes have been saved."]
    assert [p.name for p in Priority.select()][:2] == ["critical", "blocker"]


def test_renumber_enums_with_duplicates():
    req = mock_request(
        method="POST",
        args={"apply": True, "value_1": "2", "value_2": "2", "value_3": "3"}
        | {"value_4": "4", "value_5": "5"},
    )
    with pytest.raises(TracError, match="Order numbers must be unique"):
        PriorityAdminPanel().render_admin_panel(req, "ticket", "priority", None)


def test_clear_defaults():
    config.set("ticket", "default_milestone", "milestone1")
    config.set("milestone", "default_retarget_to", "milestone2")
    config.set("ticket", "default_priority", "critical")
    req = mock_request(method="POST", args={"clear": True})
    assert_redirect(
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestones", None)
    )
    req = mock_request(method="POST", args={"clear": True})
    assert_redirect(
        PriorityAdminPanel().render_admin_panel(req, "ticket", "priority", None)
    )
    assert config.get("ticket", "default_milestone") == ""
    assert config.get("milestone", "default_retarget_to") == ""
    assert config.get("ticket", "default_priority") == ""


def test_remove_milestone_retargets_its_tickets():
    insert_ticket(milestone="milestone1")
    PermissionSystem().grant_permission("joe", "MILESTONE_ADMIN")
    req = MockRequest(
        authname="joe", method="POST", args={"sel": "milestone1", "remove": True}
    )
    assert_redirect(
        MilestoneAdminPanel().render_admin_panel(req, "ticket", "milestones", None)
    )
    ticket = Ticket.fetch(1)
    assert ticket["milestone"] == ""
    change = ticket.get_change(cnum=1)
    assert change["author"] == "joe"
    assert change["fields"]["comment"]["new"] == "Milestone deleted"


def test_milestone_detail_is_read_only_without_milestone_modify():
    PermissionSystem().grant_permission("user", "TICKET_ADMIN")
    req = MockRequest(authname="user")
    template, data = MilestoneAdminPanel().render_admin_panel(
        req, "ticket", "milestones", "milestone1"
    )
    assert template == "admin_milestones.html"
    assert data["view"] == "detail"
    assert data["can_modify"] is False
