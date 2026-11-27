"""Password hashers for the hashes of Apache's htpasswd files.

Trac does not store passwords: it leaves authentication to the web server,
usually with an htpasswd file written by Apache's ``htpasswd`` or by Trac's
``contrib/htpasswd.py``. ``tracjo-admin import_trac --htpasswd FILE`` keeps
the hashes of such a file, so that users log in to Tracjo with the
passwords they had. A hash is stored as ``<algorithm>$<the hash as written
in the file>``, the algorithm being that of one of the hashers below.

These hashers come after Django's own in ``PASSWORD_HASHERS``: Django
replaces such a hash with one of its preferred hasher at the first
successful login, as it does for any hasher that is not the first one.

``htpasswd_md5``
    ``$apr1$<salt>$<hash>``: ``htpasswd -m`` (Apache's default) and
    ``contrib/htpasswd.py`` (its default, ``-t md5``); also crypt(3)'s MD5
    variant, ``$1$<salt>$<hash>``.
``htpasswd_sha1``
    ``{SHA}<base 64>``: ``htpasswd -s``.
``htpasswd_crypt``
    crypt(3): traditional DES (13 characters, ``htpasswd -d``,
    ``contrib/htpasswd.py -t des``), SHA-256 (``$5$...``, ``htpasswd -2``,
    ``-t sha256``) and SHA-512 (``$6$...``, ``htpasswd -5``, ``-t sha512``).
``htpasswd_bcrypt``
    ``$2y$...``: ``htpasswd -B``, ``contrib/htpasswd.py -t bcrypt``.

Python 3.13 removed the ``crypt`` module, which Trac's ``contrib/htpasswd.py``
uses for its ``des``, ``sha256`` and ``sha512`` methods: these crypt(3)
schemes (traditional DES, MD5, SHA-256 and SHA-512) are implemented here in
Python. Blowfish (bcrypt) is not: verifying it in Python would take seconds,
so `HtpasswdBCryptPasswordHasher` needs the ``bcrypt`` package, as Django's
own bcrypt hashers do. Plain-text entries (``htpasswd -p``, which Apache
only accepts on Windows) are not supported.
"""

import base64
import hashlib
import re

from django.contrib.auth.hashers import (
    BasePasswordHasher,
    get_hashers_by_algorithm,
    mask_hash,
)
from django.utils.crypto import constant_time_compare, get_random_string
from django.utils.encoding import force_bytes
from django.utils.translation import gettext_noop as _

__all__ = [
    "HTPASSWD_HASHERS",
    "HtpasswdBCryptPasswordHasher",
    "HtpasswdCryptPasswordHasher",
    "HtpasswdMD5PasswordHasher",
    "HtpasswdSHA1PasswordHasher",
    "des_crypt",
    "htpasswd_hasher",
    "md5_crypt",
    "sha_crypt",
]

#: The characters of the crypt(3) flavour of base 64.
ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _to64(value, length):
    """Encode the `length` lowest groups of 6 bits of `value`, lowest
    first, as crypt(3) does."""
    chars = []
    for _i in range(length):
        chars.append(ITOA64[value & 0x3F])
        value >>= 6
    return "".join(chars)


# -- MD5 crypt (FreeBSD's, and Apache's "$apr1$" variant)


def md5_crypt(password, salt, magic="$1$"):
    """Return the MD5 crypt hash of `password` (bytes): ``magic + salt +
    '$' + hash``. Apache's htpasswd uses the magic ``$apr1$``.

    Based on FreeBSD's ``src/lib/libcrypt/crypt.c`` 1.2 ("THE BEER-WARE
    LICENSE" (Revision 42): Poul-Henning Kamp), as is Trac's
    ``trac.util.md5crypt``.
    """
    salt = salt[:8]
    bsalt = salt.encode("ascii")
    bmagic = magic.encode("ascii")

    ctx = hashlib.md5(password + bmagic + bsalt)
    mixin = hashlib.md5(password + bsalt + password).digest()
    ctx.update(bytes(mixin[i % 16] for i in range(len(password))))
    i = len(password)
    while i:
        ctx.update(b"\0" if i & 1 else password[:1])
        i >>= 1
    final = ctx.digest()

    for i in range(1000):
        ctx = hashlib.md5()
        ctx.update(password if i & 1 else final)
        if i % 3:
            ctx.update(bsalt)
        if i % 7:
            ctx.update(password)
        ctx.update(final if i & 1 else password)
        final = ctx.digest()

    encoded = "".join(
        _to64(final[a] << 16 | final[b] << 8 | final[c], 4)
        for a, b, c in ((0, 6, 12), (1, 7, 13), (2, 8, 14), (3, 9, 15), (4, 10, 5))
    )
    encoded += _to64(final[11], 2)
    return f"{magic}{salt}${encoded}"


