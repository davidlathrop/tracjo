"""What the functional tests of the roadmap, the milestones and the ticket
administration share: the helpers of Trac's ``FunctionalTester`` they
use, which drive the browser of `tracjo.web.testing`.

Tickets are created with the models (`create_ticket`): Trac's tester
creates them through ``/newticket`` and leaves the browser on the ticket
page, which the scenarios here visit with `go_to_ticket` where they check
it.
"""

import re

from tracjo.accounts.models import User
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.tickets import models
from tracjo.tickets.testing import insert_ticket
from tracjo.web.testing import (
    random_page,
    random_sentence,
    random_unique_camel,
    random_word,
)


def permission_policies():
    """Trac's default ``[trac] permission_policies``, less the policy of the
    ticket pages while it is not there."""
    policies = [
        "DefaultWikiPolicy",
        "DefaultPermissionPolicy",
        "LegacyAttachmentPolicy",
    ]
    if any(cls.__name__ == "DefaultTicketPolicy" for cls in registry.components):
        policies.insert(1, "DefaultTicketPolicy")
    return ", ".join(policies)


#: What Trac's functional tests look for when a page is an internal error.
INTERNAL_ERROR = "<h1>Error: Internal Error</h1>"


# -- pages that are not ported yet


# -- the environment (``FunctionalTestEnvironment``)


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


def remove_config(section, name):
    config.remove(section, name)
    config.save()


def get_config(section, name):
    return config.get(section, name)


def grant_perm(username, *actions):
    for action in actions:
        PermissionSystem().grant_permission(username, action)


def revoke_perm(username, *actions):
    for action in actions:
        PermissionSystem().revoke_permission(username, action)


def login(tc, username):
    tc.client.force_login(User.objects.get_or_create(username=username)[0])


def logout(tc):
    tc.client.logout()


def add_component(name=None, owner=None):
    name = name or random_unique_camel()
    component = models.Component()
    component.name = name
    component.owner = owner
    component.insert()
    return name


def add_milestone(name=None, due=None):
    name = name or random_unique_camel()
    milestone = models.Milestone()
    milestone.name = name
    milestone.due = due
    milestone.insert()
    return name


def _add_enum(cls, name=None):
    name = name or random_unique_camel()
    enum = cls()
    enum.name = name
    enum.insert()
    return name


def add_priority(name=None):
    return _add_enum(models.Priority, name)


def add_resolution(name=None):
    return _add_enum(models.Resolution, name)


def add_severity(name=None):
    return _add_enum(models.Severity, name)


def add_ticket_type(name=None):
    return _add_enum(models.Type, name)


def add_version(name=None, time=None):
    name = name or random_unique_camel()
    version = models.Version()
    version.name = name
    version.time = time
    version.insert()
    return name


# -- the tester (``FunctionalTester``)


def go_to_front(tc):
    """Surf to the front page."""
    tc.go("/")


def go_to_admin(tc, panel_label=None):
    """Surf to the webadmin page. Continue surfing to a specific
    admin page if `panel_label` is specified."""
    go_to_front(tc)
    tc.follow(r"\bAdmin\b")
    tc.assert_url("/admin", regexp=False)
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


def go_to_roadmap(tc):
    """Surf to the roadmap page."""
    go_to_front(tc)
    tc.follow(r"\bRoadmap\b")
    tc.assert_url("/roadmap", regexp=False)


def go_to_milestone(tc, name):
    """Surf to the specified milestone page. Assumes milestone exists."""
    go_to_roadmap(tc)
    tc.follow(rf"\bMilestone:\s+{name}\b")
    tc.assert_url(f"/milestone/{name}", regexp=False)


def go_to_ticket(tc, ticket_id=None):
    """Surf to the page for the given ticket ID, or to the "New Ticket"
    page if `ticket_id` is not specified."""
    if ticket_id is None:
        return go_to_newticket(tc)
    url = f"/ticket/{ticket_id}"
    tc.go(url)
    tc.assert_url(url, regexp=False)


