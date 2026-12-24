# ADR 0054 — the election never reads a clock, and chronology needs a measured one

- **Status:** Accepted
- **Date:** 2026-11-22

## Context

The LAN master election ([ADR-0002](0002-p2p-master-election.md)) is a pure
ranking over advertised peer attributes, run identically on every node so the
whole mesh agrees on one master. Two comparisons invite a temporal input:

1. a **start-time tie-break** in the election: among peers equal on readiness,
   operator preference, reachability and direction, the node that started
   earliest would win;
2. the **chronological tie-break** of a true causal divergence
   ([ADR-0023](0023-corrected-mtime-tie-break.md)): the newer
   `corrected_mtime` keeps the original path.

Both compare values produced by each host's own clock. The correction that makes
them comparable is a *measurement* (`hsync_common.clock`): an NTP round-trip to
the sync server, or SNTP probes against an explicit host list in p2p mode. When
no reference answers — an offline LAN, an air-gapped NAS, a network that filters
UDP/123 — there is no offset, and using the local clock as if it were true time
makes two hosts compare unrelated clocks:

- a node whose clock runs fast would always look like "the earlier starter" and
  keep mastership against every honest peer, so the outcome of the election
  would depend on an accident of hardware rather than on policy;
- a `corrected_mtime` comparison between two unsynchronised hosts ranks
  arbitrary numbers, so the file that keeps the original path would be chosen by
  clock skew rather than by chronology.

Advertising a start instant would also make a timestamp part of the wire contract
and of every cross-language fixture, a cost the ranking does not need.

## Decision

**No decision may read a clock unless a reference measured it.**

1. The election ordering is `server_ready` → mandate `epoch` → `prefer_master` →
   `inbound` → bidirectional `sync_direction` → lowest `cid`
   (`hsync_common.protocol.p2p::election_sort_key`; ADR-0055 owns the term).
   Continuity comes from `server_ready` (a serving incumbent keeps the role),
   operator intent from `prefer_master`, and a cold start is decided by `cid`,
   which every host reads identically. No candidate carries a timestamp: the TXT
   record and the `rdv/1` frames advertise only facts a peer states about itself
   and that mean the same thing on every host.
2. The chronological tie-break is a **pure comparator of the replicated
   claims**; it never reads the evaluator's clock. Trust is enforced where the
   value is *produced*: `ClockOffsetStore.is_trusted()` is true when a reference
   produced the offset in force or the serving node installed its local basis,
   and a host that cannot vouch for its clock advertises `corrected_mtime = 0`
   (unknown) instead of a raw value
   (`hsync_client.state.sync_state._corrected_mtime_of`, Android
   `TimeSync.advertisedCorrectedMtime`). Every receiver then sees the same
   "unknown" and content identity decides
   (`hsync_common.models.arbitration::decide_arbitration`,
   `hsync_client/sync/reconcile.py::_chronological_inputs`). The guard within
   which a difference is "not an order" is the fixed
   `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, not the evaluator's own probe
   error, so two replicas order the same pair identically.
3. A content-identical `touch` (metadata-only: the bytes match, only the mtime
   moved) is metadata that must still converge. The bytes cannot decide it, so
   the touching replica mints a new *causal* version
   (`hsync_client.state.sync_state.note_local_edit` with `touch=True`) and a receiver
   adopts it by vclock dominance; the whole decision is one shared comparator
   (`hsync_client/sync/reconcile.py::_metadata_only_decision`). A one-way sync
   direction decides by itself. With trusted clocks and a non-comparable
   (equal/concurrent) version the tie follows the caller's role: the realtime
   event adopts the peer's value, the reconcile keeps and pushes the local one.
   With no measured clock the advertised **raw** mtime is used: a far-future
   value is rejected (`hsync_common.clock::clamp_incoming_raw_mtime` sets the
   bound), otherwise a dominating vector clock decides, else the greater value
   wins, computed identically on both sides
   (`hsync_client/sync/paths.py::_remote_metadata_wins`) — so the touch
   converges clock-free and without ping-pong.
4. No quorum is introduced. A partition can still yield two serving masters
   ([ADR-0027](0027-p2p-leadership-lease.md)); the guarantee is that the
   *convergence on heal* is deterministic and clock-free, and that divergence is
   bounded by causal reconciliation ([ADR-0022](0022-causal-vector-clock-conflict-model.md)).

## Consequences

- A mis-set or unsynchronised clock cannot buy mastership, keep it, or decide
  which file keeps its name. Degraded temporal mode changes *which*
  deterministic rule decides (content identity), never *whether* peers agree.
  The comparator itself never reads local state, so the server and every peer
  reach the same winner from the same replicated metadata.
- The election consumes only per-candidate facts, and the wire carries no
  timestamp for it.
- Without a measured clock, two concurrent edits of the same path resolve by
  SHA-256 instead of by time: the losing version becomes a
  `_conflicted_copy_`, and the *choice* is not chronological. Users who need
  chronological arbitration let the client reach a time reference (the sync
  server, the elected master, or the configured SNTP hosts).
- A `touch` (metadata-only, content identical) converges in realtime with no
  measured clock: the touching side advances its vector clock so the change is
  causally visible instead of waiting for the periodic full resync.
- The clock module reports trust and its provenance
  (`ClockOffsetStore.is_trusted`, `ClockSource`), which is also the signal every
  front-end surfaces as "degraded temporal mode".
