"""Tests of `tracjo.utils` (``trac/util/tests/__init__.py`` and the doctests
of ``trac.util``).

``trac/util/tests/concurrency.py`` has no counterpart: Tracjo does not port
``trac.util.concurrency``, whose ``ThreadLocal`` (a ``threading.local`` with
default values) holds Trac's per-thread database transactions, cache
metadata and active translations, which Django's database layer and
translations keep per thread themselves.
"""

import datetime
import doctest
import importlib
import io
import os
import random
import re
import signal
import struct
import subprocess
import sys
import textwrap
import zipfile

import pytest

import tracjo
from tracjo import utils as util


def test_doctests():
    failures, tests = doctest.testmod(util)
    assert tests > 0
    assert failures == 0


def test_import_needs_no_django():
    """The settings module imports `tracjo.utils`."""
    code = (
        "import sys, tracjo.utils, tracjo.utils.text\n"
        "loaded = [name for name in sys.modules if name.split('.')[0] == 'django']\n"
        "assert not loaded, loaded\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


# -- AtomicFile


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "trac-tempfile")


def test_atomic_file_non_existing(path):
    with util.AtomicFile(path) as f:
        f.write("test content")
    assert f.closed
    assert util.read_file(path) == "test content"


def test_atomic_file_existing(path):
    util.create_file(path, "Some content")
    assert util.read_file(path) == "Some content"
    with util.AtomicFile(path) as f:
        f.write("Some new content")
    assert f.closed
    assert util.read_file(path) == "Some new content"


@pytest.mark.skipif(
    os.name == "nt", reason="Symbolic links are not supported on Windows"
)
def test_atomic_file_symbolic_link(path, tmp_path):
    link_path = str(tmp_path / "trac-tempfile-link")
    os.symlink(path, link_path)

    with util.AtomicFile(link_path) as f:
        f.write("test content")

    assert os.path.islink(link_path)
    assert util.read_file(link_path) == "test content"
    assert util.read_file(path) == "test content"


@pytest.mark.skipif(
    not util.can_rename_open_file, reason="Open files cannot be renamed on Windows"
)
def test_atomic_file_existing_open_for_reading(path):
    util.create_file(path, "Initial file content")
    assert util.read_file(path) == "Initial file content"
    with open(path, "rb") as rf, util.AtomicFile(path) as f:
        f.write("Replaced content")
    assert rf.closed
    assert f.closed
    assert util.read_file(path) == "Replaced content"


def test_atomic_file_unicode_path(tmp_path):
    path = str(tmp_path / "träc-témpfilè")
    with util.AtomicFile(path) as f:
        f.write("test content")
    assert f.closed
    assert util.read_file(path) == "test content"


def test_atomic_file_rollback(path, tmp_path):
    util.create_file(path, "Some content")
    f = util.AtomicFile(path)
    f.write("Some new content")
    f.rollback()
    assert f.closed
    assert util.read_file(path) == "Some content"
    assert os.listdir(tmp_path) == ["trac-tempfile"]


def test_atomic_file_binary_and_permissions(path, tmp_path):
    util.create_file(path, b"\x00", "wb")
    os.chmod(path, 0o640)
    with util.AtomicFile(path, "wb") as f:
        f.write(b"\x01\x02")
    assert util.read_file(path, "rb") == b"\x01\x02"
    if os.name != "nt":
        assert os.stat(path).st_mode & 0o777 == 0o640
    assert os.listdir(tmp_path) == ["trac-tempfile"]


# -- paths


def assert_below(path, parent):
    assert util.is_path_below(path.replace("/", os.sep), parent.replace("/", os.sep))


def assert_not_below(path, parent):
    assert not util.is_path_below(
        path.replace("/", os.sep), parent.replace("/", os.sep)
    )


def test_is_path_below():
    assert_below("/svn/project1", "/svn/project1")
    assert_below("/svn/project1/repos", "/svn/project1")
    assert_below("/svn/project1/sub/repos", "/svn/project1")
    assert_below("/svn/project1/sub/../repos", "/svn/project1")
    assert_not_below("/svn/project2/repos", "/svn/project1")
    assert_not_below("/svn/project2/sub/repos", "/svn/project1")
    assert_not_below("/svn/project1/../project2/repos", "/svn/project1")
    assert util.is_path_below("repos", os.path.join(os.getcwd()))
    assert not util.is_path_below("../sub/repos", os.path.join(os.getcwd()))


