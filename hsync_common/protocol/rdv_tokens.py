# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""``rdv/1`` bucket-token primitives shared by the rendezvous and its clients.

The bucket token is derived from the group key (the raw ``HSYNC_P2P_KEY``, or the
64-hex key derived from ``HSYNC_P2P_PASSPHRASE``) and bound to the node it is
sent to: ``HMAC-SHA256(key, "rdv/1-token" || node_fp || bucket)``, hex-encoded
(64 chars), where ``node_fp`` is the 32-byte SHA-256 digest of the node's TLS
certificate. The key itself is never transported on the wire; only the derived
token is, and a token collected by one node authorizes nothing on another.

The same key also authenticates a peer's **election advertisement**
(:func:`advertisement_mac`): the node relays the MAC verbatim, so a client that
holds the group key can tell a group member's ``server_ready``/``epoch`` claim
from a forged one injected by any third party that knows the bucket name.

These primitives are kept apart from the frame models
(:mod:`hsync_common.protocol.rendezvous`), which only enforce the token and MAC
shapes.

Consumers: ``hsync-rendezvous`` (authorization, group keys), ``hsync-client``
(token on demand, advertisement MAC), the ``rdv/1`` models (grammar lengths),
tests.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import re
import unicodedata

from hsync_common.protocol.pairing import parse_fingerprint

__all__ = [
    "ADV_MAC_LEN",
    "BUCKET_TOKEN_LEN",
    "MIN_GROUP_KEY_CHARS",
    "MIN_GROUP_PASSPHRASE_CHARS",
    "WeakGroupPassphrase",
    "advertisement_mac",
    "constant_time_equals",
    "derive_bucket_token",
    "derive_group_key",
    "is_valid_advertisement_mac",
    "is_valid_bucket_token",
    "passphrase_warning",
    "validate_group_key",
    "validate_group_passphrase",
    "verify_advertisement_mac",
    "verify_bucket_token",
]

# hex(32 bytes) = 64 chars. Absent = open bucket.
BUCKET_TOKEN_LEN = 64

# A group key is the ONLY secret behind a bucket token (see
# ``derive_bucket_token``): with a guessable key a token seen by a node (or an
# instrumented client, a process dump) can be brute forced offline. 32
# characters carries >=128 bits for any random or passphrase-grade value, and is
# the single threshold both the node (key file) and the client
# (``HSYNC_P2P_KEY``) enforce.
MIN_GROUP_KEY_CHARS = 32

_BUCKET_TOKEN_RE = re.compile(rf"^[0-9a-f]{{{BUCKET_TOKEN_LEN}}}$")

# Domain separation: the same key derives different values per purpose.
_TOKEN_DOMAIN = b"rdv/1-token"


def derive_bucket_token(key: bytes, bucket: str, node_fp: str) -> str:
    """Derive the 64-char hex bucket token of ``bucket`` for one node.

    ``node_fp`` is the node's certificate fingerprint (any spelling
    :func:`~hsync_common.protocol.pairing.parse_fingerprint` accepts): the client
    uses the certificate of the connection it verified, the node its own. A
    token is therefore valid on that node only, and the tokens a group sends to
    different nodes cannot be linked to each other.

    Raises:
        ValueError: when ``node_fp`` is not a SHA-256 fingerprint.

    Consumers: ``hsync-client`` (``RendezvousClient``), ``hsync-rendezvous``
    (``AuthorizationPolicy``), shared fixtures/tests.
    """
    fingerprint = parse_fingerprint(node_fp)
    if fingerprint is None:
        raise ValueError("node_fp is not a SHA-256 fingerprint")
    message = _TOKEN_DOMAIN + bytes.fromhex(fingerprint) + bucket.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def is_valid_bucket_token(value: str) -> bool:
    """True iff ``value`` is a well-formed 64-char lowercase hex token."""
    return _BUCKET_TOKEN_RE.fullmatch(value) is not None


def validate_group_key(key: str) -> None:
    """Reject a group key too weak to protect the derived bucket token.

    Raises:
        ValueError: when ``key`` is shorter than :data:`MIN_GROUP_KEY_CHARS`.

    Consumers: ``hsync-rendezvous`` (``cli._parse_keys``, the node's key source) and
    ``hsync-client`` (``config.get_p2p_key``, ``HSYNC_P2P_KEY``), so both ends of
    a bucket enforce one threshold.
    """
    if len(key) < MIN_GROUP_KEY_CHARS:
        raise ValueError(
            f"group key must be at least {MIN_GROUP_KEY_CHARS} characters "
            f"(got {len(key)}); generate one with 'openssl rand -hex 32'"
        )


