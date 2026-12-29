# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""``p2p/3`` mutual authentication: both ends prove they hold the group key.

The requester runs two HTTPS calls on a TLS connection whose certificate it
checks by fingerprint:

1. ``POST`` :data:`P2P_AUTH_CHALLENGE_PATH` with its CID and a fresh nonce. The
   serving peer answers with its CID, its own nonce, its election state and the
   *server proof*. The requester verifies the proof over the fingerprint of the
   certificate of that very connection before it pins the peer, counts it as an
   election candidate or sends it anything derived from the key.
2. ``POST`` :data:`P2P_AUTH_SESSION_PATH` with both nonces and the *client
   proof*. The serving peer answers with a random session credential bound to
   the requester's CID, valid only on the listener that issued it.

Both proofs are ``HMAC-SHA256(auth_key, transcript)`` with
``auth_key = HMAC-SHA256(group_key, "p2p/3-peer-auth")``. The transcript holds,
length-prefixed: protocol version, role, both nonces, bucket, group, server CID,
client CID and the serving certificate fingerprint. The server transcript also
covers the election state, so a candidate's election inputs are authenticated
and not merely advertised. A proof obtained by relaying a challenge to another
device names that device's certificate, so it verifies nowhere else.

The key never travels. A proof is nevertheless checkable offline by whoever
obtains one, so the strength of the group secret is what protects it from being
guessed.

Consumers: ``hsync-client`` (p2p requesters and listeners), the
``p2p-peer-auth`` fixture mirrored by ``hsync-android``, tests.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import asdict, dataclass
from typing import Any

from hsync_common.ids import is_valid_cid
from hsync_common.protocol.handshake import PROTOCOL_VERSION_P2P
from hsync_common.protocol.p2p import EPOCH_MAX
from hsync_common.protocol.pairing import SYNC_DIRECTIONS, parse_fingerprint

__all__ = [
    "P2P_AUTH_CHALLENGE_PATH",
    "P2P_AUTH_MAX_BODY_BYTES",
    "P2P_AUTH_NONCE_TTL_S",
    "P2P_AUTH_SESSION_PATH",
    "P2P_SESSION_IDLE_TTL_S",
    "ElectionState",
    "PeerAuthTranscript",
    "build_challenge_request",
    "build_challenge_response",
    "build_session_request",
    "build_session_response",
    "client_proof",
    "new_nonce",
    "new_session_token",
    "parse_challenge_request",
    "parse_challenge_response",
    "parse_session_request",
    "parse_session_response",
    "server_proof",
    "verify_client_proof",
    "verify_server_proof",
]

P2P_AUTH_CHALLENGE_PATH = "/api/v1/auth/challenge"
P2P_AUTH_SESSION_PATH = "/api/v1/auth/session"

# Every body of the exchange fits well within this bound.
P2P_AUTH_MAX_BODY_BYTES = 2048
# How long a serving peer waits for the client proof of a challenge it answered.
P2P_AUTH_NONCE_TTL_S = 30.0
# A session credential expires after this long without a request or a live
# WebSocket using it; the requester then authenticates again.
P2P_SESSION_IDLE_TTL_S = 12 * 3600.0

_AUTH_KEY_DOMAIN = b"p2p/3-peer-auth"
# Nonces, proofs and session credentials are all 32 bytes, lowercase hex.
_HEX32_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ElectionState:
    """The election inputs a serving peer states about itself."""

    server_ready: bool
    epoch: int
    prefer_master: bool
    never_master: bool
    inbound: bool
    sync_direction: str


@dataclass(frozen=True, slots=True)
class PeerAuthTranscript:
    """What both proofs of one exchange are computed over."""

    client_nonce: str
    server_nonce: str
    bucket: str
    group: str | None
    server_cid: str
    client_cid: str
    server_fp: str


def new_nonce() -> str:
    """A fresh 32-byte nonce, lowercase hex."""
    return secrets.token_hex(32)


def new_session_token() -> str:
    """A fresh 32-byte session credential, lowercase hex."""
    return secrets.token_hex(32)


def _is_hex32(value: object) -> bool:
    return isinstance(value, str) and _HEX32_RE.fullmatch(value) is not None


def _field(value: bytes | None) -> bytes:
    """Length-prefixed field; ``None`` encodes apart from the empty string."""
    if value is None:
        return b"\xff\xff\xff\xff"
    return len(value).to_bytes(4, "big") + value


def _transcript_bytes(role: bytes, transcript: PeerAuthTranscript) -> bytes:
    fingerprint = parse_fingerprint(transcript.server_fp)
    if fingerprint is None:
        raise ValueError("server_fp is not a SHA-256 fingerprint")
    group = None if transcript.group is None else transcript.group.encode("utf-8")
    return b"".join(
        _field(value)
        for value in (
            PROTOCOL_VERSION_P2P.encode("ascii"),
            role,
            bytes.fromhex(transcript.client_nonce),
            bytes.fromhex(transcript.server_nonce),
            transcript.bucket.encode("utf-8"),
            group,
            transcript.server_cid.encode("ascii"),
            transcript.client_cid.encode("ascii"),
            bytes.fromhex(fingerprint),
        )
    )


