# ADR 0041 — Per-file event bursts are bracketed by marker pairs

- **Status:** Accepted
- **Date:** 2026-10-28

## Context

The `--events-json-fd` stream carries the per-file verdicts a front-end renders
(`file_status`, `rename_status`). A front-end also has to know when such a burst
is complete: without an explicit end it can only guess from a quiet period, which
makes an in-progress comparison indistinguishable from a stalled one and settles a
summary on partial data.

Bursts come from three producers with different meanings:

- a **secondary** node answers the front-end's `PREVIEW` command with the preview
  it then asks to confirm (a `SYNC` command follows an accepted summary);
- the **serving** device (p2p primary) compares the share it holds with the
  inventories the devices published. It is the source of the share, so there is
  nothing for it to pull and no sync to confirm;
- an **applied cycle** (initial sync, periodic resync, reconnect catch-up, a
  scoped Send/Receive) moves files without any preview before it. Reporting it
  only through `progress` would create rows one by one, out of plan order, as
  transfers happen to start, instead of showing the queue the user is about to
  wait for.

One pair of markers cannot describe them: a serving pass reusing the preview pair
would consume the confirmation of the preview the front-end is waiting for.
Running an extra `PREVIEW` before every automatic cycle just to fill the table
would double the classification I/O on large shares.

## Decision

Every `file_status` / `rename_status` burst of these producers is bracketed by
exactly one marker pair:

| Pair | Producer | Meaning for a front-end |
| --- | --- | --- |
| `comparison_start` / `comparison_end` (producer `preview`) | the client answering the front-end's `PREVIEW` on a requester path | the preview this front-end requested; only its end may confirm a pending sync |
| `comparison_start` / `comparison_end` (producer `serving`) | the serving role (`MasterSyncStatus.run_now`) | a classification pass of the share this device serves; render it, never confirm a sync |
| `sync_plan_start` / `sync_plan_end` | `sync()` on an applied cycle | the transfers the cycle is about to run; render them at plan time, never confirm a sync |

The names are SSOT in `hsync_common/protocol/events.py::UiEventName`. A row
carries exactly one of `comparison_id` (preview or serving comparison) or
`plan_id` (applied cycle), and a consumer accepts only the burst that belongs to
its active context. Consumers reset their per-comparison counters on a start
marker and render the summary on an end marker; quiet-period inference is not
part of the contract.

**Comparisons** are closed whatever the outcome, including the branches that can
only answer `comparison_end(outcome=awaiting_inventory|no_comparable_devices)`
(no device, or a device that has published no inventory yet). A serving pass runs
on every change of either side (its own folder, a device's inventory), on
`PREVIEW` and `SYNC`, and periodically as a safety net
(`master_status.py::CLASSIFY_INTERVAL_S`) while a device has published one.

**The applied-cycle queue** is emitted once the plan is final: after offline
renames are resolved, before deletions and before the first transfer, with one
`file_status` per download (`to_download`) and per upload or permission-only
upload (`to_upload`), each carrying `plan_id` and `synced_at`. The pair is always
emitted, even for an empty queue, and `finally` guarantees its end. Its scope is
the transfer queue, not the full action plan: deletes, renames and directories
are applied inline with their own events (`transfer`, `rename`, `dir_created`,
`dir_status`), and the complete action plan is the preview contract (ADR-0043).

## Consequences

### Benefits

- One invariant instead of heuristics: a consumer always knows when a burst
  ended, and a stalled pass stays visibly in progress.
- The confirmation state of a requested preview can only be consumed by the
  `comparison_end` of that preview.
- Per-comparison counters stay exact: a serving device's repeated passes do not
  accumulate into an inflated summary.
- Every applied cycle lists its pending transfers before the first byte, in the
  `to_download` / `to_upload` states the preview uses.
- A front-end can offer the same "compare now" action in both roles: on a
  secondary node it ends with the sync confirmation, on a primary with the
  refreshed rows and file-set state.

### Costs and limits

- Every consumer of the stream must know the marker names (the desktop does).
- Producers must keep the brackets complete, including on early returns, or a
  front-end stays in its in-progress state.
- A serving pass reports no `to_delete` / `to_rename`: it compares the identities
  the devices hold, not their intent to delete or rename.
- An applied queue is as large as the transfer diff (the order of a preview).
- A watcher-driven transfer that is not part of a cycle has no plan and creates
  its row at its first `progress` sample.

## References

- Wire contract: `hsync-common/hsync_common/protocol/events.py::UiEventName`
- Serving-side producer: `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus.run_now`,
  driven by `hsync-client/hsync_client/p2p/master_channel.py::_MasterChannel`
- Requester-side producer: `hsync-client/hsync_client/sync/preview.py::_run_preview`
- Applied-cycle producer: `hsync-client/hsync_client/sync/cycle.py::sync` via
  `hsync-client/hsync_client/telemetry/plan_events.py::emit_sync_plan`
- Desktop consumer: `hsync-desktop/hsync_desktop/engine/process.py::HsyncEngine` →
  `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin`
  (`_on_preview_ended`, `_on_status_pass_ended`, `_on_sync_plan_ended`)
