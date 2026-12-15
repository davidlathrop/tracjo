"""The tools for the files attached to tickets, wiki pages and milestones."""

import base64
import binascii
from typing import Annotated, Literal

from django.core.files.uploadedfile import SimpleUploadedFile

from tracjo.attachments.models import Attachment
from tracjo.attachments.web_ui import AttachmentModule
from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource
from tracjo.mimeview.api import Mimeview, ct_mimetype

from ..api import IMcpToolProvider, ToolResult, iso, mcp_tool

__all__ = ["AttachmentTools", "attachment_data", "attachment_list", "file_contents"]

#: The size of the largest file that is sent to applications, in bytes.
MAX_FILE_SIZE = 5 * 1024 * 1024

#: The images that models can look at.
IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})

Realm = Annotated[
    Literal["ticket", "wiki", "milestone"], "What the file is attached to."
]
Parent = Annotated[
    str, "Number of the ticket, or name of the wiki page or of the milestone."
]
Filename = Annotated[str, "Name of the file.", {"minLength": 1}]


def attachment_data(ctx, attachment):
    return {
        "filename": attachment.filename,
        "size": attachment.size,
        "description": attachment.description or "",
        "author": ctx.author(attachment.author, attachment.resource),
        "date": iso(attachment.date),
    }


def attachment_list(ctx, realm, parent):
    """Describe the attachments of something that the user may view."""
    return [
        attachment_data(ctx, attachment)
        for attachment in Attachment.select(realm, parent)
        if "ATTACHMENT_VIEW" in ctx.perm(attachment.resource)
    ]


def fetch_attachment(ctx, realm, parent, filename):
    resource = Resource(realm, parent).child("attachment", filename)
    ctx.perm(resource).require("ATTACHMENT_VIEW")
    return Attachment.fetch(resource)


def file_contents(uri, filename, content, mimetype=None):
    """Return the content of a file as MCP gives them: text, or else data in
    base 64."""
    mimeview = Mimeview()
    if not mimetype or mimetype == "application/octet-stream":
        mimetype = mimeview.get_mimetype(filename, content)
    result = {
        "uri": uri,
        "mimeType": ct_mimetype(mimetype or "") or "application/octet-stream",
    }
    if mimeview.is_binary(mimetype, filename, content):
        result["blob"] = base64.b64encode(content).decode()
    else:
        result["text"] = mimeview.to_unicode(content, mimetype)
        if result["mimeType"] == "application/octet-stream":
            result["mimeType"] = "text/plain"
    return result


def read_attachment(attachment):
    if attachment.size > MAX_FILE_SIZE:
        raise TracError(f"The file is too large to be sent: {attachment.size} bytes.")
    with attachment.open() as fileobj:
        return fileobj.read()


class AttachmentTools(Component, IMcpToolProvider):
    """MCP tools to read and attach files."""

    mcp_module = AttachmentModule

    @mcp_tool("Read an attachment")
    def get_attachment(self, ctx, realm: Realm, parent: Parent, filename: Filename):
        """Get a file attached to a ticket, a wiki page or a milestone: its
        text, the image, or other data. The names of the files are given by
        get_ticket, get_wiki_page and get_milestone."""
        from ..resources import attachment_uri

        attachment = fetch_attachment(ctx, realm, parent, filename)
        content = file_contents(
            attachment_uri(realm, parent, filename),
            filename,
            read_attachment(attachment),
        )
        data = attachment_data(ctx, attachment)
        mimetype = content["mimeType"]
        data["mimetype"] = mimetype
        if "text" in content:
            return {**data, "text": content["text"]}
        if mimetype in IMAGE_TYPES:
            block = {"type": "image", "data": content["blob"], "mimeType": mimetype}
        else:
            block = {"type": "resource", "resource": content}
        return ToolResult([block], data)

    @mcp_tool("Attach a file", scope="write")
    def add_attachment(
        self,
        ctx,
        realm: Realm,
        parent: Parent,
        filename: Filename,
        content: Annotated[str, "The content of the file."],
        encoding: Annotated[
            Literal["text", "base64"], "How the content is given."
        ] = "text",
        description: Annotated[str, "Short description of the file."] = "",
        replace: Annotated[
            bool, "Replace the file of that name, instead of adding a number to it."
        ] = False,
    ):
        """Attach a file to a ticket, a wiki page or a milestone."""
        if encoding == "base64":
            try:
                data = base64.b64decode(content, validate=True)
            except (binascii.Error, ValueError) as e:
                raise TracError("The content is not valid base 64 data.") from e
        else:
            data = content.encode()
        before = set(
            Attachment.objects.filter(parent_realm=realm, parent_id=parent).values_list(
                "pk", flat=True
            )
        )
        ctx.submit(
            AttachmentModule().process_request,
            files={"attachment": SimpleUploadedFile(filename, data)},
            action="new",
            realm=realm,
            path=parent,
            description=description,
            replace="on" if replace else None,
        )
        added = Attachment.objects.filter(parent_realm=realm, parent_id=parent)
        return attachment_data(ctx, added.exclude(pk__in=before).latest("pk"))

    @mcp_tool("Delete an attachment", scope="admin", destructive=True)
    def delete_attachment(self, ctx, realm: Realm, parent: Parent, filename: Filename):
        """Delete a file attached to a ticket, a wiki page or a milestone.
        This cannot be undone."""
        attachment = fetch_attachment(ctx, realm, parent, filename)
        ctx.perm(attachment.resource).require("ATTACHMENT_DELETE")
        ctx.confirm(f'Delete "{filename}", attached to {realm} {parent}, permanently?')
        ctx.submit(
            AttachmentModule().process_request,
            action="delete",
            realm=realm,
            path=f"{parent}/{filename}",
        )
        return {"deleted": filename}
