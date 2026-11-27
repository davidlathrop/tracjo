"""Administration of the repositories (ported from
``trac.versioncontrol.admin``).

`VersionControlAdmin` declares the ``VERSIONCONTROL_ADMIN`` permission and
indexes the repositories of a new environment; its ``trac-admin`` commands
are the ``repository`` and ``changeset`` management commands.
`RepositoryAdminPanel` is the "Repositories" panel of the web
administration.
"""

import contextlib
import os.path
import sys

from django.conf import settings
from django.db import IntegrityError
from django.shortcuts import redirect

from tracjo.admin.api import IAdminPanelProvider
from tracjo.core.components import Component, registry
from tracjo.core.config import ListOption
from tracjo.core.exceptions import TracError
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils import as_bool, is_path_below
from tracjo.utils.html import tag
from tracjo.utils.text import breakable_path, normalize_whitespace, printerr, printout
from tracjo.utils.translation import _, tag_
from tracjo.web.chrome import Chrome, add_notice, add_warning

from .api import (
    DbRepositoryProvider,
    InvalidRepository,
    NoSuchChangeset,
    RepositoryManager,
    is_default,
)

__all__ = ["RepositoryAdminPanel", "VersionControlAdmin", "admin_command"]


def admin_command(*args):
    """Return the ``tracjo-admin`` command line running the given command,
    as Trac's messages show the ``trac-admin`` one."""
    return " ".join(["tracjo-admin", *args])


class VersionControlAdmin(Component, IPermissionRequestor):
    """Version control administration: the ``VERSIONCONTROL_ADMIN``
    permission and the indexing of the repositories of a new environment.
    The commands are in `tracjo.versioncontrol.management.commands`."""

    def get_reponames(self):
        rm = RepositoryManager()
        return [reponame or "(default)" for reponame in rm.get_all_repositories()]

    def _sync_feedback(self, rev):
        if rev is not None:
            sys.stdout.write(f" [{rev}]\r")
        else:
            # Erase to end of line.
            sys.stdout.write("\033[K")
        sys.stdout.flush()

    # IEnvironmentSetupParticipant methods (the `environment_created`
    # signal, see `tracjo.versioncontrol.apps`)

    def environment_created(self):
        """Index the repositories."""
        for repos in RepositoryManager().get_real_repositories():
            pretty_name = repos.reponame or "(default)"
            printout(_(" Indexing '%(name)s' repository", name=pretty_name))
            try:
                repos.sync(self._sync_feedback)
            except TracError:
                printerr(
                    _(
                        """
 ---------------------------------------------------------------------
 Warning: couldn't index '%(pretty_name)s' repository.

 This can happen for a variety of reasons: wrong repository type,
 no appropriate third party library for this repository type,
 no repository at the specified repository path...

 You can nevertheless start using your Trac environment, but you'll
 need to check your `%(name)s.type` and `%(name)s.dir` option values
 in the [repositories] section of your trac.ini file.
""",
                        pretty_name=pretty_name,
                        name=repos.reponame or "",
                    )
                )
            else:
                self._sync_feedback(None)

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return [
            (
                "VERSIONCONTROL_ADMIN",
                ["BROWSER_VIEW", "CHANGESET_VIEW", "FILE_VIEW", "LOG_VIEW"],
            )
        ]


