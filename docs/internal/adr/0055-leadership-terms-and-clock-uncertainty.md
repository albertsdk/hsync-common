# ADR 0055 — leadership terms, and a tie-break that knows its own error

- **Status:** Accepted
- **Date:** 2026-11-22

## Context

[ADR-0054](0054-clock-free-election.md) keeps the clock out of the election and
[ADR-0027](0027-p2p-leadership-lease.md) accepts that a partition may briefly
produce two serving masters (availability over at-most-one-master, no quorum).
That leaves three questions the two decisions do not answer:

1. **Which of two serving incumbents keeps the role when a partition heals?**
   `server_ready` is a boolean: both are serving, so the ordering falls through
   to operator flags and finally to the CID. The CID is deterministic, but it
   carries no information — a node that took over minutes ago and one that has
   been serving for a week have the same claim, and the loser yields purely
   because its identifier sorts higher.
2. **How long is a measured clock offset a reference?** A measurement is a claim
   about *the local clock at that moment*. A time daemon that steps the clock, a
   suspended VM, or a manual change makes the stored offset describe a clock that
   no longer exists, while the host still reports itself synchronised.
3. **How exact is "newer"?** A probe round-trip bounds how well the offset is
   known: with a 400 ms round-trip the offset is only good to ±200 ms, and the
   peer measured its own clock with a similar error. The tie-break therefore
   needs a guard that does not depend on the evaluator.

## Decision

### 1. Leadership is a term, and the term is on the wire

Every node advertises `epoch` — a **Lamport counter**, not a clock. A node that
starts serving sets its term to `max(term seen for the bucket) + 1`; a node that
never served advertises `0`. The election ordering becomes

`server_ready` → **highest `epoch`** → `prefer_master` → `inbound` →
bidirectional `sync_direction` → lowest `cid`

(`hsync_common.protocol.p2p::election_sort_key`). A serving incumbent still beats
a newcomer (readiness comes first, so a healthy mesh never churns); between two
*serving* incumbents the newer mandate wins and the older one yields through the
existing lease path, which is exactly the heal case. The term travels with the
other election fields: TXT `epoch`, `rdv/1` `register`/`peers[].epoch`
(`hsync-rendezvous/protocol-spec/rdv-1.md`). Nothing is persisted: a restarted
node re-acquires from the terms its peers advertise, and a lone node with no
peers has nothing to fence.

### 2. One anchor per group, ranked and declared on the wire

A host computes `corrected_mtime` from exactly one anchor, and the anchors are
ranked (`hsync_common.clock.CLOCK_SOURCE_PRECEDENCE`):

1. **`server`** — the sync server, the reference by definition.
2. **`master`** — the elected p2p peer. A slave adopts the master's clock rather
   than an anchor of its own, so the whole group orders timestamps on one basis.
   The label is consumer-side only and never travels on the wire.
3. **`ntp`** — explicit SNTP (`HSYNC_NTP_HOSTS`): an opt-in deployment anchor for
   a serving node with no external anchor, or a consumer whose authority gives
   none, never a silent public-pool default.
4. **`rendezvous`** — the echo in the rendezvous `ack`: a TLS-pinned
   control-plane node whose reply already traverses the NAT, reachable exactly
   where UDP/123 is filtered. Its timestamp has one-second resolution, so the
   derived offset carries that quantization.
5. **`local`** — the serving node's own clock when it has no external anchor. It
   is a basis, not a measurement: the consumer measures the round trip and adopts
   it only within the tie-break resolution.

Every authority that may anchor another node — the sync server and the elected
master — answers `GET /api/v1/time` with one shared body
(`hsync_common.models.time.TimeSyncReply`) that names what anchors *its own*
clock (`reference`) together with that measurement's root distance
(`uncertainty_s`) and age (`age_s`). The wire vocabulary is its own type
(`WireReference`: `server`/`local`/`ntp`/`rendezvous`), strictly smaller than the
store's `ClockSource`: `master` names a *consumer* that adopted a peer's clock,
so it is not representable in a reply — a chained reference cannot even be
constructed, and the published schema cannot advertise it. An authority with no
external anchor declares `local`; an authority with no basis at all names
`null`, and the consumer stays degraded instead of adopting a clock the group
cannot order by.

