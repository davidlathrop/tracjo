import pytest
from django.db import transaction
from django.db.models import F

from tracjo.core.cache import cache_manager, cached, key_to_id
from tracjo.core.models import CacheGeneration

pytestmark = pytest.mark.django_db


class Counter:
    calls = 0

    @cached
    def value(self):
        Counter.calls += 1
        return {"calls": Counter.calls}


class Keyed:
    def __init__(self, name):
        self.name = name
        self._cache_id = name
        self.calls = 0

    @cached("_cache_id")
    def value(self):
        self.calls += 1
        return (self.name, self.calls)


@pytest.fixture(autouse=True)
def _reset_counter():
    Counter.calls = 0


def test_key_to_id_is_stable_and_31_bits():
    assert key_to_id("a.b.c") == key_to_id("a.b.c")
    assert key_to_id("a.b.c") != key_to_id("a.b.d")
    assert 0 <= key_to_id("x" * 1000) <= 0x7FFFFFFF
    assert key_to_id("") == 0


def test_value_is_retrieved_once():
    counter = Counter()
    assert counter.value == {"calls": 1}
    assert counter.value is counter.value
    assert Counter.calls == 1
    # another instance shares the value: the class behaves as a singleton
    assert Counter().value == {"calls": 1}


def test_descriptor_is_returned_on_the_class():
    assert Counter.value.retriever.__name__ == "value"


def test_delete_invalidates():
    counter = Counter()
    assert counter.value == {"calls": 1}
    del counter.value
    assert counter.value == {"calls": 2}
    row = CacheGeneration.objects.get()
    assert row.generation == 0
    assert row.key.endswith("Counter.value")
    del counter.value
    assert CacheGeneration.objects.get().generation == 1
    assert counter.value == {"calls": 3}


def test_invalidation_by_another_process_is_seen_by_the_next_request():
    counter = Counter()
    del counter.value
    assert counter.value == {"calls": 1}

    # another process bumps the generation
    CacheGeneration.objects.update(generation=F("generation") + 1)
    # within the same request the value stays consistent...
    assert counter.value == {"calls": 1}
    # ...and is reloaded by the next one
    cache_manager.reset_metadata()
    assert counter.value == {"calls": 2}
    assert counter.value == {"calls": 2}


def test_invalidation_is_rolled_back_with_the_transaction():
    counter = Counter()
    del counter.value
    assert counter.value == {"calls": 1}
    try:
        with transaction.atomic():
            del counter.value
            raise RuntimeError
    except RuntimeError:
        pass
    assert CacheGeneration.objects.get().generation == 0
    # reloading after a rollback is harmless
    assert counter.value["calls"] in (1, 2)


def test_keyed_property():
    a, b = Keyed("a"), Keyed("b")
    assert a.value == ("a", 1)
    assert b.value == ("b", 1)
    assert isinstance(a._cache_id, int)
    del a.value
    assert a.value == ("a", 2)
    assert b.value == ("b", 1)
    # an instance created later for the same key shares the cached value
    assert Keyed("b").value == ("b", 1)


def test_clear_drops_everything():
    counter = Counter()
    assert counter.value == {"calls": 1}
    cache_manager.clear()
    assert counter.value == {"calls": 2}
