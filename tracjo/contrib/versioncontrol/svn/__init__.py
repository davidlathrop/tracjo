"""Subversion backend (ported from ``tracopt.versioncontrol.svn``).

`svn_fs` needs Subversion's Python bindings (``svn.core``, ``svn.fs``,
``svn.repos``, ``svn.delta``): without them, ``tracjo.contrib`` does not
load it, and logs why. `svn_prop`, the renderers of the Subversion
properties, and `util`, the helpers that need no binding, are always
available.

Enable the backend in the ``[components]`` section::

    [components]
    tracjo.contrib.versioncontrol.svn.* = enabled
"""
