"""Tests of the hashers of htpasswd hashes.

The hashes were written by Trac's ``contrib/htpasswd.py`` (run with Trac
1.6 on Python 3.12, which still had the ``crypt`` module), by Apache's
``htpasswd`` 2.4 and by ``openssl passwd``, or come from the SHA-crypt
specification (Ulrich Drepper's test vectors).

Trac's ``BasicAuthenticationTestCase`` (``trac/web/tests/auth.py``) is
ported at the end, with Trac's hashes: Trac's standalone server ``tracd``
checks the passwords of an htpasswd file itself, where Tracjo leaves HTTP
authentication to the web server (``docs/DEPLOYMENT.md``) and reads
htpasswd files only to import the passwords they hold (``import_trac
--htpasswd``). The ``Authorization`` header of ``test_colon_in_password``
is the web server's to parse. ``DigestAuthenticationTestCase`` is not
ported: Tracjo reads no htdigest file, whose entries hold a digest of
``user:realm:password`` that no hasher checks; the importer reports such
entries as unsupported.
"""

import importlib.util
import sys
import types

import pytest
from django.conf import global_settings
from django.contrib.auth.hashers import (
    check_password,
    identify_hasher,
    is_password_usable,
    make_password,
)

from tracjo.accounts import hashers
from tracjo.accounts.hashers import (
    HTPASSWD_HASHERS,
    HtpasswdBCryptPasswordHasher,
    HtpasswdCryptPasswordHasher,
    HtpasswdMD5PasswordHasher,
    HtpasswdSHA1PasswordHasher,
    des_crypt,
    htpasswd_hasher,
    md5_crypt,
    sha_crypt,
)
from tracjo.accounts.models import User

HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher", *HTPASSWD_HASHERS]

#: (htpasswd hash, password, hasher, how it was made)
VECTORS = [
    # contrib/htpasswd.py (its default method, md5)
    ("$apr1$0v$lKx2oBaiKQmVmbJtODuJa/", "secret", HtpasswdMD5PasswordHasher),
    ("$apr1$lp$Tf/HipdBG/Cf.6mU5U2AD0", "pässwörd", HtpasswdMD5PasswordHasher),
    # htpasswd -m
    ("$apr1$nel1CMxw$rVPuICcfPFaNeIySzSG4G1", "secret", HtpasswdMD5PasswordHasher),
    ("$apr1$pTIQHuD8$3YH9gQyPH3Z.f1Qm99Thh/", "pässwörd", HtpasswdMD5PasswordHasher),
    # openssl passwd -1 (crypt(3) MD5)
    ("$1$saltsalt$9xy1btjgzLYfb7hivXtC//", "secret", HtpasswdMD5PasswordHasher),
    # htpasswd -s
    ("{SHA}5en6G6MezRroT3XKqkdPOmY/BfQ=", "secret", HtpasswdSHA1PasswordHasher),
    ("{SHA}9Rfd8dMqES/xrVXGbRsSyzjn6Pc=", "pässwörd", HtpasswdSHA1PasswordHasher),
    # contrib/htpasswd.py -t des
    ("0wUcYxGn93Jko", "secret", HtpasswdCryptPasswordHasher),
    ("X0Y97bbpnLfZE", "pässwörd", HtpasswdCryptPasswordHasher),
    # htpasswd -d
    ("LJJfDct0rjJ2g", "secret", HtpasswdCryptPasswordHasher),
    ("371xAMMCNiD8w", "verylongpassword", HtpasswdCryptPasswordHasher),
    # openssl passwd -5 / -6 (what htpasswd -2 / -5 write)
    (
        "$5$Fx3kZ9mR$Qa5jGBnzUtWoUqJIS1YEKfsQaHDQyelhzF2DtnHLdY3",
        "secret",
        HtpasswdCryptPasswordHasher,
    ),
    (
        "$5$Fx3kZ9mR$puD3o/lA6M6pf1f/Ouwba/TvAXtpjEc4ONakMbYtb0B",
        "pässwörd",
        HtpasswdCryptPasswordHasher,
    ),
    (
        "$6$Fx3kZ9mR$1k3vxyInTdZm.9xZmbQt63v1DBX2F9nMHiwG7tYYldnr6ejw5uVARoz9Eawrcg"
        "9HZKGmm5/HmbX4ecetNPDGh1",
        "secret",
        HtpasswdCryptPasswordHasher,
    ),
    # the SHA-crypt specification
    (
        "$5$saltstring$5B8vYYiY.CVt1RlTTf8KbXBH3hsxY/GNooZaBBGWEc5",
        "Hello world!",
        HtpasswdCryptPasswordHasher,
    ),
    (
        "$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJuesI68u4O"
        "TLiBFdcbYEdFCoEOfaS35inz1",
        "Hello world!",
        HtpasswdCryptPasswordHasher,
    ),
    (
        "$5$rounds=10000$saltstringsaltst$3xv.VbSHBb41AL9AvLeujZkZRBAwqFMz2.opqey6IcA",
        "Hello world!",
        HtpasswdCryptPasswordHasher,
    ),
    (
        "$6$rounds=10000$saltstringsaltst$OW1/O6BYHV6BcXZu8QVeXbDWra3Oeqh0sbHbbMCVNSnCM"
        "/UrjmM0Dp8vOuZeHBy/YTBmSK6H9qs/y3RnOaw5v.",
        "Hello world!",
        HtpasswdCryptPasswordHasher,
    ),
]
#: Written by htpasswd -B.
BCRYPT_HASH = "$2y$05$.013xRRAMw9oIJs8l13ZyeEkCBrNdvPZL65pAVThFnAHUo0RfB7K."


