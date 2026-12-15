# ADR 0023 — Corrected-mtime chronological tie-break

- **Status:** Accepted
- **Date:** 2026-08-16

## Context

The causal vector-clock model (ADR-0022) needs a tie-break for true concurrent
divergence (clocks that neither dominates). A content-only tie-break — the
highest SHA-256 wins the original path and the loser is preserved as a
``_conflicted_copy_`` — is deterministic and convergent, but not
*chronological*: when two users genuinely edit the same file at the same time
on different devices, an arbitrary hash decides the winner, not which edit is
actually the most recent. A user whose content loses simply because its digest
sorts lower finds the outcome opaque and surprising — the opposite of a
user-friendly last-write-wins.

The wall clock cannot be used directly: device clocks skew, and a far-future
(or maliciously set) local clock would win every tie-break (conflict
engineering). A usable chronological tie-break therefore needs a *reliable*
shared time reference, measured per device.

## Decision

The tie-break is a **pure, deterministic function of the replicated claims**: it
compares the two `corrected_mtime` values carried by the versions and, when a
side is unknown (`0`), the two are equal, or they differ by no more than the
fixed guard `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, falls back to the SHA-256
content tie-break. It never reads the evaluating host's own clock trust: a
decision that depended on the evaluator (server vs client, fresh vs stale probe)
would not converge.

Clock trust is enforced by the **producer** of `corrected_mtime`: a host whose
clock a reference has not measured advertises `0` (unknown) instead of a raw
clock value (`hsync_client.state.sync_state._corrected_mtime_of`, Android
`TimeSync.advertisedCorrectedMtime`), so every receiver sees the same "unknown"
and reaches the same winner (ADR-0054).

### 1. Clock offset subsystem

A clock offset (trusted remote clock − local clock) is measured and kept
process-local by ``hsync_common.clock``:

- **Client-server mode** — the HSYNC server is the time authority: an NTP-like
  HTTP round-trip against ``/api/v1/time`` (``measure_clock_offset`` /
  ``compute_clock_offset``).
- **p2p mode** — the elected master is the group basis. With an external anchor
  it answers ``ntp``/``rendezvous`` and the slave adopts its clock. With none it
  declares its own clock the basis (``reference: local``); the slave measures
  the round trip and adopts it only when the two clocks agree within
  ``CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS``. A wider gap records no trust and
  publishes ``0`` (unknown) instead of mixing a second clock into the group.
- **Explicit SNTP (opt-in)** — a configurable host list (UDP, RFC 4330) is
  probed in order until one answers (``measure_clock_offset_ntp_multi``); the
  estimate is the median of several round-trips. ``HSYNC_NTP_HOSTS`` is the only
  way to enable it: no public server is ever probed by default.
- **Rendezvous echo** — a reachable rendezvous node supplies a coarse
  one-second anchor in its registration ``ack``.
- **Offline / air-gapped** — a serving node still has its local basis; any other
  host with no reachable basis records offset 0 and publishes no corrected mtime,
  so the hash fallback covers it. Synchronisation proceeds normally.

The measurement is never persisted and never writes the system clock; it is
re-measured at process start, on each sync cycle, on the maintenance tick and
whenever a clock step revokes trust. Android mirrors the exact algorithm in
Kotlin (SNTP and HTTP/RTT, including the local basis and the alignment check).

### 2. ``corrected_mtime`` version metadata

`corrected_mtime = local_mtime + measured_offset`, computed **when a version
is recorded/advertised** (self-record and upload/listings/events metadata) and
carried alongside the vector clock:

- `FileVersion` (private store) and `VersionInfo` (wire form, inside
  `FileDict["version"]`) both gain the integer field.
- Wire parsing stays tolerant: an absent or malformed ``corrected_mtime``
  parses as 0 (unknown), which triggers the *hash fallback* — never a
  protocol error, consistently with ADR-0022 §7.
- No protocol-version bump: the field is optional metadata inside the
  `vector_clocks` capability payload (ADR-0005 / ADR-0022 §7).
- Receiver-side guard: a peer-supplied ``corrected_mtime`` far in the future
  relative to the receiver's corrected clock is clamped
  (`CORRECTED_MTIME_MAX_FUTURE_SKEW = 300 s`) so a mis-set or malicious peer
  cannot win every tie-break.

### 3. Tie-break rule

`resolve_three_way` gains ``local_corrected_mtime`` and
``remote_corrected_mtime`` keyword inputs. On true concurrent divergence:

1. If **both** sides carry a known corrected mtime (> 0), the **higher
   (more recent) value wins** the original path.
2. Otherwise — a side unknown (0), or the two values equal — the existing
   deterministic **SHA-256 fallback** decides, so every peer still converges
   on the same winner from the same inputs.
3. Causal dominance (upstream of the tie-break) is never overridden: the
   corrected mtime is consulted only for genuine divergence.

The losing content keeps the existing preservation contract (ADR-0021):
``<stem>_conflicted_copy_<ISO8601-UTC>_<cid>.<ext>`` and the
``conflict_resolved`` UI event.

### 4. Relationship to ADR-0022

ADR-0022 §3 defines the tie-break on true divergence; the corrected mtime is
the primary criterion and the SHA-256 hash is the fallback. §3.4.5 of ADR-0022
(the SHA fallback) is otherwise unchanged.

## Consequences

- The tie-break is chronological and user-explainable ("the most recent edit
  keeps the name"), while remaining deterministic and convergent.
- The raw wall clock still never decides: only offset-corrected values,
  produced from a shared basis (a measured reference or the serving node's
  verified local clock), enter the comparison.
- A peer that cannot align with the serving node's local basis publishes `0`
  (unknown) and the hash fallback decides, so an isolated LAN still converges
  safely without requiring an external time source.
- Cross-language parity is enforced through the regenerated
  `causal-resolution-scenarios.json` golden fixtures, replayed by Python and
  Android tests (ADR-0022 §Consequences).
- The ``HSYNC_NTP_HOSTS`` environment variable is surfaced in the WD OS5
  packaging web UI (config_get/config_set, i18n) in lockstep with the client.

## Related

- [ADR-0021](0021-server-conflicted-copy.md) — conflicted-copy preservation
- [ADR-0022](0022-causal-vector-clock-conflict-model.md) — causal model
  (tie-break defined here)
- `hsync_common/clock.py` — HTTP/NTP offset measurement, offset store,
  clamping
- `hsync_common/models/version.py` — `corrected_mtime` field and tie-break
- `hsync-client` (`sync_state.py`, `transfer.py`, `main_logic.py`,
  `p2p_handler.py`) — probing and metadata propagation
- `hsync-server/arbitration.py` — upload arbitration consuming the field
