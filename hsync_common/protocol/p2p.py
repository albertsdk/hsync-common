# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Canonical LAN master-election algorithm (single source of truth).

The election ordering used to pick the LAN coordinator lives here once and is
consumed by every component (the Python client's ``PeerManager`` and, via the
shared golden fixtures, the Android ``P2PManager``). Keeping the algorithm in
:mod:`hsync_common` is what stops the two implementations from drifting: both
are validated against the same scenario fixtures (``p2p-election-scenarios``).

Ordering (highest priority first):

1. ``server_ready`` — an already-serving incumbent wins, so a newcomer never
   triggers a takeover/split-brain for the same bucket.
2. highest ``epoch`` — the leadership *term*: a mandate acquired more
   recently outranks an older one, so after a partition heals the side that
   took over last keeps the role and the older one yields (ADR-0055). An
   epoch is a Lamport counter, not a clock: no host time is involved.
3. ``prefer_master`` — an operator-preferred master wins over ordinary peers.
4. ``inbound`` — a node with a confirmed externally dialable endpoint is
   preferred over a relay-only one: it serves every peer directly, while the
   other forces them all onto the relay.
5. bidirectional ``sync_direction`` — a fully bidirectional peer is preferred
   over an upload-only/download-only one (it can serve every other peer).
6. lowest ``cid`` lexicographically — a deterministic final tiebreaker.

No component reads a clock: two hosts have no shared timebase they can trust
without an external reference, and a tie-break that ranks by wall time hands
mastership to whichever clock is fastest. Continuity comes from
``server_ready`` (the incumbent keeps the role) and operator intent from
``prefer_master``; a cold start is decided by ``cid``, which every host reads
identically. The ordering is a total order built only from per-candidate
values, so no pairwise comparison can make it intransitive.

Nodes flagged ``never_master`` are excluded from candidacy entirely; if every
candidate is excluded no master is elected (``elect_master`` returns ``None``).

The canonical TXT keys carried on the wire are defined once in
:mod:`hsync_common.protocol.schemas` (``P2P_TXT_KEYS``); this module owns only
the election semantics that read them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from hsync_common.protocol.rest import REST_BUCKET_EVENTS_PATH_TEMPLATE

__all__ = [
    "EPOCH_MAX",
    "P2P_FILES_SOURCES_SUFFIX",
    "P2P_WS_EVENTS_PATH",
    "SYNC_DIRECTION_BIDIRECTIONAL",
    "ElectionCandidate",
    "elect_master",
    "election_sort_key",
    "p2p_ws_events_path",
    "rank_election_candidates",
]

# Upper bound of the leadership term on every wire that carries it (TXT,
# ``rdv/1``): a Lamport counter stays far below it, and it is the largest integer
# a JSON number represents exactly. A node clamps its next term here instead of
# advertising a value every validator would reject.
# Consumers: ``hsync_common.protocol.rendezvous``, ``hsync-client`` (term bump).
EPOCH_MAX = 2**53

# Canonical default/preferred sync direction; a bidirectional peer can serve
# every other peer and is therefore favoured during election.
SYNC_DIRECTION_BIDIRECTIONAL = "bidirectional"

# Peer-download endpoint served by the master that is NOT part of the hsync
# server REST surface (source resolution is p2p-only).
P2P_FILES_SOURCES_SUFFIX = "/files/sources"

# Canonical realtime control-plane path served by the master on its single
# HTTPS/WSS listener. The master registers the ``{bucket}``/``{cid}`` route
# template and the slave builds the concrete path from the same definition, so
# the two sides (and the hsync-android mirror) cannot drift.
P2P_WS_EVENTS_PATH = REST_BUCKET_EVENTS_PATH_TEMPLATE


def p2p_ws_events_path(bucket: str, cid: str) -> str:
    """Return the canonical realtime control-plane path for *bucket* / *cid*.

    Consumers: ``hsync-client`` (slave WSS client) and the ``hsync-android``
    mirror; the master registers :data:`P2P_WS_EVENTS_PATH` unchanged.
    """
    return P2P_WS_EVENTS_PATH.format(bucket=bucket, cid=cid)


# WebSocket close code a master sends to every slave when its process shuts down
# gracefully (RFC 6455 "Going Away"). A slave that receives it drops the master
# from its roster at once and elects the successor, instead of waiting out the
# heartbeat window: the master closes its WSS sessions before its mDNS goodbye,
# so a reconnecting slave would otherwise ignore that goodbye. A role yield is
# not a departure and keeps the normal close (1000).
# Consumers: ``hsync-client`` (master WSS server sends it, slave WSS client
# honours it) and the ``hsync-android`` mirror
# (``Protocol.P2P_WS_CLOSE_GOING_AWAY``, same roles).
P2P_WS_CLOSE_GOING_AWAY = 1001

# ``Retry-After`` delay in seconds on a serving listener's admission refusals
# (503 per-peer in-flight share, 429 request rate). A slot frees as soon as one
# of the peer's own requests completes, so the requester comes back shortly; it
# treats a refusal naming a ``Retry-After`` as a deferral, not a failed attempt.
# Consumers: ``hsync-client`` (P2P listener) and the ``hsync-android`` listener
# mirror (``Protocol.P2P_ADMISSION_RETRY_AFTER_S``).
P2P_ADMISSION_RETRY_AFTER_S = 1


@dataclass(frozen=True)
class ElectionCandidate:
    """A node participating in (or excluded from) LAN master election.

    Field names mirror the canonical TXT keys so the same values flow from the
    mDNS record straight into the election without an intermediate vocabulary.
    """

    cid: str
    prefer_master: bool = False
    sync_direction: str = SYNC_DIRECTION_BIDIRECTIONAL
    server_ready: bool = False
    never_master: bool = False
    inbound: bool = False
    # Leadership term: the highest mandate seen for this bucket, bumped by
    # one every time a node starts serving. Monotonic per bucket, never a
    # wall-clock value (TXT ``epoch``, ``rdv/1`` register/peer ``epoch``).
    epoch: int = 0


def election_sort_key(candidate: ElectionCandidate) -> tuple[bool, int, bool, bool, bool, str]:
    """Return the canonical sort key; the smallest key wins the election.

    Booleans are negated so that ``True`` (e.g. ``server_ready``) sorts before
    ``False`` under ascending ordering; ``epoch`` is negated so a higher term
    sorts first. The key never contains a timestamp: see the module docstring
    for why the clock is out of the election.
    """
    return (
        not candidate.server_ready,
        -candidate.epoch,
        not candidate.prefer_master,
        not candidate.inbound,
        candidate.sync_direction != SYNC_DIRECTION_BIDIRECTIONAL,
        candidate.cid,
    )


def rank_election_candidates(
    candidates: Iterable[ElectionCandidate],
) -> list[ElectionCandidate]:
    """Return the eligible candidates ranked by :func:`election_sort_key`.

    ``never_master`` nodes are filtered out first. Callers that need more than
    the winner (e.g. the client's pre-computed successor, or the ranked
    ``prefer_master`` subset for conflict reporting) must use this function so
    the ranking itself lives only here; :func:`elect_master` is its
    winner-only projection.
    """
    return sorted((c for c in candidates if not c.never_master), key=election_sort_key)


def elect_master(candidates: Iterable[ElectionCandidate]) -> str | None:
    """Elect the master CID from ``candidates``.

    ``never_master`` nodes are filtered out first; the remaining candidates are
    ranked by :func:`election_sort_key`. Returns the winning ``cid`` or ``None``
    when no node is eligible.
    """
    ranked = rank_election_candidates(candidates)
    return ranked[0].cid if ranked else None
