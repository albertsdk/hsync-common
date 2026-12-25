# ADR 0022 — Causal vector-clock conflict model

- **Status:** Accepted
- **Date:** 2026-08-13 (last revised 2026-11-14)

## Context

Concurrent edits from multiple writers must reconcile predictably without
trusting wall-clock timestamps (clock skew causes silent overwrites and false
conflicts) and without granting any single node authority over the others (a
role-based winner biases the cluster toward one node's edits regardless of
causality). A decentralized causal model based on vector clocks deduces the
history autonomously on every node: false conflicts vanish (dominance is
detected across relays), and no node is authoritative.

## Decision

### 1. Vector clock per file

Each recorded version (`FileVersion`) carries a `vclock: dict[str, int]` mapping
node cid → logical counter. Pure operations (`compare_vclocks`, `tick_vclock`,
`merge_vclocks`) live in `hsync_common.models.version` and are mirrored in
Kotlin (`util/Version.kt`).

A local edit that no other replica has confirmed also carries `synced_hash`, the
content hash both sides last agreed on.

### 2. Causal resolution matrix

`resolve_three_way(local_hash, local_vclock, remote_hash, remote_vclock,
base_hash)` decides by content identity first, then the common ancestor (the
side still equal to `base_hash` yields), then causal dominance, then a
deterministic tie-break — never by the raw wall clock.

`base_hash` is content both sides are known to hold. An unconfirmed local edit
qualifies only when the remote clock covers its clock; otherwise the ancestor is
its `synced_hash`. Without this rule an edit whose upload failed would look
unchanged since the last sync and be replaced by the version it was made from.

### 3. Tie-break on true divergence

When clocks are concurrent (true divergence), the version with the higher
**corrected modification time** (``corrected_mtime``, the local mtime shifted
by the clock offset measured against the group's clock basis — the server, an
explicit SNTP source, or the serving node's verified local clock) wins.
When either side lacks the field, or the two values differ by no more than
`CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, the deterministic SHA-256 fallback
picks the winner. The losing content is preserved as a
``_conflicted_copy_`` — the only case for conflict copies (extrema ratio).
Both sides compute the same winner from the same inputs.

### 4. No authoritative node

The server and the elected p2p master are **transport hubs only** (who serves,
ADR 0002); they do not decide conflicts by role. Every node applies the same
algorithm. Upload arbitration at the hub compares the incoming version against
its current stored version (causally, with a self-record pre-step for
out-of-band edits) and serializes concurrent uploads per path via the existing
`FileLockManager`.

### 5. Merge-on-record (convergence invariant)

The clock recorded after any sync is `merge_vclocks(local, remote)`. On a
conflict the winner's clock includes both histories, so third nodes recognise
either side as an ancestor and no false conflict propagates downstream.

### 6. Self-record-before-compare (anti-aliasing)

A node persists its own edit (tick + hash + version_id) when it observes it
(watcher for latency; reconcile/arbitration as catch-all). The advertised
version is always the store — two sequential local edits produce monotonically
increasing clocks, preventing aliasing (two distinct versions sharing one
clock ⇒ silent overwrite). The pure/persistent split keeps dry-run preview
read-only.

The edit is recorded as unconfirmed. It is confirmed when a transfer records it
as synced, or when a hub refuses it but names the conflicted copy that keeps its
bytes (`conflicted_copy` in the `409 conflict_lost` reply).

The invariant is **node-scoped, not path-scoped**. Ticking the stored clock is
monotone only while the path keeps causal state; a path whose version row *and*
deletion marker are both gone — a file that vanished outside the watcher (an
unmounted volume) and came back, or a marker dropped by its TTL — would restart
at 1 and re-publish a counter the node already used, so a peer's surviving
marker could prove the fresh version a stale ancestor and delete the
re-creation on both peers. When no history is retained the mint therefore
reserves a value from an installation-wide monotonic counter
(`StateDb.next_counter`, raised by every persisted version and marker clock),
strictly above everything the node has ever published.

### 7. Capability

A `Capability.vector_clocks` is advertised on the handshakes (WS auth, p2p WSS),
within the protocol versions `api/1`, `ws/1`, `p2p/2`. Version metadata is
attached to file payloads (`FileDict.version`) whenever a version is recorded.
Absent metadata ⇒ empty clock, handled natively by the same matrix.

## Consequences

- Conflict copies appear only on true causal divergence.
- For content conflicts the raw wall clock is informational only (`ts`): causal
  decisions use hashes and vector clocks, and the chronological tie-break uses
  only offset-corrected `corrected_mtime` values (ADR-0023). A metadata-only
  touch follows ADR-0054.
- Deletions follow the same causal model: tombstones carry vector clocks
  inherited from the deleted version and ticked by the deleter (ADR 0003).
- All consumers (server, client, Android) mirror the algorithm; cross-language
  parity is enforced by `causal-resolution-scenarios.json` golden fixtures.
