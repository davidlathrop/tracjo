"""Process-level caching kept coherent across processes by the database
(ported from ``trac.cache``).

Each cached value is identified by an integer id and carries a generation
number stored in the `CacheGeneration` table. Every process keeps its own
copy of the value; invalidating it bumps the generation in the database,
which tells all other processes to reload theirs. The generations are read
once per request, so a request sees a consistent set of cached values and
checking for staleness costs a single query.

This needs no cache server and works with every database backend, which is
why it is used for small, hot, rarely-changing data (configuration,
permission rules, ticket fields, wiki page names) instead of Django's cache
framework.
"""

import functools
import threading

from asgiref.local import Local
from django.db import DatabaseError, connection, transaction
from django.db.models import F

__all__ = ["CacheManager", "cache_manager", "cached", "key_to_id"]

_id_to_key = {}


def key_to_id(s):
    """Return a stable 31-bit hash of the given cache key."""
    result = ord(s[0]) << 7 if s else 0
    for c in s:
        result = ((1000003 * result) & 0x7FFFFFFF) ^ ord(c)
    result ^= len(s)
    _id_to_key[result] = s
    return result


class CacheManager:
    """Keeps cached values and their generation bookkeeping."""

    def __init__(self):
        self._cache = {}
        self._local = Local()
        self._lock = threading.RLock()

    # -- request scope

    def reset_metadata(self):
        """Forget the per-request generation snapshot.

        Called at the start and end of every request so that the next
        request re-reads the generations from the database.
        """
        self._local.meta = None
        self._local.cache = None

    def clear(self):
        """Drop every cached value held by this process."""
        with self._lock:
            self._cache.clear()
        self.reset_metadata()

    # -- public interface

    def get(self, id, retriever, instance=None):
        """Return the cached value for `id`, calling `retriever(instance)`
        to (re)load it when it is missing or stale."""
        local_meta = getattr(self._local, "meta", None)
        local_cache = getattr(self._local, "cache", None)
        if local_meta is None:
            # First cache access of this request: snapshot the generations
            # and take a request-local copy of the process cache.
            local_meta = self._load_metadata()
            if local_meta is None:
                # The table doesn't exist yet (before the first `migrate`).
                return retriever(instance)
            self._local.meta = local_meta
            self._local.cache = local_cache = self._cache.copy()

        db_generation = local_meta.get(id, -1)

        try:
            data, generation = local_cache[id]
            if generation == db_generation:
                return data
        except KeyError:
            pass

        with self._lock:
            try:
                data, generation = local_cache[id] = self._cache[id]
                if generation == db_generation:
                    return data
            except KeyError:
                generation = None  # force retrieval

            # The process cache may be newer than this request's snapshot.
            db_generation = self._load_generation(id)
            if db_generation == generation:
                return data

            data = retriever(instance)
            local_cache[id] = self._cache[id] = data, db_generation
            local_meta[id] = db_generation
            return data

    def invalidate(self, id):
        """Invalidate the cached value for `id` in every process."""
        from .models import CacheGeneration

        with transaction.atomic(), self._lock:
            updated = CacheGeneration.objects.filter(pk=id).update(
                generation=F("generation") + 1
            )
            if not updated:
                CacheGeneration.objects.get_or_create(
                    pk=id,
                    defaults={"generation": 0, "key": _id_to_key.get(id, "<unknown>")},
                )
            self._cache.pop(id, None)
            local_cache = getattr(self._local, "cache", None)
            if local_cache is not None:
                local_cache.pop(id, None)

    # -- internals

    def _load_metadata(self):
        from .models import CacheGeneration

        try:
            return dict(CacheGeneration.objects.values_list("id", "generation"))
        except DatabaseError:
            if connection.in_atomic_block:
                raise
            return None

    def _load_generation(self, id):
        from .models import CacheGeneration

        generation = (
            CacheGeneration.objects.filter(pk=id)
            .values_list("generation", flat=True)
            .first()
        )
        return -1 if generation is None else generation


#: The process-wide cache manager.
cache_manager = CacheManager()


class CachedPropertyBase(property):
    """Base class for cached property descriptors."""

    def __init__(self, retriever):
        self.retriever = retriever
        functools.update_wrapper(self, retriever)

    def make_key(self, cls):
        attr = self.retriever.__name__
        for base in cls.mro():
            if base.__dict__.get(attr) is self:
                cls = base
                break
        return f"{cls.__module__}.{cls.__name__}.{attr}"


class CachedSingletonProperty(CachedPropertyBase):
    """Cached property for classes that behave as singletons, such as
    components. The cache key is derived from the module, class and
    attribute names alone."""

    def _id(self, owner):
        try:
            return self.id
        except AttributeError:
            self.id = key_to_id(self.make_key(owner))
            return self.id

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return cache_manager.get(self._id(type(instance)), self.retriever, instance)

    def __delete__(self, instance):
        cache_manager.invalidate(self._id(type(instance)))


class CachedProperty(CachedPropertyBase):
    """Cached property for classes with several instances. The cache key
    is extended with the string found in the instance attribute
    `key_attr`, which is overwritten with the computed id on first use."""

    def __init__(self, retriever, key_attr):
        super().__init__(retriever)
        self.key_attr = key_attr

    def _id(self, instance):
        id = getattr(instance, self.key_attr)
        if isinstance(id, str):
            id = key_to_id(self.make_key(type(instance)) + ":" + id)
            setattr(instance, self.key_attr, id)
        return id

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return cache_manager.get(self._id(instance), self.retriever, instance)

    def __delete__(self, instance):
        cache_manager.invalidate(self._id(instance))


def cached(fn_or_attr=None):
    r"""Method decorator turning a data retrieval method into a cached
    attribute.

    Reading the attribute returns the cached value; the retrieval method
    runs on first use and again after the value has been invalidated,
    which is done by ``del``\ eting the attribute::

        class WikiSystem(Component):
            @cached
            def pages(self):
                return set(WikiPage.objects.values_list("name", flat=True))

        del WikiSystem().pages    # after a page was added or removed

    For classes with more than one instance, pass the name of an instance
    attribute holding a string unique to the instance::

        class Repository:
            def __init__(self, name):
                self._metadata_id = name

            @cached("_metadata_id")
            def metadata(self):
                ...
    """
    if callable(fn_or_attr):
        return CachedSingletonProperty(fn_or_attr)

    def decorator(fn):
        return CachedProperty(fn, fn_or_attr)

    return decorator
