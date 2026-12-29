# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Versioned handshake contract shared by every HSYNC component.

This is the single source of truth for the *protocol version* — deliberately
separate from the semantic app version — and for the *capability registry*.
Server and clients import the constants and the ``build_*``/``parse_*``
helpers from here instead of re-spelling the handshake payloads by hand on
each side (REST header, WebSocket auth frame, LAN/TXT).

Because there is no legacy install base to support, a ``protocol_version`` that
differs from the peer's is a *hard failure*: capabilities are only feature flags
*within* the same protocol version, never a cross-version negotiation mechanism.

The LAN WebSocket channel (master ⇄ slave) reuses the same capability registry:
the master advertises it in the connect-time handshake (greeting/auth reply) so
peers learn each other's capabilities over an **authenticated** channel instead
of relying on the unauthenticated mDNS/TXT record alone (ADR-0024).
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Any, NotRequired, TypedDict

from hsync_common.device_name import is_valid_device_name
from hsync_common.protocol.peer_download import (
    P2P_SERVE_SLOTS_MAX,
    P2P_SERVE_SLOTS_MIN,
    is_valid_serve_slots,
)

__all__ = [
    "ALL_CAPABILITIES",
    "PROTOCOL_VERSION_P2P",
    "PROTOCOL_VERSION_REST",
    "PROTOCOL_VERSION_WS",
    "Capability",
    "P2PAuthFrame",
    "P2PAuthRequiredFrame",
    "P2PAuthResultFrame",
    "P2PGroupPresenceFrame",
    "P2PHelloFrame",
    "P2PPresenceBootstrapFrame",
    "WsAuthRequest",
    "WsAuthResponse",
    "WsPresenceFrame",
    "build_p2p_auth",
    "build_p2p_auth_failed",
    "build_p2p_auth_ok",
    "build_p2p_auth_required",
    "build_p2p_group_presence",
    "build_p2p_hello",
    "build_p2p_presence_bootstrap",
    "build_ws_auth_error",
    "build_ws_auth_ok",
    "build_ws_auth_request",
    "build_ws_presence",
    "decode_capabilities",
    "encode_capabilities",
]

# Per-channel protocol versions. Bump the channel suffix on any breaking change
# to that channel's wire shape; the matching peer then hard-fails the handshake.
PROTOCOL_VERSION_REST = "api/1"
PROTOCOL_VERSION_WS = "ws/1"
PROTOCOL_VERSION_P2P = "p2p/3"


class Capability(StrEnum):
    """Registry of optional features advertised during the handshake.

    Values are the exact on-the-wire tokens shared across REST/WS/LAN and the
    Android client; treat them as stable identifiers, not display strings.

    Consumers: server (WS auth reply, ``build_ws_auth_ok``), clients
    (``decode_capabilities`` on the auth reply and LAN TXT record), Android
    (``Protocol.kt`` ``KNOWN_CAPABILITIES`` mirror), desktop (``--capabilities-json``
    output parsing). ``vector_clocks`` advertises causal version-metadata support
    (ADR-0022): peers that do not advertise it simply omit the ``version`` field
    on file payloads and the receiver treats it as an empty clock — no legacy
    fallback path.
    """

    compression = "compression"  # zstd-compressed file transfers
    tombstones = "tombstones"  # deletion markers to avoid resurrecting files
    never_master = "never_master"  # node refuses LAN master election
    https = "https"  # TLS-secured master endpoint
    delta = "delta"  # rsync-style delta transfer (block-level sync)
    vector_clocks = "vector_clocks"  # causal version metadata exchanged on file payloads (ADR-0022)
    # The member name is the wire token; it deliberately shadows ``str.index``.
    # Supports the read-only inventory protocol: a node advertising it can store
    # and compare the inventories peers publish (the serving role always can).
    index = "index"  # type: ignore[assignment]
    publishes_index = "publishes_index"  # publishes its own read-only inventory now
    early_transfer = "early_transfer"  # hosts sessions for files still being written (ADR-0070)
    early_download = "early_download"  # copies those sessions before the commit (ADR-0071)
    peer_download = "peer_download"  # serves file blocks to other peers (source/seeder)
    readonly_permissions = (
        "readonly_permissions"  # local modes are lossy (owner-write/read-only only)
    )


ALL_CAPABILITIES: frozenset[Capability] = frozenset(Capability)

# Precomputed value -> Capability lookup for decode_capabilities (built once at
# import instead of rebuilding the dict on every handshake decode).
_CAPABILITY_BY_VALUE: dict[str, Capability] = {c.value: c for c in Capability}


def encode_capabilities(capabilities: Iterable[Capability | str]) -> list[str]:
    """Serialize capabilities to a sorted, de-duplicated list of wire tokens."""
    return sorted({str(c) for c in capabilities})