@pytest.fixture
def htpasswd_hashers(settings):
    settings.PASSWORD_HASHERS = HASHERS


@pytest.mark.parametrize(("htpasswd_hash", "password", "hasher"), VECTORS)
def test_vectors(htpasswd_hashers, htpasswd_hash, password, hasher):
    assert htpasswd_hasher(htpasswd_hash) is hasher
    encoded = f"{hasher.algorithm}${htpasswd_hash}"
    assert isinstance(identify_hasher(encoded), hasher)
    assert check_password(password, encoded)
    assert not check_password("x" + password, encoded)
    assert not check_password("", encoded)


def test_algorithms():
    assert md5_crypt(b"admin", "H6", "$apr1$") == "$apr1$H6$8/R.CTPIkDXuChwXi1Xwn1"
    assert des_crypt(b"secret", "LJ") == "LJJfDct0rjJ2g"
    # The salt is cut to 16 characters, rounds are bounded.
    assert sha_crypt(b"x", "$5$rounds=10$" + "s" * 20).startswith(
        "$5$rounds=1000$" + "s" * 16 + "$"
    )
    with pytest.raises(ValueError, match="SHA-crypt"):
        sha_crypt(b"x", "$7$salt")


def test_des_crypt_uses_eight_characters(htpasswd_hashers):
    encoded = "htpasswd_crypt$371xAMMCNiD8w"
    assert check_password("verylong", encoded)
    assert check_password("verylongANYTHING", encoded)
    assert not check_password("verylon", encoded)


@pytest.mark.parametrize(
    "htpasswd_hash",
    [
        "secret",  # htpasswd -p (plain text)
        "Trac:5f4dcc3b5aa765d61d8327deb882cf99",  # an htdigest entry
        "$apr1$toolongsalt$rVPuICcfPFaNeIySzSG4G1",
        "{SHA}tooshort=",
        "$7$salt$hash",
        "",
    ],
)
def test_unsupported_formats(htpasswd_hash):
    assert htpasswd_hasher(htpasswd_hash) is None


def test_bcrypt_hashes_are_recognized():
    assert htpasswd_hasher(BCRYPT_HASH) is HtpasswdBCryptPasswordHasher
    assert htpasswd_hasher(BCRYPT_HASH.replace("$2y$", "$2b$", 1)) is (
        HtpasswdBCryptPasswordHasher
    )


def test_bcrypt_availability():
    available = importlib.util.find_spec("bcrypt") is not None
    assert HtpasswdBCryptPasswordHasher.is_available() is available


def test_bcrypt_with_the_library(htpasswd_hashers):
    pytest.importorskip("bcrypt")
    encoded = f"htpasswd_bcrypt${BCRYPT_HASH}"
    assert check_password("erinpass", encoded)
    assert not check_password("erinpasx", encoded)


