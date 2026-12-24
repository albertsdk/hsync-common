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

### 1. Clock offset

The offset (trusted remote clock − local clock) is measured and held by
``hsync_common.clock``: against the server's ``/api/v1/time`` in client-server
mode, against the elected master's basis in p2p mode. The anchors, their
ranking and the expiry of trust are defined in
[ADR-0055](0055-leadership-terms-and-clock-uncertainty.md). Explicit SNTP
(UDP, RFC 4330) is opt-in, through ``HSYNC_NTP_HOSTS`` (on Android also the
``ntpHosts`` setting): hosts are probed in order until one answers, the estimate
is the median of several round-trips, and no public server is probed by default.
The measurement is never persisted and never writes the system clock. A host
with no reachable basis publishes no corrected mtime, so the hash fallback
covers it and synchronisation proceeds normally.

### 2. ``corrected_mtime`` version metadata

`corrected_mtime = local_mtime + measured_offset`, computed **when a version
is recorded/advertised** (self-record and upload/listings/events metadata) and
carried alongside the vector clock:

- `FileVersion` (private store) and `VersionInfo` (wire form, inside
  `FileDict["version"]`) both carry the integer field.
- Wire parsing stays tolerant: an absent or malformed ``corrected_mtime``
  parses as 0 (unknown), which triggers the *hash fallback* — never a
  protocol error, consistently with ADR-0022 §7.
- The field is optional metadata inside the `vector_clocks` capability payload
  (ADR-0005 / ADR-0022 §7).
- Receiver-side guard: a peer-supplied ``corrected_mtime`` far in the future
  relative to the receiver's corrected clock is clamped
  (`CORRECTED_MTIME_MAX_FUTURE_SKEW = 300 s`) so a mis-set or malicious peer
  cannot win every tie-break.

### 3. Tie-break rule

`resolve_three_way` takes ``local_corrected_mtime``, ``remote_corrected_mtime``
and ``mtime_uncertainty`` keyword inputs. On true concurrent divergence:

1. If **both** sides carry a known corrected mtime (> 0) and they differ by
   more than ``CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS``, the **higher (more
   recent) value wins** the original path.
2. Otherwise — a side unknown (0), or the values within the bound — the
   deterministic **SHA-256 fallback** decides, so every peer converges on the
   same winner from the same inputs.
3. Causal dominance (upstream of the tie-break) is never overridden: the
   corrected mtime is consulted only for genuine divergence.

The losing content follows the preservation contract of ADR-0021:
``<stem>_conflicted_copy_<ISO8601-UTC>_<cid>.<ext>`` and the
``conflict_resolved`` UI event.

## Consequences

- The tie-break is chronological and user-explainable ("the most recent edit
  keeps the name"), while remaining deterministic and convergent.
- The raw wall clock still never decides: only offset-corrected values,
  produced from a shared basis (a measured reference or the serving node's
  verified local clock), enter the comparison.
- A peer that cannot align with the serving node's local basis publishes `0`
  (unknown) and the hash fallback decides, so an isolated LAN still converges
  safely without requiring an external time source.
- Cross-language parity is enforced through the
  `causal-resolution-scenarios.json` golden fixtures, replayed by Python and
  Android tests (ADR-0022 §Consequences).
- The ``HSYNC_NTP_HOSTS`` environment variable is surfaced in the WD OS5
  packaging web UI (config_get/config_set, i18n) in lockstep with the client.

## Related

- [ADR-0021](0021-server-conflicted-copy.md) — conflicted-copy preservation
- [ADR-0022](0022-causal-vector-clock-conflict-model.md) — causal model
- `hsync_common/clock.py` — HTTP/NTP offset measurement, offset store,
  clamping
- `hsync_common/models/version.py` — `corrected_mtime` field and tie-break
- `hsync-client` (`net/timesync.py`, `state/sync_state.py`, `transfer/`,
  `p2p/handler.py`) — probing and metadata propagation
- `hsync-server/hsync_server/arbitration.py` — upload arbitration consuming the
  field
