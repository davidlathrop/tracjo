"""Optional ticket components (Trac's ``tracopt.ticket``).

Enable them in the ``[components]`` section::

    [components]
    tracjo.contrib.ticket.clone.* = enabled
    tracjo.contrib.ticket.commit_updater.* = enabled
    tracjo.contrib.ticket.deleter.* = enabled

Their static files are in ``tracjo/contrib/static/ticketopt/`` (served under
``/chrome/ticketopt/``, Trac's prefix) and the template of the deleter in
``tracjo/contrib/templates/``: the directories of the ``tracjo.contrib``
app, which Django's loaders search.
"""
