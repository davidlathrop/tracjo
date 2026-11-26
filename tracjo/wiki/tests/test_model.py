"""Wiki pages (``trac/wiki/tests/model.py``)."""

from datetime import datetime

import pytest
from django.db import IntegrityError, connection, transaction

from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, resource_exists
from tracjo.utils.datefmt import from_utimestamp, to_utimestamp, utc
from tracjo.wiki import signals
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db


class WikiChangeListener:
    """Records the signals of `tracjo.wiki.signals`, as the change listener
    of Trac's tests records the calls."""

    def __init__(self):
        self.added = []
        self.changed = []
        self.deleted = []
        self.deleted_version = []
        self.renamed = []
        self.comment_modified = []

    def wiki_page_added(self, sender, page, **kwargs):
        self.added.append(page)

    def wiki_page_changed(self, sender, page, version, t, comment, author, **kwargs):
        self.changed.append((page, version, t, comment, author))

    def wiki_page_deleted(self, sender, page, **kwargs):
        self.deleted.append(page)

    def wiki_page_version_deleted(self, sender, page, **kwargs):
        self.deleted_version.append(page)

    def wiki_page_renamed(self, sender, page, old_name, **kwargs):
        self.renamed.append((page, old_name))

    def wiki_page_comment_modified(self, sender, page, old_comment, **kwargs):
        self.comment_modified.append((page, old_comment))


@pytest.fixture
def listener():
    listener = WikiChangeListener()
    names = signals.__all__
    for name in names:
        getattr(signals, name).connect(getattr(listener, name), sender=WikiPage)
    yield listener
    for name in names:
        getattr(signals, name).disconnect(getattr(listener, name), sender=WikiPage)


