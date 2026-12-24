# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Substream framing of a p2p tunnel (relayed or direct data plane).

One tunnel — a paired ``rdv/1`` relay stream, or a direct punched-QUIC stream —
carries every TCP connection of a sync cycle (REST + WSS). The two peers
multiplex those connections onto it with a fixed header the transport never
inspects::

    kind (1 byte) | stream id (4 bytes, big-endian) | payload length (4 bytes, big-endian) | payload

* ``DATA`` (1) carries bytes of one connection. The serving side opens its local
  connection lazily on the first ``DATA`` of a stream id.
* ``CLOSE`` (2) ends one connection, in both directions; a closed id is never
  reused within the same tunnel.
* ``PING`` (3) is a keepalive (stream id ``0``, empty payload) that keeps the
  transport out of its idle timeout; receivers ignore it.

A payload is at most :data:`SUBSTREAM_MAX_PAYLOAD` bytes. A header announcing a
longer payload is a protocol error that ends the whole tunnel (the receiver
cannot resynchronise a byte stream); an unknown ``kind`` is dropped without its
payload ever reaching a connection.

The framing is peer-to-peer: the rendezvous node forwards it opaquely and never
parses it. It is defined here so every peer implementation (the Python client,
the Android app) frames identically; the ``p2p-relay-substream`` fixture pins it.

Consumers: ``hsync-client`` (``p2p.transport.tunnel``), ``hsync-android``
(Kotlin mirror, fixture parity test), tests.
"""

from __future__ import annotations

import struct

__all__ = [
    "SUBSTREAM_CLOSE",
    "SUBSTREAM_DATA",
    "SUBSTREAM_HEADER",
    "SUBSTREAM_KINDS",
    "SUBSTREAM_MAX_PAYLOAD",
    "SUBSTREAM_PING",
    "decode_substream_header",
    "encode_substream",
]

SUBSTREAM_HEADER = struct.Struct("!BII")
SUBSTREAM_DATA = 1
SUBSTREAM_CLOSE = 2
SUBSTREAM_PING = 3
SUBSTREAM_KINDS = frozenset({SUBSTREAM_DATA, SUBSTREAM_CLOSE, SUBSTREAM_PING})
# Largest payload one frame carries: also the forwarding chunk, so the memory a
# tunnel holds per frame is bounded on both peers.
SUBSTREAM_MAX_PAYLOAD = 64 * 1024


def encode_substream(kind: int, stream_id: int, payload: bytes = b"") -> bytes:
    """Encode one multiplexed frame.

    Raises :class:`ValueError` for a payload over :data:`SUBSTREAM_MAX_PAYLOAD`,
    a ``kind`` outside one byte or a ``stream_id`` outside 32 bits: the sender
    never produces a frame its peer must reject.
    """
    if len(payload) > SUBSTREAM_MAX_PAYLOAD:
        raise ValueError(f"substream payload over {SUBSTREAM_MAX_PAYLOAD} bytes")
    try:
        header = SUBSTREAM_HEADER.pack(kind, stream_id, len(payload))
    except struct.error as exc:
        raise ValueError(str(exc)) from exc
    return header + payload


def decode_substream_header(header: bytes) -> tuple[int, int, int] | None:
    """Decode a frame header into ``(kind, stream_id, length)``.

    Returns ``None`` when *header* is not exactly :attr:`SUBSTREAM_HEADER.size`
    bytes or announces a payload over :data:`SUBSTREAM_MAX_PAYLOAD`, i.e. when
    the tunnel must be torn down. An unknown ``kind`` decodes: the caller reads
    and discards its payload.
    """
    if len(header) != SUBSTREAM_HEADER.size:
        return None
    kind, stream_id, length = SUBSTREAM_HEADER.unpack(header)
    if length > SUBSTREAM_MAX_PAYLOAD:
        return None
    return kind, stream_id, length
