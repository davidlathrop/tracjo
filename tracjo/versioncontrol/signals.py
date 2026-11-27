"""Signals sent when changesets are added to or modified in a repository
(Trac's ``IRepositoryChangeListener``).

They are sent by `RepositoryManager.notify`, which the ``changeset added``
and ``changeset modified`` commands call from the hooks of the version
control system (post-commit, post-revprop-change), once for each revision
named on the command line. ``sender`` is the class of the repository and
the keyword arguments are those Trac passes to the listener method of the
same name::

    from django.dispatch import receiver
    from tracjo.versioncontrol.signals import changeset_added

    @receiver(changeset_added)
    def added(sender, repos, changeset, **kwargs):
        ...

The signals are sent after the repository cache (when the repository is
cached) has been brought up to date, outside of any transaction opened by
`notify`. As in Trac, an error in a receiver is not caught: it reaches the
caller, the command reports it and exits with status 2, and neither the
following receivers nor the following revisions are processed.
"""

from django.dispatch import Signal

__all__ = ["changeset_added", "changeset_modified"]

#: A changeset was added to a repository. Arguments: ``repos``, the
#: `Repository`, and ``changeset``, the `Changeset` that was added.
changeset_added = Signal()

#: A changeset was modified in a repository: its message, author or date
#: changed (a Subversion revision property, for example). Arguments:
#: ``repos``, ``changeset`` and ``old_changeset``, a changeset holding the
#: metadata as it was before the modification, or `None` if it cannot be
#: retrieved (typically when the repository is not cached).
changeset_modified = Signal()
