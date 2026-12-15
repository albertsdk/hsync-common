# ADR 0061 — Applied-sync plan events

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

The `--events-json-fd` stream brackets every per-file verdict burst with an
explicit marker pair (ADR 0041). Two producers existed: the comparison a
front-end requests (`comparison_start` / `comparison_end` (producer `preview`)) and the serving device's
classification pass (`comparison_start` / `comparison_end` (producer `serving`)).

An applied cycle driven by `sync()` — the initial sync, the periodic resync, the
reconnect catch-up and a scoped Send/Receive — was bracketed by neither. It
performed its transfers and reported each one only through `progress`, whose
first sample creates the row in a consumer. A cycle that was **not** preceded by a
preview therefore listed nothing until bytes started moving: rows appeared one by
one, out of plan order, as their transfers happened to start, instead of showing
the queue the user is about to wait for. Best-in-class tools (Syncthing's
"Out of Sync Items", FreeFileSync/GoodSync comparison tables, rsync's itemized
plan, a transfer queue in Dropbox) all show the plan before execution and move
each row through waiting → in progress → done.

The shares involved are large and automatic cycles are frequent, so an extra
`PREVIEW` per cycle just to populate the table would double the classification I/O
and would reuse a contract (`comparison_end` confirms a pending sync) it is not.

## Decision

An applied cycle is bracketed by `sync_plan_start` / `sync_plan_end`, with an
engine-local `plan_id` on both markers and on every row of the queue:

| Pair | Producer | Meaning for a front-end |
| --- | --- | --- |
| `comparison_start` / `comparison_end` (producer `preview`) | the client answering a `PREVIEW` | the comparison this front-end requested; only its end may confirm a sync |
| `comparison_start` / `comparison_end` (producer `serving`) | the serving role | a classification pass of the served share; render it, never confirm a sync |
| `sync_plan_start` / `sync_plan_end` | `sync()` on an applied cycle | the transfers the cycle is about to run; render them at plan time, never confirm a sync |

`hsync-client/hsync_client/sync/cycle.py::sync` emits the pair once the plan is final —
after offline renames are resolved, before deletions and before the first
transfer — with one `file_status` per download (`to_download`) and per upload and
permission-only upload (`to_upload`). Each row carries the `plan_id` and
`synced_at`. The pair is always emitted, even for an empty queue, and its end is
guaranteed by `finally`.

Scope is the transfer queue, not the full action plan: deletes, renames and empty
directories are applied inline with their own immediate events (`dir_status`,
`file_transferred`, `file_renamed`), and the complete action plan remains the
preview contract. The names are SSOT in `hsync_common/protocol/events.py::UiEventName`.

`EVENTS_SCHEMA_VERSION` is 4. A row carries exactly one of `comparison_id`
(preview/serving comparison) or `plan_id` (applied cycle); the desktop accepts
only the burst that belongs to its active context.

## Consequences

### Benefits

- Every applied cycle lists its pending transfers before the first byte, so a
  consumer never has to create rows from `progress` for a planned cycle.
- The front-end can render the queue in the same `to_download`/`to_upload` states
  the preview already uses: no new status, label or locale string.
- The confirmation state stays single-sourced: only `comparison_end` confirms a sync.

### Costs and limits

- The event contract carries two marker names and a per-row plan id; the desktop
  consumer must know them.
- The burst is as large as the transfer diff (the same order as a preview).
- A live watcher-driven transfer that is not part of a cycle has no plan and
  still creates its row at its first `progress` sample.

## References

- Wire contract: `hsync-common/hsync_common/protocol/events.py::UiEventName`
- Producer: `hsync-client/hsync_client/sync/cycle.py::sync` via
  `hsync-client/hsync_client/telemetry/plan_events.py::emit_sync_plan`
- Desktop consumer: `hsync-desktop/hsync_desktop/engine/process.py::HsyncEngine` →
  `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._on_sync_plan_ended`
- Prior art in this repository: [ADR 0041](0041-serving-side-status-pass-events.md)
