"""The tools of the repository browser."""

from itertools import islice
from typing import Annotated

from django.http.response import HttpResponseBase

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceNotFound
from tracjo.versioncontrol.api import RepositoryManager
from tracjo.versioncontrol.diff import unified_diff
from tracjo.versioncontrol.web_ui.browser import BrowserModule
from tracjo.versioncontrol.web_ui.changeset import ChangesetModule
from tracjo.versioncontrol.web_ui.log import LogModule
from tracjo.versioncontrol.web_ui.util import get_changes

from ..api import IMcpToolProvider, iso, mcp_tool
from .attachments import MAX_FILE_SIZE, file_contents

__all__ = [
    "SourceTools",
    "changeset_data",
    "find_node",
    "find_repository",
    "node_content",
    "repository_list",
]

#: The length of the longest diff that is sent to applications.
MAX_DIFF_SIZE = 200_000

Path = Annotated[
    str,
    "Path in the repository. On sites with several repositories, it starts with the "
    "name of the repository unless it is in the default one: see get_project_info.",
]
Revision = Annotated[
    str | None, "Revision, branch or tag; the latest revision if omitted."
]


def repository_list(ctx):
    """Describe the repositories that the user may browse."""
    manager = RepositoryManager()
    repositories = []
    for name, info in sorted(manager.get_all_repositories().items()):
        root = Resource("repository", name).child("source", "/")
        if "alias" in info or "BROWSER_VIEW" not in ctx.perm(root):
            continue
        repositories.append(
            {
                "name": name or "(default)",
                "path": name,
                "type": info.get("type") or manager.default_repository_type,
                "description": info.get("description") or "",
                "url": ctx.request.abs_href.browser(name or None),
            }
        )
    return repositories


def find_repository(path):
    """Return the repository that a path is in, and the path within it."""
    _name, repos, path = RepositoryManager().get_repository_by_path(path or "/")
    if repos is None:
        raise ResourceNotFound(
            "There is no such repository. get_project_info lists the repositories."
        )
    return repos, path


def find_node(ctx, path, rev=None):
    """Return the repository and the file or directory at a path, that the
    user may view."""
    repos, path = find_repository(path)
    node = repos.get_node(path, repos.normalize_rev(rev))
    ctx.perm(node.resource).require("BROWSER_VIEW" if node.isdir else "FILE_VIEW")
    return repos, node


def node_content(node):
    if node.isdir:
        raise TracError(f"'{node.path}' is a directory.")
    if (node.content_length or 0) > MAX_FILE_SIZE:
        raise TracError(f"The file is too large: {node.content_length} bytes.")
    stream = node.get_processed_content()
    try:
        return stream.read()
    finally:
        if hasattr(stream, "close"):
            stream.close()


def _entry_data(node):
    data = {"name": node.name, "kind": node.kind, "revision": str(node.created_rev)}
    if node.isfile:
        data["size"] = node.content_length
    return data


def _full_path(repos, path):
    return "/".join(part for part in (repos.reponame, path.strip("/")) if part)


def _revision_data(ctx, repos, changeset):
    return {
        "revision": str(changeset.rev),
        "date": iso(changeset.date),
        "author": ctx.author(changeset.author, changeset.resource),
        "message": changeset.message,
    }


def changeset_data(ctx, repos, rev):
    """Describe a changeset that the user may view, without its diff."""
    changeset = repos.get_changeset(repos.normalize_rev(rev))
    ctx.perm(changeset.resource).require("CHANGESET_VIEW")
    source = repos.resource.child("source")
    changes = []
    for path, kind, change, base_path, base_rev in changeset.get_changes():
        action = "BROWSER_VIEW" if kind == "dir" else "FILE_VIEW"
        if action not in ctx.perm(source(id=path or "/", version=changeset.rev)):
            continue
        data = {"path": path, "kind": kind, "change": change}
        if change in ("copy", "move"):
            data.update(from_path=base_path, from_revision=str(base_rev))
        changes.append(data)
    return {
        **_revision_data(ctx, repos, changeset),
        "url": ctx.request.abs_href.changeset(changeset.rev, repos.reponame or None),
        "repository": repos.reponame,
        "changes": changes,
    }


def _diff(ctx, **args):
    """Return the unified diff that a changeset page would give to
    download, cut if it is too long."""
    response = ctx.visit(ChangesetModule().process_request, format="diff", **args)
    if not isinstance(response, HttpResponseBase) or response.status_code != 200:
        raise TracError("There is no diff for these revisions.")
    result = _cut(chunk.decode("utf-8", "replace") for chunk in response)
    response.close()
    return result


def _cut(chunks):
    """Join the parts of a diff, until it is long enough."""
    text = ""
    for chunk in chunks:
        text += chunk.replace("\r\n", "\n")
        if len(text) > MAX_DIFF_SIZE:
            return {"diff": text[:MAX_DIFF_SIZE], "truncated": True}
    return {"diff": text, "truncated": False}