def test_native_path():
    assert util.native_path(None) is None
    if os.name == "posix":
        assert util.native_path("D:\\Trac\\x") == "/D/Trac/x"
        assert util.native_path("/D/Trac/x") == "/D/Trac/x"
        assert util.native_path("D:\\") == "/D/"
        assert util.native_path("\\Trac\\x") == "/Trac/x"
        assert util.native_path("Trac\\x") == "Trac/x"
        assert util.native_path("Trac/x") == "Trac/x"
    elif os.name == "nt":
        assert util.native_path("/D/Trac/x") == "D:\\Trac\\x"
        assert util.native_path("D:/Trac/x") == "D:\\Trac\\x"
        assert util.native_path("D:\\Trac\\x") == "D:\\Trac\\x"
        assert util.native_path("/D/") == "D:\\"
        assert util.native_path("/D") == "D:"
        assert util.native_path("/") == "C:\\"
        assert util.native_path("/Trac/x") == "C:\\Trac\\x"
        assert util.native_path("Trac/x") == "Trac\\x"
        assert util.native_path("Trac\\x") == "Trac\\x"


def test_pathjoin():
    assert util.pathjoin("/a/", "/b", "c/", "", None, "/") == "a/b/c"
    assert util.pathjoin() == ""


@pytest.mark.parametrize(
    ("filepath", "expected"),
    [
        ("file.txt", "file.txt"),
        ("/path/to/file.txt", "file.txt"),
        ("C:\\Documents\\file.txt", "file.txt"),
        ("\\\\server\\share\\file.txt", "file.txt"),
        ("back\\slash.txt", "back\\slash.txt"),
        ("  spaces.txt \N{ZERO WIDTH SPACE}", "spaces.txt"),
        ("new\nline\x00.txt\x7f", "new line .txt"),
        (
            "cafe\N{COMBINING ACUTE ACCENT}.txt",
            "café.txt",
        ),
        (
            "café.txt".encode(),
            "café.txt",
        ),
    ],
)
def test_normalize_filename(filepath, expected):
    assert util.normalize_filename(filepath) == expected


# -- random


@pytest.fixture
def random_state():
    state = random.getstate()
    yield
    random.setstate(state)


def test_urandom():
    """urandom() returns random bytes"""
    for i in range(129):
        assert len(util.urandom(i)) == i
    # For a large enough sample, each value should appear at least once
    entropy = util.urandom(65536)
    values = set(entropy)
    assert len(values) == 256


def test_hex_entropy():
    """hex_entropy() returns random hex digits"""
    hex_digits = set("0123456789abcdef")
    for i in range(129):
        entropy = util.hex_entropy(i)
        assert len(entropy) == i
        assert set(entropy) - hex_digits == set()
    assert len(util.hex_entropy()) == 32


def test_hex_entropy_global_state(random_state):
    """hex_entropy() not affected by global random generator state"""
    random.seed(0)
    data = util.hex_entropy(64)
    random.seed(0)
    assert util.hex_entropy(64) != data


def test_salt(random_state):
    assert len(util.salt()) == 2
    assert re.fullmatch(r"[A-Za-z0-9/.]{8}", util.salt(8))
    random.seed(0)
    data = util.salt(32)
    random.seed(0)
    assert util.salt(32) != data


@pytest.mark.parametrize(
    ("password", "salt", "magic", "expected"),
    [
        # computed with Trac 1.6
        ("password", "xxxxxxxx", "$apr1$", "$apr1$xxxxxxxx$dxHfLAsjHkDRmG83UXe8K0"),
        (
            "pässword",
            "ab",
            "$1$",
            "$1$ab$zSxXTAOa3MsUL6fbBrrN71",
        ),
        ("", "ab", "$1$", "$1$ab$rn6aQS/o7141mj179E/zA."),
    ],
)
def test_md5crypt(password, salt, magic, expected):
    assert util.md5crypt(password, salt, magic) == expected
    assert util.md5crypt(password.encode(), salt, magic) == expected


def test_md5crypt_default_magic():
    assert util.md5crypt("", "ab") == "$1$ab$rn6aQS/o7141mj179E/zA."


# -- Content-Disposition