# -- SHA-256 and SHA-512 crypt (Ulrich Drepper's specification)

_SHA_CRYPT = {
    "5": (
        hashlib.sha256,
        (
            (0, 10, 20),
            (21, 1, 11),
            (12, 22, 2),
            (3, 13, 23),
            (24, 4, 14),
            (15, 25, 5),
            (6, 16, 26),
            (27, 7, 17),
            (18, 28, 8),
            (9, 19, 29),
        ),
        ((None, 31, 30), 3),
    ),
    "6": (
        hashlib.sha512,
        (
            (0, 21, 42),
            (22, 43, 1),
            (44, 2, 23),
            (3, 24, 45),
            (25, 46, 4),
            (47, 5, 26),
            (6, 27, 48),
            (28, 49, 7),
            (50, 8, 29),
            (9, 30, 51),
            (31, 52, 10),
            (53, 11, 32),
            (12, 33, 54),
            (34, 55, 13),
            (56, 14, 35),
            (15, 36, 57),
            (37, 58, 16),
            (59, 17, 38),
            (18, 39, 60),
            (40, 61, 19),
            (62, 20, 41),
        ),
        ((None, None, 63), 2),
    ),
}
_SHA_CRYPT_RE = re.compile(r"\$([56])\$(?:rounds=([0-9]+)\$)?([^$]*)")
SHA_CRYPT_DEFAULT_ROUNDS = 5000
SHA_CRYPT_MIN_ROUNDS = 1000
SHA_CRYPT_MAX_ROUNDS = 999_999_999