# A user-typed passphrase is derived to a full-strength group key, so it has its
# own (lower) floor. The derived value is a 64-char hex string, byte-identical in
# shape to a raw HSYNC_P2P_KEY, so every downstream consumer is unchanged.
MIN_GROUP_PASSPHRASE_CHARS = 12

# The salt names the bucket, so one precomputed dictionary never serves two
# buckets. It is not random: every device derives the key on its own from what
# the user typed. It is independent of the (display-only) group label, so
# renaming a group never silently re-keys it.
_GROUP_KEY_SALT_DOMAIN = b"hsync-p2p-group-key\x00"
# OWASP's 64 MiB scrypt profile (N=2^16, r=8, p=2): the same work as N=2^17 at
# half the memory, which an Android heap affords. The key is derived once per
# start, so the ~0.5 s it costs is paid by an offline guesser for every guess.
_GROUP_KEY_N = 2**16
_GROUP_KEY_R = 8
_GROUP_KEY_P = 2
# 128 * r * N bytes for the scrypt state plus OpenSSL's working blocks.
_GROUP_KEY_MAXMEM = 80 * 1024 * 1024

# Short exact-match denylist. It must be mirrored verbatim in the Android client
# (util/GroupKey.kt) and the parity test pins the same cases; keep it exact-match
# (no leet/substring heuristics) so the two implementations cannot drift.
_WEAK_GROUP_PASSPHRASES = frozenset(
    {
        "password1234",
        "password12345",
        "passw0rd1234",
        "qwertyuiopas",
        "qwerty123456",
        "123456789012",
        "letmein12345",
        "iloveyou1234",
        "adminadmin12",
        "changeme1234",
        "welcome12345",
        "hsyncpassword",
        "hsynchsync123",
    }
)


