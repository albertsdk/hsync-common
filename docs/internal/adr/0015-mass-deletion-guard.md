# ADR 0015 — Mass-Deletion Safety Guard

- **Status:** Accepted
- **Date:** 2026-10-15

## Context

Devices converge on a shared state, so a deletion on one side removes the file
on the others. The same mechanism spreads a mistake: a master or server that
exposes an empty or partial listing (an empty directory set as preferred master,
a bucket nobody filled yet, a half-reachable disk), or a synced folder that lost
its content while it still looks authoritative (an unmounted drive, a revoked
permission, a failed network mount, a wrong `rm -r`). A serving node whose
folder is empty would mint a deletion marker for every file, and peers apply
marker-proven deletions.

### Alternatives considered

| Alternative | Rejected because |
|-------------|-----------------|
| Ask for confirmation on every deletion | Unusable for daemons and embedded targets (WD OS5, systemd service) |
| Rely on the trash ([ADR-0056](0056-sync-trash-causal-restore.md)) | It keeps the bytes, but the wipe still has to be restored on every device |
| Causal conflict resolution alone | A marker proves a deletion descends from the common history, not that it was meant |
| Guard only one direction | The loss travels both ways |
| **Limits on every batch of deletions (chosen)** | Simple, needs no setup, stops the wipe before data moves |

## Decision

Every client judges **every batch of deletions**, in both directions: those it
would apply to its own files and those it would send to the others.

### Limits

A batch is over the limits when either is reached:

- **count**: `MASS_DELETE_THRESHOLD` deletions (default 50);
- **percentage**: `MASS_DELETE_PERCENT` percent of the files the folder holds
  (default 50), judged from `MASS_DELETE_PERCENT_MIN_FILES` (10) deletions up,
  so removing one of two files is not "half the folder".

A value of `0` disables that limit. A rename or move is not a deletion, and an
edit is not one either.

### Batches

| Batch | Judged |
|-------|--------|
| Deletions a cycle applies (markers and listing-based) | per cycle |
| Deletions made while HSYNC was not running | per cycle, moved files excluded |
| Deletions seen live by the watcher or received as events | accumulated over 10 seconds |
| A directory deletion received as an event | counted by the files it lists |

### Holding

A batch over the limits is **held**: only the deletions pause, uploads and
downloads go on, and a `[GUARD]` log line plus a `sync_paused` event are
emitted (`side`: `local` = deletions this device would apply, `remote` =
deletions it would send).

- Nothing held is forgotten: the merge bases and markers stay, so each cycle
  judges the deletions again.
- Holding is sticky: while a batch waits, a smaller remainder of it is held too.
- A held deletion does not come back: the copies of those files that still
  exist remotely with the same content are left out of the plan, and a P2P
  master refuses to accept them back from a peer. A copy with new content syncs
  as usual.
- Restoring the files releases the hold.

### Empty sides

Two rules apply whatever the count and percentage limits say:

- **Empty master**: a listing with no files never deletes files that no marker
  covers.
- **Emptied folder**: when none of the tracked files is left on disk, the whole
  cycle stops before any transfer. Without the markers a bidirectional run would
  download everything back into a possibly unmounted folder, so pausing only the
  deletions is not enough. New files and the `.hsyncfolder` marker do not count:
  an unmounted drive leaves the mount point behind.

### Confirmation

The disk cannot say whether content left on purpose; the operator does:

- HSYNC Desktop asks in the problems badge and sends the client's stdin command
  `ALLOW_EMPTY_FOLDER_DELETION`, which confirms **one** held or emptied-folder
  batch (`hsync_client.sync.deletion_guard.allow_deletion_once`); the next one
  asks again;
- a run without a command channel (`--once`, cron, a service) is confirmed by
  running it with `--no-mass-delete-guard`.

A run that skipped incoming deletions, or stopped for an emptied folder, exits
with code `3`.

## Consequences

- A wrong listing or a vanished folder cannot wipe the other devices, and needs
  no operator setup to be caught.
- A legitimate bulk deletion or reorganisation across many files needs one
  confirmation.
- Live deletions are sent as they happen, so up to the limit minus one can
  leave before the window reaches it. The trash keeps their bytes.
- Deletions slower than the limits are not caught; the trash and
  `--deletion-policy keep` cover that case.
- The hold lives in memory. After a restart it is recomputed from the merge
  bases and markers that the held deletions left in place.
- The guard does not judge single deletions and is not a backup.

## References

- [ADR-0022](0022-causal-vector-clock-conflict-model.md) — Causal vector-clock conflict model
- [ADR-0003](0003-tombstone-gossip.md) — Causal tombstone gossip for deletions
- Implementation, `hsync-client/hsync_client/`: `sync/deletion_guard.py` (limits,
  hold, confirmation), `sync/deletions.py` (`offline_guard_verdict`,
  `_guard_incoming`), `sync/deletion_live.py` and `sync/event_dispatch.py`
  (realtime), `p2p/endpoints/upload.py` (refusal of held files).
