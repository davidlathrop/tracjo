"""What the tests of the ticket models share."""

from contextlib import contextmanager

from django.db import connection

from tracjo.tickets import signals


def db_query(sql, params=None):
    """Run an SQL statement as Trac's tests do, and return its rows if it
    has any."""
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


class ChangeListener:
    """Records what the signals of `tracjo.tickets.signals` send, as the
    change listeners of Trac's tests record their calls: the name of the
    last call in `action` and its arguments as attributes."""

    def __init__(self):
        self.action = None
        self.calls = []


@contextmanager
def listening(prefix):
    """Record the ``ticket`` or the ``milestone`` signals in a
    `ChangeListener`."""
    listener = ChangeListener()

    def make_receiver(action):
        def receiver(sender, signal=None, **kwargs):
            listener.action = action
            listener.calls.append(action)
            listener.__dict__.update(kwargs)

        return receiver

    receivers = []
    for name in signals.__all__:
        if not name.startswith(prefix + "_"):
            continue
        receiver = make_receiver(name[len(prefix) + 1 :])
        getattr(signals, name).connect(receiver)
        receivers.append((name, receiver))
    try:
        yield listener
    finally:
        for name, receiver in receivers:
            getattr(signals, name).disconnect(receiver)
