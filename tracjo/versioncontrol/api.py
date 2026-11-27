"""Version control API (ported from ``trac.versioncontrol.api``).

Repositories are made known by *repository providers*
(`IRepositoryProvider`): the ``[repositories]`` section of the
configuration (`RepositoryManager`), the ``repository`` table
(`DbRepositoryProvider`) or a plugin. Each one is opened by the *connector*
of its type (`IRepositoryConnector`), which returns a `Repository`; its
`Node` and `Changeset` objects give access to the content and history of
the repository::

    repos = RepositoryManager().get_repository("")     # default repository
    node = repos.get_node("/trunk/README", rev)
    for path, kind, change, base_path, base_rev in \\
            repos.get_changeset(rev).get_changes():
        ...

The listeners of Trac's ``IRepositoryChangeListener`` are the receivers of
the signals of `tracjo.versioncontrol.signals`.
"""

import os.path
import threading
import weakref
from abc import ABC, abstractmethod
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.db.models import Max

from tracjo.core.cache import cached
from tracjo.core.components import Component, ExtensionPoint, Interface
from tracjo.core.config import ConfigSection, Option
from tracjo.core.exceptions import TracError
from tracjo.core.resource import IResourceManager, Resource, ResourceNotFound
from tracjo.utils import as_bool, native_path
from tracjo.utils.datefmt import time_now, utc
from tracjo.utils.text import exception_to_unicode, to_unicode
from tracjo.utils.translation import _
from tracjo.web.api import IRequestFilter
from tracjo.web.chrome import add_warning

from . import signals

__all__ = [
    "Changeset",
    "DbRepositoryProvider",
    "EmptyChangeset",
    "IRepositoryConnector",
    "IRepositoryProvider",
    "InvalidConnector",
    "InvalidRepository",
    "NoSuchChangeset",
    "NoSuchNode",
    "Node",
    "Repository",
    "RepositoryManager",
    "is_default",
]


def is_default(reponame):
    """Check whether `reponame` is the default repository."""
    return not reponame or reponame in ("(default)", _("(default)"))


class InvalidRepository(TracError):
    """Exception raised when a repository is invalid."""


class InvalidConnector(TracError):
    """Exception raised when a repository connector is invalid."""


class IRepositoryConnector(Interface):
    """Provide support for a specific version control system."""

    error = None  # place holder for storing relevant error message

    @abstractmethod
    def get_supported_types(self):
        """Return the types of version control systems that are supported.

        Yields `(repotype, priority)` pairs, where `repotype` is used to
        match against the repository's `type` attribute.

        If multiple provider match a given type, the `priority` is used to
        choose between them (highest number is highest priority).

        If the `priority` returned is negative, this indicates that the
        connector for the given `repotype` indeed exists but can't be
        used for some reason. The `error` property can then be used to
        store an error message or exception relevant to the problem detected.
        """

    @abstractmethod
    def get_repository(self, repos_type, repos_dir, params):
        """Return a Repository instance for the given repository type and dir."""


class IRepositoryProvider(Interface):
    """Provide known named instances of Repository."""

    @abstractmethod
    def get_repositories(self):
        """Generate repository information for known repositories.

        Repository information is a key,value pair, where the value is
        a dictionary which must contain at the very least either of
        the following entries:

         - `'dir'`: the repository directory which can be used by the
                    connector to create a `Repository` instance. This
                    defines a "real" repository.

         - `'alias'`: the name of another repository. This defines an
                      alias to another (real) repository.

        Optional entries:

         - `'type'`: the type of the repository (if not given, the
                     default repository type will be used).

         - `'description'`: a description of the repository (can
                            contain WikiFormatting).

         - `'hidden'`: if set to `'true'`, the repository is hidden
                       from the repository index (default: `'false'`).

         - `'sync_per_request'`: if set to `'true'`, the repository will be
                                 synchronized on every request (default:
                                 `'false'`).

         - `'url'`: the base URL for checking out the repository.
        """