def test_content_disposition_filename():
    assert (
        util.content_disposition("attachment", "myfile.txt")
        == "attachment; filename=myfile.txt"
    )
    assert (
        util.content_disposition("attachment", "a file.txt")
        == "attachment; filename=a%20file.txt"
    )
    assert (
        util.content_disposition(
            "attachment",
            "été.txt",
        )
        == "attachment; filename=%C3%A9t%C3%A9.txt"
    )


def test_content_disposition_no_filename():
    assert util.content_disposition("inline") == "inline"
    assert util.content_disposition("attachment") == "attachment"


def test_content_disposition_no_type():
    assert util.content_disposition(filename="myfile.txt") == "filename=myfile.txt"
    assert util.content_disposition(filename="a file.txt") == "filename=a%20file.txt"


# -- get_reporter_id


@pytest.fixture
def req(rf):
    request = rf.get("/")
    request.authname = "anonymous"
    request.prefs = {}
    return request


def test_get_reporter_id(req):
    assert util.get_reporter_id(req) == "anonymous"
    req.prefs["email"] = "joe@example.org"
    assert util.get_reporter_id(req) == "joe@example.org"
    req.prefs["name"] = "Joe"
    assert util.get_reporter_id(req) == "Joe <joe@example.org>"
    del req.prefs["email"]
    assert util.get_reporter_id(req) == "Joe"
    req.authname = "joe"
    assert util.get_reporter_id(req) == "joe"


def test_get_reporter_id_from_argument(rf):
    for request in (rf.get("/", {"author": "jack"}), rf.post("/", {"author": "jack"})):
        request.authname = "anonymous"
        request.prefs = {"name": "Joe"}
        assert util.get_reporter_id(request, "author") == "jack"
        assert util.get_reporter_id(request, "reporter") == "Joe"
        assert util.get_reporter_id(request) == "Joe"
        request.authname = "joe"
        assert util.get_reporter_id(request, "author") == "joe"


# -- safe_repr


def test_safe_repr_normal_repr():
    for x in (
        [1, 2, 3],
        "été",
        b"\xc3\xa9t\xc3\xa9",
    ):
        assert util.safe_repr(x) == repr(x)


def test_safe_repr_buggy_repr():
    class eh_ix:
        def __repr__(self):
            return 1 + "2"

    with pytest.raises(TypeError):
        repr(eh_ix())
    sr = util.safe_repr(eh_ix())
    sr = re.sub("[A-F0-9]{4,}", "ADDRESS", sr)
    sr = re.sub(r"tracjo\.utils\.tests\.test_utils", "MODULE", sr)
    assert sr == (
        "<MODULE.eh_ix object at 0xADDRESS "
        "(repr() error: TypeError: unsupported operand "
        "type(s) for +: 'int' and 'str')>"
    )


def test_fq_class_name():
    assert util.fq_class_name([]) == "list"
    assert util.fq_class_name(util.Ranges()) == "tracjo.utils.Ranges"


# -- packaging utils


