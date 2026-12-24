# ADR 0062: Serving comparisons are keyed; role transitions drain the producer

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

The UI event channel carries comparison bursts from a preview requested by a
front-end and from a serving device classifying the share it holds. A P2P node
can lose mastership while its serving status worker is mid-pass, and the new
requester role may start its own comparison. The front-end must never apply a
verdict, confirm a plan, or mark a file tree verified from a burst that belongs to
a different producer, role or serving stint.

The protocol also requires the serving role to disappear promptly on yield
(`hsync-common/docs/p2p-protocol.md`, leadership lease): the transition must not
delay server shutdown or the announcement that the node no longer serves.

## Decision

### Client: tag every comparison and drain the producer before the role changes

1. Every comparison burst carries an engine-local `comparison_id`, a `producer`
   (`preview` or `serving`) and, for a serving comparison, the serving
   `authority_instance` and `group_generation`. Every row emitted inside the
   burst carries the same `comparison_id`; applied-cycle rows carry their own
   `plan_id`.
2. `MasterSyncStatus.stop(timeout)` reports whether the worker actually
   terminated. A worker that survives the timeout is kept tracked; a terminal
   stop flag prevents it from opening another burst.
3. A retirement request wins over a pass that has not started: `run_now()` does
   not open a comparison after stop is observed.
4. `_MasterChannel.retire(timeout)` stops the reader and change hooks, then
   drains the classification worker. It returns `True` only when no serving
   comparison can be emitted after the call. The channel is single-use; a later
   master stint creates a fresh one.
5. A role transition revokes serving first (`_stop_p2p_serving`,
   `update_server_not_ready`) and then waits for the drain. The requester start
   is what waits, so the prompt yield is preserved.
6. If the drain does not complete within
   `hsync_client/p2p/master_channel.py::MASTER_STATUS_STOP_TIMEOUT_S`, the
   transition fails closed: the loop exits with `ExitCode.FATAL` instead of
   entering the requester role over a live producer. No preview, initial sync or
   new status worker is started.
7. A serving stint starts a channel only when its control plane is running; a
   failed watcher return retires the previous channel.

### Desktop: attribute by id and generation

- The comparison controller accepts rows and end markers only for the active
  `comparison_id` and the current serving `authority_instance`/generation.
- A serving comparison that arrives while a preview is active cannot consume the
  preview confirmation; the serving rows are rendered under their own id, and a
  preview whose context becomes invalid is cancelled rather than applied.
- A generation or authority change invalidates the active comparison and marks
  the previous verified snapshot stale immediately.
- Only a complete serving comparison (`comparison_end(outcome="complete")`)
  updates the verified file view and the last-check timestamp.

## Consequences

- A late serving burst cannot overwrite a preview, confirm a sync, or verify a
  file tree.
- A role transition may start the requester role a few seconds later while the
  old producer drains; the node is already withdrawn from serving.
- A pathological scan that prevents the drain stops the client with `FATAL`
  instead of risking an unconfirmed deletion.
- The event schema carries `comparison_id`/`plan_id`/generation; consumers do not
  infer the producer from ordering or global state.

## References

- Protocol: `hsync-common/docs/p2p-protocol.md` (leadership lease and prompt yield)
- Producer: `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus.stop`
  and `hsync-client/hsync_client/p2p/master_channel.py::_MasterChannel.retire`
- Transition: `hsync-client/hsync_client/p2p/handler.py::_retire_master_channel`,
  `::_handle_mastership_yield`, `::_serve_slave_stint`
- Consumer: `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin`
- Related: [ADR 0041](0041-serving-side-status-pass-events.md),
  [ADR 0065](0065-p2p-group-presence.md)