class DbRepositoryProvider(Component, IRepositoryProvider):
    """Component providing repositories registered in the DB.

    The ``repository`` command of ``tracjo-admin`` and the "Repositories"
    administration panel manage them.
    """

    repository_attrs = (
        "alias",
        "description",
        "dir",
        "hidden",
        "name",
        "sync_per_request",
        "type",
        "url",
    )

    # IRepositoryProvider methods

    def get_repositories(self):
        """Retrieve repositories specified in the repository DB table."""
        from .models import RepositoryAttribute

        repos = {}
        rows = RepositoryAttribute.objects.filter(
            name__in=self.repository_attrs
        ).values_list("id", "name", "value")
        for id, name, value in rows:
            if value is not None:
                repos.setdefault(id, {})[name] = value
        reponames = {}
        for id, info in repos.items():
            if "name" in info and ("dir" in info or "alias" in info):
                info["id"] = id
                reponames[info["name"]] = info
            info["sync_per_request"] = as_bool(info.get("sync_per_request"))
        return iter(reponames.items())

    def get_reponames(self):
        rm = RepositoryManager()
        return [reponame or "(default)" for reponame in rm.get_all_repositories()]

    # Public interface

    def add_repository(self, reponame, dir, type_=None):
        """Add a repository."""
        from .models import RepositoryAttribute

        if not os.path.isabs(dir):
            raise TracError(_("The repository directory must be absolute"))
        if is_default(reponame):
            reponame = ""
        rm = RepositoryManager()
        if type_ and type_ not in rm.get_supported_types():
            raise TracError(
                _("The repository type '%(type)s' is not supported", type=type_)
            )
        with transaction.atomic():
            id = rm.get_repository_id(reponame)
            RepositoryAttribute.objects.bulk_create(
                [
                    RepositoryAttribute(id=id, name="dir", value=dir),
                    RepositoryAttribute(id=id, name="type", value=type_ or ""),
                ]
            )
        rm.reload_repositories()

    def add_alias(self, reponame, target):
        """Create an alias repository."""
        from .models import RepositoryAttribute

        if is_default(reponame):
            reponame = ""
        if is_default(target):
            target = ""
        rm = RepositoryManager()
        repositories = rm.get_all_repositories()
        if target not in repositories:
            raise TracError(
                _('Repository "%(repo)s" doesn\'t exist', repo=target or "(default)")
            )
        if "alias" in repositories[target]:
            raise TracError(
                _(
                    'Cannot create an alias to the alias "%(repo)s"',
                    repo=target or "(default)",
                )
            )
        with transaction.atomic():
            id = rm.get_repository_id(reponame)
            RepositoryAttribute.objects.bulk_create(
                [
                    RepositoryAttribute(id=id, name="dir", value=None),
                    RepositoryAttribute(id=id, name="alias", value=target),
                ]
            )
        rm.reload_repositories()

    def remove_repository(self, reponame):
        """Remove a repository."""
        from .cache import invalidate_metadata
        from .models import NodeChange, RepositoryAttribute, Revision

        if is_default(reponame):
            reponame = ""
        rm = RepositoryManager()
        repositories = rm.get_all_repositories()
        if any(reponame == repos.get("alias") for repos in repositories.values()):
            raise TracError(
                _(
                    'Cannot remove the repository "%(repos)s" used in aliases',
                    repos=reponame or "(default)",
                )
            )
        with transaction.atomic():
            id = rm.get_repository_id(reponame)
            RepositoryAttribute.objects.filter(id=id).delete()
            Revision.objects.filter(repos=id).delete()
            NodeChange.objects.filter(repos=id).delete()
        # A repository added later may be given the same id.
        invalidate_metadata(id)
        rm.reload_repositories()

    def modify_repository(self, reponame, changes):
        """Modify attributes of a repository."""
        from .models import RepositoryAttribute

        if is_default(reponame):
            reponame = ""
        new_reponame = changes.get("name", reponame)
        if is_default(new_reponame):
            new_reponame = ""
        rm = RepositoryManager()
        if reponame != new_reponame:
            repositories = rm.get_all_repositories()
            if any(reponame == repos.get("alias") for repos in repositories.values()):
                raise TracError(
                    _(
                        'Cannot rename the repository "%(repos)s" used in aliases',
                        repos=reponame or "(default)",
                    )
                )
        with transaction.atomic():
            id = rm.get_repository_id(reponame)
            if (
                reponame != new_reponame
                and RepositoryAttribute.objects.filter(
                    name="name", value=new_reponame
                ).exists()
            ):
                raise TracError(
                    _(
                        'The repository "%(name)s" already exists.',
                        name=new_reponame or "(default)",
                    )
                )
            for k, v in changes.items():
                if k not in self.repository_attrs:
                    continue
                if k in ("alias", "name") and is_default(v):
                    v = ""
                if k in ("hidden", "sync_per_request"):
                    v = "1" if as_bool(v) else None
                if k == "dir" and not os.path.isabs(native_path(v)):
                    raise TracError(_("The repository directory must be absolute"))
                rows = RepositoryAttribute.objects.filter(id=id, name=k)
                if not rows.update(value=v):
                    RepositoryAttribute.objects.bulk_create(
                        [RepositoryAttribute(id=id, name=k, value=v)]
                    )
        rm.reload_repositories()