@pytest.fixture
def plugins_dir(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    return tmp_path


def test_get_module_path():
    assert util.get_module_path(util) == util.get_module_path(tracjo)
    assert os.path.isdir(os.path.join(util.get_module_path(util), "tracjo", "utils"))


def test_get_pkginfo_trac():
    pkginfo = util.get_pkginfo(tracjo)
    assert pkginfo.get("version") == tracjo.__version__
    assert pkginfo.get("name") == "tracjo"
    assert pkginfo.get("license") == "BSD-3-Clause"
    assert pkginfo.get("summary")


def test_get_pkginfo_non_toplevel():
    from tracjo import core
    from tracjo.core import config

    pkginfo = util.get_pkginfo(tracjo)
    assert pkginfo != {}
    assert util.get_pkginfo(util) == pkginfo
    assert util.get_pkginfo(core) == pkginfo
    assert util.get_pkginfo(config) == pkginfo


def test_get_pkginfo_django():
    import django.utils.html

    pkginfo = util.get_pkginfo(django)
    assert pkginfo["version"] == django.get_version()
    assert pkginfo["name"] == "Django"
    assert pkginfo["home_page"].startswith("https://")
    assert util.get_pkginfo(django.utils.html) == pkginfo


@pytest.mark.parametrize(
    ("package", "submodule"),
    [
        # Tracjo's optional dependencies, where Trac's tests take Babel,
        # PyMySQL and psycopg2 (test_get_pkginfo_babel, _pymysql, _psycopg2)
        ("pygments", "pygments.lexers"),
        ("docutils", "docutils.core"),
        ("textile", "textile.core"),
        ("psycopg", "psycopg.errors"),
        # the name of the distribution, mysqlclient, is not that of the package
        ("MySQLdb", "MySQLdb.cursors"),
    ],
)
def test_get_pkginfo_optional_dependency(package, submodule):
    module = pytest.importorskip(package)
    importlib.import_module(submodule)
    pkginfo = util.get_pkginfo(module)
    assert pkginfo != {}
    assert pkginfo == util.get_pkginfo(sys.modules[submodule])


def test_get_pkginfo_distribution():
    dist = importlib.metadata.distribution("pytest")
    assert util.get_pkginfo(dist)["version"] == pytest.__version__


def test_get_pkginfo_unknown(plugins_dir):
    (plugins_dir / "tracjo_test_single_file.py").write_text("", encoding="utf-8")
    module = importlib.import_module("tracjo_test_single_file")
    try:
        assert util.get_pkginfo(module) == {}
        assert util.get_pkginfo(sys) == {}
    finally:
        del sys.modules["tracjo_test_single_file"]


def test_file_metadata(plugins_dir):
    pkgname = "TestModule_" + util.hex_entropy(16)
    modname = pkgname.lower()
    (plugins_dir / f"{pkgname}-0.1.egg-info").write_text(
        "Metadata-Version: 1.1\n"
        f"Name: {pkgname}\n"
        "Version: 0.1\n"
        "Author: Joe\n"
        "Author-email: joe@example.org\n"
        "Maintainer: Jim\n"
        "Maintainer-email: jim@example.org\n"
        "Home-page: http://example.org/\n"
        "Summary: summary.\n"
        "Description: description.\n"
        f"Provides: {modname}\n"
        f"Provides: {modname}.foo\n",
        encoding="utf-8",
    )
    (plugins_dir / modname).mkdir()
    for name in ("__init__.py", "bar.py", "foo.py"):
        (plugins_dir / modname / name).write_text("", encoding="utf-8")

    try:
        mod = importlib.import_module(modname)
        mod.bar = importlib.import_module(modname + ".bar")
        mod.foo = importlib.import_module(modname + ".foo")
        pkginfo = util.get_pkginfo(mod)
        assert pkginfo["version"] == "0.1"
        assert pkginfo["author"] == "Joe"
        assert pkginfo["author_email"] == "joe@example.org"
        assert pkginfo["maintainer"] == "Jim"
        assert pkginfo["maintainer_email"] == "jim@example.org"
        assert pkginfo["home_page"] == "http://example.org/"
        assert pkginfo["summary"] == "summary."
        assert pkginfo["description"] == "description."
        assert util.get_pkginfo(mod.bar) == pkginfo
        assert util.get_pkginfo(mod.foo) == pkginfo
    finally:
        for name in [name for name in sys.modules if name.startswith(modname)]:
            del sys.modules[name]


def _write_module(plugins_dir, version, url):
    modname = "TestModule_" + util.hex_entropy(16)
    (plugins_dir / f"{modname}.py").write_text(
        textwrap.dedent(f"""\
            version = '{version}'
            author = 'Joe'
            author_email = 'joe@example.org'
            maintainer = 'Jim'
            maintainer_email = 'jim@example.org'
            home_page = '{url}'
            license = 'BSD 3-Clause'
            summary = 'summary.'
            trac = 'http://my.trac.com'
            """),
        encoding="utf-8",
    )
    return modname


def test_get_module_metadata(plugins_dir):
    version = "0.1"
    home_page = "http://example.org"
    modname = _write_module(plugins_dir, version, home_page)

    try:
        mod = importlib.import_module(modname)
        info = util.get_module_metadata(mod)
    finally:
        sys.modules.pop(modname, None)

    assert info["version"] == version
    assert info["author"] == "Joe"
    assert info["author_email"] == "joe@example.org"
    assert info["maintainer"] == "Jim"
    assert info["maintainer_email"] == "jim@example.org"
    assert info["home_page"] == home_page
    assert info["summary"] == "summary."
    assert info["license"] == "BSD 3-Clause"
    assert info["trac"] == "http://my.trac.com"


def test_get_module_metadata_keyword_expansion(plugins_dir):
    version = "10"
    url = "http://example.org"
    modname = _write_module(plugins_dir, f"$Rev: {version} $", f"$URL: {url} $")

    try:
        mod = importlib.import_module(modname)
        info = util.get_module_metadata(mod)
    finally:
        sys.modules.pop(modname, None)

    assert info["version"] == f"r{version}"
    assert info["home_page"] == url


# -- lazy


class LazyClass:
    @util.lazy
    def f(self):
        """The docstring."""
        return object()


def test_lazy_get():
    obj = LazyClass()
    f = obj.f
    assert obj.f is f


def test_lazy_set():
    obj = LazyClass()
    obj.f = 2
    assert obj.f == 2


def test_lazy_del():
    obj = LazyClass()
    f = obj.f
    del obj.f
    assert obj.f is not f


def test_lazy_del_before_get():
    obj = LazyClass()
    del obj.f
    del obj.f
    f = obj.f
    assert obj.f is f


def test_lazy_on_class():
    assert isinstance(LazyClass.f, util.lazy)
    assert LazyClass.f.__doc__ == "The docstring."
    assert LazyClass().f is not LazyClass().f


# -- files


@pytest.fixture
def data():
    return b"Lorem\ripsum\ndolor\r\nsit\namet,\rconsectetur\r\n"


def test_create_and_read_file(path, data):
    util.create_file(path, data, "wb")
    with open(path, "rb") as f:
        assert f.read() == data
    assert util.read_file(path, "rb") == data


def test_create_file_from_text_and_lines(path):
    util.create_file(path)
    assert util.read_file(path) == ""
    util.create_file(
        path,
        "été\n",
    )
    assert util.read_file(path, "rb") == b"\xc3\xa9t\xc3\xa9\n"
    util.create_file(path, ["a\n", "b\n"])
    assert util.read_file(path) == "a\nb\n"


def test_touch_file(path, data):
    util.create_file(path, data, "wb")
    os.utime(path, (0, 0))
    util.touch_file(path)
    with open(path, "rb") as f:
        assert f.read() == data
    assert os.path.getmtime(path) > 0


def test_touch_file_missing(path):
    util.touch_file(path)
    assert os.path.isfile(path)
    assert os.path.getsize(path) == 0


def test_create_unique_file(tmp_path):
    names = []
    for _i in range(3):
        name, f = util.create_unique_file(str(tmp_path / "file.txt"))
        f.write(b"x")
        f.close()
        names.append(os.path.basename(name))
    assert names == ["file.txt", "file.2.txt", "file.3.txt"]
    assert sorted(os.listdir(tmp_path)) == sorted(names)


def test_makedirs(tmp_path):
    path = tmp_path / "a" / "b"
    util.makedirs(path)
    assert path.is_dir()
    util.makedirs(path, overwrite=True)
    with pytest.raises(FileExistsError):
        util.makedirs(path)


def test_copytree(tmp_path):
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "a.txt").write_text("a")
    (src / "skipped.txt").write_text("skipped")
    (src / "sub" / "b.txt").write_text("b")
    (src / "skipped-dir").mkdir()
    (src / "skipped-dir" / "c.txt").write_text("c")
    dst = tmp_path / "dst"

    def tree(path):
        return sorted(str(p.relative_to(path)) for p in path.rglob("*"))

    skip = [str(src / "skipped.txt"), src / "skipped-dir"]
    util.copytree(src, dst, skip=skip)
    assert tree(dst) == ["a.txt", "sub", os.path.join("sub", "b.txt")]
    assert (dst / "sub" / "b.txt").read_text() == "b"

    with pytest.raises(FileExistsError):
        util.copytree(src, dst, skip=skip)

    (src / "a.txt").write_text("changed")
    util.copytree(src, dst, skip=skip, overwrite=True)
    assert (dst / "a.txt").read_text() == "changed"