def _initial_diff(repos, data, path):
    """Return the diff of a changeset without parent, whose files are all
    new. The changeset page compares it with the latest revision, as Trac
    does, which tells the opposite of what it did."""
    path = path.strip("/")

    def chunks():
        for change in data["changes"]:
            name = change["path"]
            if path and name != path and not name.startswith(path + "/"):
                continue
            if change["kind"] != "file":
                continue
            node = repos.get_node(name, data["revision"])
            if (node.content_length or 0) > MAX_FILE_SIZE:
                continue
            content = file_contents("", name, node_content(node), node.content_type)
            if "text" not in content:
                continue
            lines = content["text"].splitlines()
            yield f"Index: {name}\n{'=' * 67}\n--- /dev/null\n+++ {name}\n"
            yield "".join(f"{line}\n" for line in unified_diff([], lines, 3))

    return _cut(chunks())


class SourceTools(Component, IMcpToolProvider):
    """MCP tools to read the source code repositories."""

    mcp_module = BrowserModule

    @mcp_tool("List a source directory", requires="BROWSER_VIEW", realm="source")
    def list_source_directory(self, ctx, path: Path = "/", revision: Revision = None):
        """List the files and directories of a directory in a repository."""
        repos, node = find_node(ctx, path, revision)
        if not node.isdir:
            raise TracError(f"'{path}' is a file: use read_source_file.")
        entries = [e for e in node.get_entries() if e.is_viewable(ctx.perm)]
        entries.sort(key=lambda entry: (entry.isfile, entry.name.lower()))
        return {
            "path": _full_path(repos, node.path),
            "revision": str(node.rev),
            "entries": [_entry_data(entry) for entry in entries],
        }

    @mcp_tool("Read a source file", requires="FILE_VIEW", realm="source")
    def read_source_file(
        self,
        ctx,
        path: Path,
        revision: Revision = None,
        start_line: Annotated[int, "First line to return.", {"minimum": 1}] = 1,
        max_lines: Annotated[
            int, "Number of lines.", {"minimum": 1, "maximum": 5000}
        ] = 2000,
    ):
        """Read a text file of a repository, at any revision."""
        repos, node = find_node(ctx, path, revision)
        content = file_contents("", node.name, node_content(node), node.content_type)
        if "text" not in content:
            raise TracError(f"'{path}' is not a text file.")
        lines = content["text"].splitlines()
        end = start_line - 1 + max_lines
        return {
            "path": _full_path(repos, node.path),
            "revision": str(node.rev),
            "last_change": str(node.created_rev),
            "url": ctx.request.abs_href.browser(
                repos.reponame or None, node.path, rev=revision
            ),
            "total_lines": len(lines),
            "start_line": start_line,
            "truncated": end < len(lines),
            "text": "\n".join(lines[start_line - 1 : end]),
        }

    @mcp_tool("Source history", requires="LOG_VIEW", module=LogModule)
    def get_source_log(
        self,
        ctx,
        path: Path = "/",
        revision: Revision = None,
        max_revisions: Annotated[
            int, "Number of revisions.", {"minimum": 1, "maximum": 500}
        ] = 30,
    ):
        """List the changesets that changed a file or a directory, the latest
        first: revision, date, author and message."""
        ctx.perm.require("LOG_VIEW")
        repos, node = find_node(ctx, path, revision)
        realm = repos.resource.child("changeset")
        history = (
            rev
            for _path, rev, _change in node.get_history()
            if "CHANGESET_VIEW" in ctx.perm(realm(id=rev))
        )
        revs = list(islice(history, max_revisions))
        changesets = get_changes(repos, revs)
        return {
            "path": _full_path(repos, node.path),
            "revisions": [_revision_data(ctx, repos, changesets[rev]) for rev in revs],
        }

    @mcp_tool("Read a changeset", requires="CHANGESET_VIEW", module=ChangesetModule)
    def get_changeset(
        self,
        ctx,
        revision: Annotated[str, "The revision.", {"minLength": 1}],
        path: Annotated[
            str,
            "On sites with several repositories, the name of the repository. It may "
            "be followed by a path, to limit the diff to it.",
        ] = "",
        include_diff: Annotated[bool, "Include the diff of the files."] = True,
    ):
        """Get a changeset (commit): message, author, date, files changed, and
        their unified diff."""
        repos, inner = find_repository(path)
        data = changeset_data(ctx, repos, revision)
        if include_diff and not repos.parent_revs(data["revision"]):
            data.update(_initial_diff(repos, data, inner))
        elif include_diff:
            data.update(
                _diff(ctx, new=revision, new_path=_full_path(repos, inner) or None)
            )
        return data

    @mcp_tool("Compare revisions", requires="CHANGESET_VIEW", module=ChangesetModule)
    def diff_source(
        self,
        ctx,
        old_revision: Annotated[str, "The revision to start from.", {"minLength": 1}],
        new_revision: Revision = None,
        path: Path = "/",
    ):
        """Compare a file, a directory or a whole repository between two
        revisions, branches or tags, as a unified diff."""
        repos, node = find_node(ctx, path, new_revision)
        full_path = _full_path(repos, node.path)
        old = str(repos.normalize_rev(old_revision))
        if old == str(node.rev):
            return {"path": full_path, "diff": "", "truncated": False}
        diff = _diff(
            ctx,
            new=node.rev,
            new_path=full_path or None,
            old=old,
            old_path=full_path or "/",
        )
        return {
            "path": full_path,
            "old_revision": old,
            "new_revision": str(node.rev),
            **diff,
        }
