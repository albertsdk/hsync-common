# ADR 0049 — An empty directory reports its own sync status

- **Status:** Accepted
- **Date:** 2026-11-03

## Context

A directory with no syncable content carries nothing to compare, so it travels as
an internal `.hsynckeep` sentinel: the client materialises one per empty
directory (`sync.ensure_hsynckeep_files`) and the sentinel is the entry the engine
moves. Every consumer treats it as internal, never user content — the desktop
file panel excludes it from the scan, the plan never names it, the serving pass
keeps it out of the per-device backlog, and the sync-set totals skip it.

A front-end renders one row per entry, and a directory row carries the verdict
the engine reports for it. An empty directory that is already in sync is named by
no transfer, so without a report of its own its row would have no verdict.

## Decision

The client reports the directory itself. `UiEventName.dir_status` carries `path`
(the directory, without the sentinel and without a trailing slash) and `state`:
`synced`, `to_upload` or `to_download`, and on a one-way device
`to_upload_blocked` / `to_download_blocked` for the direction it does not apply.
The comparison verdict is derived from the sentinel identity the peer side holds:

* the preview (`sync/preview.py::_run_preview`, via `empty_dirs.empty_dir_states`
  driven by the local and remote listings) emits it for the comparison a
  front-end requests;
* the serving-side status pass (`master_status.py::_classify`, via
  `empty_dirs.empty_dir_states` driven by the published inventories) emits it for
  the device that serves the share.

The live apply paths also emit `synced` for a directory they have just settled.

`empty_dirs` is the single source of the comparison rule: `synced` when the peers
hold the sentinel identity, `to_upload` when nobody does, `to_download` for a
sentinel only the peers hold. A consumer renders the directory row from it and
does not count it as a file: the sentinel stays out of every plan counter and
every per-device backlog.

**A marker only suggests emptiness.** A sentinel is created whenever a directory
is momentarily empty — a copy materialises the directory before its files, a
peer creates it before downloading into it — and the marker it leaves behind is
not content. The verdict is therefore emitted only for a directory that is empty
on **both** sides (the listings, plus the local tree on disk, where a
subdirectory is content exactly as it is for `ensure_sentinel`); the bucket root
has no row. The markers themselves are kept honest: the P2P watchers drop the
parent's marker when an entry appears (`sync.prune_parent_sentinel` →
`prune_sentinel`), the per-cycle walk reconciles both directions
(`sync.ensure_hsynckeep_files`), and a marker's deletion is never propagated to
a peer — the marker is per-device, and on a serving master a `.hsynckeep` delete
also removes the now-empty directory.

## Consequences

### Benefits

- An empty directory shows the truth — synced, to upload/download, or to delete —
  the same way a file does, and the same on every device.
- The rule is uniform across front-ends: the client decides, the front-end renders.

### Costs and limits

- The event vocabulary carries one more name, and a consumer that ignores it
  renders the directory row from its own scan.
- The desktop keeps directory verdicts out of the file plan counters; a directory
  is not a file.

## References

- Wire contract: `hsync-common/hsync_common/protocol/events.py::UiEventName.dir_status`
- Rule: `hsync-client/hsync_client/sync/empty_dirs.py`
- Producers: `hsync-client/hsync_client/sync/preview.py::_run_preview`,
  `hsync-client/hsync_client/p2p/master_status.py::_classify`
- Consumer: `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._on_directory_status`