class RepositoryManager(
    Component, IRequestFilter, IResourceManager, IRepositoryProvider
):
    """Version control system manager."""

    changeset_realm = "changeset"
    source_realm = "source"
    repository_realm = "repository"

    connectors = ExtensionPoint(IRepositoryConnector)
    providers = ExtensionPoint(IRepositoryProvider)

    repositories_section = ConfigSection(
        "repositories",
        """One of the methods for registering repositories is to
        populate the `[repositories]` section of `trac.ini`.

        This is especially suited for setting up aliases, using a
        [TracIni#GlobalConfiguration shared configuration], or specifying
        repositories at the time of environment creation.

        See [TracRepositoryAdmin#ReposTracIni TracRepositoryAdmin] for
        details on the format of this section, and look elsewhere on the
        page for information on other repository providers.
        """,
    )

    default_repository_type = Option(
        "versioncontrol",
        "default_repository_type",
        "svn",
        """Default repository connector type.

        This is used as the default repository type for repositories
        defined in the [TracIni#repositories-section repositories] section
        or using the "Repositories" admin panel.
        """,
    )

    def __init__(self):
        self._cache = {}
        self._lock = threading.Lock()
        self._connectors = None
        self._all_repositories = None
        self._all_repositories_token = None
        _managers.add(self)

    # IRequestFilter methods

    def pre_process_request(self, request, handler):
        # Trac skips the requests for static resources, which Chrome
        # handles; those of Tracjo have no handler.
        if handler is not None:
            for repo_info in self.get_all_repositories().values():
                if not as_bool(repo_info.get("sync_per_request")):
                    continue
                start = time_now()
                repo_name = repo_info["name"] or "(default)"
                try:
                    repo = self.get_repository(repo_info["name"])
                    repo.sync()
                except InvalidConnector:
                    continue
                except TracError as e:
                    add_warning(
                        request,
                        _(
                            'Can\'t synchronize with repository "%(name)s" '
                            "(%(error)s). Look in the Trac log for more "
                            "information.",
                            name=repo_name,
                            error=to_unicode(e),
                        ),
                    )
                except Exception as e:
                    add_warning(
                        request,
                        _(
                            'Failed to sync with repository "%(name)s": '
                            "%(error)s; repository information may be out of "
                            "date. Look in the Trac log for more information "
                            "including mitigation strategies.",
                            name=repo_name,
                            error=to_unicode(e),
                        ),
                    )
                    self.log.error(
                        'Failed to sync with repository "%s"; You may be '
                        "able to reduce the impact of this issue by "
                        "configuring the sync_per_request option; see "
                        "https://trac.edgewall.org/wiki/TracRepositoryAdmin"
                        "#ExplicitSync for more detail: %s",
                        repo_name,
                        exception_to_unicode(e, traceback=True),
                    )
                self.log.info(
                    "Synchronized '%s' repository in %0.2f seconds",
                    repo_name,
                    time_now() - start,
                )
        return handler

    def post_process_request(self, request, template, data, metadata=None):
        return template, data, metadata

    # IResourceManager methods

    def get_resource_realms(self):
        yield self.changeset_realm
        yield self.source_realm
        yield self.repository_realm

    def get_resource_description(self, resource, format=None, **kwargs):
        if resource.realm == self.changeset_realm:
            parent = resource.parent
            reponame = parent and parent.id
            id = resource.id
            if reponame:
                return _("Changeset %(rev)s in %(repo)s", rev=id, repo=reponame)
            else:
                return _("Changeset %(rev)s", rev=id)
        elif resource.realm == self.source_realm:
            parent = resource.parent
            reponame = parent and parent.id
            id = resource.id
            version = ""
            if format == "summary":
                repos = self.get_repository(reponame)
                node = repos.get_node(resource.id, resource.version)
                if node.isdir:
                    kind = _("directory")
                elif node.isfile:
                    kind = _("file")
                if resource.version:
                    version = _(" at version %(rev)s", rev=resource.version)
            else:
                kind = _("path")
                if resource.version:
                    version = f"@{resource.version}"
            in_repo = _(" in %(repo)s", repo=reponame) if reponame else ""
            # TRANSLATOR: file /path/to/file.py at version 13 in reponame
            return _(
                "%(kind)s %(id)s%(at_version)s%(in_repo)s",
                kind=kind,
                id=id,
                at_version=version,
                in_repo=in_repo,
            )
        elif resource.realm == self.repository_realm:
            if not resource.id:
                return _("Default repository")
            return _("Repository %(repo)s", repo=resource.id)

    def get_resource_url(self, resource, href, **kwargs):
        if resource.realm == self.changeset_realm:
            parent = resource.parent
            return href.changeset(resource.id, (parent and parent.id) or None)
        elif resource.realm == self.source_realm:
            parent = resource.parent
            return href.browser(
                (parent and parent.id) or None,
                resource.id,
                rev=resource.version or None,
            )
        elif resource.realm == self.repository_realm:
            return href.browser(resource.id or None)

    def resource_exists(self, resource):
        if resource.realm == self.repository_realm:
            reponame = resource.id
        else:
            reponame = resource.parent.id
        repos = RepositoryManager().get_repository(reponame)
        if not repos:
            return False
        if resource.realm == self.changeset_realm:
            try:
                repos.get_changeset(resource.id)
                return True
            except NoSuchChangeset:
                return False
        elif resource.realm == self.source_realm:
            try:
                repos.get_node(resource.id, resource.version)
                return True
            except NoSuchNode:
                return False
        elif resource.realm == self.repository_realm:
            return True

    # IRepositoryProvider methods

    def get_repositories(self):
        """Retrieve repositories specified in TracIni.

        The `[repositories]` section can be used to specify a list
        of repositories.
        """
        repositories = self.repositories_section
        reponames = {}
        # first pass to gather the <name>.dir entries
        for option in repositories:
            if option.endswith(".dir") and repositories.get(option):
                reponames[option[:-4]] = {"sync_per_request": False}
        # second pass to gather aliases
        for option in repositories:
            alias = repositories.get(option)
            if "." not in option:  # Support <alias> = <repo> syntax
                option += ".alias"
            if option.endswith(".alias") and alias in reponames:
                reponames.setdefault(option[:-6], {})["alias"] = alias
        # third pass to gather the <name>.<detail> entries
        for option in repositories:
            if "." in option:
                name, detail = option.rsplit(".", 1)
                if name in reponames and detail != "alias":
                    reponames[name][detail] = repositories.get(option)

        yield from reponames.items()

    # Public API methods

    def get_supported_types(self):
        """Return the list of supported repository types."""
        types = {
            type_
            for connector in self.connectors
            for (type_, prio) in connector.get_supported_types() or []
            if prio >= 0
        }
        return list(types)

    def get_repositories_by_dir(self, directory):
        """Retrieve the repositories based on the given directory.

        :param directory: the key for identifying the repositories.
        :return: list of `Repository` instances.
        """
        directory = os.path.join(os.path.normcase(native_path(directory)), "")
        repositories = []
        for reponame, repoinfo in self.get_all_repositories().items():
            dir = native_path(repoinfo.get("dir"))
            if dir:
                dir = os.path.join(os.path.normcase(dir), "")
                if dir.startswith(directory):
                    repos = self.get_repository(reponame)
                    if repos:
                        repositories.append(repos)
        return repositories

    def get_repository_id(self, reponame):
        """Return a unique id for the given repository name.

        This will create and save a new id if none is found.

        Note: this should probably be renamed as we're dealing
              exclusively with *db* repository ids here.
        """
        from .models import RepositoryAttribute

        with transaction.atomic():
            rows = RepositoryAttribute.objects.filter(name="name", value=reponame)
            id = rows.values_list("id", flat=True).first()
            if id is not None:
                return id
            id = (RepositoryAttribute.objects.aggregate(id=Max("id"))["id"] or 0) + 1
            RepositoryAttribute.objects.create(id=id, name="name", value=reponame)
            return id

    def get_repository(self, reponame):
        """Retrieve the appropriate `Repository` for the given
        repository name.

        :param reponame: the key for specifying the repository.
                         If no name is given, take the default
                         repository.
        :return: if no corresponding repository was defined,
                 simply return `None`.

        :raises InvalidConnector: if the repository connector cannot be
                                  opened.
        :raises InvalidRepository: if the repository cannot be opened.
        """
        reponame = reponame or ""
        repoinfo = self.get_all_repositories().get(reponame, {})
        if "alias" in repoinfo:
            reponame = repoinfo["alias"]
            repoinfo = self.get_all_repositories().get(reponame, {})
        rdir = native_path(repoinfo.get("dir"))
        if not rdir:
            return None
        rtype = repoinfo.get("type") or self.default_repository_type

        # get a Repository for the reponame (use a thread-level cache)
        with self._lock:
            tid = threading.get_ident()
            if tid in self._cache:
                repositories = self._cache[tid]
            else:
                repositories = self._cache[tid] = {}
            repos = repositories.get(reponame)
            if not repos:
                if not os.path.isabs(rdir):
                    rdir = os.path.join(settings.TRACJO_ENV_DIR, rdir)
                connector = self._get_connector(rtype)
                repos = connector.get_repository(rtype, rdir, repoinfo.copy())
                repositories[reponame] = repos
            return repos

    def get_repository_by_path(self, path):
        """Retrieve a matching `Repository` for the given `path`.

        :param path: the eventually scoped repository-scoped path
        :return: a `(reponame, repos, path)` triple, where `path` is
                 the remaining part of `path` once the `reponame` has
                 been truncated, if needed.
        """
        matches = []
        path = path.strip("/") + "/" if path else "/"
        for reponame in self.get_all_repositories():
            stripped_reponame = reponame.strip("/") + "/"
            if path.startswith(stripped_reponame):
                matches.append((len(stripped_reponame), reponame))
        if matches:
            matches.sort()
            length, reponame = matches[-1]
            path = path[length:]
        else:
            reponame = ""
        return (reponame, self.get_repository(reponame), path.rstrip("/") or "/")

    def get_default_repository(self, context):
        """Recover the appropriate repository from the current context.

        Lookup the closest source or changeset resource in the context
        hierarchy and return the name of its associated repository.
        """
        while context:
            if (
                context.resource.realm in (self.source_realm, self.changeset_realm)
                and context.resource.parent
            ):
                return context.resource.parent.id
            context = context.parent

    def get_all_repositories(self):
        """Return a dictionary of repository information, indexed by name."""
        token = self._repositories_token
        if token is not self._all_repositories_token:
            # The repositories changed, maybe in another process.
            with self._lock:
                self._cache = {}
                self._all_repositories = None
                self._all_repositories_token = token
        if self._all_repositories is None:
            all_repositories = {}
            for provider in self.providers:
                for reponame, info in provider.get_repositories() or []:
                    if reponame in all_repositories:
                        self.log.warning(
                            "Discarding duplicate repository '%s'", reponame
                        )
                    else:
                        info["name"] = reponame
                        if "id" not in info:
                            info["id"] = self.get_repository_id(reponame)
                        all_repositories[reponame] = info
            self._all_repositories = all_repositories
        return self._all_repositories

    def get_real_repositories(self):
        """Return a sorted list of all real repositories (i.e. excluding
        aliases).
        """
        repositories = set()
        for reponame in self.get_all_repositories():
            try:
                repos = self.get_repository(reponame)
            except TracError:
                pass  # Skip invalid repositories
            else:
                if repos is not None:
                    repositories.add(repos)
        return sorted(repositories, key=lambda r: r.reponame)

    def reload_repositories(self):
        """Reload the repositories from the providers."""
        with self._lock:
            self._cache = {}
            self._all_repositories = None
        # Trac touches the configuration to have the environment reloaded
        # in the other processes; Tracjo tells them through the cache.
        del self._repositories_token

    def notify(self, event, reponame, revs):
        """Notify repositories and change listeners about repository events.

        The supported events are ``changeset_added`` and
        ``changeset_modified``, the names of the signals of
        `tracjo.versioncontrol.signals` that are sent.
        """
        self.log.debug(
            "Event %s on repository '%s' for changesets %r",
            event,
            reponame or "(default)",
            revs,
        )
        signal = getattr(signals, event)

        # Notify a repository by name, and all repositories with the same
        # base, or all repositories by base or by repository dir
        repos = self.get_repository(reponame)
        repositories = []
        if repos:
            base = repos.get_base()
        else:
            dir = os.path.abspath(reponame)
            repositories = self.get_repositories_by_dir(dir)
            if repositories:
                base = None
            else:
                base = reponame
        if base:
            repositories = [
                r for r in self.get_real_repositories() if r.get_base() == base
            ]
        if not repositories:
            self.log.warning(
                "Found no repositories matching '%s' base.", base or reponame
            )
            return [
                _("Repository '%(repo)s' not found", repo=reponame or _("(default)"))
            ]

        errors = []
        for repos in sorted(repositories, key=lambda r: r.reponame):
            reponame = repos.reponame or "(default)"
            repos.sync()
            for rev in revs:
                args = {}
                if event == "changeset_modified":
                    try:
                        old_changeset = repos.sync_changeset(rev)
                    except NoSuchChangeset as e:
                        errors.append(exception_to_unicode(e))
                        self.log.warning(
                            "No changeset '%s' found in repository '%s'. "
                            "Skipping subscribers for event %s",
                            rev,
                            reponame,
                            event,
                        )
                        continue
                    else:
                        args["old_changeset"] = old_changeset
                try:
                    changeset = repos.get_changeset(rev)
                except NoSuchChangeset:
                    try:
                        repos.sync_changeset(rev)
                        changeset = repos.get_changeset(rev)
                    except NoSuchChangeset as e:
                        errors.append(exception_to_unicode(e))
                        self.log.warning(
                            "No changeset '%s' found in repository '%s'. "
                            "Skipping subscribers for event %s",
                            rev,
                            reponame,
                            event,
                        )
                        continue
                self.log.debug(
                    "Event %s on repository '%s' for revision '%s'",
                    event,
                    reponame,
                    rev,
                )
                signal.send(
                    sender=type(repos), repos=repos, changeset=changeset, **args
                )
        return errors

    def shutdown(self, tid=None):
        """Free `Repository` instances bound to a given thread identifier"""
        if tid:
            assert tid == threading.get_ident()
            with self._lock:
                repositories = self._cache.pop(tid, {})
                for repos in repositories.values():
                    repos.close()

    def read_file_by_path(self, path):
        """Read the file specified by `path`

        :param path: the repository-scoped path. The repository revision may
                     specified by appending `@` followed by the revision,
                     otherwise the HEAD revision is assumed.
        :return: the file content as a `str` string. `None` is returned if
                 the file is not found.

        :since: 1.2.2
        """
        repos, path = self.get_repository_by_path(path)[1:]
        if not repos:
            return None
        rev = None
        if "@" in path:
            path, rev = path.split("@", 1)
        try:
            node = repos.get_node(path, rev)
        except NoSuchChangeset, NoSuchNode:
            return None
        content = node.get_content()
        if content:
            return to_unicode(content.read())

    # private methods

    @cached
    def _repositories_token(self):
        """A value that is replaced whenever the repositories may have
        changed: invalidated by `reload_repositories` and when a row of the
        ``repository`` table holding an attribute of a repository is saved
        or deleted (see `tracjo.versioncontrol.apps`). A change of the
        configuration creates a new instance of the component."""
        return object()

    def _get_connector(self, rtype):
        """Retrieve the appropriate connector for the given repository type.

        Note that the self._lock must be held when calling this method.
        """
        if self._connectors is None:
            # build an environment-level cache for the preferred connectors
            self._connectors = {}
            for connector in self.connectors:
                for type_, prio in connector.get_supported_types() or []:
                    keep = (connector, prio)
                    if type_ in self._connectors and prio <= self._connectors[type_][1]:
                        keep = None
                    if keep:
                        self._connectors[type_] = keep
        if rtype in self._connectors:
            connector, prio = self._connectors[rtype]
            if prio >= 0:  # no error condition
                return connector
            else:
                raise InvalidConnector(
                    _(
                        'Unsupported version control system "%(name)s": %(error)s',
                        name=rtype,
                        error=to_unicode(connector.error),
                    )
                )
        else:
            raise InvalidConnector(
                _(
                    'Unsupported version control system "%(name)s": '
                    "Can't find an appropriate component, maybe the "
                    "corresponding plugin was not enabled? ",
                    name=rtype,
                )
            )