class RepositoryAdminPanel(Component, IAdminPanelProvider):
    """Web admin panel for repository administration."""

    allowed_repository_dir_prefixes = ListOption(
        "versioncontrol",
        "allowed_repository_dir_prefixes",
        "",
        doc="""Comma-separated list of allowed prefixes for repository
        directories when adding and editing repositories in the repository
        admin panel. If the list is empty, all repository directories are
        allowed.
        """,
    )

    # IAdminPanelProvider methods

    def get_admin_panels(self, request):
        types = RepositoryManager().get_supported_types()
        if types and "VERSIONCONTROL_ADMIN" in request.perm(
            "admin", "versioncontrol/repository"
        ):
            yield (
                "versioncontrol",
                _("Version Control"),
                "repository",
                _("Repositories"),
            )

    def render_admin_panel(self, request, category, page, path_info):
        # Retrieve info for all repositories
        rm = RepositoryManager()
        all_repos = rm.get_all_repositories()
        db_provider = registry[DbRepositoryProvider]

        if path_info:
            # Detail view
            reponame = path_info if not is_default(path_info) else ""
            info = all_repos.get(reponame)
            if info is None:
                raise TracError(_("Repository '%(repo)s' not found", repo=path_info))
            if request.method == "POST":
                if request.args.get("cancel"):
                    return redirect(request.href.admin(category, page))

                elif db_provider and request.args.get("save"):
                    # Modify repository
                    changes = {}
                    valid = True
                    for field in db_provider.repository_attrs:
                        value = normalize_whitespace(request.args.get(field))
                        if (
                            value is not None or field in ("hidden", "sync_per_request")
                        ) and value != info.get(field):
                            changes[field] = value
                    if "dir" in changes and not self._check_dir(
                        request, changes["dir"]
                    ):
                        valid = False
                    if valid and changes:
                        db_provider.modify_repository(reponame, changes)
                        add_notice(request, _("Your changes have been saved."))
                        name = request.args.get("name")
                        pretty_name = name or "(default)"
                        resync = tag.code(
                            admin_command("repository", "resync", f'"{pretty_name}"')
                        )
                        if "dir" in changes:
                            msg = tag_(
                                "You should now run %(resync)s to "
                                "synchronize Trac with the repository.",
                                resync=resync,
                            )
                            add_notice(request, msg)
                        elif "type" in changes:
                            msg = tag_(
                                "You may have to run %(resync)s to "
                                "synchronize Trac with the repository.",
                                resync=resync,
                            )
                            add_notice(request, msg)
                        if name and name != path_info and "alias" not in info:
                            cset_added = tag.code(
                                admin_command(
                                    "changeset", "added", f'"{pretty_name}"', "$REV"
                                )
                            )
                            msg = tag_(
                                "You will need to update your "
                                "post-commit hook to call "
                                "%(cset_added)s with the new "
                                "repository name.",
                                cset_added=cset_added,
                            )
                            add_notice(request, msg)
                    if valid:
                        return redirect(request.href.admin(category, page))

            chrome = Chrome()
            chrome.add_wiki_toolbars(request)
            chrome.add_auto_preview(request)
            data = {"view": "detail", "reponame": reponame}

        else:
            # List view
            if request.method == "POST":
                # Add a repository
                if db_provider and request.args.get("add_repos"):
                    name = request.args.get("name")
                    pretty_name = name or "(default)"
                    if name in all_repos:
                        raise TracError(
                            _(
                                'The repository "%(name)s" already exists.',
                                name=pretty_name,
                            )
                        )
                    type_ = request.args.get("type")
                    # Avoid errors when copy/pasting paths
                    dir = normalize_whitespace(request.args.get("dir", ""))
                    if name is None or type_ is None or not dir:
                        add_warning(
                            request, _("Missing arguments to add a repository.")
                        )
                    elif self._check_dir(request, dir):
                        db_provider.add_repository(name, dir, type_)
                        add_notice(
                            request,
                            _(
                                'The repository "%(name)s" has been added.',
                                name=pretty_name,
                            ),
                        )
                        resync = tag.code(
                            admin_command("repository", "resync", f'"{pretty_name}"')
                        )
                        msg = tag_(
                            "You should now run %(resync)s to "
                            "synchronize Trac with the repository.",
                            resync=resync,
                        )
                        add_notice(request, msg)
                        cset_added = tag.code(
                            admin_command(
                                "changeset", "added", f'"{pretty_name}"', "$REV"
                            )
                        )
                        doc = tag.a(
                            _("documentation"),
                            href=request.href.wiki("TracRepositoryAdmin")
                            + "#Synchronization",
                        )
                        msg = tag_(
                            "You should also set up a post-commit hook "
                            "on the repository to call %(cset_added)s "
                            "for each committed changeset. See the "
                            "%(doc)s for more information.",
                            cset_added=cset_added,
                            doc=doc,
                        )
                        add_notice(request, msg)

                # Add a repository alias
                elif db_provider and request.args.get("add_alias"):
                    name = request.args.get("name")
                    pretty_name = name or "(default)"
                    alias = request.args.get("alias")
                    if name is not None and alias is not None:
                        try:
                            db_provider.add_alias(name, alias)
                        except IntegrityError:
                            raise TracError(
                                _(
                                    'The alias "%(name)s" already exists.',
                                    name=pretty_name,
                                )
                            ) from None
                        add_notice(
                            request,
                            _('The alias "%(name)s" has been added.', name=pretty_name),
                        )
                    else:
                        add_warning(request, _("Missing arguments to add an alias."))

                # Refresh the list of repositories
                elif request.args.get("refresh"):
                    pass

                # Remove repositories
                elif db_provider and request.args.get("remove"):
                    sel = request.args.getlist("sel")
                    if sel:
                        for name in sel:
                            db_provider.remove_repository(name)
                        add_notice(
                            request,
                            _("The selected repositories have been removed."),
                        )
                    else:
                        add_warning(request, _("No repositories were selected."))

                return redirect(request.href.admin(category, page))

            data = {"view": "list"}

        # Find repositories that are editable
        db_repos = {}
        if db_provider is not None:
            db_repos = dict(db_provider.get_repositories())

        # Prepare common rendering data
        repositories = {
            reponame: self._extend_info(reponame, info.copy(), reponame in db_repos)
            for (reponame, info) in all_repos.items()
        }
        types = sorted(["", *rm.get_supported_types()])
        data.update(
            {
                "types": types,
                "default_type": rm.default_repository_type,
                "repositories": repositories,
                "can_add_alias": any(
                    "alias" not in info for info in repositories.values()
                ),
            }
        )

        return "admin_repositories.html", data

    def _extend_info(self, reponame, info, editable):
        """Extend repository info for rendering."""
        info["name"] = reponame
        info["hidden"] = as_bool(info.get("hidden"))
        info["sync_per_request"] = as_bool(info.get("sync_per_request"))
        info["editable"] = editable
        if "alias" not in info:
            if info.get("dir") is not None:
                info["prettydir"] = breakable_path(info["dir"]) or ""
            try:
                repos = RepositoryManager().get_repository(reponame)
            except InvalidRepository as e:
                info["error"] = e
            except TracError:
                pass  # Probably "unsupported connector"
            else:
                youngest_rev = repos.get_youngest_rev()
                info["rev"] = youngest_rev
                with contextlib.suppress(NoSuchChangeset):
                    info["display_rev"] = repos.display_rev(youngest_rev)
        return info

    def _check_dir(self, request, dir):
        """Check that a repository directory is valid, and add a warning
        message if not.
        """
        if not os.path.isabs(dir):
            add_warning(
                request, _("The repository directory must be an absolute path.")
            )
            return False
        prefixes = [
            os.path.join(self._env_dir, prefix)
            for prefix in self.allowed_repository_dir_prefixes
        ]
        if prefixes and not any(is_path_below(dir, prefix) for prefix in prefixes):
            add_warning(
                request,
                _(
                    "The repository directory must be located "
                    "below one of the following directories: "
                    "%(dirs)s",
                    dirs=", ".join(prefixes),
                ),
            )
            return False
        return True

    @property
    def _env_dir(self):
        return str(settings.TRACJO_ENV_DIR)