class WeakGroupPassphrase(ValueError):
    """A passphrase rejected by :func:`validate_group_passphrase`.

    ``code`` is stable (``"too_short"`` / ``"too_weak"``) so localized clients
    map it to their own message instead of surfacing English prose.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _normalize_passphrase(passphrase: str) -> str:
    """NFKC + strip: visually identical passphrases derive the same key."""
    return unicodedata.normalize("NFKC", passphrase).strip()


def derive_group_key(passphrase: str, bucket: str) -> str:
    """Derive the 64-char hex group key of *bucket* from a user-typed passphrase.

    scrypt (``n=2**16, r=8, p=2``) salted with the bucket name. The
    result has the shape of a raw ``HSYNC_P2P_KEY`` (64 hex), so
    ``derive_bucket_token`` and the p2p peer proofs treat both alike.
    """
    normalized = _normalize_passphrase(passphrase)
    digest = hashlib.scrypt(
        normalized.encode("utf-8"),
        salt=_GROUP_KEY_SALT_DOMAIN + bucket.encode("utf-8"),
        n=_GROUP_KEY_N,
        r=_GROUP_KEY_R,
        p=_GROUP_KEY_P,
        dklen=32,
        maxmem=_GROUP_KEY_MAXMEM,
    )
    return digest.hex()


def _is_strictly_consecutive(value: str) -> bool:
    return len(value) >= 2 and all(
        ord(right) - ord(left) == 1 for left, right in itertools.pairwise(value)
    )


def validate_group_passphrase(passphrase: str) -> None:
    """Reject a passphrase that is too short or trivially weak.

    Raises:
        WeakGroupPassphrase: with ``code`` ``"too_short"`` or ``"too_weak"``.

    The four blocking rules are intentionally algorithmic (plus an exact-match
    denylist) so the Kotlin mirror makes identical decisions.
    """
    normalized = _normalize_passphrase(passphrase)
    if len(normalized) < MIN_GROUP_PASSPHRASE_CHARS:
        raise WeakGroupPassphrase(
            "too_short",
            f"shared password must be at least {MIN_GROUP_PASSPHRASE_CHARS} "
            f"characters (got {len(normalized)})",
        )
    if len(set(normalized)) == 1:
        raise WeakGroupPassphrase("too_weak", "shared password must not repeat a single character")
    if _is_strictly_consecutive(normalized):
        raise WeakGroupPassphrase("too_weak", "shared password must not be a consecutive sequence")
    if normalized.lower() in _WEAK_GROUP_PASSPHRASES:
        raise WeakGroupPassphrase("too_weak", "shared password is too common")


def passphrase_warning(passphrase: str) -> str | None:
    """Non-blocking hint code (``"short"``) for a 12-15 char passphrase."""
    normalized = _normalize_passphrase(passphrase)
    if MIN_GROUP_PASSPHRASE_CHARS <= len(normalized) < 16:
        return "short"
    return None


def constant_time_equals(a: bytes, b: bytes) -> bool:
    """Constant-time byte-string comparison (no timing side-channel)."""
    return hmac.compare_digest(a, b)


def verify_bucket_token(expected: str, provided: str | None) -> bool:
    """Return True iff a provided token matches the expected one, uniformly.

    A missing/malformed token simply never matches (caller decides whether the
    bucket requires one — this helper never reveals that a bucket exists).
    """
    if provided is None:
        return False
    if not is_valid_bucket_token(provided):
        return False
    return constant_time_equals(
        expected.encode("ascii"),
        provided.encode("ascii"),
    )


# hex(HMAC-SHA256) = 64 chars, the same wire grammar as a bucket token.
ADV_MAC_LEN = 64

# Distinct from ``_TOKEN_DOMAIN``: neither domain is a prefix of the other.
_ADV_DOMAIN = b"rdv/1-adv"


def _adv_field(value: str | None) -> bytes:
    """Length-prefixed field (``None`` encodes apart from ``""``).

    ``group`` is free text, so a separator-joined message would be ambiguous.
    """
    if value is None:
        return b"\xff\xff\xff\xff"
    raw = value.encode("utf-8")
    return len(raw).to_bytes(4, "big") + raw


def advertisement_mac(
    key: bytes,
    *,
    cid: str,
    bucket: str,
    group: str | None,
    cert_fp: str,
    server_ready: bool,
    prefer_master: bool,
    never_master: bool,
    inbound: bool,
    epoch: int,
    sync_direction: str,
) -> str:
    """Hex ``HMAC-SHA256`` binding a peer's identity to its election advertisement.

    Covers the fields that decide trust and the master election: ``cid``,
    ``bucket``, ``group``, the normalized ``cert_fp`` and the advertisement.
    Endpoints are not covered: a dialed endpoint is authenticated by the pinned
    certificate, and they change on every network event. ``cert_fp`` is
    normalized first, so every accepted spelling of one digest yields one MAC.

    Raises:
        ValueError: when ``cert_fp`` is not a SHA-256 fingerprint.

    Consumers: ``hsync-client`` (``register`` producer and ``query`` peer
    verifier), shared fixtures/tests.
    """
    fingerprint = parse_fingerprint(cert_fp)
    if fingerprint is None:
        raise ValueError("cert_fp is not a SHA-256 fingerprint")
    message = b"".join(
        (
            _ADV_DOMAIN,
            _adv_field(cid),
            _adv_field(bucket),
            _adv_field(group),
            _adv_field(fingerprint),
            bytes((server_ready, prefer_master, never_master, inbound)),
            epoch.to_bytes(8, "big"),
            _adv_field(sync_direction),
        )
    )
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def is_valid_advertisement_mac(value: object) -> bool:
    """True iff ``value`` is a well-formed 64-char lowercase hex MAC.

    Consumers: :func:`verify_advertisement_mac`, tests.
    """
    return isinstance(value, str) and _BUCKET_TOKEN_RE.fullmatch(value) is not None


def verify_advertisement_mac(
    key: bytes,
    mac: str | None,
    *,
    cid: str,
    bucket: str,
    group: str | None,
    cert_fp: str,
    server_ready: bool,
    prefer_master: bool,
    never_master: bool,
    inbound: bool,
    epoch: int,
    sync_direction: str,
) -> bool:
    """Whether ``mac`` authenticates the advertisement under ``key`` (constant time).

    A missing or malformed MAC, or an unparsable ``cert_fp``, never verifies.

    Consumers: ``hsync-client`` (``query`` peer ingestion), tests.
    """
    if mac is None or not is_valid_advertisement_mac(mac):
        return False
    try:
        expected = advertisement_mac(
            key,
            cid=cid,
            bucket=bucket,
            group=group,
            cert_fp=cert_fp,
            server_ready=server_ready,
            prefer_master=prefer_master,
            never_master=never_master,
            inbound=inbound,
            epoch=epoch,
            sync_direction=sync_direction,
        )
    except (ValueError, OverflowError):
        return False
    return constant_time_equals(expected.encode("ascii"), mac.encode("ascii"))
