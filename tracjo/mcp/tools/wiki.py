"""The tools of the wiki."""

import difflib
import os
from typing import Annotated

from django.db.models import Max

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceNotFound
from tracjo.utils.text import unicode_unquote
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.models import WikiPage
from tracjo.wiki.web_ui import WikiModule

from ..api import IMcpToolProvider, iso, mcp_tool
from .attachments import attachment_list

__all__ = ["WikiTools", "guide_pages", "page_data", "viewable_pages"]

PageName = Annotated[str, "Name of the page, for example WikiStart or Dev/Setup."]
Comment = Annotated[str, "Comment describing the change, for the page history."]


def guide_pages():
    """The names of the pages documenting Trac itself, which every site
    has."""
    names = map(unicode_unquote, os.listdir(WikiAdmin().default_pages_dir))
    return set(names) - {"SandBox", "WikiStart"}


def viewable_pages(ctx, prefix="", with_guide=True):
    """Return the sorted names of the pages that the user may view."""
    hidden = frozenset() if with_guide else guide_pages()
    return [
        name
        for name in sorted(WikiSystem().get_pages(prefix))
        if name not in hidden and "WIKI_VIEW" in ctx.perm("wiki", name)
    ]


def fetch_page(ctx, name, version=None):
    """Return a page that exists and that the user may view."""
    page = WikiPage.fetch(name, version)
    ctx.perm(page.resource).require("WIKI_VIEW")
    if not page.exists:
        what = f"version {version} of the page" if version else "page"
        raise ResourceNotFound(f"There is no {what} '{name}'.")
    return page


def page_data(ctx, page):
    return {
        "name": page.name,
        "version": page.version,
        "url": ctx.request.abs_href.wiki(page.name),
        "author": ctx.author(page.author, page.resource),
        "modified": iso(page.time),
        "comment": page.comment or "",
        "readonly": bool(page.readonly),
        "text": page.text or "",
        "attachments": attachment_list(ctx, "wiki", page.name),
    }


