"""Signals sent when wiki pages change (Trac's ``IWikiChangeListener``).

Every signal is sent with ``sender=WikiPage`` and the keyword arguments
listed below, which are the arguments Trac passes to the listener method
of the same name. ``page`` is the `~tracjo.wiki.models.WikiPage` instance
the operation was performed on, in its state after the operation::

    from django.dispatch import receiver
    from tracjo.wiki.signals import wiki_page_changed

    @receiver(wiki_page_changed)
    def page_changed(sender, page, version, t, comment, author, **kwargs):
        ...

A model method is not the only way to change the ``wiki`` table: what must
follow *any* change of the data (caches) listens to Django's ``post_save``
and ``post_delete`` of the model instead.
"""

from django.dispatch import Signal

__all__ = [
    "wiki_page_added",
    "wiki_page_changed",
    "wiki_page_comment_modified",
    "wiki_page_deleted",
    "wiki_page_renamed",
    "wiki_page_version_deleted",
]

#: A new wiki page was added. Arguments: ``page``.
#:
#: Sent by `WikiPage.save_changes` after the change is committed. An error
#: in a receiver is logged and does not reach the caller.
wiki_page_added = Signal()

#: A page was modified. Arguments: ``page``, ``version`` (the version of
#: the page after the change), ``t`` (the `datetime` of the change),
#: ``comment`` and ``author``.
#:
#: Sent by `WikiPage.save_changes` after the change is committed. An error
#: in a receiver is logged and does not reach the caller.
wiki_page_changed = Signal()

#: A page was deleted, with all its versions. Arguments: ``page``.
#:
#: Sent by `WikiPage.remove` inside its transaction: an error in a receiver
#: cancels the deletion.
wiki_page_deleted = Signal()

#: A version of a page was deleted and the page still exists. Arguments:
#: ``page``.
#:
#: Sent by `WikiPage.remove` inside its transaction: an error in a receiver
#: cancels the deletion.
wiki_page_version_deleted = Signal()

#: A page was renamed. Arguments: ``page`` (which has the new name) and
#: ``old_name``.
#:
#: Sent by `WikiPage.rename` inside its transaction: an error in a receiver
#: cancels the renaming.
wiki_page_renamed = Signal()

#: The comment of a page version was modified. Arguments: ``page`` and
#: ``old_comment``.
#:
#: Sent by `WikiPage.edit_comment` after the change is committed.
wiki_page_comment_modified = Signal()
