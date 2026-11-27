"""The pages of the attachments (ported from the ``AttachmentModule`` of
``trac.attachment``).

``/attachment/<realm>/<id>/`` lists the attachments of a resource and
``/attachment/<realm>/<id>/<filename>`` shows one of them; the same paths
below ``/raw-attachment`` and ``/zip-attachment`` send the file as it is
and as a ``.zip`` archive. `AttachmentModule` also resolves the
``attachment:`` links of the wiki syntax and gives the modules of the
parent resources what they need to list attachments on their own pages, in
the timeline and in the search results.
"""

import os
import re
from tempfile import TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from django.http import FileResponse, HttpResponseBase
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.config import BoolOption, IntOption
from tracjo.core.exceptions import TracError
from tracjo.core.href import Href
from tracjo.core.resource import (
    IResourceManager,
    Resource,
    ResourceNotFound,
    ResourceSystem,
    get_resource_name,
    get_resource_shortname,
    get_resource_summary,
    get_resource_url,
    resource_exists,
)
from tracjo.mimeview.api import Mimeview
from tracjo.search.api import search_to_q, shorten_result
from tracjo.utils import (
    content_disposition,
    create_zipinfo,
    get_reporter_id,
    normalize_filename,
)
from tracjo.utils.datefmt import from_utimestamp, to_utimestamp
from tracjo.utils.html import tag
from tracjo.utils.text import pretty_size, unicode_unquote
from tracjo.utils.translation import _, tag_
from tracjo.web.api import (
    HTTPBadRequest,
    INavigationContributor,
    IRequestHandler,
    check_modified,
    handled_by,
    send_file,
)
from tracjo.web.chrome import (
    add_ctxtnav,
    add_link,
    add_stylesheet,
    add_warning,
    web_context,
)
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.formatter import format_to

from .api import ATTACHMENT_REALM, IAttachmentManipulator
from .models import Attachment

__all__ = ["AttachmentModule", "attachment"]