def test_bcrypt_translates_apache_version(htpasswd_hashers, monkeypatch):
    """Apache writes "$2y$", the library "$2b$": the hasher passes the
    library the latter and compares with the former."""
    calls = []

    def hashpw(password, setting):
        calls.append(setting)
        digest = (b"%d" % sum(password)).ljust(31, b".")[:31]
        return setting[:29] + digest

    monkeypatch.setitem(sys.modules, "bcrypt", types.SimpleNamespace(hashpw=hashpw))
    setting = "$2y$05$" + "a" * 22
    digest = (b"%d" % sum(b"secret")).ljust(31, b".")[:31].decode()
    encoded = f"htpasswd_bcrypt${setting}{digest}"
    assert check_password("secret", encoded)
    assert calls == [("$2b$05$" + "a" * 22 + digest).encode()]
    assert not check_password("other", encoded)


@pytest.mark.parametrize(
    "hasher",
    [
        HtpasswdMD5PasswordHasher,
        HtpasswdSHA1PasswordHasher,
        HtpasswdCryptPasswordHasher,
    ],
)
def test_make_password(htpasswd_hashers, hasher):
    encoded = make_password("pässwörd", hasher=hasher.algorithm)
    assert encoded.startswith(hasher.algorithm + "$")
    assert hasher.accepts(encoded.split("$", 1)[1])
    assert check_password("pässwörd", encoded)
    assert not check_password("password", encoded)


def test_safe_summary_masks_the_hash(htpasswd_hashers):
    hasher = HtpasswdMD5PasswordHasher()
    summary = hasher.safe_summary("htpasswd_md5$$apr1$nel1CMxw$rVPuICcfPFaNeIySzSG4G1")
    assert summary["algorithm"] == "htpasswd_md5"
    assert summary["salt"] == "ne******"
    assert summary["hash"] == "$apr1$" + "*" * 31
    assert hasher.decode("htpasswd_md5$$apr1$nel1CMxw$rVPu")["salt"] == "nel1CMxw"


@pytest.mark.django_db
def test_hash_is_replaced_at_first_login(htpasswd_hashers):
    user = User.objects.create(
        username="joe", password="htpasswd_md5$$apr1$HP$JJwSmkVP5vxr2WfFuPG79."
    )
    assert not user.check_password("wrong")
    assert user.password.startswith("htpasswd_md5$")
    assert user.check_password("joepass")
    user.refresh_from_db()
    assert user.password.startswith("md5$")  # the first of PASSWORD_HASHERS
    assert user.check_password("joepass")


def test_unknown_algorithm_is_not_usable(settings):
    # Without the hashers in PASSWORD_HASHERS, the hash matches nothing.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    encoded = "htpasswd_sha1${SHA}5en6G6MezRroT3XKqkdPOmY/BfQ="
    assert is_password_usable(encoded)
    assert not check_password("secret", encoded)
    assert hashers.installed_htpasswd_algorithms() == set()


def test_installed_algorithms(htpasswd_hashers):
    assert hashers.installed_htpasswd_algorithms() == {
        "htpasswd_md5",
        "htpasswd_sha1",
        "htpasswd_crypt",
        "htpasswd_bcrypt",
    }


def test_settings_list_the_hashers_after_djangos():
    from tracjo.conf import settings as site_settings

    configured = site_settings.PASSWORD_HASHERS
    assert configured == [*global_settings.PASSWORD_HASHERS, *HTPASSWD_HASHERS]


# -- Trac's BasicAuthenticationTestCase: the htpasswd file is read as the
#    importer reads it, and each hash checked by its hasher.

HASH_CRYPT = "PgjnZnmDQ8S7w"
HASH_MD5 = "$apr1$PjxHNVvY$41a7qPozEZ1b47OomFoos/"
HASH_SHA = "{SHA}2PRZAyDhNDqRW2OUFwZQqPNdaSY="
HASH_BCRYPT = "$2b$05$b6vmJqKFbMa9k0EYTbPn4OmniMo2cHULRX3C4FxbI2iijv1.qBt.e"
HASH_SHA256 = "$5$GoITETngL2iA/Mkl$zOQuOlD10PvoELd9wQaV5YLWNun.iAm.pS8cKXlUjO."
HASH_SHA512 = (
    "$6$K0aa86U7nBj4rbxv$BI70lxTsmw9aN6OrUOrSb4h/CjZ0t5rCQMUY1ag0UMQZceHkb8tgqn9X6"
    "WxjcXEpKfzE.sOeDz6qIeBQMUdXG/"
)
HASH_COLON = "$apr1$YMlTTmM3$01fy1fQDi4sc48d/FaohC/"
HASH_UNKNOWN = "$unknown$hash"

