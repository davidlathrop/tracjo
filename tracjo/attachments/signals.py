"""Signals sent when attachments change (Trac's
``IAttachmentChangeListener``).

Every signal is sent with ``sender=Attachment`` and the keyword arguments
listed below, which are the arguments Trac passes to the listener method
of the same name. ``attachment`` is the
`~tracjo.attachments.models.Attachment` instance the operation was
performed on, in its state after the operation::

    from django.dispatch import receiver
    from tracjo.attachments.signals import attachment_added

    @receiver(attachment_added)
    def notify(sender, attachment, **kwargs):
        if attachment.parent_realm == "ticket":
            ...

The three signals are sent once the operation is done, that is after the
row is written and the file is created, removed or moved, outside the
transaction of the operation itself. When the operation is part of a
larger one (`Attachment.delete_all`, `Attachment.reparent_all`, the
deletion or the renaming of the parent resource), the signal is sent for
each attachment before the larger transaction is committed. An error in a
receiver is logged and does not reach the caller.

Trac 1.6 still calls ``attachment_reparented(attachment, old_parent_realm,
old_parent_id)`` on the listeners which define that method of older
versions. There is no such signal: `attachment_moved` is sent for every
move and its arguments tell whether the parent changed.
"""

from django.dispatch import Signal

__all__ = ["attachment_added", "attachment_deleted", "attachment_moved"]

#: An attachment was added. Arguments: ``attachment``.
#:
#: Sent by `Attachment.insert` once the row and the file are written. An
#: error in a receiver is logged and does not reach the caller.
attachment_added = Signal()

#: An attachment was deleted. Arguments: ``attachment``, which still has
#: the parent, the file name and the other attributes of the attachment
#: that is gone.
#:
#: Sent by `Attachment.delete` once the row and the file are removed. An
#: error in a receiver is logged and does not reach the caller.
attachment_deleted = Signal()

#: An attachment was renamed or moved to another resource. Arguments:
#: ``attachment`` (which has the new parent and file name),
#: ``old_parent_realm``, ``old_parent_id`` and ``old_filename``.
#:
#: Sent by `Attachment.move` and, for each attachment, by
#: `Attachment.reparent_all`, once the row is updated and the file is
#: moved. An error in a receiver is logged and does not reach the caller.
attachment_moved = Signal()