def insert(*rows):
    """Insert rows of the ``wiki`` table, given as Trac's tests give them:
    ``(name, version, time, author, text, comment, readonly)``, the time
    being in microseconds."""
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO wiki (name, version, time, author, text, comment, "
            "readonly) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
    WikiSystem().invalidate()


def select(name):
    """Return the rows of a page as they are in the database."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT version, time, author, text, comment, readonly "
            "FROM wiki WHERE name=%s ORDER BY version",
            (name,),
        )
        return cursor.fetchall()


def test_new_page():
    page = WikiPage.fetch()
    assert not page.exists
    assert page.name is None
    assert page.version == 0
    assert page.text == ""
    assert page.readonly == 0
    assert page.author == ""
    assert page.comment == ""
    assert page.time is None
    assert repr(page) == "<WikiPage None>"


def test_existing_page():
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    insert(("TestPage", 1, to_utimestamp(t), "joe", "Bla bla", "Testing", 0))

    page = WikiPage.fetch("TestPage")
    assert page.exists
    assert page.name == "TestPage"
    assert page.version == 1
    assert page.resource.version is None
    assert page.text == "Bla bla"
    assert page.readonly == 0
    assert page.author == "joe"
    assert page.comment == "Testing"
    assert page.time == t
    assert repr(page) == "<WikiPage 'TestPage@1'>"

    history = list(page.get_history())
    assert len(history) == 1
    assert history[0] == (1, t, "joe", "Testing")

    page = WikiPage.fetch("TestPage", 1)
    assert page.resource.version == 1
    assert page.version == 1

    resource = Resource("wiki", "TestPage")
    page = WikiPage.fetch(resource, 1)
    assert page.version == 1


def test_create_page(listener):
    page = WikiPage.fetch()
    page.name = "TestPage"
    page.text = "Bla bla"
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    page.save_changes("joe", "Testing", t)

    assert page.exists
    assert page.version == 1
    assert page.resource.version is None
    assert page.readonly == 0
    assert page.author == "joe"
    assert page.comment == "Testing"
    assert page.time == t

    assert select("TestPage") == [(1, to_utimestamp(t), "joe", "Bla bla", "Testing", 0)]

    assert listener.added[0] is page


def test_update_page(listener):
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    insert(("TestPage", 1, to_utimestamp(t), "joe", "Bla bla", "Testing", 0))

    page = WikiPage.fetch("TestPage")
    page.text = "Bla"
    page.save_changes("kate", "Changing", t2)

    assert page.version == 2
    assert page.resource.version is None
    assert page.readonly == 0
    assert page.author == "kate"
    assert page.comment == "Changing"
    assert page.time == t2

    rows = select("TestPage")
    assert len(rows) == 2
    assert rows[0] == (1, to_utimestamp(t), "joe", "Bla bla", "Testing", 0)
    assert rows[1] == (2, to_utimestamp(t2), "kate", "Bla", "Changing", 0)

    assert listener.changed[0] == (page, 2, t2, "Changing", "kate")
    assert listener.added == []

    page = WikiPage.fetch("TestPage")
    history = list(page.get_history())
    assert len(history) == 2
    assert history[0] == (2, t2, "kate", "Changing")
    assert history[1] == (1, t, "joe", "Testing")


def test_delete_page(listener):
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))

    page = WikiPage.fetch("TestPage")
    page.remove()

    assert not page.exists

    assert select("TestPage") == []

    assert listener.deleted[0] is page
    assert listener.deleted_version == []


def test_delete_page_version(listener):
    insert(
        ("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0),
        ("TestPage", 2, 43, "kate", "Bla", "Changing", 0),
    )

    page = WikiPage.fetch("TestPage")
    page.remove(version=2)

    assert page.exists
    assert select("TestPage") == [(1, 42, "joe", "Bla bla", "Testing", 0)]

    assert listener.deleted_version[0] is page
    assert listener.deleted == []
    # the page is now at the version that is left
    assert page.version == 1
    assert page.text == "Bla bla"
    assert page.author == "joe"
    assert page.time == from_utimestamp(42)


def test_delete_page_last_version(listener):
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))

    page = WikiPage.fetch("TestPage")
    page.remove(version=1)

    assert not page.exists

    assert select("TestPage") == []

    assert listener.deleted[0] is page


def test_rename_page(listener):
    data = (1, 42, "joe", "Bla bla", "Testing", 0)
    insert(("TestPage", *data))
    # Trac's test also checks that the attachments of the page follow it:
    # that is tested with the attachments, which subscribe to the signal.

    page = WikiPage.fetch("TestPage")
    page.rename("PageRenamed")
    assert page.name == "PageRenamed"
    assert page.resource.id == "PageRenamed"

    assert select("PageRenamed") == [data]

    old_page = WikiPage.fetch("TestPage")
    assert not old_page.exists

    assert select("TestPage") == []

    assert listener.renamed[0] == (page, "TestPage")


def test_edit_comment_of_page_version(listener):
    insert(
        ("TestPage", 1, 42, "joe", "Bla bla", "old 1", 0),
        ("TestPage", 2, 43, "kate", "Bla", "old 2", 0),
    )

    page = WikiPage.fetch("TestPage")
    page.edit_comment("edited comment two")

    old_page = WikiPage.fetch("TestPage", 1)
    old_page.edit_comment("new comment one")

    assert page.comment == "edited comment two"
    assert old_page.comment == "new comment one"
    assert select("TestPage") == [
        (1, 42, "joe", "Bla bla", "new comment one", 0),
        (2, 43, "kate", "Bla", "edited comment two", 0),
    ]

    assert listener.comment_modified[0] == (page, "old 2")
    assert listener.comment_modified[1] == (old_page, "old 1")


def test_invalid_page_name():
    invalid_names = (
        "../Page",
        "Page/..",
        "Page/////SubPage",
        "Page/./SubPage",
        "/PagePrefix",
        "PageSuffix/",
    )

    for name in invalid_names:
        page = WikiPage.fetch()
        page.name = name
        page.text = "Bla bla"
        t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
        with pytest.raises(TracError):
            page.save_changes("joe", "Testing", t)

    page = WikiPage.fetch()
    page.name = "TestPage"
    page.text = "Bla bla"
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    page.save_changes("joe", "Testing", t)
    for name in invalid_names:
        page = WikiPage.fetch("TestPage")
        with pytest.raises(TracError):
            page.rename(name)


def test_invalid_version():
    insert(
        ("TestPage", 1, 42, "joe", "First revision", "Rev1", 0),
        ("TestPage", 2, 42, "joe", "Second revision", "Rev2", 0),
    )

    page = WikiPage.fetch("TestPage", "1abc")
    assert page.version == 2

    resource = Resource("wiki", "TestPage")
    page = WikiPage.fetch(resource, "1abc")
    assert page.version == 2

    resource = Resource("wiki", "TestPage", "1abc")
    page = WikiPage.fetch(resource)
    assert page.version == 2

    resource = Resource("wiki", "TestPage", 1)
    page = WikiPage.fetch(resource)
    assert page.version == 1

    resource = Resource("wiki", "TestPage", 2)
    page = WikiPage.fetch(resource, 1)
    assert page.version == 1


# -- more of the model


def _create(name="TestPage", text="Bla bla", author="joe", comment="Testing", t=None):
    page = WikiPage.fetch(name)
    page.text = text
    page.save_changes(author, comment, t)
    return page


def test_missing_page_and_version():
    _create()
    page = WikiPage.fetch("Missing")
    assert not page.exists
    assert page.name == "Missing"
    assert page.version == 0
    assert page.text == ""
    assert page.pk is None
    assert repr(page) == "<WikiPage 'Missing@0'>"

    page = WikiPage.fetch("TestPage", 7)
    assert not page.exists
    assert page.version == 0
    assert page.resource == Resource("wiki", "TestPage", 7)


def test_error_messages():
    page = WikiPage.fetch("Missing")
    for operation, message in (
        (page.remove, "Cannot delete non-existent page"),
        (lambda: page.rename("Other"), "Cannot rename non-existent page"),
        (lambda: page.edit_comment("x"), "Cannot edit comment of non-existent page"),
        (lambda: page.save_changes("joe", ""), "Page not modified"),
    ):
        with pytest.raises(TracError) as excinfo:
            operation()
        assert str(excinfo.value) == message

    page.name = "Bad/../Name"
    page.text = "text"
    with pytest.raises(TracError) as excinfo:
        page.save_changes("joe", "")
    assert str(excinfo.value) == "Invalid Wiki page name 'Bad/../Name'"

    page = _create()
    _create("Other")
    for new_name, message in (
        ("", "A new name is mandatory for a rename."),
        ("TestPage", "Page name is unchanged."),
        ("Bad//Name", "Invalid Wiki page name 'Bad//Name'"),
        ("Other", "The page 'Other' already exists."),
    ):
        with pytest.raises(TracError) as excinfo:
            page.rename(new_name)
        assert str(excinfo.value) == message
        assert page.name == "TestPage"


def test_save_unmodified_page():
    page = _create()
    with pytest.raises(TracError):
        page.save_changes("kate", "nothing new")
    assert page.version == 1
    assert len(select("TestPage")) == 1
    # also when loaded again
    with pytest.raises(TracError):
        WikiPage.fetch("TestPage").save_changes("kate", "nothing new")


def test_readonly_flag(listener):
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    page = _create(t=t)
    _create(text="More", author="kate", comment="Changing", t=t)

    page = WikiPage.fetch("TestPage")
    page.readonly = 1
    page.save_changes("admin", "", t)
    # no new version, and the flag is set for all versions
    assert page.version == 2
    assert [(row[0], row[5]) for row in select("TestPage")] == [(1, 1), (2, 1)]
    assert [row[2] for row in select("TestPage")] == ["joe", "kate"]
    assert WikiPage.fetch("TestPage").readonly == 1
    assert WikiPage.fetch("TestPage", 1).readonly == 1
    assert len(listener.changed) == 2

    # a new version takes the flag of the page
    page.text = "Even more"
    page.save_changes("kate", "", t)
    assert select("TestPage")[2][5] == 1


def test_readonly_null_is_zero():
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", None))
    assert WikiPage.fetch("TestPage").readonly == 0
    assert WikiPage.objects.get(name="TestPage").readonly == 0


def test_replace_text(listener):
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    page = _create(t=t)
    page.text = "Bla"
    page.save_changes("kate", "Changing", t2)

    page.text = "Replaced"
    page.save_changes("admin", "replacing", replace=True)
    assert page.version == 2
    # only the text of the version is replaced
    assert select("TestPage") == [
        (1, to_utimestamp(t), "joe", "Bla bla", "Testing", 0),
        (2, to_utimestamp(t2), "kate", "Replaced", "Changing", 0),
    ]
    assert len(listener.changed) == 2

    # a page without any version is created as usual
    new_page = WikiPage.fetch("NewPage")
    new_page.text = "New"
    new_page.save_changes("admin", "", replace=True)
    assert new_page.version == 1
    assert len(listener.added) == 2
    assert listener.added[0] is page
    assert listener.added[1] is new_page


def test_save_sets_time():
    page = _create()
    assert page.time.tzinfo is not None
    assert WikiPage.fetch("TestPage").time == page.time


def test_history_stops_at_the_version_of_the_page():
    _create()
    _create(text="two")
    _create(text="three")
    page = WikiPage.fetch("TestPage", 2)
    assert [version for version, *_rest in page.get_history()] == [2, 1]
    page = WikiPage.fetch("TestPage")
    assert [version for version, *_rest in page.get_history()] == [3, 2, 1]


def test_delete_older_version_keeps_the_page_as_it_is(listener):
    _create()
    _create(text="two")
    page = WikiPage.fetch("TestPage")
    page.remove(version=1)
    assert page.exists
    assert page.version == 2
    assert [row[0] for row in select("TestPage")] == [2]
    assert listener.deleted_version == [page]


def test_old_text_follows_what_is_stored():
    page = WikiPage.fetch("TestPage")
    assert page.old_text == ""
    page.text = "Bla bla"
    page.save_changes("joe", "")
    assert page.old_text == "Bla bla"
    assert page.old_readonly == 0

    row = WikiPage.objects.get(name="TestPage")
    assert row.old_text == "Bla bla"
    row.text = "changed, not saved"
    row.refresh_from_db()
    assert row.text == row.old_text == "Bla bla"
    row.text = "Bla"
    row.save_changes("kate", "through a row")
    assert row.version == 2
    assert [r[3] for r in select("TestPage")] == ["Bla bla", "Bla"]

    # a row loaded in part doesn't need more queries for that
    partial = WikiPage.objects.only("name").get(name="TestPage", version=1)
    assert "text" not in partial.__dict__


def test_page_as_new_instance():
    page = WikiPage(name="TestPage", version=0, text="Bla bla")
    assert not page.exists
    assert page.resource == Resource("wiki", "TestPage")
    page.save_changes("joe", "Testing")
    assert page.exists
    assert WikiPage.fetch("TestPage").text == "Bla bla"


def test_rows_are_unique():
    insert(("TestPage", 1, 42, "joe", "Bla bla", "Testing", 0))
    with pytest.raises(IntegrityError), transaction.atomic():
        WikiPage.objects.create(name="TestPage", version=1)


def test_str():
    assert str(_create()) == "TestPage@1"


# -- signals


def test_failing_listener_of_save_is_ignored():
    def fail(sender, **kwargs):
        raise RuntimeError("listener failure")

    signals.wiki_page_added.connect(fail)
    signals.wiki_page_changed.connect(fail)
    try:
        page = _create()
        assert page.exists
        page.text = "Bla"
        page.save_changes("kate", "")
        assert page.version == 2
    finally:
        signals.wiki_page_added.disconnect(fail)
        signals.wiki_page_changed.disconnect(fail)
    assert len(select("TestPage")) == 2


def test_failing_listener_cancels_deletion():
    def fail(sender, **kwargs):
        raise RuntimeError("the attachments cannot be deleted")

    page = _create()
    signals.wiki_page_deleted.connect(fail)
    try:
        with pytest.raises(RuntimeError):
            page.remove()
    finally:
        signals.wiki_page_deleted.disconnect(fail)
    assert len(select("TestPage")) == 1
    assert WikiSystem().has_page("TestPage")


def test_failing_listener_cancels_renaming():
    def fail(sender, **kwargs):
        raise RuntimeError("the attachments cannot be moved")

    page = _create()
    signals.wiki_page_renamed.connect(fail)
    try:
        with pytest.raises(RuntimeError):
            page.rename("PageRenamed")
    finally:
        signals.wiki_page_renamed.disconnect(fail)
    assert page.name == "TestPage"
    assert len(select("TestPage")) == 1
    assert select("PageRenamed") == []
    assert WikiSystem().has_page("TestPage")
    assert not WikiSystem().has_page("PageRenamed")


# -- the page names known to the wiki follow the pages


def test_pages_follow_the_model():
    wiki = WikiSystem()
    assert wiki.pages == set()

    page = _create()
    assert wiki.pages == {"TestPage"}
    assert resource_exists(page.resource)
    _create(text="two")
    assert wiki.pages == {"TestPage"}

    page = WikiPage.fetch("TestPage")
    page.rename("PageRenamed")
    assert wiki.pages == {"PageRenamed"}

    page.remove(version=2)
    assert wiki.pages == {"PageRenamed"}
    page.remove()
    assert wiki.pages == set()
    assert resource_exists(Resource("wiki", "PageRenamed")) is False


def test_pages_follow_rows_changed_by_other_means():
    wiki = WikiSystem()
    assert wiki.pages == set()

    row = WikiPage.objects.create(name="TestPage", version=1, text="Bla bla")
    assert wiki.pages == {"TestPage"}
    second = WikiPage.objects.create(name="TestPage", version=2, text="Bla")
    row.name = "Other"
    row.save()
    assert wiki.pages == {"TestPage", "Other"}
    second.delete()
    assert wiki.pages == {"Other"}
    WikiPage.objects.all().delete()
    assert wiki.pages == set()

    # bulk operations send no signals
    WikiPage.objects.bulk_create([WikiPage(name="Bulk", version=1, text="x")])
    assert wiki.pages == set()
    wiki.invalidate()
    assert wiki.pages == {"Bulk"}
