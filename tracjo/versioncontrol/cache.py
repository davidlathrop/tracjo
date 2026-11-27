"""Database cache of the history of a repository (ported from
``trac.versioncontrol.cache``).

`CachedRepository` wraps the `Repository` of a backend and keeps its
changesets in the ``revision`` and ``node_change`` tables, so that the
timeline, the search and the logs need not ask the version control system.
Its metadata (``repository_dir``, ``youngest_rev``) are rows of the
``repository`` table.

The queries are expressed with the ORM; the prefix matches of Trac's
``LIKE`` clauses are ``startswith`` lookups, which Django escapes for each
database.
"""

import os

from django.db import IntegrityError, transaction
from django.db.models import Case, CharField, F, Max, Min, Q, Value, When

from tracjo.core.cache import cache_manager, cached, key_to_id
from tracjo.core.exceptions import TracError
from tracjo.utils.translation import _

from .api import Changeset, Node, NoSuchChangeset, Repository

__all__ = [
    "CACHE_METADATA_KEYS",
    "CACHE_REPOSITORY_DIR",
    "CACHE_YOUNGEST_REV",
    "CachedChangeset",
    "CachedRepository",
    "invalidate_metadata",
]

_kindmap = {"D": Node.DIRECTORY, "F": Node.FILE}
_actionmap = {
    "A": Changeset.ADD,
    "C": Changeset.COPY,
    "D": Changeset.DELETE,
    "E": Changeset.EDIT,
    "M": Changeset.MOVE,
}


def _invert_dict(d):
    return dict(zip(d.values(), list(d), strict=True))


_inverted_kindmap = _invert_dict(_kindmap)
_inverted_actionmap = _invert_dict(_actionmap)

CACHE_REPOSITORY_DIR = "repository_dir"
CACHE_YOUNGEST_REV = "youngest_rev"

CACHE_METADATA_KEYS = (CACHE_REPOSITORY_DIR, CACHE_YOUNGEST_REV)


def _norm_reponame(repos):
    return repos.reponame or "(default)"


def _revisions():
    from .models import Revision

    return Revision.objects


def _node_changes():
    from .models import NodeChange

    return NodeChange.objects


def _attributes():
    from .models import RepositoryAttribute

    return RepositoryAttribute.objects