def _repeat(data, length):
    """`data` repeated to make `length` bytes."""
    return (data * (length // len(data) + 1))[:length]


def sha_crypt(password, setting):
    """Return the SHA-256 (``$5$``) or SHA-512 (``$6$``) crypt hash of
    `password` (bytes) for `setting`, a hash or its first part:
    ``$5$[rounds=<n>$]<salt>``."""
    match = _SHA_CRYPT_RE.match(setting)
    if not match:
        raise ValueError("Not a SHA-crypt setting")
    variant, rounds, salt = match.groups()
    hash_func, groups, last_group = _SHA_CRYPT[variant]
    if rounds is None:
        prefix = f"${variant}$"
        rounds = SHA_CRYPT_DEFAULT_ROUNDS
    else:
        rounds = min(max(int(rounds), SHA_CRYPT_MIN_ROUNDS), SHA_CRYPT_MAX_ROUNDS)
        prefix = f"${variant}$rounds={rounds}$"
    salt = salt[:16]
    bsalt = salt.encode("ascii")
    plen = len(password)

    alternate = hash_func(password + bsalt + password).digest()
    ctx = hash_func(password + bsalt)
    ctx.update(_repeat(alternate, plen))
    i = plen
    while i:
        ctx.update(alternate if i & 1 else password)
        i >>= 1
    result = ctx.digest()

    p_bytes = _repeat(hash_func(password * plen).digest(), plen) if plen else b""
    s_bytes = _repeat(hash_func(bsalt * (16 + result[0])).digest(), len(bsalt))

    for i in range(rounds):
        ctx = hash_func()
        ctx.update(p_bytes if i & 1 else result)
        if i % 3:
            ctx.update(s_bytes)
        if i % 7:
            ctx.update(p_bytes)
        ctx.update(result if i & 1 else p_bytes)
        result = ctx.digest()

    def byte(index):
        return 0 if index is None else result[index]

    encoded = "".join(
        _to64(byte(a) << 16 | byte(b) << 8 | byte(c), length)
        for (a, b, c), length in [*((group, 4) for group in groups), last_group]
    )
    return f"{prefix}{salt}${encoded}"


# -- traditional DES crypt

# The tables of the Data Encryption Standard (FIPS 46-3), 1-based.
_IP = (
    58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4,
    62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
    57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
    61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7,
)  # fmt: skip
_FP = (
    40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31,
    38, 6, 46, 14, 54, 22, 62, 30, 37, 5, 45, 13, 53, 21, 61, 29,
    36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
    34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25,
)  # fmt: skip
_E = (
    32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13,
    12, 13, 14, 15, 16, 17, 16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25,
    24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1,
)  # fmt: skip
_P = (
    16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
    2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25,
)  # fmt: skip
_PC1 = (
    57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18,
    10, 2, 59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36,
    63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22,
    14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4,
)  # fmt: skip
_PC2 = (
    14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10,
    23, 19, 12, 4, 26, 8, 16, 7, 27, 20, 13, 2,
    41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48,
    44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32,
)  # fmt: skip
_SHIFTS = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
_SBOXES = (
    (
        14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7,
        0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
        4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0,
        15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13,
    ),
    (
        15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10,
        3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
        0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15,
        13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9,
    ),
    (
        10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8,
        13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
        13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7,
        1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12,
    ),
    (
        7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15,
        13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
        10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4,
        3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14,
    ),
    (
        2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9,
        14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
        4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14,
        11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3,
    ),
    (
        12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11,
        10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
        9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6,
        4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13,
    ),
    (
        4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1,
        13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
        1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2,
        6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12,
    ),
    (
        13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7,
        1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
        7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8,
        2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11,
    ),
)  # fmt: skip


def _des_subkeys(key_bits):
    """The 16 round keys (lists of 48 bits) of a 64-bit key."""
    cd = [key_bits[i - 1] for i in _PC1]
    c, d = cd[:28], cd[28:]
    subkeys = []
    for shift in _SHIFTS:
        c = c[shift:] + c[:shift]
        d = d[shift:] + d[:shift]
        cd = c + d
        subkeys.append([cd[i - 1] for i in _PC2])
    return subkeys


def _des_encrypt(block, subkeys, salt_swaps):
    """Encrypt a block (a list of 64 bits) with DES, the output of the
    expansion being perturbed by the salt as crypt(3) does."""
    block = [block[i - 1] for i in _IP]
    left, right = block[:32], block[32:]
    for subkey in subkeys:
        expanded = [right[i - 1] for i in _E]
        for i in salt_swaps:
            expanded[i], expanded[i + 24] = expanded[i + 24], expanded[i]
        mixed = [x ^ k for x, k in zip(expanded, subkey, strict=True)]
        output = []
        for box in range(8):
            b = mixed[box * 6 : box * 6 + 6]
            row = b[0] << 1 | b[5]
            col = b[1] << 3 | b[2] << 2 | b[3] << 1 | b[4]
            value = _SBOXES[box][row * 16 + col]
            output.extend((value >> shift) & 1 for shift in (3, 2, 1, 0))
        f = [output[i - 1] for i in _P]
        left, right = right, [x ^ y for x, y in zip(left, f, strict=True)]
    block = right + left
    return [block[i - 1] for i in _FP]


def des_crypt(password, salt):
    """Return the traditional DES crypt(3) hash of `password` (bytes) with
    a two-character `salt`: 13 characters, the salt first.

    Only the first 8 bytes of the password count, of which the high bit is
    ignored.
    """
    key_bits = []
    for i in range(8):
        byte = (password[i] << 1) & 0xFF if i < len(password) else 0
        key_bits.extend((byte >> (7 - j)) & 1 for j in range(8))
    subkeys = _des_subkeys(key_bits)
    salt_value = ITOA64.index(salt[0]) | ITOA64.index(salt[1]) << 6
    salt_swaps = [i for i in range(12) if salt_value >> i & 1]
    block = [0] * 64
    for _i in range(25):
        block = _des_encrypt(block, subkeys, salt_swaps)
    bits = [*block, 0, 0]
    encoded = "".join(
        ITOA64[int("".join(map(str, bits[i : i + 6])), 2)] for i in range(0, 66, 6)
    )
    return salt[:2] + encoded


# -- the hashers


class HtpasswdPasswordHasher(BasePasswordHasher):
    """Base class of the hashers of htpasswd hashes.

    The encoded password is ``<algorithm>$<htpasswd hash>``. Subclasses
    define `pattern`, matching the hashes they verify, and `htpasswd_hash`,
    computing the hash of a password for the salt and parameters of a
    given hash.
    """

    #: A regular expression matching the htpasswd hashes of this hasher.
    pattern = None

    @classmethod
    def accepts(cls, htpasswd_hash):
        """Whether `htpasswd_hash`, as written in an htpasswd file, is
        verified by this hasher."""
        return bool(cls.pattern.fullmatch(htpasswd_hash))

    def htpasswd_hash(self, password, setting):
        """Return the htpasswd hash of `password` (bytes) with the salt and
        parameters found in `setting` (an htpasswd hash)."""
        raise NotImplementedError

    def make_setting(self, salt):
        """Return an htpasswd hash setting made of `salt`."""
        raise NotImplementedError

    def salt(self):
        return get_random_string(8, ITOA64)

    def encode(self, password, salt):
        self._check_encode_args(password, salt)
        password = force_bytes(password)
        return (
            f"{self.algorithm}${self.htpasswd_hash(password, self.make_setting(salt))}"
        )

    def decode(self, encoded):
        algorithm, htpasswd_hash = encoded.split("$", 1)
        assert algorithm == self.algorithm
        return {
            "algorithm": algorithm,
            "hash": htpasswd_hash,
            "salt": self.get_salt(htpasswd_hash),
        }

    def get_salt(self, htpasswd_hash):
        return ""

    def verify(self, password, encoded):
        htpasswd_hash = self.decode(encoded)["hash"]
        if not self.accepts(htpasswd_hash):
            return False
        computed = self.htpasswd_hash(force_bytes(password), htpasswd_hash)
        return constant_time_compare(computed, htpasswd_hash)

    def safe_summary(self, encoded):
        decoded = self.decode(encoded)
        return {
            _("algorithm"): decoded["algorithm"],
            _("salt"): mask_hash(decoded["salt"], show=2),
            _("hash"): mask_hash(decoded["hash"]),
        }

    def must_update(self, encoded):
        # These hashes are kept only until Django replaces them with one of
        # its preferred hasher, which it does whenever a hasher is not the
        # preferred one.
        return True

    def harden_runtime(self, password, encoded):
        pass


class HtpasswdMD5PasswordHasher(HtpasswdPasswordHasher):
    """MD5 crypt: Apache's ``$apr1$`` hashes (the default of ``htpasswd``
    and of Trac's ``contrib/htpasswd.py``) and crypt(3)'s ``$1$``."""

    algorithm = "htpasswd_md5"
    pattern = re.compile(r"\$(apr1|1)\$[^$]{0,8}\$[./0-9A-Za-z]{22}")

    def make_setting(self, salt):
        return f"$apr1${salt}$"

    def get_salt(self, htpasswd_hash):
        return htpasswd_hash.split("$")[2]

    def htpasswd_hash(self, password, setting):
        _empty, magic, salt = setting.split("$")[:3]
        return md5_crypt(password, salt, f"${magic}$")


class HtpasswdSHA1PasswordHasher(HtpasswdPasswordHasher):
    """Apache's ``{SHA}`` hashes (``htpasswd -s``): the unsalted SHA-1 of
    the password, in base 64."""

    algorithm = "htpasswd_sha1"
    pattern = re.compile(r"\{SHA\}[A-Za-z0-9+/]{27}=")

    def salt(self):
        return ""

    def _check_encode_args(self, password, salt):
        if password is None:
            raise TypeError("password must be provided.")

    def make_setting(self, salt):
        return "{SHA}"

    def htpasswd_hash(self, password, setting):
        digest = hashlib.sha1(password).digest()  # Apache's format
        return "{SHA}" + base64.b64encode(digest).decode("ascii")


class HtpasswdCryptPasswordHasher(HtpasswdPasswordHasher):
    """crypt(3) hashes: traditional DES (13 characters, ``htpasswd -d``),
    SHA-256 (``$5$``, ``htpasswd -2``) and SHA-512 (``$6$``, ``htpasswd
    -5``), those that ``contrib/htpasswd.py -t des|sha256|sha512`` writes
    through Python's former ``crypt`` module."""

    algorithm = "htpasswd_crypt"
    pattern = re.compile(
        r"[./0-9A-Za-z]{13}"
        r"|\$5\$(rounds=[0-9]+\$)?[^$]{0,16}\$[./0-9A-Za-z]{43}"
        r"|\$6\$(rounds=[0-9]+\$)?[^$]{0,16}\$[./0-9A-Za-z]{86}"
    )

    def make_setting(self, salt):
        return f"$6${salt}$"

    def get_salt(self, htpasswd_hash):
        if htpasswd_hash.startswith("$"):
            return htpasswd_hash.rsplit("$", 2)[1]
        return htpasswd_hash[:2]

    def htpasswd_hash(self, password, setting):
        if setting.startswith("$"):
            return sha_crypt(password, setting)
        return des_crypt(password, setting[:2])


class HtpasswdBCryptPasswordHasher(HtpasswdPasswordHasher):
    """bcrypt hashes (``$2y$``, ``htpasswd -B``). Needs the ``bcrypt``
    package."""

    algorithm = "htpasswd_bcrypt"
    library = "bcrypt"
    pattern = re.compile(r"\$2[abxy]?\$[0-9]{2}\$[./0-9A-Za-z]{53}")

    def salt(self):
        bcrypt = self._load_library()
        return bcrypt.gensalt(5).decode("ascii").replace("$2b$", "$2y$", 1)

    def _check_encode_args(self, password, salt):
        # The salt of bcrypt is its whole setting, "$" included.
        if password is None:
            raise TypeError("password must be provided.")
        if not self.pattern.fullmatch(salt + "." * 31):
            raise ValueError("salt must be a bcrypt setting.")

    def make_setting(self, salt):
        return salt

    def get_salt(self, htpasswd_hash):
        return htpasswd_hash[7:29]

    def htpasswd_hash(self, password, setting):
        bcrypt = self._load_library()
        # "$2y$" (Apache) and "$2b$" (OpenBSD) name the same algorithm;
        # the library writes the latter.
        version = setting[:4]
        normalized = setting.replace("$2y$", "$2b$", 1).encode("ascii")
        computed = bcrypt.hashpw(password, normalized).decode("ascii")
        return version + computed[4:]

    @classmethod
    def is_available(cls):
        try:
            cls()._load_library()
        except ValueError:
            return False
        return True


_HASHER_CLASSES = (
    HtpasswdMD5PasswordHasher,
    HtpasswdSHA1PasswordHasher,
    HtpasswdCryptPasswordHasher,
    HtpasswdBCryptPasswordHasher,
)

#: The hashers of this module, for ``PASSWORD_HASHERS``.
HTPASSWD_HASHERS = [f"{__name__}.{cls.__name__}" for cls in _HASHER_CLASSES]


def htpasswd_hasher(htpasswd_hash):
    """Return the class of the hasher verifying `htpasswd_hash`, a hash as
    written in an htpasswd file, or `None` if none does."""
    for cls in _HASHER_CLASSES:
        if cls.accepts(htpasswd_hash):
            return cls
    return None


def installed_htpasswd_algorithms():
    """The algorithms of the hashers of this module that are listed in
    ``PASSWORD_HASHERS``."""
    hashers = get_hashers_by_algorithm()
    return {
        cls.algorithm
        for cls in _HASHER_CLASSES
        if isinstance(hashers.get(cls.algorithm), cls)
    }
