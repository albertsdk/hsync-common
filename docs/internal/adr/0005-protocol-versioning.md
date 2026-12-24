# ADR 0005 — Protocol versioning & capability negotiation

- **Status:** Accepted
- **Date:** 2026-06-21

## Context

HSYNC has multiple wire channels (REST, WebSocket, p2p/TXT) shared by a server
and three clients (Python, desktop, Android). The *app* version and the
*protocol* version are distinct concerns: a cosmetic app bump must not imply a
protocol change, and compatibility must be checked against an explicit protocol
version rather than fuzzy "is this version new enough?" logic — which, across
independent repos, invites silent drift and ambiguous failures.

## Decision

We will separate the **protocol version from the semantic app version** and make
capabilities explicit, with a single source of truth in
`hsync_common.protocol.handshake`:

- Per-channel constants `PROTOCOL_VERSION_REST = "api/1"`,
  `PROTOCOL_VERSION_WS = "ws/1"`, `PROTOCOL_VERSION_P2P = "p2p/2"`, bumped only on
  a breaking change to *that* channel's wire shape. The rendezvous channel's
  `PROTOCOL_VERSION_RDV` lives in `hsync_common.protocol.rendezvous`
  ([ADR-0033](0033-rdv-frame-models-in-hsync-common.md)).
- A mismatched `protocol_version` is a **hard failure** (REST → 426, WS →
  handshake closed, p2p → peer ignored), never a negotiation.
- A `Capability` registry (`compression`, `tombstones`, `never_master`,
  `https`, `delta`, `vector_clocks`, `index`, `publishes_index`,
  `peer_download`, `readonly_permissions`) carried on the handshake channels as
  **feature flags within the same protocol version** — unknown tokens are
  dropped, never treated as a version conflict.
- All sides build handshakes via the shared `build_*` helpers and read the
  advertised flags with `decode_capabilities`; Android mirrors them in
  `Protocol.kt` and validates against golden fixtures.

## Consequences

- Channels evolve independently; a breaking change forces an explicit version
  bump and an immediate, legible failure instead of subtle misbehaviour.
- Optional features are advertised and detected uniformly, which the desktop
  reuses to gate its UI ([ADR-0004](0004-desktop-subprocess-contract.md)).
- The capabilities document for the CLI/desktop builds on these same constants,
  so protocol versions and feature flags have one origin.
- `vector_clocks` advertises causal version metadata support
  ([ADR-0022](0022-causal-vector-clock-conflict-model.md)): when absent, a peer
  simply sends no version metadata and the receiver treats it as an empty clock
  — never an error.