class CachedRepository(Repository):
    has_linear_changesets = False

    scope = property(lambda self: self.repos.scope)

    def __init__(self, repos, log):
        self.repos = repos
        self._metadata_id = str(self.repos.id)
        Repository.__init__(self, repos.name, repos.params, log)

    def close(self):
        self.repos.close()

    def get_base(self):
        return self.repos.get_base()

    def get_quickjump_entries(self, rev):
        return self.repos.get_quickjump_entries(self.normalize_rev(rev))

    def get_path_url(self, path, rev):
        return self.repos.get_path_url(path, rev)

    def get_changeset(self, rev):
        return CachedChangeset(self, self.normalize_rev(rev))

    def get_changeset_uid(self, rev):
        return self.repos.get_changeset_uid(rev)

    def get_changesets(self, start, stop):
        revs = (
            _revisions()
            .filter(repos=self.id, time__gte=start, time__lt=stop)
            .order_by("-time", "-rev")
            .values_list("rev", flat=True)
        )
        for rev in revs:
            try:
                changeset = self.get_changeset(rev)
            except NoSuchChangeset:
                continue  # skip changesets currently being resync'ed
            yield changeset

    def sync_changeset(self, rev):
        cset = self.repos.get_changeset(rev)
        srev = self.db_rev(cset.rev)
        old_cset = None

        with transaction.atomic():
            try:
                old_cset = CachedChangeset(self, cset.rev)
            except NoSuchChangeset:
                old_cset = None
            if old_cset:
                _revisions().filter(repos=self.id, rev=srev).update(
                    time=cset.date, author=cset.author, message=cset.message
                )
            else:
                self.insert_changeset(cset.rev, cset)
        return old_cset

    @cached("_metadata_id")
    def metadata(self):
        """Retrieve data for the cached `metadata` attribute."""
        return dict(
            _attributes()
            .filter(id=self.id, name__in=CACHE_METADATA_KEYS)
            .values_list("name", "value")
        )

    def sync(self, feedback=None, clean=False):
        if clean:
            self.remove_cache()

        metadata = self.metadata
        self.save_metadata(metadata)

        # -- retrieve the youngest revision in the repository and the youngest
        #    revision cached so far
        self.repos.clear()
        repos_youngest = self.repos.youngest_rev
        youngest = metadata.get(CACHE_YOUNGEST_REV)

        # -- verify and normalize youngest revision
        if youngest:
            youngest = self.repos.normalize_rev(youngest)
            if not youngest:
                self.log.debug(
                    "normalize_rev failed (youngest_rev=%r, reponame=%s)",
                    self.youngest_rev,
                    _norm_reponame(self),
                )
        else:
            self.log.debug(
                "cache metadata undefined (youngest_rev=%r, reponame=%s)",
                self.youngest_rev,
                _norm_reponame(self),
            )
            youngest = None

        # -- compare them and try to resync if different
        next_youngest = None
        if youngest != repos_youngest:
            self.log.info(
                "repos rev [%s] != cached rev [%s] in '%s'",
                repos_youngest,
                youngest,
                _norm_reponame(self),
            )
            if youngest:
                next_youngest = self.repos.next_rev(youngest)
            else:
                try:
                    next_youngest = self.repos.oldest_rev
                    # Ugly hack needed because doing that every time in
                    # oldest_rev suffers from horrendeous performance (#5213)
                    if self.repos.scope != "/" and not self.repos.has_node(
                        "/", next_youngest
                    ):
                        next_youngest = self.repos.next_rev(
                            next_youngest, find_initial_rev=True
                        )
                    next_youngest = self.repos.normalize_rev(next_youngest)
                except TracError:
                    # can't normalize oldest_rev: repository was empty
                    return

            if next_youngest is None:  # nothing to cache yet
                return
            srev = self.db_rev(next_youngest)

            # 0. first check if there's no (obvious) resync in progress
            if _revisions().filter(repos=self.id, rev=srev).exists():
                # already there, but in progress, so keep ''previous''
                # notion of 'youngest'
                self.repos.clear(youngest_rev=youngest)
                return

            # prepare for resyncing (there might still be a race
            # condition at this point)
            while next_youngest is not None:
                srev = self.db_rev(next_youngest)

                try:
                    with transaction.atomic():
                        self.log.info(
                            "Trying to sync revision [%s] in '%s'",
                            next_youngest,
                            _norm_reponame(self),
                        )
                        cset = self.repos.get_changeset(next_youngest)
                        try:
                            # steps 1. and 2.
                            self.insert_changeset(next_youngest, cset)
                        except Exception as e:  # *another* 1.1. resync attempt won
                            if isinstance(e, IntegrityError):
                                self.log.warning(
                                    "Revision %s in '%s' already cached: %r",
                                    next_youngest,
                                    _norm_reponame(self),
                                    e,
                                )
                            else:
                                self.log.error(
                                    "Unable to create cache records for "
                                    "revision %s in '%s': %r",
                                    next_youngest,
                                    _norm_reponame(self),
                                    e,
                                )
                            raise _SyncAborted from e

                        # 3. update 'youngest_rev' metadata (minimize
                        # possibility of failures at point 0.)
                        _attributes().filter(
                            id=self.id, name=CACHE_YOUNGEST_REV
                        ).update(value=str(next_youngest))
                        del self.metadata
                except _SyncAborted:
                    # the other resync attempts is also
                    # potentially still in progress, so for our
                    # process/thread, keep ''previous'' notion of
                    # 'youngest'
                    self.repos.clear(youngest_rev=youngest)
                    return

                # 4. iterate (1. should always succeed now)
                youngest = next_youngest
                next_youngest = self.repos.next_rev(next_youngest)

                # 5. provide some feedback
                if feedback:
                    feedback(youngest)

    def remove_cache(self):
        """Remove the repository cache."""
        self.log.info("Cleaning cache in '%s'", _norm_reponame(self))
        with transaction.atomic():
            _revisions().filter(repos=self.id).delete()
            _node_changes().filter(repos=self.id).delete()
            attributes = _attributes()
            attributes.filter(id=self.id, name__in=CACHE_METADATA_KEYS).delete()
            attributes.bulk_create(
                [
                    attributes.model(id=self.id, name=k, value="")
                    for k in CACHE_METADATA_KEYS
                ]
            )
            del self.metadata

    def save_metadata(self, metadata):
        """Save the repository metadata."""
        with transaction.atomic():
            invalidate = False
            attributes = _attributes()

            # -- check that we're populating the cache for the correct
            #    repository
            repository_dir = metadata.get(CACHE_REPOSITORY_DIR)
            if repository_dir:
                # directory part of the repo name can vary on case insensitive
                # fs
                if os.path.normcase(repository_dir) != os.path.normcase(self.name):
                    self.log.info(
                        "'repository_dir' has changed from %r to %r",
                        repository_dir,
                        self.name,
                    )
                    raise TracError(
                        _(
                            "The repository directory has changed, "
                            "you should resynchronize the "
                            "repository with: trac-admin $ENV "
                            "repository resync '%(reponame)s'",
                            reponame=_norm_reponame(self),
                        )
                    )
            elif repository_dir is None:
                self.log.info('Storing initial "repository_dir": %s', self.name)
                attributes.bulk_create(
                    [
                        attributes.model(
                            id=self.id, name=CACHE_REPOSITORY_DIR, value=self.name
                        )
                    ]
                )
                invalidate = True
            else:  # 'repository_dir' cleared by a resync
                self.log.info('Resetting "repository_dir": %s', self.name)
                attributes.filter(id=self.id, name=CACHE_REPOSITORY_DIR).update(
                    value=self.name
                )
                invalidate = True

            # -- insert a 'youngeset_rev' for the repository if necessary
            if CACHE_YOUNGEST_REV not in metadata:
                attributes.bulk_create(
                    [attributes.model(id=self.id, name=CACHE_YOUNGEST_REV, value="")]
                )
                invalidate = True

            if invalidate:
                del self.metadata

    def insert_changeset(self, rev, cset):
        """Create revision and node_change records for the given changeset
        instance."""
        srev = self.db_rev(rev)
        with transaction.atomic():
            # 1. Attempt to resync the 'revision' table.  In case of
            # concurrent syncs, only such insert into the `revision` table
            # will succeed, the others will fail and raise an exception.
            _revisions().create(
                repos=self.id,
                rev=srev,
                time=cset.date,
                author=cset.author,
                message=cset.message,
            )
            # 2. now *only* one process was able to get there (i.e. there
            # *shouldn't* be any race condition here)
            node_changes = []
            for path, kind, action, bpath, brev in cset.get_changes():
                self.log.debug(
                    "Caching node change in [%s] in '%s': %r",
                    rev,
                    _norm_reponame(self.repos),
                    (path, kind, action, bpath, brev),
                )
                node_changes.append(
                    _node_changes().model(
                        repos=self.id,
                        rev=srev,
                        path=path,
                        node_type=_inverted_kindmap[kind],
                        change_type=_inverted_actionmap[action],
                        base_path=bpath,
                        base_rev=brev,
                    )
                )
            _node_changes().bulk_create(node_changes)

    def get_node(self, path, rev=None):
        return self.repos.get_node(path, self.normalize_rev(rev))

    def _get_node_revs(self, path, last=None, first=None):
        """Return the revisions affecting `path` between `first` and `last`
        revisions.
        """
        last = self.normalize_rev(last)
        slast = self.db_rev(last)
        self.get_node(path, last)  # Check node existence
        node_changes = _node_changes().filter(repos=self.id)
        if first is None:
            first = node_changes.filter(
                rev__lte=slast, path=path, change_type__in=("A", "C", "M")
            ).aggregate(rev=Max("rev"))["rev"]
            first = int(first) if first is not None else 0
        sfirst = self.db_rev(first)
        revs = (
            node_changes.filter(rev__gte=sfirst, rev__lte=slast)
            .filter(Q(path=path) | Q(path__startswith=path + "/"))
            .values_list("rev", flat=True)
            .order_by()
            .distinct()
        )
        return [int(rev) for rev in revs]

    def _get_changed_revs(self, node_infos):
        if not node_infos:
            return {}

        node_infos = [(node, self.normalize_rev(first)) for node, first in node_infos]
        sfirst = self.db_rev(min(first for node, first in node_infos))
        slast = self.db_rev(max(node.rev for node, first in node_infos))
        path_infos = {node.path: (node, first) for node, first in node_infos}
        path_revs = {node.path: [] for node, first in node_infos}

        # Prevent "too many SQL variables" since max number of parameters is
        # 999 on SQLite. No limitation on PostgreSQL and MySQL.
        idx = 0
        delta = (999 - 3) // 5
        node_changes = _node_changes().filter(
            repos=self.id, rev__gte=sfirst, rev__lte=slast
        )
        while idx < len(node_infos):
            subset = node_infos[idx : idx + delta]
            idx += delta
            paths = [node.path for node, first in subset]

            # The path of the node a change is below.
            node_path = Case(
                When(path__in=paths, then=F("path")),
                *(When(path__startswith=p + "/", then=Value(p)) for p in paths),
                output_field=CharField(),
            )
            condition = Q(path__in=paths)
            for p in paths:
                condition |= Q(path__startswith=p + "/")
            rows = (
                node_changes.filter(condition)
                .annotate(node_path=node_path)
                .values_list("rev", "node_path")
                .order_by()
                .distinct()
            )
            for srev, path in rows:
                rev = self.rev_db(srev)
                node, first = path_infos[path]
                if first <= rev <= node.rev:
                    path_revs[path].append(rev)

        return path_revs

    def has_node(self, path, rev=None):
        return self.repos.has_node(path, self.normalize_rev(rev))

    def get_oldest_rev(self):
        return self.repos.oldest_rev

    def get_youngest_rev(self):
        return self.rev_db(self.metadata.get(CACHE_YOUNGEST_REV))

    def previous_rev(self, rev, path=""):
        # Hitting the repository directly is faster than searching the
        # database.  When there is a long stretch of inactivity on a file (in
        # particular, when a file is added late in the history) the database
        # query can take a very long time to determine that there is no
        # previous revision in the node_changes table.  However, the repository
        # will have a datastructure that will allow it to find the previous
        # version of a node fairly directly.
        # if self.has_linear_changesets:
        #    return self._next_prev_rev('<', rev, path)
        return self.repos.previous_rev(self.normalize_rev(rev), path)

    def next_rev(self, rev, path=""):
        if self.has_linear_changesets:
            return self._next_prev_rev(">", rev, path)
        else:
            return self.repos.next_rev(self.normalize_rev(rev), path)

    def _next_prev_rev(self, direction, rev, path=""):
        srev = self.db_rev(rev)
        # the changeset revs are sequence of ints:
        aggregate = Max if direction == "<" else Min
        lookup = "rev__lt" if direction == "<" else "rev__gt"
        if path:
            path = path.lstrip("/")
            # changes on path itself or its children
            condition = Q(path=path) | Q(path__startswith=path + "/")
            # deletion of path ancestors
            components = path.lstrip("/").split("/")
            parents = ["/".join(components[:i]) for i in range(1, len(components) + 1)]
            condition |= Q(path__in=parents, change_type="D")
            rows = _node_changes().filter(condition)
        else:
            rows = _revisions().all()
        rev = rows.filter(repos=self.id, **{lookup: srev}).aggregate(
            rev=aggregate("rev")
        )["rev"]
        if rev is not None:
            return int(rev)

    def parent_revs(self, rev):
        if self.has_linear_changesets:
            return Repository.parent_revs(self, rev)
        else:
            return self.repos.parent_revs(rev)

    def rev_older_than(self, rev1, rev2):
        return self.repos.rev_older_than(
            self.normalize_rev(rev1), self.normalize_rev(rev2)
        )

    def get_path_history(self, path, rev=None, limit=None):
        return self.repos.get_path_history(path, self.normalize_rev(rev), limit)

    def normalize_path(self, path):
        return self.repos.normalize_path(path)

    def normalize_rev(self, rev):
        if rev is None or (
            isinstance(rev, str) and rev.lower() in ("", "head", "latest", "youngest")
        ):
            return self.rev_db(self.youngest_rev or 0)
        else:
            try:
                rev = int(rev)
                youngest_rev = int(self.youngest_rev)
            except ValueError, TypeError:
                pass
            else:
                if rev <= youngest_rev:
                    return rev
            raise NoSuchChangeset(rev)

    def db_rev(self, rev):
        """Convert a revision to its representation in the database."""
        return str(rev)

    def rev_db(self, rev):
        """Convert a revision from its representation in the database."""
        return rev

    def get_changes(self, old_path, old_rev, new_path, new_rev, ignore_ancestry=1):
        return self.repos.get_changes(
            old_path,
            self.normalize_rev(old_rev),
            new_path,
            self.normalize_rev(new_rev),
            ignore_ancestry,
        )


