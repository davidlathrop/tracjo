"""Signals sent by the core app."""

from django.dispatch import Signal

#: Sent once by the ``initenv`` command, after the database schema has been
#: created, so that apps can insert their default data (default permissions,
#: ticket priorities, wiki pages...). This is the counterpart of Trac's
#: ``IEnvironmentSetupParticipant.environment_created``.
#:
#: Receivers must be idempotent. Arguments: ``default_data`` is false when
#: the site should start empty (only data the site cannot work without
#: should then be inserted).
environment_created = Signal()
