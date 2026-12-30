# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""STUN (RFC 5389) binding wire codec — the SSOT for both sides of the exchange.

The rendezvous node answers a binding request on its QUIC/UDP port, and every
peer uses the answer to learn the server-reflexive address of the exact socket
its direct data plane will hole-punch from. That makes this a wire contract
between two repositories, so the encoding lives here and both sides import it:
the node's responder (``hsync-rendezvous/python/src/hsync_rendezvous/stun.py``)
and the client's prober and master server
(``hsync-client/hsync_client/net/stun.py``, ``hsync-client/hsync_client/p2p/transport/direct.py``).

Only the wire rules live here (header shape, XOR-MAPPED-ADDRESS, transaction-id
correlation) and the request-size bound both responders apply; policy stays in
each consumer — the node's per-source budget, the client's timeout/retry budget.
No function keeps state beyond the returned bytes.

Consumers: ``hsync-rendezvous`` (STUN responder), ``hsync-client`` (direct data
plane), tests on both sides.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address

from hsync_common.net import parse_ip_literal

__all__ = [
    "BINDING_REQUEST",
    "BINDING_SUCCESS",
    "MAGIC_COOKIE",
    "STUN_HEADER_BYTES",
    "STUN_MAX_REQUEST_BYTES",
    "TRANSACTION_ID_BYTES",
    "MappedAddress",
    "binding_response",
    "build_binding_request",
    "is_binding_request",
    "new_transaction_id",
    "parse_binding_response",
]

STUN_HEADER_BYTES = 20
# Bound of a binding request a node or a serving peer answers: it carries at most a
# few small attributes, none of which the responder reads; anything larger is junk.
STUN_MAX_REQUEST_BYTES = 64
TRANSACTION_ID_BYTES = 12
MAGIC_COOKIE = 0x2112A442
BINDING_REQUEST = 0x0001
BINDING_SUCCESS = 0x0101
_XOR_MAPPED_ADDRESS = 0x0020
_ATTR_HEADER_BYTES = 4
_ATTR_ALIGN = 4
_FAMILY_IPV4 = 0x01
_FAMILY_IPV6 = 0x02


@dataclass(frozen=True, slots=True)
class MappedAddress:
    """A public ``host:port``: an XOR-MAPPED-ADDRESS, or the rendezvous-observed endpoint.

    The client's one public-address type (STUN answer and ``ack.observed_endpoint``).
    """

    host: str
    port: int


def new_transaction_id() -> bytes:
    """A fresh 12-byte STUN transaction id."""
    return os.urandom(TRANSACTION_ID_BYTES)


def build_binding_request(transaction_id: bytes) -> bytes:
    """A bare 20-byte binding request carrying *transaction_id*."""
    if len(transaction_id) != TRANSACTION_ID_BYTES:
        raise ValueError("a STUN transaction id is 12 bytes")
    return struct.pack("!HH", BINDING_REQUEST, 0) + _cookie_bytes() + transaction_id


def is_binding_request(data: bytes, *, max_request_bytes: int) -> bool:
    """Whether *data* is exactly one RFC 5389 binding request.

    Deliberately strict — type, magic cookie, an attribute length that is a
    multiple of four and within the caller's bound, and no trailing bytes — so a
    malformed datagram is either a QUIC packet (handed to its stack) or dropped,
    never answered from an unverified header.
    """
    if len(data) < STUN_HEADER_BYTES:
        return False
    if data[0:2] != BINDING_REQUEST.to_bytes(2, "big") or data[4:8] != _cookie_bytes():
        return False
    declared = int.from_bytes(data[2:4], "big")
    if declared % _ATTR_ALIGN or declared > max_request_bytes:
        return False
    return len(data) == STUN_HEADER_BYTES + declared


