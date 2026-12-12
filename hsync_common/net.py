# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Peer-address helpers shared by every ``hsync*`` process.

The wire only ever names a peer by address, and the same host must present one
identity whichever path observed it: a dual-stack listener reports IPv4 peers as
IPv4-mapped IPv6 addresses (``::ffff:a.b.c.d``), while a direct socket reports
the plain form. Peer records, rate-limit identities, connection budgets and the
duplicate-identity checks all key on that string, so two spellings of one host
would double its budget and split its state.

Consumers: ``hsync-client`` (P2P master peer records), ``hsync-server``
(per-IP rate limiting and WebSocket slot accounting),
``hsync-rendezvous`` (per-source budgets).
"""

from __future__ import annotations

from ipaddress import ip_address

__all__ = ["is_loopback_host", "normalize_peer_ip"]


def is_loopback_host(host: str) -> bool:
    """True when *host* names a loopback endpoint.

    Accepts ``localhost`` (case-insensitive), IPv4 loopback (``127.0.0.0/8``)
    and IPv6 loopback (``::1``, optionally bracketed or scoped). A hostname is
    treated as non-loopback because it can resolve to a routable address.

    Consumers: ``hsync-server`` (cleartext-bind guard) and
    ``hsync-rendezvous`` (plaintext metrics bind guard).
    """
    candidate = host.strip().strip("[]").split("%", 1)[0].strip()
    if not candidate:
        return False
    if candidate.lower() == "localhost":
        return True
    try:
        return ip_address(candidate).is_loopback
    except ValueError:
        return False


def normalize_peer_ip(value: str) -> str:
    """Map an IPv4-mapped IPv6 source (``::ffff:a.b.c.d``) to plain IPv4.

    Non-mapped values (hostnames, IPv4, real IPv6) pass through unchanged, and an
    optional ``%scope`` suffix is ignored when parsing. Empty input is returned
    as-is so callers can keep using truthiness.
    """
    if not value:
        return value
    try:
        parsed = ip_address(value.split("%", 1)[0])
    except ValueError:
        return value
    mapped = getattr(parsed, "ipv4_mapped", None)
    return str(mapped) if mapped is not None else value