def decode_capabilities(values: Any) -> set[Capability]:
    """Parse a wire capability list into known :class:`Capability` members.

    Unknown tokens are dropped silently: an unrecognised capability is simply a
    feature this peer does not understand, never a protocol-version mismatch.
    """
    if not isinstance(values, (list, tuple, set, frozenset)):
        return set()
    return {
        _CAPABILITY_BY_VALUE[v] for v in values if isinstance(v, str) and v in _CAPABILITY_BY_VALUE
    }


class WsAuthRequest(TypedDict):
    """Client → server first WebSocket frame (authentication).

    ``label`` is the device name (:mod:`hsync_common.device_name`), shown to the
    administrator next to the session.
    """

    type: str  # always "auth"
    token: str
    label: str
    app_version: str
    protocol_version: str
    capabilities: list[str]


class WsAuthResponse(TypedDict):
    """Server → client WebSocket auth reply (ok or error)."""

    type: str  # always "auth"
    status: str  # "ok" | "error"
    protocol_version: str
    app_version: NotRequired[str]
    capabilities: NotRequired[list[str]]
    error: NotRequired[str]
    client_protocol_version: NotRequired[str]


def _checked_label(label: str) -> str:
    """Return *label*, failing at the sender instead of in the peer's handshake."""
    if not is_valid_device_name(label):
        raise ValueError("label must be a valid device name")
    return label


def build_ws_auth_request(
    *, token: str, label: str, app_version: str, capabilities: Iterable[Capability | str]
) -> WsAuthRequest:
    """Build the client's WebSocket auth frame with protocol + capabilities."""
    return {
        "type": "auth",
        "token": token,
        "label": _checked_label(label),
        "app_version": app_version,
        "protocol_version": PROTOCOL_VERSION_WS,
        "capabilities": encode_capabilities(capabilities),
    }


def build_ws_auth_ok(
    *, app_version: str, capabilities: Iterable[Capability | str]
) -> WsAuthResponse:
    """Build the server's successful WebSocket auth reply."""
    return {
        "type": "auth",
        "status": "ok",
        "protocol_version": PROTOCOL_VERSION_WS,
        "app_version": app_version,
        "capabilities": encode_capabilities(capabilities),
    }


def build_ws_auth_error(*, error: str, client_protocol_version: str) -> WsAuthResponse:
    """Build the server's WebSocket auth rejection (e.g. protocol mismatch)."""
    return {
        "type": "auth",
        "status": "error",
        "protocol_version": PROTOCOL_VERSION_WS,
        "error": error,
        "client_protocol_version": client_protocol_version,
    }


class WsPresenceFrame(TypedDict):
    """Server → client presence frame, broadcast to a bucket's connected clients.

    Carries the display-ready presence counters for the bucket: ``connected``
    is the number of accounts currently connected (self included), ``total``
    is the number of clients that have access to the bucket. Both are always
    present and ``connected <= total``.
    """

    type: str  # always "presence"
    connected: int  # accounts currently connected (self included)
    total: int  # accounts with access to the bucket (self included)


def build_ws_presence(*, connected: int, total: int) -> WsPresenceFrame:
    """Build the server's presence frame for a bucket."""
    return {
        "type": "presence",
        "connected": connected,
        "total": total,
    }


class P2PGroupPresenceFrame(TypedDict):
    """Master → slave structured roster frame on the P2P WebSocket.

    The body is the serialized ``hsync_common.models.presence.GroupPresence``;
    the shared model validates the shape. It is not the central server's scalar
    bucket-account frame above.
    """

    type: str  # always "presence"
    presence: dict


def build_p2p_group_presence(presence: dict) -> P2PGroupPresenceFrame:
    """Build the P2P master's authoritative roster frame."""
    return {"type": "presence", "presence": presence}


class P2PPresenceBootstrapFrame(TypedDict):
    """HTTPS bootstrap response for a peer joining before its WebSocket exists.

    ``protocol_version`` is mandatory on the P2P channel; ``session_token`` is
    the short-lived handle later bootstrap polls present, and ``presence`` is the
    same authoritative roster the WebSocket broadcasts. Consumers: hsync-client
    bootstrap client, hsync-android mirror, shared fixtures/tests.
    """

    protocol_version: str
    session_token: str
    presence: dict


def build_p2p_presence_bootstrap(
    *, session_token: str, presence: dict
) -> P2PPresenceBootstrapFrame:
    """Build the P2P HTTPS presence bootstrap response."""
    return {
        "protocol_version": PROTOCOL_VERSION_P2P,
        "session_token": session_token,
        "presence": presence,
    }


class P2PAuthRequiredFrame(TypedDict):
    """LAN master → slave first frame (``auth_required`` greeting).

    Carries the LAN protocol version and the master's capabilities so the auth
    path and the unauthenticated ``hello`` path exchange the same information
    (ADR-0024).
    """

    type: str  # always "auth_required"
    protocol_version: str
    capabilities: list[str]