def binding_response(data: bytes, host: str, port: int, *, max_request_bytes: int) -> bytes | None:
    """The ``XOR-MAPPED-ADDRESS`` success response for a binding request.

    ``host``/``port`` are the datagram's source endpoint (the peer's
    server-reflexive view of its own socket). Returns ``None`` when *data* is not
    a binding request or the source is not a usable unicast endpoint.
    """
    if not is_binding_request(data, max_request_bytes=max_request_bytes):
        return None
    address = parse_ip_literal(host)
    if address is None:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if not 0 < port <= 65535:
        return None
    transaction_id = data[8:STUN_HEADER_BYTES]
    family, x_address = _xor_address(address, transaction_id)
    x_port = port ^ (MAGIC_COOKIE >> 16)
    value = struct.pack("!BBH", 0, family, x_port) + x_address
    attribute = struct.pack("!HH", _XOR_MAPPED_ADDRESS, len(value)) + value
    header = struct.pack("!HH", BINDING_SUCCESS, len(attribute)) + _cookie_bytes()
    return header + transaction_id + attribute


def parse_binding_response(data: bytes, transaction_id: bytes) -> MappedAddress | None:
    """The ``XOR-MAPPED-ADDRESS`` of a binding success echoing *transaction_id*.

    Strict for the same reason as :func:`is_binding_request`: matching a response
    against the wrong id would accept a datagram an off-path attacker could have
    sent. Every attribute bound is checked before a value is decoded.
    """
    if len(data) < STUN_HEADER_BYTES:
        return None
    if int.from_bytes(data[0:2], "big") != BINDING_SUCCESS:
        return None
    if data[4:8] != _cookie_bytes():
        return None
    if data[8:STUN_HEADER_BYTES] != transaction_id:
        return None
    declared = int.from_bytes(data[2:4], "big")
    end = STUN_HEADER_BYTES + declared
    if len(data) != end:
        return None
    offset = STUN_HEADER_BYTES
    while offset + _ATTR_HEADER_BYTES <= end:
        attr_type = int.from_bytes(data[offset : offset + 2], "big")
        length = int.from_bytes(data[offset + 2 : offset + 4], "big")
        value_start = offset + _ATTR_HEADER_BYTES
        value_end = value_start + length
        if value_end > end:
            return None
        if attr_type == _XOR_MAPPED_ADDRESS:
            return _decode_xor_address(data[value_start:value_end], transaction_id)
        offset = value_start + length + (-length % _ATTR_ALIGN)
    return None


def _cookie_bytes() -> bytes:
    return MAGIC_COOKIE.to_bytes(4, "big")


def _xor_address(address: IPv4Address | IPv6Address, transaction_id: bytes) -> tuple[int, bytes]:
    """The family byte and the XOR-obfuscated address (RFC 5389 §15.2)."""
    if isinstance(address, IPv4Address):
        return _FAMILY_IPV4, (int(address) ^ MAGIC_COOKIE).to_bytes(4, "big")
    key = _cookie_bytes() + transaction_id
    return (
        _FAMILY_IPV6,
        bytes(byte ^ mask for byte, mask in zip(address.packed, key, strict=True)),
    )


def _decode_xor_address(value: bytes, transaction_id: bytes) -> MappedAddress | None:
    """Decode one ``XOR-MAPPED-ADDRESS`` value (RFC 5389 §15.2)."""
    if len(value) < 4:
        return None
    family = value[1]
    port = int.from_bytes(value[2:4], "big") ^ (MAGIC_COOKIE >> 16)
    if not 0 < port <= 65535:
        return None
    if family == _FAMILY_IPV4 and len(value) >= 8:
        host = str(IPv4Address(int.from_bytes(value[4:8], "big") ^ MAGIC_COOKIE))
    elif family == _FAMILY_IPV6 and len(value) >= 20:
        key = _cookie_bytes() + transaction_id
        host = str(IPv6Address(bytes(b ^ m for b, m in zip(value[4:20], key, strict=True))))
    else:
        return None
    return MappedAddress(host=host, port=port)
