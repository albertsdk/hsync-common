# ADR-0065: P2P group presence, comparison epochs, and live activity

## Status

Accepted.

## Context

A p2p group can contain more than two devices. The serving master must present one
authoritative roster; a slave must not infer membership from a scalar mDNS count,
a WebSocket-only count, or a local discovery snapshot. A newcomer syncs over HTTPS
before its steady-state WebSocket exists, so presence must be available in that
phase. The serving classification can also wait for a newcomer's inventory while
the previous verified snapshot is still on screen; presenting that snapshot as
current, or treating a failed/incomplete pass as a successful verification, is
incorrect.

## Decision

1. The serving master owns a `GroupPresence` snapshot
   (`hsync_common.models.presence`). Every device has independent connection,
   activity and inventory axes, plus a bounded offline grace. Counts are derived
   from the roster; no scalar `connected/total` is authoritative for p2p.
2. Presence is available before the WebSocket through an authenticated HTTPS
   bootstrap (`GET /api/v1/presence`) with a short-lived, CID/address-bound session
   token. The master pushes the same snapshot on the WSS control channel and on
   admission. A slave applies only the selected authority's snapshot; it never
   merges local discovery into authoritative membership.
3. `comparison_start`/`comparison_end` replace the producer-less preview and
   status-pass pairs. Every burst carries an engine-local `comparison_id`, a
   `producer` (`preview` or `serving`), and the serving stint/generation. Scoped
   rows carry the comparison id; applied-cycle rows carry their `plan_id`.
4. The serving pass reports `complete`, `awaiting_inventory`,
   `no_comparable_devices`, `failed` or `cancelled`. Only `complete` marks the
   file tree verified and updates the last-check/sync stamp. An incomplete pass
   keeps the waiting state, marks the previous verified snapshot stale and names
   the missing remote publisher CIDs. A non-publishing device is
   `not_applicable`, never a permanent missing publisher.
5. Live transfer activity is local to the observing engine. The file panel shows
   active progress independent of the current folder; classification verdicts
   never overwrite a newer terminal transfer or an in-flight row. Aggregate speed
   is a local UI fact, not part of the roster.
6. The central server keeps its bucket-account `presence` frame and `peers`
   count; it does not expose device identities. P2P uses the new snapshot.

## Consequences

- An HTTPS-only newcomer is visible from its first accepted presence bootstrap
  and is expected (`pending`) when it declares inventory publishing; arbitrary
  authenticated data-plane requests never invent roster members.
- An idle connected device stays counted; a socket-less peer keeps a bounded
  HTTPS lease, and a lost device is explicitly `offline` before retirement.
- A waiting serving pass cannot masquerade as a completed verification.
- Python and Android P2P peers share the `p2p/2` frame contract; mixed versions
  are rejected.
- The presence payload is bounded and progress-free; per-file detail and rates
  remain local.