The store enforces the ranking in one place (`ClockOffsetStore`):

* `record_measured` adopts a measurement only when its source outranks the anchor
  in force (equal rank refreshes), and composes the root distance as
  `rtt/2 + reference_uncertainty` so a chain never looks tighter than its
  weakest link. A late SNTP result therefore cannot demote the master that
  anchors the group.
* `record_local_basis` installs the serving node's own clock (offset 0, source
  `LOCAL`) when no external anchor exists; a measured anchor replaces it.
* `revoke(source)` drops only the trust that source established, so a peer that
  stops vouching never leaves the host worse off than the anchor it already had.
* `record_untrusted` states that no reference answered.

### 3. Trust has a shelf life, and a step revokes it

`ClockOffsetStore` (`hsync_common/clock.py`) records *when* a measurement was
taken and degrades on its own:

* `is_trusted()` also requires `age() <= CLOCK_OFFSET_MAX_AGE_SECONDS` for a
  measured anchor; an expired measurement is not a reference, which is why a
  server-mode client and a p2p slave refresh their anchor at the start of each
  `sync()` cycle, and the serving master from its maintenance tick. The local
  basis does not expire: it is the clock itself, not a claim about it;
* `observe()` compares the wall clock against the monotonic clock on every
  sample `now_corrected()` takes. A divergence larger than
  `CLOCK_STEP_THRESHOLD_SECONDS` is a **step** (time daemon, manual change,
  suspend/resume), not drift: trust is revoked immediately and the next probe
  re-establishes it (a serving node re-installs its local basis; a slave
  re-verifies the master).

An untrusted host publishes **no** timestamp: the corrected mtime it would record
and advertise becomes `0` ("unknown"). A value derived from a clock the host
cannot vouch for is stored by every peer and competes again in the tie-break once
the clock recovers, so withholding it is what keeps a stale or stepped clock out
of the mesh's recorded history
(`hsync-client/hsync_client/state/sync_state.py::_corrected_mtime_of`,
`hsync-android/app/src/main/java/com/hsync/android/util/TimeSync.kt::TimeSync.advertisedCorrectedMtime`).
The state is visible where it matters: the client logs `[CLOCK DEGRADED]` when
no basis is reachable, logs `[CLOCK MISMATCH]` when a serving node's local basis
is outside the tie-break resolution, and publishes a standing `clock` warning
that the front-end retracts as soon as a usable basis is adopted again.

### 4. A difference inside the measurement error is not an order

`resolve_three_way` takes `mtime_uncertainty`: the chronological tie-break only
ranks two versions whose corrected mtimes differ by **more** than that bound.
The bound is the fixed, protocol-wide `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`,
never the evaluating host's own probe error: a per-node bound would let two
replicas disagree on the boundary and is not convergent. The producer withholds
the value (it advertises `0`) when its own measurement is untrusted, so the
comparator never reads local clock state. Inside the bound the deterministic
SHA-256 fallback decides, exactly as for an absent timestamp.

## Consequences

- A partition heal never hands the role to a node because of its identifier: the
  most recent mandate continues, which is what every Raft-derived system gets
  from the term of a log entry.
- The election is clock-free: an epoch is a counter, and the ordering consumes
  only per-candidate values (pinned by
  `hsync-common/tests/test_p2p_election_properties.py`).
- A host that cannot keep time honest is not a time authority *by itself*
  (expiry, step, a revocation from the source that granted it). A serving node
  with no external anchor still gives the group a basis (`local`), and each
  consumer decides whether it can align with it.
- An expired offset is re-established on the next cycle/tick for every role, so
  a long-lived process never silently degrades to the hash fallback after the
  measurement expires.
- The group shares one clock basis instead of one per node, so two `corrected_mtime`
  values are comparable across the whole group by construction.
- Two edits closer together than the probe's error resolve by content. That is
  the intended trade: a deterministic, comparable outcome beats a
  chronologically plausible coin flip. Users who want finer resolution need a
  reference with a tighter round-trip, not a looser rule.