def _proof(group_key: str, message: bytes) -> str:
    auth_key = hmac.new(group_key.encode("utf-8"), _AUTH_KEY_DOMAIN, hashlib.sha256).digest()
    return hmac.new(auth_key, message, hashlib.sha256).hexdigest()


def server_proof(group_key: str, transcript: PeerAuthTranscript, state: ElectionState) -> str:
    """The serving peer's proof over *transcript* and its election *state*."""
    state_bytes = b"".join(
        (
            bytes((state.server_ready, state.prefer_master, state.never_master, state.inbound)),
            _field(state.epoch.to_bytes(8, "big")),
            _field(state.sync_direction.encode("ascii")),
        )
    )
    return _proof(group_key, _transcript_bytes(b"server", transcript) + state_bytes)


def client_proof(group_key: str, transcript: PeerAuthTranscript) -> str:
    """The requester's proof over *transcript*."""
    return _proof(group_key, _transcript_bytes(b"client", transcript))


def verify_server_proof(
    group_key: str, transcript: PeerAuthTranscript, state: ElectionState, provided: object
) -> bool:
    """Constant-time check of a serving peer's proof."""
    if not _is_hex32(provided):
        return False
    return hmac.compare_digest(server_proof(group_key, transcript, state), str(provided))


def verify_client_proof(group_key: str, transcript: PeerAuthTranscript, provided: object) -> bool:
    """Constant-time check of a requester's proof."""
    if not _is_hex32(provided):
        return False
    return hmac.compare_digest(client_proof(group_key, transcript), str(provided))


def build_challenge_request(*, cid: str, client_nonce: str) -> dict[str, Any]:
    return {"protocol_version": PROTOCOL_VERSION_P2P, "cid": cid, "client_nonce": client_nonce}


def parse_challenge_request(payload: object) -> tuple[str, str] | None:
    """``(cid, client_nonce)`` of a well-formed challenge request, else ``None``."""
    if not isinstance(payload, dict) or payload.get("protocol_version") != PROTOCOL_VERSION_P2P:
        return None
    cid, nonce = payload.get("cid"), payload.get("client_nonce")
    if not isinstance(cid, str) or not is_valid_cid(cid) or not _is_hex32(nonce):
        return None
    return cid, str(nonce)


def build_challenge_response(
    *, cid: str, server_nonce: str, state: ElectionState, proof: str
) -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION_P2P,
        "cid": cid,
        "server_nonce": server_nonce,
        "state": asdict(state),
        "proof": proof,
    }


def _parse_state(value: object) -> ElectionState | None:
    if not isinstance(value, dict):
        return None
    flags = [
        value.get(name) for name in ("server_ready", "prefer_master", "never_master", "inbound")
    ]
    epoch, direction = value.get("epoch"), value.get("sync_direction")
    if not all(isinstance(flag, bool) for flag in flags):
        return None
    if not isinstance(epoch, int) or isinstance(epoch, bool) or not 0 <= epoch <= EPOCH_MAX:
        return None
    if not isinstance(direction, str) or direction not in SYNC_DIRECTIONS:
        return None
    return ElectionState(
        server_ready=bool(value["server_ready"]),
        epoch=epoch,
        prefer_master=bool(value["prefer_master"]),
        never_master=bool(value["never_master"]),
        inbound=bool(value["inbound"]),
        sync_direction=direction,
    )


def parse_challenge_response(payload: object) -> tuple[str, str, ElectionState, str] | None:
    """``(cid, server_nonce, state, proof)`` of a well-formed response, else ``None``."""
    if not isinstance(payload, dict) or payload.get("protocol_version") != PROTOCOL_VERSION_P2P:
        return None
    cid, nonce, proof = payload.get("cid"), payload.get("server_nonce"), payload.get("proof")
    state = _parse_state(payload.get("state"))
    if not isinstance(cid, str) or not is_valid_cid(cid) or state is None:
        return None
    if not _is_hex32(nonce) or not _is_hex32(proof):
        return None
    return cid, str(nonce), state, str(proof)


def build_session_request(
    *, cid: str, client_nonce: str, server_nonce: str, proof: str
) -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION_P2P,
        "cid": cid,
        "client_nonce": client_nonce,
        "server_nonce": server_nonce,
        "proof": proof,
    }


def parse_session_request(payload: object) -> tuple[str, str, str, str] | None:
    """``(cid, client_nonce, server_nonce, proof)``, else ``None``."""
    head = parse_challenge_request(payload)
    if head is None or not isinstance(payload, dict):
        return None
    server_nonce, proof = payload.get("server_nonce"), payload.get("proof")
    if not _is_hex32(server_nonce) or not _is_hex32(proof):
        return None
    return head[0], head[1], str(server_nonce), str(proof)


def build_session_response(*, session_token: str) -> dict[str, Any]:
    return {"protocol_version": PROTOCOL_VERSION_P2P, "session_token": session_token}


def parse_session_response(payload: object) -> str | None:
    """The session credential of a well-formed response, else ``None``."""
    if not isinstance(payload, dict) or payload.get("protocol_version") != PROTOCOL_VERSION_P2P:
        return None
    token = payload.get("session_token")
    return str(token) if _is_hex32(token) else None