class AttachmentModule(
    Component,
    INavigationContributor,
    IRequestHandler,
    IResourceManager,
    IWikiSyntaxProvider,
):
    realm = ATTACHMENT_REALM
    is_valid_default_handler = False

    manipulators = ExtensionPoint(IAttachmentManipulator)

    CHUNK_SIZE = 4096

    max_size = IntOption(
        "attachment",
        "max_size",
        262144,
        """Maximum allowed file size (in bytes) for attachments.""",
    )

    max_zip_size = IntOption(
        "attachment",
        "max_zip_size",
        2097152,
        """Maximum allowed total size (in bytes) for an attachment list to be
        downloadable as a `.zip`. Set this to -1 to disable download as
        `.zip`. (''since 1.0'')
        """,
    )

    render_unsafe_content = BoolOption(
        "attachment",
        "render_unsafe_content",
        "false",
        """Whether attachments should be rendered in the browser, or
        only made downloadable.

        Pretty much any file may be interpreted as HTML by the browser,
        which allows a malicious user to attach a file containing cross-site
        scripting attacks.

        For public sites where anonymous users can create attachments it is
        recommended to leave this option disabled.
        """,
    )

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return request.args.get("realm")

    def get_navigation_items(self, request):
        return []

    # IRequestHandler methods

    def process_request(self, request):
        """Serve the request for an attachment or the attachments of a
        resource. The view has put what the URL says in the ``realm``,
        ``path`` and ``format`` request arguments."""
        parent_realm = request.args.get("realm")
        path = request.args.get("path")

        if not parent_realm or not path:
            raise HTTPBadRequest(_("Bad request"))
        if parent_realm == "attachment":
            raise TracError(
                tag_(
                    "%(realm)s is not a valid parent realm",
                    realm=tag.code(parent_realm),
                )
            )

        parent_realm = Resource(parent_realm)
        action = request.args.get("action", "view")
        if action == "new":
            parent_id, filename = path.rstrip("/"), None
        else:
            last_slash = path.rfind("/")
            if last_slash == -1:
                parent_id, filename = path, ""
            else:
                parent_id, filename = path[:last_slash], path[last_slash + 1 :]

        parent = parent_realm(id=parent_id)
        if not resource_exists(parent):
            raise ResourceNotFound(
                _(
                    "Parent resource %(parent)s doesn't exist",
                    parent=get_resource_name(parent),
                )
            )

        # Link the attachment page to parent resource
        parent_name = get_resource_name(parent)
        parent_url = get_resource_url(parent, request.href)
        add_link(request, "up", parent_url, parent_name)
        add_ctxtnav(request, _("Back to %(parent)s", parent=parent_name), parent_url)

        if not filename:  # there's a trailing '/'
            if request.args.get("format") == "zip":
                return self._download_as_zip(request, parent)
            elif action != "new":
                return self._render_list(request, parent)

        attachment = Attachment.fetch(parent.child(self.realm, filename))

        if request.method == "POST":
            if action == "new":
                data = self._do_save(request, attachment)
            elif action == "delete":
                data = self._do_delete(request, attachment)
            else:
                raise HTTPBadRequest(_("Invalid request arguments."))
        elif action == "delete":
            data = self._render_confirm_delete(request, attachment)
        elif action == "new":
            data = self._render_form(request, attachment)
        else:
            data = self._render_view(request, attachment)

        if isinstance(data, HttpResponseBase):
            return data  # a redirect, or the file itself
        add_stylesheet(request, "common/css/code.css")
        return TemplateResponse(request, "attachment.html", data)

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield "raw-attachment", self._format_link
        yield "attachment", self._format_link

    # Public methods

    def viewable_attachments(self, context):
        """Return the list of viewable attachments in the given context.

        :param context: the `~tracjo.web.context.RenderingContext`
                        corresponding to the parent
                        `~tracjo.core.resource.Resource` for the attachments
        """
        parent = context.resource
        attachments = []
        for attachment in Attachment.select(parent.realm, parent.id):
            if "ATTACHMENT_VIEW" in context.perm(attachment.resource):
                attachments.append(attachment)
        return attachments

    def attachment_data(self, context):
        """Return a data dictionary describing the list of viewable
        attachments in the current context.

        It is the ``alist`` argument of ``list_of_attachments.html``.
        """
        attachments = self.viewable_attachments(context)
        parent = context.resource
        total_size = sum(attachment.size for attachment in attachments)
        new_att = parent.child(self.realm)
        return {
            "attach_href": get_resource_url(new_att, context.href),
            "download_href": get_resource_url(new_att, context.href, format="zip")
            if total_size <= self.max_zip_size
            else None,
            "can_create": "ATTACHMENT_CREATE" in context.perm(new_att),
            "attachments": attachments,
            "parent": context.resource,
        }

    def get_history(self, start, stop, realm):
        """Return an iterable of tuples describing changes to attachments on
        a particular object realm.

        The tuples are in the form (change, realm, id, filename, time,
        description, author). `change` can currently only be `created`.
        """
        rows = Attachment.objects.filter(
            date__gt=to_utimestamp(start),
            date__lt=to_utimestamp(stop),
            parent_realm=realm,
        ).values_list(
            "parent_realm", "parent_id", "filename", "date", "description", "author"
        )
        for realm, id_, filename, time, description, author in rows:
            time = time or from_utimestamp(0)
            yield "created", realm, id_, filename, time, description, author

    def get_timeline_events(self, req, resource_realm, start, stop):
        """Return an event generator suitable for ITimelineEventProvider.

        Events are changes to attachments on resources of the given
        `resource_realm.realm`.
        """
        for _change, _realm, id_, filename, time, descr, author in self.get_history(
            start, stop, resource_realm.realm
        ):
            attachment = resource_realm(id=id_).child(self.realm, filename)
            if "ATTACHMENT_VIEW" in req.perm(attachment):
                yield "attachment", time, author, (attachment, descr), self

    def render_timeline_event(self, context, field, event):
        attachment, descr = event[3]
        if field == "url":
            return self.get_resource_url(attachment, context.href)
        elif field == "title":
            name = get_resource_name(attachment.parent)
            title = get_resource_summary(attachment.parent)
            return tag_(
                "%(attachment)s attached to %(resource)s",
                attachment=tag.em(os.path.basename(attachment.id)),
                resource=tag.em(name, title=title, class_="trac-parent-resource"),
            )
        elif field == "description":
            return format_to(None, context.child(attachment.parent), descr)

    def get_search_results(self, req, resource_realm, terms):
        """Return a search result generator suitable for ISearchSource.

        Search results are attachments on resources of the given
        `resource_realm.realm` whose filename, description or author match
        the given terms.
        """
        rows = Attachment.objects.filter(
            search_to_q(["filename", "description", "author"], terms),
            parent_realm=resource_realm.realm,
        ).values_list("parent_id", "date", "filename", "description", "author")
        for id, time, filename, desc, author in rows:
            attachment = resource_realm(id=id).child(self.realm, filename)
            if "ATTACHMENT_VIEW" in req.perm(attachment):
                yield (
                    get_resource_url(attachment, req.href),
                    get_resource_shortname(attachment),
                    time or from_utimestamp(0),
                    author,
                    shorten_result(desc, terms),
                )

    # IResourceManager methods

    def get_resource_realms(self):
        yield self.realm

    def get_resource_url(self, resource, href, **kwargs):
        """Return an URL to the attachment itself.

        A `format` keyword argument equal to `'raw'` will be converted
        to the raw-attachment prefix.
        """
        if not resource.parent:
            return None
        format = kwargs.get("format")
        prefix = "attachment"
        if format in ("raw", "zip"):
            kwargs.pop("format")
            prefix = format + "-attachment"
        parent_href = unicode_unquote(
            get_resource_url(resource.parent(version=None), Href(""))
        )
        if not resource.id:
            # link to list of attachments, which must end with a trailing '/'
            # (see process_request)
            return href(prefix, parent_href, "", **kwargs)
        else:
            return href(prefix, parent_href, resource.id, **kwargs)

    def get_resource_description(
        self, resource, format="default", context=None, **kwargs
    ):
        if not resource.parent:
            return _("Unparented attachment %(id)s", id=resource.id)
        if format == "compact":
            return f"{resource.id} ({get_resource_name(resource.parent)})"
        elif format == "summary":
            return Attachment.fetch(resource).description
        if resource.id:
            return _(
                "Attachment '%(id)s' in %(parent)s",
                id=resource.id,
                parent=get_resource_name(resource.parent),
            )
        else:
            return _(
                "Attachments of %(parent)s", parent=get_resource_name(resource.parent)
            )

    def resource_exists(self, resource):
        try:
            attachment = Attachment.fetch(resource)
            return os.path.exists(attachment.path)
        except ResourceNotFound:
            return False

    # Internal methods

    def _do_save(self, req, attachment):
        req.perm(attachment.resource).require("ATTACHMENT_CREATE")
        parent_resource = attachment.resource.parent

        if "cancel" in req.args:
            return redirect(get_resource_url(parent_resource, req.href))

        upload = req.FILES.get("attachment")
        filename = normalize_filename(upload.name) if upload else None
        if not filename:
            raise TracError(_("No file uploaded"))
        fileobj, filesize = upload, upload.size
        upload_failed = _("Upload failed for %(filename)s", filename=filename)
        if filesize == 0:
            raise TracError(_("Can't upload empty file"), upload_failed)
        if 0 <= self.max_size < filesize:
            raise TracError(
                _(
                    "Maximum attachment size: %(num)s",
                    num=pretty_size(self.max_size),
                ),
                upload_failed,
            )

        # Now the filename is known, update the attachment resource
        attachment.filename = filename
        attachment.description = req.args.get("description", "")
        attachment.author = get_reporter_id(req, "author")

        # Validate attachment
        valid = True
        for manipulator in self.manipulators:
            for field, message in manipulator.validate_attachment(req, attachment):
                valid = False
                if field:
                    add_warning(
                        req,
                        tag_(
                            "Attachment field %(field)s is invalid: %(message)s",
                            field=tag.strong(field),
                            message=message,
                        ),
                    )
                else:
                    add_warning(
                        req, tag_("Invalid attachment: %(message)s", message=message)
                    )
        if not valid:
            # Display the attach form with pre-existing data
            # NOTE: Local file path not known, file field cannot be repopulated
            add_warning(req, _("Note: File must be selected again."))
            data = self._render_form(req, attachment)
            data["is_replace"] = req.args.get("replace")
            return data

        if req.args.get("replace"):
            try:
                old_attachment = Attachment.fetch(attachment.resource(id=filename))

                req.perm(attachment.resource).require(
                    "ATTACHMENT_DELETE",
                    message=_(
                        "You don't have permission to replace the "
                        "attachment %(name)s. You can only replace "
                        "your own attachments. Replacing other's "
                        "attachments requires ATTACHMENT_DELETE "
                        "permission.",
                        name=filename,
                    ),
                )
                if not attachment.description.strip() and old_attachment.description:
                    attachment.description = old_attachment.description
                old_attachment.delete()
            except TracError:
                pass  # don't worry if there's nothing to replace
        attachment.insert(filename, fileobj, filesize)

        return redirect(get_resource_url(attachment.resource(id=None), req.href))

    def _do_delete(self, req, attachment):
        req.perm(attachment.resource).require("ATTACHMENT_DELETE")

        parent_href = get_resource_url(attachment.resource.parent, req.href)
        if "cancel" in req.args:
            return redirect(parent_href)

        attachment.delete()
        return redirect(parent_href)

    def _render_confirm_delete(self, req, attachment):
        req.perm(attachment.resource).require("ATTACHMENT_DELETE")
        return {
            "mode": "delete",
            "title": _(
                "%(attachment)s (delete)",
                attachment=get_resource_name(attachment.resource),
            ),
            "attachment": attachment,
        }

    def _render_form(self, req, attachment):
        req.perm(attachment.resource).require("ATTACHMENT_CREATE")
        return {
            "mode": "new",
            "author": get_reporter_id(req),
            "attachment": attachment,
            "max_size": self.max_size,
        }

    def _download_as_zip(self, req, parent, attachments=None):
        if attachments is None:
            attachments = self.viewable_attachments(web_context(req, parent))
        total_size = sum(attachment.size for attachment in attachments)
        if total_size > self.max_zip_size:
            raise TracError(
                _(
                    "Maximum total attachment size: %(num)s",
                    num=pretty_size(self.max_zip_size),
                ),
                _("Download failed"),
            )

        filename = "attachments-{}-{}.zip".format(
            parent.realm, re.sub(r"[/\\:]", "-", str(parent.id))
        )
        # Trac sends the archive entry by entry while it is written. Here
        # it is complete before the response starts, so that a failure
        # gives an error page and not a truncated archive.
        fileobj = TemporaryFile(prefix="tracjo-", suffix=".zip")  # noqa: SIM115
        try:
            with ZipFile(fileobj, "w", ZIP_DEFLATED) as zipfile:
                for attachment in attachments:
                    zipinfo = create_zipinfo(
                        attachment.filename,
                        mtime=attachment.date,
                        comment=attachment.description,
                    )
                    try:
                        with attachment.open() as fd:
                            zipfile.writestr(zipinfo, fd.read())
                    except ResourceNotFound:
                        pass  # skip missing files
            fileobj.seek(0)
        except BaseException:
            fileobj.close()
            raise
        response = FileResponse(fileobj, content_type="application/zip")
        response["Content-Disposition"] = content_disposition("inline", filename)
        return response

    def _render_list(self, req, parent):
        data = {
            "mode": "list",
            "attachment": None,  # no specific attachment
            "attachments": self.attachment_data(web_context(req, parent)),
        }

        return TemplateResponse(req, "attachment.html", data)

    def _render_view(self, req, attachment):
        req.perm(attachment.resource).require("ATTACHMENT_VIEW")
        can_delete = "ATTACHMENT_DELETE" in req.perm(attachment.resource)
        not_modified = check_modified(req, attachment.date, str(can_delete))
        if not_modified:
            return not_modified

        data = {
            "mode": "view",
            "title": get_resource_name(attachment.resource),
            "attachment": attachment,
        }

        with attachment.open() as fd:
            mimeview = Mimeview()

            # MIME type detection
            str_data = fd.read(1000)
            fd.seek(0)

            mime_type = mimeview.get_mimetype(attachment.filename, str_data)

            # Eventually send the file directly
            format = req.args.get("format")
            if format == "zip":
                return self._download_as_zip(
                    req, attachment.resource.parent, [attachment]
                )
            elif format in ("raw", "txt"):
                if format == "txt":
                    mime_type = "text/plain"
                elif not mime_type:
                    mime_type = "application/octet-stream"
                if "charset=" not in mime_type:
                    charset = mimeview.get_charset(str_data, mime_type)
                    mime_type = mime_type + "; charset=" + charset
                response = send_file(req, attachment.path, mime_type)
                if not self.render_unsafe_content:
                    # Force browser to download files instead of rendering
                    # them, since they might contain malicious code enabling
                    # XSS attacks
                    response["Content-Disposition"] = "attachment"
                else:
                    # No name is to be suggested for the file: the name
                    # it has on disk is not the name of the attachment.
                    del response["Content-Disposition"]
                return response

            # add ''Plain Text'' alternate link if needed
            if (
                self.render_unsafe_content
                and mime_type
                and not mime_type.startswith("text/plain")
            ):
                plaintext_href = get_resource_url(
                    attachment.resource, req.href, format="txt"
                )
                add_link(req, "alternate", plaintext_href, _("Plain Text"), mime_type)

            # add ''Original Format'' alternate link (always)
            raw_href = get_resource_url(attachment.resource, req.href, format="raw")
            add_link(req, "alternate", raw_href, _("Original Format"), mime_type)

            self.log.debug(
                "Rendering preview of file %s with mime-type %s",
                attachment.filename,
                mime_type,
            )

            data["preview"] = mimeview.preview_data(
                web_context(req, attachment.resource),
                fd,
                os.fstat(fd.fileno()).st_size,
                mime_type,
                attachment.filename,
                raw_href,
                annotations=["lineno"],
            )
            return data

    def _format_link(self, formatter, ns, target, label):
        link, params, _fragment = formatter.split_link(target)
        ids = link.split(":", 2)
        attachment = None
        if len(ids) == 3:
            known_realms = ResourceSystem().get_known_realms()
            # new-style attachment: TracLinks (filename:realm:id)
            if ids[1] in known_realms:
                attachment = Resource(ids[1], ids[2]).child(self.realm, ids[0])
            else:  # try old-style attachment: TracLinks (realm:id:filename)
                if ids[0] in known_realms:
                    attachment = Resource(ids[0], ids[1]).child(self.realm, ids[2])
        else:  # local attachment: TracLinks (filename)
            attachment = formatter.resource.child(self.realm, link)
        if attachment and "ATTACHMENT_VIEW" in formatter.perm(attachment):
            try:
                Attachment.fetch(attachment)
            except ResourceNotFound:
                pass
            else:
                raw_href = get_resource_url(attachment, formatter.href, format="raw")
                title = get_resource_name(attachment)
                if ns.startswith("raw"):
                    return tag.a(
                        label, class_="attachment", href=raw_href + params, title=title
                    )
                href = get_resource_url(attachment, formatter.href)
                return tag(
                    tag.a(label, class_="attachment", title=title, href=href + params),
                    tag.a(
                        "​",
                        class_="trac-rawlink",
                        href=raw_href + params,
                        title=_("Download"),
                    ),
                )
            # FIXME: should be either:
            #
            # model = Attachment.fetch(attachment)
            # if model.exists:
            #     ...
            #
            # or directly:
            #
            # if attachment.exists:
            #
            # (related to #4130)
        return tag.a(label, class_="missing attachment")


@handled_by(AttachmentModule)
def attachment(request, realm, path=None, format=None):
    """The view of ``/attachment/<realm>/<path>``, and of the same below
    ``/raw-attachment`` and ``/zip-attachment``.

    The path is the id of the parent resource, which may contain slashes,
    followed by the name of the attachment, or by nothing for the list of
    the attachments of the parent: ``/attachment/wiki/SandBox/``.
    """
    # What Trac's `match_request` does.
    if format:
        request.args["format"] = format[:-1]
    request.args["realm"] = realm
    if path:
        request.args["path"] = path
    return AttachmentModule().process_request(request)
