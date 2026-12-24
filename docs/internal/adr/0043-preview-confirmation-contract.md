# ADR 0043 — The preview confirmation reports the plan

- **Status:** Accepted
- **Date:** 2026-10-28

## Context

A sync plan reaches the user through a confirmation dialog: how many actions,
which ones, how much data and how long it will take. Most of it is derivable from
the per-file event stream (`file_status` carries path and size, `rename_status`
carries both paths), but two facts are not:

* **deletions the configured policy drops.** With `keep`, the client never emits
  a `to_delete` row, so a front-end sees the same stream as a run with nothing to
  delete. "Nothing to delete" and "deletions kept" are different answers, and one
  of them the user must be able to verify before confirming.
* **a plan the mass-deletion guard pauses.** The guard decides per cycle over the
  *unconfirmed* deletions only (a tombstone proves the removal is intentional).
  A confirmation that promised the wipe would be wrong about the run it describes.
* **where a deletion happens.** A plan removes files on this device (`to_delete`)
  and, for a proven local removal, copies on the other side (`to_delete_remote`).
  Reporting both as `to_delete` would make the confirmation call every removal
  recoverable from this device's trash.
* **the deletions the run itself will detect.** The run mints deletion markers for
  tracked files missing from disk (deleted while the engine was stopped, or the
  share is empty), and those markers turn the peer-only copies into remote
  deletions. A preview planning with the remote markers alone would show those
  paths as *downloads*, so the confirmation would describe a different run.

## Decision

`preview_skipped` (`reason="deletion_policy"`, `count`, `size`) and
`preview_warning` (`reason`, `deletes`, `local`, `side`) are emitted inside the
preview cycle, before the per-file rows; an applied cycle reports the same guard
pause as `sync_paused`. A front-end states both, and never infers them from the
absence of a row. `side` names the guard's direction: `local` for deletions held
on this device, `remote` for deletions this device would send to the others.

`file_status` reports a removal on this device as `to_delete` and the copy the run
removes on the other side as `to_delete_remote`. Only `to_delete` is restorable
from this device's trash, and a front-end words the two accordingly.

The preview plans with the same deletion-marker view the cycle would build:
the local markers, the remote ones, and the markers the run would mint for
offline-detected deletions, all combined in memory and never persisted. The plan
a confirmation shows is therefore the plan the run executes. When the outgoing
guard would stop that run, the preview reports the pause (`side="remote"`) instead
of promising the deletions.

The estimate is the front-end's job and uses the configured bandwidth limit per
direction (`MAX_BANDWIDTH_UPLOAD` / `MAX_BANDWIDTH_DOWNLOAD`). With no limit, no
number is shown: an invented rate would be worse than no estimate. Delta
transfer can move fewer bytes than the plan's sizes, so the value is presented as
approximate.

The plan's detail lists stay front-end-side and bounded (paths and sizes), because
a share can hold 100k files: the confirmation names every destructive action up to
a cap plus "and N more", and only the largest transfers. Counts and totals are
always exact.

## Consequences

### Benefits

- The dialog never claims a deletion that will be kept, nor a wipe that the guard
  will pause.
- Every removal says where it lands: this device's trash, or the other side.
- The plan a confirmation shows is the plan the run executes, offline-detected
  deletions included.
- The estimate has a stated basis, or is absent.
- A destructive plan is named file by file before the user confirms it.

### Costs and limits

- The event vocabulary carries two preview-only names; a consumer that ignores
  them shows a plan without the policy/guard context (still correct, less informative).
- The preview repeats the run's offline-deletion scan, so it walks the share and
  reads the state store it would only write during the run.
- The detail lists bound what a single confirmation can name; the full plan stays
  visible in the file table.

## References

- Wire contract: `hsync-common/hsync_common/protocol/events.py::UiEventName.preview_skipped`
- Producer: `hsync-client/hsync_client/sync/preview.py::_run_preview`
- Consumer: `hsync-desktop/hsync_desktop/preview_summary_dialog.py::PreviewSummaryDialog`