class WikiTools(Component, IMcpToolProvider):
    """MCP tools to read and write wiki pages."""

    mcp_module = WikiModule
    mcp_realm = "wiki"

    def _save(self, ctx, page, text, comment, version=None, readonly=None):
        """Submit the form editing a page."""
        if readonly is None:
            readonly = page.readonly
        ctx.submit(
            WikiModule().process_request,
            action="edit",
            page=page.name,
            version=page.version if version is None else version,
            text=text,
            comment=comment,
            # A check box: only sent when it is checked.
            readonly="on" if readonly else None,
        )
        page = WikiPage.fetch(page.name)
        return {
            "name": page.name,
            "version": page.version,
            "url": ctx.request.abs_href.wiki(page.name),
        }

    @mcp_tool("List wiki pages", requires="WIKI_VIEW")
    def list_wiki_pages(
        self,
        ctx,
        prefix: Annotated[str, "Only the pages whose name starts with this."] = "",
        include_guide: Annotated[
            bool, "Include the documentation of Trac itself (TracGuide, TracQuery...)."
        ] = False,
        page: Annotated[int, "Page of the results.", {"minimum": 1}] = 1,
    ):
        """List the names of wiki pages, 200 at a time, with their version
        and the date of the last change."""
        names = viewable_pages(ctx, prefix, with_guide=include_guide or bool(prefix))
        shown = names[(page - 1) * 200 : page * 200]
        rows = WikiPage.objects.filter(name__in=shown).values_list("name")
        rows = rows.annotate(Max("version"), Max("time"))
        details = {name: (version, time) for name, version, time in rows}
        return {
            "total": len(names),
            "pages": [
                {
                    "name": name,
                    "version": details[name][0],
                    "modified": iso(details[name][1]),
                }
                for name in shown
                if name in details
            ],
        }

    @mcp_tool("Read a wiki page", requires="WIKI_VIEW")
    def get_wiki_page(
        self,
        ctx,
        name: PageName,
        version: Annotated[
            int | None, "An old version; the latest one if omitted.", {"minimum": 1}
        ] = None,
    ):
        """Get the text of a wiki page, in Trac wiki markup, with its
        version, its last author and its attachments."""
        return page_data(ctx, fetch_page(ctx, name, version))

    @mcp_tool("Wiki page history", requires="WIKI_VIEW")
    def get_wiki_page_history(
        self,
        ctx,
        name: PageName,
        max_versions: Annotated[
            int, "Number of versions, the latest first.", {"minimum": 1, "maximum": 500}
        ] = 50,
    ):
        """List the versions of a wiki page: date, author and comment."""
        page = fetch_page(ctx, name)
        versions = []
        for version, date, author, comment in page.get_history():
            if len(versions) == max_versions:
                break
            if "WIKI_VIEW" in ctx.perm(page.resource(version=version)):
                versions.append(
                    {
                        "version": version,
                        "date": iso(date),
                        "author": ctx.author(author, page.resource),
                        "comment": comment or "",
                    }
                )
        return {"name": page.name, "versions": versions}

    @mcp_tool("Compare wiki page versions", requires="WIKI_VIEW")
    def diff_wiki_page(
        self,
        ctx,
        name: PageName,
        new_version: Annotated[
            int | None, "The latest version if omitted.", {"minimum": 1}
        ] = None,
        old_version: Annotated[
            int | None, "The version before the new one if omitted.", {"minimum": 0}
        ] = None,
    ):
        """Show what changed between two versions of a wiki page, as a
        unified diff."""
        new = fetch_page(ctx, name, new_version)
        if old_version is None:
            old_version = new.version - 1
        old_text = fetch_page(ctx, name, old_version).text if old_version else ""
        diff = difflib.unified_diff(
            (old_text or "").splitlines(),
            (new.text or "").splitlines(),
            f"{name}@{old_version}",
            f"{name}@{new.version}",
            lineterm="",
        )
        return {
            "name": name,
            "old_version": old_version,
            "new_version": new.version,
            "diff": "\n".join(diff),
        }

    @mcp_tool(
        "Write a wiki page", scope="write", requires=("WIKI_CREATE", "WIKI_MODIFY")
    )
    def write_wiki_page(
        self,
        ctx,
        name: PageName,
        text: Annotated[str, "The whole text of the page, in Trac wiki markup."],
        comment: Comment = "",
        version: Annotated[
            int | None,
            "The version that the text is based on, 0 for a new page. If the "
            "page has changed since, nothing is saved. If omitted, the latest "
            "version is replaced.",
            {"minimum": 0},
        ] = None,
        readonly: Annotated[
            bool | None, "Lock or unlock the page (wiki administrators only)."
        ] = None,
    ):
        """Create a wiki page, or replace the text of an existing one. The
        previous versions are kept. To change part of a page, use
        edit_wiki_page instead."""
        page = WikiPage.fetch(name)
        if version is not None and version != page.version:
            raise TracError(
                f"The page is now at version {page.version}, not {version}: read "
                f"it again before changing it."
            )
        return self._save(ctx, page, text, comment, version, readonly)

    @mcp_tool("Edit a wiki page", scope="write", requires="WIKI_MODIFY")
    def edit_wiki_page(
        self,
        ctx,
        name: PageName,
        old_text: Annotated[
            str,
            "Text of the page to replace, exactly as in the page. It must be "
            "there only once: include enough of what surrounds it.",
            {"minLength": 1},
        ],
        new_text: Annotated[str, "Text to put in its place, in Trac wiki markup."],
        comment: Comment = "",
    ):
        """Replace a passage of a wiki page, and leave the rest as it is."""
        page = fetch_page(ctx, name)
        # Pages saved by browsers have Windows line ends.
        text = (page.text or "").replace("\r\n", "\n")
        old_text = old_text.replace("\r\n", "\n")
        count = text.count(old_text)
        if count != 1:
            raise TracError(
                f"old_text is {count} times in the page: it must be there once."
                if count
                else "old_text is not in the page: read it again and copy the "
                "text exactly."
            )
        return self._save(ctx, page, text.replace(old_text, new_text), comment)

    @mcp_tool("Rename a wiki page", scope="write", requires="WIKI_RENAME")
    def rename_wiki_page(
        self,
        ctx,
        name: PageName,
        new_name: Annotated[str, "The new name.", {"minLength": 1}],
        leave_redirect: Annotated[
            bool, "Leave a page with the old name that links to the new one."
        ] = True,
    ):
        """Rename a wiki page, with its history and attachments. The links
        to it in other pages are not updated."""
        page = fetch_page(ctx, name)
        ctx.submit(
            WikiModule().process_request,
            action="rename",
            page=page.name,
            new_name=new_name,
            redirect="on" if leave_redirect else None,
        )
        new_name = new_name.strip("/")
        return {"name": new_name, "url": ctx.request.abs_href.wiki(new_name)}

    @mcp_tool(
        "Delete a wiki page", scope="admin", requires="WIKI_DELETE", destructive=True
    )
    def delete_wiki_page(
        self,
        ctx,
        name: PageName,
        version: Annotated[
            int | None,
            "Only delete this version; the whole page if omitted.",
            {"minimum": 1},
        ] = None,
    ):
        """Delete a wiki page with all its versions and attachments, or one
        version of it. This cannot be undone."""
        page = fetch_page(ctx, name, version)
        ctx.perm(page.resource).require("WIKI_DELETE")
        what = f"version {version} of the wiki page" if version else "the wiki page"
        ctx.confirm(f'Delete {what} "{name}" permanently?')
        ctx.submit(
            WikiModule().process_request, action="delete", page=name, version=version
        )
        return {"deleted": name, "version": version}