class P2PAuthFrame(TypedDict):
    """LAN slave → master session frame, sent on an authenticated socket.

    The WebSocket upgrade itself carries the session credential
    (:mod:`hsync_common.protocol.peer_auth`), so the frame holds none.

    ``label`` is the slave's device name; the master publishes it in the roster.
    ``serve_slots`` is present exactly when this node serves peer downloads, and
    states its concurrent-read capacity (``P2P_SERVE_SLOTS_MIN``/``_MAX``). The
    master records it on the authenticated session and only returns CIDs with a
    live advertisement as source candidates (ADR-0028).
    """

    type: str  # always "auth"
    cid: str
    label: str
    protocol_version: str
    capabilities: list[str]
    serve_slots: NotRequired[int]


class P2PAuthResultFrame(TypedDict):
    """LAN master → slave auth reply (``ok`` or ``failed``)."""

    type: str  # always "auth"
    status: str  # "ok" | "failed"
    protocol_version: str
    capabilities: NotRequired[list[str]]
    reason: NotRequired[str]


class P2PHelloFrame(TypedDict):
    """LAN hello frame (both directions on the unauthenticated path).

    The master greets with ``{"type": "hello", protocol_version, capabilities}``
    and the slave replies with the same shape plus its ``cid`` and ``label``
    (device name). Both are self-declared hints when no ``P2P_KEY`` is configured.
    ``serve_slots`` follows
    the same rule as :class:`P2PAuthFrame`: present exactly when the sender
    serves peer downloads.
    """

    type: str  # always "hello"
    protocol_version: str
    capabilities: list[str]
    cid: NotRequired[str]
    label: NotRequired[str]
    serve_slots: NotRequired[int]


def build_p2p_auth_required(*, capabilities: Iterable[Capability | str]) -> P2PAuthRequiredFrame:
    """Build the LAN master's ``auth_required`` greeting frame."""
    return {
        "type": "auth_required",
        "protocol_version": PROTOCOL_VERSION_P2P,
        "capabilities": encode_capabilities(capabilities),
    }


def _serve_slots_field(serve_slots: int | None) -> dict[str, int]:
    """Return the optional ``serve_slots`` field for a LAN frame.

    Raises:
        ValueError: when a slot count is given but is outside the wire bounds,
            so a malformed advertisement fails at the sender instead of being
            silently ignored by the master.
    """
    if serve_slots is None:
        return {}
    if not is_valid_serve_slots(serve_slots):
        raise ValueError(
            f"serve_slots must be between {P2P_SERVE_SLOTS_MIN} and {P2P_SERVE_SLOTS_MAX}"
        )
    return {"serve_slots": serve_slots}


def build_p2p_auth(
    *,
    cid: str,
    label: str,
    capabilities: Iterable[Capability | str],
    serve_slots: int | None = None,
) -> P2PAuthFrame:
    """Build the LAN slave's authentication frame."""
    frame: P2PAuthFrame = {
        "type": "auth",
        "cid": cid,
        "label": _checked_label(label),
        "protocol_version": PROTOCOL_VERSION_P2P,
        "capabilities": encode_capabilities(capabilities),
    }
    frame.update(_serve_slots_field(serve_slots))  # type: ignore[typeddict-item]
    return frame


def build_p2p_auth_ok(*, capabilities: Iterable[Capability | str]) -> P2PAuthResultFrame:
    """Build the LAN master's successful auth reply."""
    return {
        "type": "auth",
        "status": "ok",
        "protocol_version": PROTOCOL_VERSION_P2P,
        "capabilities": encode_capabilities(capabilities),
    }


def build_p2p_auth_failed(*, reason: str) -> P2PAuthResultFrame:
    """Build the LAN master's auth rejection frame."""
    return {
        "type": "auth",
        "status": "failed",
        "protocol_version": PROTOCOL_VERSION_P2P,
        "reason": reason,
    }


def build_p2p_hello(
    *,
    capabilities: Iterable[Capability | str],
    cid: str | None = None,
    label: str | None = None,
    serve_slots: int | None = None,
) -> P2PHelloFrame:
    """Build a LAN hello frame (master greeting, or slave reply with ``cid`` and ``label``).

    Raises:
        ValueError: when only one of ``cid`` and ``label`` is given.
    """
    if (cid is None) != (label is None):
        raise ValueError("cid and label identify the slave together")
    frame: P2PHelloFrame = {
        "type": "hello",
        "protocol_version": PROTOCOL_VERSION_P2P,
        "capabilities": encode_capabilities(capabilities),
    }
    if cid is not None and label is not None:
        frame["cid"] = cid
        frame["label"] = _checked_label(label)
    frame.update(_serve_slots_field(serve_slots))  # type: ignore[typeddict-item]
    return frame
