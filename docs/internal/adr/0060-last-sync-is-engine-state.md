# ADR 0060 — "Last synced" is the engine's state, and an attempt is not a success

- **Status:** Accepted
- **Date:** 2026-12-01

## Context

Every sync interface has to answer two questions that look like one: *is
everything fine now?* and *when was that last true?* The first is a state, the
second is a moment, and they age differently — a run that has been idle for an
hour is healthy, a run that failed five minutes ago is not.

HSYNC answers the first at three scales: the link state and the file-set state in
the status bar, the per-row verdict in the file list, and the per-path verdict in
the details pane. The moments were missing or owned by the wrong side:
the per-row "last synced" was stamped by the front-end with its own clock, so it
was lost on restart and could claim a sync the engine had never recorded, and the
moment of the last run existed only as a time of day inside one tooltip.

A single "last sync" number cannot carry both facts. A run that transfers nothing
but fails a file must not move the success moment, or the interface dates a sync
that did not happen.

## Decision

1. **The engine owns both moments.** A `file_status` verdict carries `synced_at`
   — the moment this device last agreed on the path's shared version — taken from
   the causal state store (`hsync-client/hsync_client/state/sync_state.py::synced_at_for_relpath`,
   the merge base's own timestamp). No front-end dates a row with its own clock,
   so the claim survives a restart and cannot disagree with the causal state.
   `0` means the store holds no agreement yet and the interface says nothing.
2. **Two facts, never one.** The shell keeps the moment of the last **successful**
   cycle and the moment and outcome of the last **attempt**
   (`hsync-desktop/hsync_desktop/sync_stamp.py::SyncStamp`). A cycle with any
   failed transfer updates only the attempt
   (`hsync_client/sync/cycle.py::SyncCycleResult` travels on `sync_complete`), so a
   failed run leaves the last success where it was.
3. **Relative at a glance, absolute on demand.** The status bar, the details card
   and the tray tooltip all render the same value
   (`hsync_desktop/sync_stamp.py::to_display`): a short relative phrase in the
   bar, the locale date and time in the tooltip and in the card, and the failure
   named when the last attempt is newer than the last success.
4. **The stamp belongs to a share.** It is persisted per share path
   (`hsync_desktop/sync_stamp.py::save_stamp` / `::load_stamp`), because a moment
   recorded for one folder is a claim about a folder the user is not looking at.
5. **A comparison is not a sync.** The moment a preview or a serving pass answered
   is kept separately (`SyncStamp.last_check_at`) and never feeds the success
   stamp: checking is not transferring.

## Consequences

- The bar reads "aligned · last sync 3 min ago", the card reads the two absolute
  moments, and the tray repeats the bar while the window is closed — one
  formulation, one test.
- A restart no longer erases either scale: the per-file stamp comes from the
  causal store, the per-share stamp from the settings.
- A failed run is visible as a failure instead of being hidden behind a fresh
  timestamp, and the problems badge stays the place where the *reasons* live.
- The event contract gained a required field, so the envelope version moved with
  it (`hsync_common/protocol/events.py::EVENTS_SCHEMA_VERSION`) and every producer
  must supply it: a partial `file_status` cannot be emitted at all.
