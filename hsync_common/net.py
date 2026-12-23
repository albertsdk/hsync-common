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

import functools
from ipaddress import IPv6Address, IPv6Network, ip_address

__all__ = ["IPV6_BUDGET_PREFIX", "is_loopback_host", "normalize_peer_ip", "source_budget_key"]

# An IPv6 end site is normally delegated at least a /64 and a host can pick any
# address inside it (privacy addresses, RFC 8981), so per-address budgets would
# never bind: the /64 is the smallest unit an attacker cannot multiply for free.
IPV6_BUDGET_PREFIX = 64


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


@functools.lru_cache(maxsize=4096)
def source_budget_key(value: str) -> str:
    """The key a per-source budget is charged to: the IPv4 address or the IPv6 /64.

    An IPv4-mapped IPv6 source (``::ffff:a.b.c.d``) is the IPv4 address it
    carries, and a ``%scope`` suffix is ignored. A value that is not an IP literal
    (``"unknown"``, a test hostname) passes through unchanged. Only budgets use
    this key: anything bound to the exact peer (record ownership, allowlists)
    keeps the observed address.

    Consumers: ``hsync-server`` (per-client rate limits and WebSocket slots),
    ``hsync-rendezvous`` (connection, request, relay and STUN budgets).
    """
    try:
        address = ip_address(value.split("%", 1)[0])
    except ValueError:
        return value
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(IPv6Network((address, IPV6_BUDGET_PREFIX), strict=False))
    return str(address)