#: The instances of `RepositoryManager`: a change of the configuration
#: replaces the component, while requests may still use the repositories
#: opened by the previous one.
_managers = weakref.WeakSet()


def shutdown_repositories(tid):
    """Close the repositories opened by the thread `tid` (the current
    one), as Trac does when it shuts the environment down for the thread
    at the end of a request."""
    for manager in list(_managers):
        manager.shutdown(tid)


class NoSuchChangeset(ResourceNotFound):
    def __init__(self, rev):
        super().__init__(
            _("No changeset %(rev)s in the repository", rev=rev),
            _("No such changeset"),
        )


class NoSuchNode(ResourceNotFound):
    def __init__(self, path, rev, msg=None):
        if msg is None:
            msg = _("No node %(path)s at revision %(rev)s", path=path, rev=rev)
        else:
            msg = _(
                "%(msg)s: No node %(path)s at revision %(rev)s",
                msg=msg,
                path=path,
                rev=rev,
            )
        super().__init__(msg, _("No such node"))


class Repository(ABC):
    """Base class for a repository provided by a version control system."""

    has_linear_changesets = False

    scope = "/"

    realm = RepositoryManager.repository_realm

    @property
    def resource(self):
        return Resource(self.realm, self.reponame)

    def __init__(self, name, params, log):
        """Initialize a repository.

        :param name: a unique name identifying the repository, usually a
                     type-specific prefix followed by the path to the
                     repository.
        :param params: a `dict` of parameters for the repository. Contains
                       the name of the repository under the key "name" and
                       the surrogate key that identifies the repository in
                       the database under the key "id".
        :param log: a logger instance.

        :raises InvalidRepository: if the repository cannot be opened.
        """
        self.name = name
        self.params = params
        self.reponame = params["name"]
        self.id = params["id"]
        self.log = log

    def __repr__(self):
        return f"<{type(self).__name__} {self.id!r} {self.name!r} {self.scope!r}>"

    @abstractmethod
    def close(self):
        """Close the connection to the repository."""

    def get_base(self):
        """Return the name of the base repository for this repository.

        This function returns the name of the base repository to which scoped
        repositories belong. For non-scoped repositories, it returns the
        repository name.
        """
        return self.name

    def clear(self, youngest_rev=None):  # noqa: B027 - optional
        """Clear any data that may have been cached in instance properties.

        `youngest_rev` can be specified as a way to force the value
        of the `youngest_rev` property (''will change in 0.12'').
        """

    def sync(self, rev_callback=None, clean=False):  # noqa: B027 - optional
        """Perform a sync of the repository cache, if relevant.

        If given, `rev_callback` must be a callable taking a `rev` parameter.
        The backend will call this function for each `rev` it decided to
        synchronize, once the synchronization changes are committed to the
        cache. When `clean` is `True`, the cache is cleaned first.
        """

    def sync_changeset(self, rev):
        """Resync the repository cache for the given `rev`, if relevant.

        Returns a "metadata-only" changeset containing the metadata prior to
        the resync, or `None` if the old values cannot be retrieved (typically
        when the repository is not cached).
        """
        return None

    def get_quickjump_entries(self, rev):
        """Generate a list of interesting places in the repository.

        `rev` might be used to restrict the list of available locations,
        but in general it's best to produce all known locations.

        The generated results must be of the form (category, name, path, rev).
        """
        return []

    def get_path_url(self, path, rev):
        """Return the repository URL for the given path and revision.

        The returned URL can be `None`, meaning that no URL has been specified
        for the repository, an absolute URL, or a scheme-relative URL starting
        with `//`, in which case the scheme of the request should be prepended.
        """
        return None

    @abstractmethod
    def get_changeset(self, rev):
        """Retrieve a Changeset corresponding to the given revision `rev`."""

    def get_changeset_uid(self, rev):  # noqa: B027 - optional
        """Return a globally unique identifier for the ''rev'' changeset.

        Two changesets from different repositories can sometimes refer to
        the ''very same'' changeset (e.g. the repositories are clones).
        """

    def get_changesets(self, start, stop):
        """Generate Changeset belonging to the given time period (start, stop)."""
        rev = self.youngest_rev
        while rev:
            chgset = self.get_changeset(rev)
            if chgset.date < start:
                return
            if chgset.date < stop:
                yield chgset
            rev = self.previous_rev(rev)

    def has_node(self, path, rev=None):
        """Tell if there's a node at the specified (path,rev) combination.

        When `rev` is `None`, the latest revision is implied.
        """
        try:
            self.get_node(path, rev)
            return True
        except TracError:
            return False

    @abstractmethod
    def get_node(self, path, rev=None):
        """Retrieve a Node from the repository at the given path.

        A Node represents a directory or a file at a given revision in the
        repository.
        If the `rev` parameter is specified, the Node corresponding to that
        revision is returned, otherwise the Node corresponding to the youngest
        revision is returned.
        """

    @abstractmethod
    def get_oldest_rev(self):
        """Return the oldest revision stored in the repository."""

    oldest_rev = property(lambda self: self.get_oldest_rev())

    @abstractmethod
    def get_youngest_rev(self):
        """Return the youngest revision in the repository."""

    youngest_rev = property(lambda self: self.get_youngest_rev())

    @abstractmethod
    def previous_rev(self, rev, path=""):
        """Return the revision immediately preceding the specified revision.

        If `path` is given, filter out ancestor revisions having no changes
        below `path`.

        In presence of multiple parents, this follows the first parent.
        """

    @abstractmethod
    def next_rev(self, rev, path=""):
        """Return the revision immediately following the specified revision.

        If `path` is given, filter out descendant revisions having no changes
        below `path`.

        In presence of multiple children, this follows the first child.
        """

    def parent_revs(self, rev):
        """Return a list of parents of the specified revision."""
        parent = self.previous_rev(rev)
        return [parent] if parent is not None else []

    @abstractmethod
    def rev_older_than(self, rev1, rev2):
        """Provides a total order over revisions.

        Return `True` if `rev1` is an ancestor of `rev2`.
        """

    @abstractmethod
    def get_path_history(self, path, rev=None, limit=None):
        """Retrieve all the revisions containing this path.

        If given, `rev` is used as a starting point (i.e. no revision
        ''newer'' than `rev` should be returned).
        The result format should be the same as the one of Node.get_history()
        """

    @abstractmethod
    def normalize_path(self, path):
        """Return a canonical representation of path in the repos."""

    @abstractmethod
    def normalize_rev(self, rev):
        """Return a (unique) canonical representation of a revision.

        It's up to the backend to decide which string values of `rev`
        (usually provided by the user) should be accepted, and how they
        should be normalized. Some backends may for instance want to match
        against known tags or branch names.

        In addition, if `rev` is `None` or '', the youngest revision should
        be returned.

        :raise NoSuchChangeset: If the given `rev` isn't found.
        """

    def short_rev(self, rev):
        """Return a compact string representation of a revision in the
        repos.

        :raise NoSuchChangeset: If the given `rev` isn't found.
        :since 1.2: Always returns a string or `None`.
        """
        norm_rev = self.normalize_rev(rev)
        return str(norm_rev) if norm_rev is not None else norm_rev

    def display_rev(self, rev):
        """Return a string representation of a revision in the repos for
        displaying to the user.

        This can be a shortened revision string, e.g. for repositories
        using long hashes.

        :raise NoSuchChangeset: If the given `rev` isn't found.
        :since 1.2: Always returns a string or `None`.
        """
        norm_rev = self.normalize_rev(rev)
        return str(norm_rev) if norm_rev is not None else norm_rev

    @abstractmethod
    def get_changes(self, old_path, old_rev, new_path, new_rev, ignore_ancestry=1):
        """Generates changes corresponding to generalized diffs.

        Generator that yields change tuples (old_node, new_node, kind, change)
        for each node change between the two arbitrary (path,rev) pairs.

        The old_node is assumed to be None when the change is an ADD,
        the new_node is assumed to be None when the change is a DELETE.
        """

    def is_viewable(self, perm):
        """Return True if view permission is granted on the repository."""
        return "BROWSER_VIEW" in perm(self.resource.child("source", "/"))

    can_view = is_viewable  # 0.12 compatibility