def go_to_newticket(tc):
    """Surf to the "New Ticket" page."""
    tc.go("/newticket")


def create_ticket(summary=None, info=None):
    """Create a ticket with the models, with a random summary if none is
    given, and return its number. See the module documentation."""
    values = {"reporter": "admin", "summary": summary or random_sentence(5)}
    values.update(info or {})
    return insert_ticket(**values).id


def close_ticket(ticket_id, resolution="fixed", author="admin"):
    """Resolve a ticket with the models, as the ``resolve`` action of the
    ticket page does."""
    ticket = models.Ticket.fetch(ticket_id)
    ticket["status"] = "closed"
    ticket["resolution"] = resolution
    ticket.save_changes(author)


def create_milestone(tc, name=None, due=None):
    """Creates the specified milestone, with a random name if none is
    provided.  Returns the name of the milestone.
    """
    if name is None:
        name = random_unique_camel()
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    values = {"name": name}
    if due:
        values["duedate"] = due
    tc.submit(formname="addmilestone", **values)
    tc.notfind(INTERNAL_ERROR)
    tc.notfind("Milestone .* already exists")
    tc.assert_url(milestone_url, regexp=False)
    tc.find(name)

    return name


def attach_file_to_milestone(
    tc, name, data=None, filename=None, description=None, replace=False
):
    """Attaches a file to the given milestone, with random content if none
    is provided.  Assumes the milestone exists.
    """
    go_to_milestone(tc, name)
    if data is None:
        data = random_page()
    if description is None:
        description = random_sentence()
    if filename is None:
        filename = random_word()

    tc.submit("attachfilebutton", "attachfile")
    tc.assert_url(f"/attachment/milestone/{name}/?action=new", regexp=False)
    form = tc.form("attachment")
    form.set_file("attachment", filename, data.encode("utf-8"))
    form.set("description", description)
    if replace:
        form.set("replace", True)
    form.submit()
    tc.assert_url(f"/attachment/milestone/{name}/", regexp=False)

    return filename


def create_component(tc, name=None, owner=None, description=None):
    """Creates the specified component, with a random camel-cased name if
    none is provided.  Returns the name."""
    if name is None:
        name = random_unique_camel()
    component_url = "/admin/ticket/components"
    tc.go(component_url)
    values = {"name": name}
    if owner is not None:
        values["owner"] = owner
    tc.submit(formname="addcomponent", **values)
    # Verify the component appears in the component list
    tc.assert_url(re.escape(component_url) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    if description is not None:
        tc.follow(rf"\b{name}\b")
        tc.submit("save", "edit", description=description)
        tc.assert_url(re.escape(component_url) + "#?$")
        tc.find("Your changes have been saved.")
        tc.notfind(INTERNAL_ERROR)
    return name


def create_enum(tc, kind, name=None):
    """Helper to create the specified enum (used for ``priority``,
    ``severity``, etc). If no name is given, a unique random word is used.
    The name is returned.
    """
    if name is None:
        name = random_unique_camel()
    enum_url = "/admin/ticket/" + kind
    tc.go(enum_url)
    tc.submit(formname="addenum", name=name)
    tc.assert_url(re.escape(enum_url) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    return name


def create_priority(tc, name=None):
    """Create a new priority enum"""
    return create_enum(tc, "priority", name)


def create_resolution(tc, name=None):
    """Create a new resolution enum"""
    return create_enum(tc, "resolution", name)


def create_severity(tc, name=None):
    """Create a new severity enum"""
    return create_enum(tc, "severity", name)


def create_type(tc, name=None):
    """Create a new ticket type enum"""
    return create_enum(tc, "type", name)


def create_version(tc, name=None, releasetime=None):
    """Create a new version.  The name defaults to a random camel-cased
    word if not provided."""
    version_admin = "/admin/ticket/versions"
    if name is None:
        name = random_unique_camel()
    tc.go(version_admin)
    values = {"name": name}
    if releasetime is not None:
        values["time"] = releasetime
    tc.submit(formname="addversion", **values)
    tc.assert_url(re.escape(version_admin) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    return name