has_bcrypt = importlib.util.find_spec("bcrypt") is not None


class Htpasswd:
    """The entries of an htpasswd file, read by the importer (Trac's
    ``BasicAuthentication``)."""

    def __init__(self, path):
        from tracjo.core.importer import TracImporter

        self.hash = TracImporter(path.parent, htpasswd=path)._read_htpasswd()

    def test(self, user, password):
        """Whether `password` is the password of `user`."""
        htpasswd_hash = self.hash.get(user)
        if htpasswd_hash is None:
            return False
        hasher = htpasswd_hasher(htpasswd_hash)
        if hasher is None:
            return False
        return check_password(password, f"{hasher.algorithm}${htpasswd_hash}")


@pytest.fixture
def htpasswd_file(tmp_path, htpasswd_hashers):
    return tmp_path / "htpasswd.txt"


@pytest.fixture
def auth(htpasswd_file):
    htpasswd_file.write_text(
        f"crypt:{HASH_CRYPT}\n"
        f"md5:{HASH_MD5}\n"
        f"sha:{HASH_SHA}\n"
        f"bcrypt:{HASH_BCRYPT}\n"
        f"sha256:{HASH_SHA256}\n"
        f"sha512:{HASH_SHA512}\n"
        f"colon:{HASH_COLON}\n"
        f"unknown:{HASH_UNKNOWN}\n",
        encoding="utf-8",
    )
    return Htpasswd(htpasswd_file)


def test_crypt(auth):
    assert auth.test("crypt", "crypt")
    assert not auth.test("crypt", "other")


def test_md5(auth):
    assert auth.test("md5", "md5")
    assert not auth.test("md5", "other")


def test_sha(auth):
    assert auth.test("sha", "sha")
    assert not auth.test("sha", "other")


def test_colon_in_password(auth):
    assert auth.test("colon", "blah:blah")
    assert not auth.test("colon", "blah:blah:")
    assert not auth.test("colon", "blah:blah:blah")


@pytest.mark.skipif(not has_bcrypt, reason="bcrypt unavailable")
def test_bcrypt(auth):
    assert auth.test("bcrypt", "bcrypt")
    assert not auth.test("bcrypt", "other")


def test_sha256(auth):
    assert auth.test("sha256", "sha256")
    assert not auth.test("sha256", "other")


def test_sha512(auth):
    assert auth.test("sha512", "sha512")
    assert not auth.test("sha512", "other")


def test_unknown(auth):
    assert not auth.test("unknown", "unknown")


def test_extra_entries_ignored(htpasswd_file):
    """Extra entries and comments are ignored."""
    htpasswd_file.write_text(
        f"crypt:{HASH_CRYPT}:User One #comment\n"
        f"md5:{HASH_MD5}:User Two \n"
        f"sha:{HASH_SHA}:User Three #\n"
        f"bcrypt:{HASH_BCRYPT}:User Four\n"
        f"sha256:{HASH_SHA256}:User Five\n"
        f"sha512:{HASH_SHA512}:User Six\n"
        f"unknown:{HASH_UNKNOWN}:User Unknown ?\n",
        encoding="utf-8",
    )
    auth = Htpasswd(htpasswd_file)
    assert auth.test("crypt", "crypt")
    assert not auth.test("crypt", "other")
    assert auth.test("md5", "md5")
    assert not auth.test("md5", "other")
    assert auth.test("sha", "sha")
    assert not auth.test("sha", "other")
    assert auth.hash["bcrypt"] == HASH_BCRYPT
    if has_bcrypt:
        assert auth.test("bcrypt", "bcrypt")
        assert not auth.test("bcrypt", "other")
    assert auth.test("sha256", "sha256")
    assert not auth.test("sha256", "other")
    assert auth.test("sha512", "sha512")
    assert not auth.test("sha512", "other")
    assert not auth.test("unknown", "unknown")
