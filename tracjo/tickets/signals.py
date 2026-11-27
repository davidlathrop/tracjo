"""Signals sent when tickets and milestones change (Trac's
``ITicketChangeListener`` and ``IMilestoneChangeListener``).

Every signal is sent with the model class as ``sender`` (``Ticket`` or
``Milestone``) and the keyword arguments listed below, which are the
arguments Trac passes to the listener method of the same name. ``ticket``
and ``milestone`` are the model instances the operation was performed on,
in their state after the operation::

    from django.dispatch import receiver
    from tracjo.tickets.signals import ticket_changed

    @receiver(ticket_changed)
    def changed(sender, ticket, comment, author, old_values, **kwargs):
        ...

A model method is not the only way to change these tables: what must follow
*any* change of the data (caches) listens to Django's ``post_save`` and
``post_delete`` of the models instead.
"""

from django.dispatch import Signal

__all__ = [
    "milestone_changed",
    "milestone_created",
    "milestone_deleted",
    "ticket_change_deleted",
    "ticket_changed",
    "ticket_comment_modified",
    "ticket_created",
    "ticket_deleted",
]

#: A ticket was created. Arguments: ``ticket``.
#:
#: Sent by `Ticket.insert` after the change is committed. An error in a
#: receiver is logged and does not reach the caller.
ticket_created = Signal()

#: A ticket was modified. Arguments: ``ticket``, ``comment``, ``author``
#: and ``old_values``, a dictionary containing the previous values of the
#: fields that have changed.
#:
#: Sent by `Ticket.save_changes` after the change is committed. An error in
#: a receiver is logged and does not reach the caller.
ticket_changed = Signal()

#: A ticket was deleted. Arguments: ``ticket``, which still has its ``id``.
#:
#: Sent by `Ticket.delete` inside its transaction: an error in a receiver
#: cancels the deletion.
ticket_deleted = Signal()

#: A ticket comment was modified. Arguments: ``ticket``, ``cdate`` (the
#: `datetime` of the change the comment belongs to), ``author`` (of the
#: modification), ``comment`` and ``old_comment``.
#:
#: Sent by `Ticket.modify_comment` after the change is committed.
ticket_comment_modified = Signal()

#: A ticket change was deleted. Arguments: ``ticket``, ``cdate`` (the
#: `datetime` of the deleted change) and ``changes``, a dictionary mapping
#: each field that had changed to its ``(oldvalue, newvalue)`` tuple, as
#: they were stored.
#:
#: Sent by `Ticket.delete_change` after the change is committed.
ticket_change_deleted = Signal()

#: A milestone was created. Arguments: ``milestone``.
#:
#: Sent by `Milestone.insert` after the change is committed. An error in a
#: receiver is logged and does not reach the caller.
milestone_created = Signal()

#: A milestone was modified. Arguments: ``milestone`` and ``old_values``,
#: a dictionary containing the previous values of the milestone properties
#: that changed. Currently those properties can be ``name``, ``due``,
#: ``completed`` or ``description``.
#:
#: Sent by `Milestone.update` inside its transaction: an error in a
#: receiver cancels the update. Unlike the other "changed" signals it is
#: not sent after the transaction, because what refers to a milestone by
#: its name (its attachments) has to follow a renaming or be rolled back
#: with it.
milestone_changed = Signal()

#: A milestone was deleted. Arguments: ``milestone``, which still has its
#: ``name``.
#:
#: Sent by `Milestone.delete` inside its transaction: an error in a
#: receiver cancels the deletion.
milestone_deleted = Signal()
