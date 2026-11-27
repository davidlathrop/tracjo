"""Running ``git`` in the tests (Trac's ``GitCommandMixin``)."""

import os
import shutil
from subprocess import DEVNULL, PIPE, Popen

import pytest

from tracjo.utils.datefmt import to_timestamp, utc

__all__ = ["GIT_BIN", "GitCommands", "requires_git"]

#: The git executable, or `None` if it is not installed.
GIT_BIN = shutil.which("git")

#: Marks the tests that run git (Trac skips them when it is not installed).
requires_git = pytest.mark.skipif(
    GIT_BIN is None, reason="git cli binary, 'git', not found"
)


class GitCommands:
    """Runs ``git`` in the directory `repos_path`, failing the test when it
    fails."""

    def __init__(self, repos_path):
        self.repos_path = str(repos_path)

    def commit(self, *args, **kwargs):
        env = kwargs.get("env") or os.environ.copy()
        if "date" in kwargs:
            self._set_committer_date(env, kwargs.pop("date"))
        args = ("commit", *args)
        kwargs["env"] = env
        return self(*args, **kwargs)

    def spawn(self, *args, **kwargs):
        args = (GIT_BIN, *args)
        kwargs.setdefault("stdin", DEVNULL)
        kwargs.setdefault("stdout", PIPE)
        kwargs.setdefault("stderr", PIPE)
        kwargs.setdefault("cwd", self.repos_path)
        return Popen(args, close_fds=True, **kwargs)

    def __call__(self, *args, **kwargs):
        args = (
            "-c",
            "init.defaultBranch=master",
            "-c",
            "protocol.file.allow=always",
            *args,
        )
        with self.spawn(*args, **kwargs) as proc:
            stdout, stderr = proc.communicate()
        assert proc.returncode == 0, (
            f"git exits with {proc.returncode!r}, args {args!r}, kwargs "
            f"{kwargs!r}, stdout {stdout!r}, stderr {stderr!r}"
        )
        return proc

    def fast_import(self, data, **kwargs):
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self.spawn("fast-import", stdin=PIPE, **kwargs) as proc:
            stdout, stderr = proc.communicate(input=data)
        assert proc.returncode == 0, (
            f"git exits with {proc.returncode!r}, stdout {stdout!r}, stderr {stderr!r}"
        )

    @staticmethod
    def date_format(dt):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=utc)
        offset = dt.utcoffset()
        secs = offset.days * 3600 * 24 + offset.seconds
        hours, rem = divmod(abs(secs), 3600)
        sign = "-" if secs < 0 else "+"
        return f"{to_timestamp(dt)} {sign}{hours:02d}:{rem // 60:02d}"

    def _set_committer_date(self, env, dt):
        if not isinstance(dt, str):
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=utc)
            dt = self.date_format(dt)
        env["GIT_COMMITTER_DATE"] = dt
        env["GIT_AUTHOR_DATE"] = dt
