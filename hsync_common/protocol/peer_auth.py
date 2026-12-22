# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""``p2p/2`` peer token: how a device proves it holds the group key.

A device never sends the group key itself. Towards a peer (the master, or a
seeder serving peer downloads) it presents
``HMAC-SHA256(group_key, "p2p/2-peer-token" || peer_fp)``, hex-encoded (64
chars), where ``peer_fp`` is the 32-byte SHA-256 digest of the certificate of
the peer it is talking to. The peer recomputes the value from its own
certificate and compares in constant time.

Binding the token to the receiver's certificate is what keeps the key safe from
an impostor: a device that pins a forged master or seeder (first sighting under
``accept-new``) hands that impostor a token valid only for the impostor's own
certificate, never one the genuine peers accept, and the group key itself never
leaves the device.

The token travels as ``Authorization: Bearer <token>`` on REST requests and as
the ``token`` field of the WSS ``auth`` frame.

Consumers: ``hsync-client`` (p2p REST/WSS clients and the serving endpoints),
the ``p2p-peer-token`` fixture mirrored by ``hsync-android``, tests.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from hsync_common.protocol.pairing import parse_fingerprint

__all__ = [
    "PEER_TOKEN_LEN",
    "derive_peer_token",
    "is_valid_peer_token",
    "peer_bearer",
    "verify_peer_token",
]

PEER_TOKEN_LEN = 64

_PEER_TOKEN_RE = re.compile(rf"^[0-9a-f]{{{PEER_TOKEN_LEN}}}$")

# Domain separation from the rendezvous derivations (``rdv/1-token``,
# ``rdv/1-adv``): the same group key yields unrelated values per purpose.
_PEER_TOKEN_DOMAIN = b"p2p/2-peer-token"


def derive_peer_token(group_key: str, peer_fp: str) -> str:
    """Derive the token that authenticates this group towards the peer *peer_fp*.

    ``peer_fp`` is the receiving peer's certificate fingerprint, in any spelling
    :func:`~hsync_common.protocol.pairing.parse_fingerprint` accepts: the sender
    uses the pinned certificate of the peer it connects to, the receiver its own.

    Raises:
        ValueError: when ``peer_fp`` is not a SHA-256 fingerprint.
    """
    fingerprint = parse_fingerprint(peer_fp)
    if fingerprint is None:
        raise ValueError("peer_fp is not a SHA-256 fingerprint")
    message = _PEER_TOKEN_DOMAIN + bytes.fromhex(fingerprint)
    return hmac.new(group_key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def is_valid_peer_token(value: object) -> bool:
    """True iff *value* is a well-formed 64-char lowercase hex peer token."""
    return isinstance(value, str) and _PEER_TOKEN_RE.fullmatch(value) is not None


def verify_peer_token(group_key: str, own_fp: str, provided: object) -> bool:
    """True iff *provided* is the token of *group_key* for the certificate *own_fp*.

    A missing or malformed value never matches; a well-formed one is compared in
    constant time.
    """
    if not is_valid_peer_token(provided):
        return False
    expected = derive_peer_token(group_key, own_fp)
    return hmac.compare_digest(expected.encode("ascii"), str(provided).encode("ascii"))


def peer_bearer(group_key: str, peer_fp: str) -> str:
    """``Authorization`` header value carrying the peer token for *peer_fp*."""
    return f"Bearer {derive_peer_token(group_key, peer_fp)}"
