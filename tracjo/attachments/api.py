"""Attachment API (ported from ``trac.attachment``).

Files can be attached to the resources of other realms: wiki pages,
tickets, milestones. This module has the interfaces through which
components take part in it and the permission policy for attachments. The
attachments themselves are `tracjo.attachments.models.Attachment`, their
pages are served by `tracjo.attachments.web_ui.AttachmentModule`.

Trac's ``IAttachmentChangeListener`` is replaced by the signals of
`tracjo.attachments.signals`.
"""

import os
from abc import abstractmethod

from django.conf import settings

from tracjo.core.components import Component, ExtensionPoint, Interface
from tracjo.perm.api import IPermissionPolicy

__all__ = [
    "ATTACHMENT_REALM",
    "IAttachmentManipulator",
    "ILegacyAttachmentPolicyDelegate",
    "LegacyAttachmentPolicy",
    "get_attachments_dir",
]

#: The realm of the attachment resources. The parent of such a resource
#: is the resource the file is attached to, its id is the file name.
ATTACHMENT_REALM = "attachment"


def get_attachments_dir():
    """Absolute path to the attachments directory (Trac's
    ``env.attachments_dir``): ``files/attachments`` in the environment
    directory, ``files`` being Django's ``MEDIA_ROOT``."""
    path = os.path.join(settings.MEDIA_ROOT, "attachments")
    return os.path.normcase(os.path.realpath(path))


class IAttachmentManipulator(Interface):
    """Extension point interface for components that need to
    manipulate attachments.

    Unlike change listeners, a manipulator can reject changes being
    committed to the database."""

    def prepare_attachment(self, req, attachment, fields):
        """Not currently called, but should be provided for future
        compatibility."""

    @abstractmethod
    def validate_attachment(self, req, attachment):
        """Validate an attachment after upload but before being stored
        in Trac environment.

        Must return a list of ``(field, message)`` tuples, one for
        each problem detected. ``field`` can be any of
        ``description``, ``username``, ``filename``, ``content``, or
        `None` to indicate an overall problem with the
        attachment. Therefore, a return value of ``[]`` means
        everything is OK."""


class ILegacyAttachmentPolicyDelegate(Interface):
    """Interface that can be used by plugins to seamlessly participate
    to the legacy way of checking for attachment permissions.

    This should no longer be necessary once it becomes easier to
    setup fine-grained permissions in the default permission store.
    """

    @abstractmethod
    def check_attachment_permission(self, action, username, resource, perm):
        """Return the usual `True`/`False`/`None` security policy
        decision appropriate for the requested action on an
        attachment.

        :param action: one of ATTACHMENT_VIEW, ATTACHMENT_CREATE,
                              ATTACHMENT_DELETE
        :param username: the user string
        :param resource: the `~tracjo.core.resource.Resource` for the
                         attachment. Note that when
                         ATTACHMENT_CREATE is checked, the
                         resource ``.id`` will be `None`.
        :param perm: the permission cache for that username and resource
        """


class LegacyAttachmentPolicy(Component, IPermissionPolicy):
    """Default permission policy for the attachment system.

    Authenticated users can delete attachments they added.
    """

    delegates = ExtensionPoint(ILegacyAttachmentPolicyDelegate)

    realm = ATTACHMENT_REALM

    # IPermissionPolicy methods

    _perm_maps = {
        "ATTACHMENT_CREATE": {
            "ticket": "TICKET_APPEND",
            "wiki": "WIKI_MODIFY",
            "milestone": "MILESTONE_MODIFY",
        },
        "ATTACHMENT_VIEW": {
            "ticket": "TICKET_VIEW",
            "wiki": "WIKI_VIEW",
            "milestone": "MILESTONE_VIEW",
        },
        "ATTACHMENT_DELETE": {
            "ticket": "TICKET_ADMIN",
            "wiki": "WIKI_DELETE",
            "milestone": "MILESTONE_DELETE",
        },
    }

    def check_permission(self, action, username, resource, perm):
        perm_map = self._perm_maps.get(action)
        if not perm_map or not resource or resource.realm != self.realm:
            return None
        if not resource.parent:
            return None  # nothing can be told about an unparented attachment

        # User can delete their own attachments.
        if resource.id and username != "anonymous" and action == "ATTACHMENT_DELETE":
            from .models import Attachment

            attachment = Attachment.fetch(resource)
            if username == attachment.author:
                return True

        legacy_action = perm_map.get(resource.parent.realm)
        if legacy_action:
            decision = legacy_action in perm(resource.parent)
            if not decision:
                self.log.debug(
                    "LegacyAttachmentPolicy denied %s access to %s. User needs %s",
                    username,
                    resource,
                    legacy_action,
                )
            return decision
        else:
            for d in self.delegates:
                decision = d.check_attachment_permission(
                    action, username, resource, perm
                )
                if decision is not None:
                    return decision
        return None