class Node(ABC):
    """Represents a directory or file in the repository at a given revision."""

    DIRECTORY = "dir"
    FILE = "file"

    realm = RepositoryManager.source_realm

    @property
    def resource(self):
        return Resource(self.realm, self.path, self.rev, self.repos.resource)

    # created_path and created_rev properties refer to the Node "creation"
    # in the Subversion meaning of a Node in a versioned tree (see #3340).
    #
    # Those properties must be set by subclasses.
    #
    created_rev = None
    created_path = None

    def __init__(self, repos, path, rev, kind):
        assert kind in (Node.DIRECTORY, Node.FILE), f"Unknown node kind {kind}"
        self.repos = repos
        self.path = to_unicode(path)
        self.rev = rev
        self.kind = kind

    def __repr__(self):
        name = f"{self.repos.name}:{self.path}"
        if self.rev is not None:
            name += "@" + str(self.rev)
        return f"<{type(self).__name__} {name!r}>"

    @abstractmethod
    def get_content(self):
        """Return a stream for reading the content of the node.

        This method will return `None` for directories.
        The returned object must support a `read([len])` method.
        """

    def get_processed_content(self, keyword_substitution=True, eol_hint=None):
        """Return a stream for reading the content of the node, with some
        standard processing applied.

        :param keyword_substitution: if `True`, meta-data keywords
            present in the content like ``$Rev$`` are substituted
            (which keyword are substituted and how they are
            substituted is backend specific)

        :param eol_hint: which style of line ending is expected if
            `None` was explicitly specified for the file itself in
            the version control backend (for example in Subversion,
            if it was set to ``'native'``).  It can be `None`,
            ``'LF'``, ``'CR'`` or ``'CRLF'``.
        """
        return self.get_content()

    @abstractmethod
    def get_entries(self):
        """Generator that yields the immediate child entries of a directory.

        The entries are returned in no particular order.
        If the node is a file, this method returns `None`.
        """

    @abstractmethod
    def get_history(self, limit=None):
        """Provide backward history for this Node.

        Generator that yields `(path, rev, chg)` tuples, one for each revision
        in which the node was changed. This generator will follow copies and
        moves of a node (if the underlying version control system supports
        that), which will be indicated by the first element of the tuple
        (i.e. the path) changing.
        Starts with an entry for the current revision.

        :param limit: if given, yield at most ``limit`` results.
        """

    def get_previous(self):
        """Return the change event corresponding to the previous revision.

        This returns a `(path, rev, chg)` tuple.
        """
        skip = True
        for p in self.get_history(2):
            if skip:
                skip = False
            else:
                return p

    @abstractmethod
    def get_annotations(self):
        """Provide detailed backward history for the content of this Node.

        Retrieve an array of revisions, one `rev` for each line of content
        for that node.
        Only expected to work on (text) FILE nodes, of course.
        """

    @abstractmethod
    def get_properties(self):
        """Returns the properties (meta-data) of the node, as a dictionary.

        The set of properties depends on the version control system.
        """

    @abstractmethod
    def get_content_length(self):
        """The length in bytes of the content.

        Will be `None` for a directory.
        """

    content_length = property(lambda self: self.get_content_length())

    @abstractmethod
    def get_content_type(self):
        """The MIME type corresponding to the content, if known.

        Will be `None` for a directory.
        """

    content_type = property(lambda self: self.get_content_type())

    def get_name(self):
        return self.path.split("/")[-1]

    name = property(lambda self: self.get_name())

    @abstractmethod
    def get_last_modified(self):
        pass

    last_modified = property(lambda self: self.get_last_modified())

    isdir = property(lambda self: self.kind == Node.DIRECTORY)
    isfile = property(lambda self: self.kind == Node.FILE)

    def is_viewable(self, perm):
        """Return True if view permission is granted on the node."""
        return ("BROWSER_VIEW" if self.isdir else "FILE_VIEW") in perm(self.resource)

    can_view = is_viewable  # 0.12 compatibility