class CachedChangeset(Changeset):
    def __init__(self, repos, rev):
        drev = repos.db_rev(rev)
        row = (
            _revisions()
            .filter(repos=repos.id, rev=drev)
            .values_list("time", "author", "message")
            .first()
        )
        if row is None:
            repos.log.debug(
                "Missing revision record (%r, %r) in '%s'",
                repos.id,
                drev,
                _norm_reponame(repos),
            )
            raise NoSuchChangeset(rev)
        date, author, message = row
        Changeset.__init__(self, repos, repos.rev_db(rev), message, author, date)

    def get_changes(self):
        rows = (
            _node_changes()
            .filter(repos=self.repos.id, rev=self.repos.db_rev(self.rev))
            .values_list("path", "node_type", "change_type", "base_path", "base_rev")
        )
        for path, kind, change, base_path, base_rev in sorted(
            rows, key=lambda row: tuple("" if v is None else v for v in row)
        ):
            kind = _kindmap[kind]
            change = _actionmap[change]
            yield path, kind, change, base_path, self.repos.rev_db(base_rev)

    def get_properties(self):
        return self.repos.repos.get_changeset(self.rev).get_properties()


class _SyncAborted(Exception):
    """The changeset could not be cached: roll back and stop."""


def invalidate_metadata(repos_id):
    """Invalidate the cached `CachedRepository.metadata` of the repository
    whose id is `repos_id`.

    Done by `CachedRepository` itself after it changes them; needed after
    the metadata rows are changed by other means (see
    `tracjo.versioncontrol.apps`).
    """
    key = CachedRepository.metadata.make_key(CachedRepository)
    cache_manager.invalidate(key_to_id(f"{key}:{repos_id}"))
