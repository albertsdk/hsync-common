# ADR 0002 — Deterministic p2p master election

- **Status:** Accepted
- **Date:** 2026-06-21

## Context

In p2p mode ([ADR-0001](0001-server-vs-p2p-modes.md)) there is no fixed
server, yet the bucket needs exactly **one node to host the transport hub** (the
HTTPS/WSS server peers connect to and that relays events). Two clients
implement p2p: the Python client and the Android client. If they elected
masters by different rules they would split-brain — each believing a different
peer is master — corrupting the bucket. Peer discovery is also unauthenticated,
so election input is a hint, never proof.

## Decision

We make master election a **deterministic, total-order function** defined once
in `hsync_common.protocol.p2p` (`elect_master`, `election_sort_key`) and mirrored
byte-for-byte by Android (`com.hsync.android.p2p.Election`). The winner is the
eligible candidate with the smallest sort key, prioritised:

1. `server_ready` (an already-serving incumbent — avoids needless takeover),
2. highest `epoch` (the leadership term,
   [ADR-0055](0055-leadership-terms-and-clock-uncertainty.md)),
3. `prefer_master` (operator-preferred),
4. `inbound` (a node with a confirmed externally dialable endpoint, so it
   serves every peer without the relay, over a relay-only one),
5. bidirectional `sync_direction` over upload/download-only,
6. lowest `cid` lexicographically (final deterministic tiebreaker).

The wall clock is not part of the ordering (ADR-0054): a tie-break that ranks
by start time hands mastership to whichever host clock runs fastest.

`never_master` nodes are excluded; if no candidate is eligible, **no master is
elected** (`NO_MASTER`) rather than a wrong one. Parity is enforced by golden
fixtures (`protocol/fixtures/p2p-election-scenarios.json`) replayed in both
`tests/test_protocol_p2p.py` and Android `P2PElectionParityTest`.

## Consequences

- Identical inputs yield an identical master on every peer and language → no
  split-brain by construction; divergence fails a parity test, not the field.
- The algorithm is pure and clock-free: it depends only on the advertised
  fields (mDNS TXT or `rdv/1`) and the CID, so it is testable offline and immune
  to per-node clock skew by construction (ADR-0054).
- Edge cases are first-class and observable via parsable log markers
  (`[MASTER CONFLICT]`, `[MASTER TAKEOVER]`, `[NO MASTER]`) and structured events.
- The election decides only *who serves* the transport hub; it confers no
  authority over conflicts, which are resolved causally on every node
  ([ADR-0022](0022-causal-vector-clock-conflict-model.md)). *Who to trust* is a
  separate concern (TOFU pinning / pairing) documented in
  [p2p-protocol.md](../../p2p-protocol.md).
- Any change to ranking or TXT keys must regenerate the golden fixtures and the
  Android copy, keeping the human doc and the machine sources aligned.