class Changeset(ABC):
    """Represents a set of changes committed at once in a repository."""

    ADD = "add"
    COPY = "copy"
    DELETE = "delete"
    EDIT = "edit"
    MOVE = "move"

    # change types which can have diff associated to them
    DIFF_CHANGES = (EDIT, COPY, MOVE)  # MERGE
    OTHER_CHANGES = (ADD, DELETE)
    ALL_CHANGES = DIFF_CHANGES + OTHER_CHANGES

    realm = RepositoryManager.changeset_realm

    @property
    def resource(self):
        return Resource(self.realm, self.rev, parent=self.repos.resource)

    def __init__(self, repos, rev, message, author, date):
        self.repos = repos
        self.rev = rev
        self.message = message or ""
        self.author = author or ""
        self.date = date

    def __repr__(self):
        name = f"{self.repos.name}@{self.rev}"
        return f"<{type(self).__name__} {name!r}>"

    def get_properties(self):
        """Returns the properties (meta-data) of the node, as a dictionary.

        The set of properties depends on the version control system.

        Warning: this used to yield 4-elements tuple (besides `name` and
        `text`, there were `wikiflag` and `htmlclass` values).
        This is now replaced by the usage of IPropertyRenderer (see #1601).
        """
        return []

    @abstractmethod
    def get_changes(self):
        """Generator that produces a tuple for every change in the changeset.

        The tuple will contain `(path, kind, change, base_path, base_rev)`,
        where `change` can be one of Changeset.ADD, Changeset.COPY,
        Changeset.DELETE, Changeset.EDIT or Changeset.MOVE,
        and `kind` is one of Node.FILE or Node.DIRECTORY.
        The `path` is the targeted path for the `change` (which is
        the ''deleted'' path  for a DELETE change).
        The `base_path` and `base_rev` are the source path and rev for the
        action (`None` and `-1` in the case of an ADD change).
        """

    def get_branches(self):
        """Yield branches to which this changeset belong.
        Each branch is given as a pair `(name, head)`, where `name` is
        the branch name and `head` a flag set if the changeset is a head
        for this branch (i.e. if it has no children changeset).
        """
        return []

    def get_tags(self):
        """Yield tags associated with this changeset.

        .. versionadded :: 1.0
        """
        return []

    def get_bookmarks(self):
        """Yield bookmarks associated with this changeset.

        .. versionadded :: 1.1.5
        """
        return []

    def is_viewable(self, perm):
        """Return True if view permission is granted on the changeset."""
        return "CHANGESET_VIEW" in perm(self.resource)

    can_view = is_viewable  # 0.12 compatibility


class EmptyChangeset(Changeset):
    """Changeset that contains no changes. This is typically used when the
    changeset can't be retrieved."""

    def __init__(self, repos, rev, message=None, author=None, date=None):
        if date is None:
            date = datetime(1970, 1, 1, tzinfo=utc)
        super().__init__(repos, rev, message, author, date)

    def get_changes(self):
        return iter([])


# Note: Since Trac 0.12, Exception PermissionDenied class is gone,
# and class Authorizer is gone as well.
#
# Fine-grained permissions are now handled via normal permission policies.