@pytest.mark.skipif(
    os.name == "nt", reason="Symbolic links are not supported on Windows"
)
def test_copytree_symlinks(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    os.symlink("a.txt", src / "link.txt")

    util.copytree(src, tmp_path / "followed")
    assert not (tmp_path / "followed" / "link.txt").is_symlink()
    assert (tmp_path / "followed" / "link.txt").read_text() == "a"

    util.copytree(src, tmp_path / "kept", symlinks=True)
    assert os.readlink(tmp_path / "kept" / "link.txt") == "a.txt"
    util.copytree(src, tmp_path / "kept", symlinks=True, overwrite=True)
    assert os.readlink(tmp_path / "kept" / "link.txt") == "a.txt"


def test_file_or_std(path, monkeypatch):
    with util.file_or_std(path, "w") as f:
        f.write("été")
    assert f.closed
    with util.file_or_std(path, "rb") as f:
        assert f.read() == b"\xc3\xa9t\xc3\xa9"
    with util.file_or_std(path) as f:
        assert f.read() == "été"

    stdin = io.TextIOWrapper(io.BytesIO(b"input"))
    stdout = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    with util.file_or_std(None) as f:
        assert f is stdin
    with util.file_or_std("", "w") as f:
        assert f is stdout
    with util.file_or_std(None, "rb") as f:
        assert f is stdin.buffer
    with util.file_or_std(None, "ab") as f:
        assert f is stdout.buffer
    assert not stdin.closed
    assert not stdout.closed


def test_create_zipinfo():
    info = util.create_zipinfo(
        "dir/file.txt",
        comment="été",
    )
    assert info.filename == "dir/file.txt"
    assert info.compress_type == zipfile.ZIP_DEFLATED
    assert info.external_attr == 0o644 << 16
    assert info.comment == b"\xc3\xa9t\xc3\xa9"
    assert info.extra == b""

    info = util.create_zipinfo("dir", dir=True, comment=b"comment")
    assert info.filename == "dir/"
    assert info.compress_type == zipfile.ZIP_STORED
    assert info.external_attr == (0o40755 << 16) | 0x10
    assert info.comment == b"comment"

    info = util.create_zipinfo("script.sh", executable=True)
    assert info.external_attr == 0o755 << 16

    info = util.create_zipinfo("link", symlink=True)
    assert info.compress_type == zipfile.ZIP_STORED
    assert info.external_attr == (0o120000 | 0o644) << 16


def test_create_zipinfo_mtime():
    mtime = datetime.datetime(2011, 2, 3, 4, 5, 6, tzinfo=datetime.UTC)
    info = util.create_zipinfo("file.txt", mtime=mtime)
    assert info.date_time == (2011, 2, 3, 4, 5, 6)
    assert info.extra == struct.pack("<hhBl", 0x5455, 5, 1, int(mtime.timestamp()))

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(info, "content")
    with zipfile.ZipFile(out) as archive:
        assert archive.read("file.txt") == b"content"
        assert archive.getinfo("file.txt").date_time == (2011, 2, 3, 4, 5, 6)


# -- processes


def test_getuser():
    user = util.getuser()
    assert user
    assert isinstance(user, str)


def test_terminate():
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    util.terminate(process)
    returncode = process.wait(30)
    if os.name != "nt":
        assert returncode == -signal.SIGTERM
    # the process has finished: nothing happens
    util.terminate(process)
    util.terminate(process.pid)


# -- sys utils


def test_arity():
    class Sample:
        def method(self, a, b):
            pass

    def function(a, b, c=None, *args, **kwargs):
        pass

    assert util.arity(function) == 3
    assert util.arity(Sample.method) == 3
    assert util.arity(Sample().method) == 2
    assert util.arity(lambda: None) == 0


def test_get_last_traceback():
    try:
        raise ValueError("test")
    except ValueError:
        text = util.get_last_traceback()
    lines = text.splitlines()
    assert lines[0] == "Traceback (most recent call last):"
    assert "in test_get_last_traceback" in lines[1]
    assert lines[-1] == "ValueError: test"


def test_get_lines_from_file(tmp_path):
    filename = str(tmp_path / "source.py")
    util.create_file(filename, "".join(f"line {n}\n" for n in range(10)))
    assert util.get_lines_from_file(filename, 4, 2) == (
        ["line 2", "line 3"],
        "line 4",
        ["line 5", "line 6"],
    )
    assert util.get_lines_from_file(filename, 0, 2) == (
        [],
        "line 0",
        ["line 1", "line 2"],
    )
    assert util.get_lines_from_file(filename, 9, 1) == (["line 8"], "line 9", [])
    assert util.get_lines_from_file(filename, 3) == ([], "line 3", [])
    assert util.get_lines_from_file(filename, 10, 2) == ((), None, ())
    assert util.get_lines_from_file(filename, -1, 2) == ((), None, ())
    assert util.get_lines_from_file(str(tmp_path / "missing.py"), 0) == ((), None, ())


def test_get_frame_info():
    def inner(value):
        raise ValueError(value)

    def hidden(value):
        __traceback_hide__ = True
        inner(value)

    def outer(value):
        hidden(value)

    try:
        outer("test")
    except ValueError as e:
        frames = util.get_frame_info(e.__traceback__)

    assert [frame["function"] for frame in frames] == [
        "test_get_frame_info",
        "outer",
        "inner",
    ]
    frame = frames[-1]
    assert frame["filename"] == __file__.replace("\\", "/")
    assert frame["line"] == "        raise ValueError(value)"
    assert frame["lines_before"][-1] == "    def inner(value):"
    assert frame["lines_after"][1] == "    def hidden(value):"
    assert len(frame["lines_before"]) == len(frame["lines_after"]) == 5
    assert frame["vars"] == {"value": "test"}
    assert frame["traceback"].tb_lineno == frame["lineno"] + 1


def test_get_frame_info_hides_frames_before():
    def inner():
        raise ValueError

    def middle():
        __traceback_hide__ = "before_and_this"
        inner()

    def boundary():
        __traceback_hide__ = "before"
        inner()

    for function, expected in ((middle, ["inner"]), (boundary, ["boundary", "inner"])):
        try:
            function()
        except ValueError as e:
            frames = util.get_frame_info(e.__traceback__)
        assert [frame["function"] for frame in frames] == expected


def test_get_doc():
    def documented():
        """The summary,
        on two lines.

        The description.

        In two paragraphs.
        """

    def undocumented():
        pass

    def only_summary():
        """The summary."""

    # the compiler removes the indentation of docstrings
    assert util.get_doc(documented) == (
        "The summary, on two lines.",
        "The description.\n\nIn two paragraphs.\n",
    )
    assert util.get_doc(only_summary) == ("The summary.", None)
    assert util.get_doc(undocumented) == (None, None)


# -- algorithmic utilities


def test_as_int():
    assert util.as_int("1") == 1
    assert util.as_int("1", None) == 1
    assert util.as_int("A", None) is None
    assert util.as_int("A", 2) == 2
    assert util.as_int("1", None, min=2) == 2
    assert util.as_int("1", None, max=0) == 0


def test_as_float():
    assert util.as_float("1.1") == 1.1
    assert util.as_float("1.1", None) == 1.1
    assert util.as_float("1", None) == 1
    assert util.as_float("A", None) is None
    assert util.as_float("A", 2.2) == 2.2
    assert util.as_float("1.1", None, min=2.2) == 2.2
    assert util.as_float("1.1", None, max=0.1) == 0.1


def test_to_list():
    assert util.to_list("1,2, 3,4 ") == ["1", "2", "3", "4"]
    assert util.to_list("a|b.c", "|") == ["a", "b.c"]
    assert util.to_list("a.b|c", ".") == ["a", "b|c"]
    assert util.to_list("a@example.org; b@example.org,c", r"[;,]") == [
        "a@example.org",
        "b@example.org",
        "c",
    ]
    assert util.to_list("a, b;c\td", r"[;,\s]+") == ["a", "b", "c", "d"]
    assert util.to_list("") == []
    assert util.to_list(None) == []
    assert util.to_list(()) == []


def test_embedded_numbers():
    names = ["milestone10", "milestone2", "milestone1", "1.10", "1.9", "alpha"]
    assert sorted(names, key=util.embedded_numbers) == [
        "1.9",
        "1.10",
        "alpha",
        "milestone1",
        "milestone2",
        "milestone10",
    ]
    assert util.embedded_numbers("a12b3") == ["a", 12, "b", 3, ""]


def test_sub_val():
    values = ["a", "b", "a"]
    util.sub_val(values, "a", "c")
    assert values == ["c", "b", "a"]
    util.sub_val(values, "missing", "d")
    assert values == ["c", "b", "a"]


def test_ranges():
    ranges = util.Ranges("3,5-7,10-12")
    assert list(ranges) == [3, 5, 6, 7, 10, 11, 12]
    assert 6 in ranges
    assert 8 not in ranges
    assert len(ranges) == 10
    assert ranges
    assert not util.Ranges()
    assert str(util.Ranges(["1-2", "3", "7-5"], reorder=True)) == "1-3,5-7"
    assert re.fullmatch(util.Ranges.RE_STR, "1,2-3,\N{ZERO WIDTH SPACE}5:7")
    assert not re.fullmatch(util.Ranges.RE_STR, "1,,2")
