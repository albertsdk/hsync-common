# ADR 0062 — Role transitions drain the serving classification; overlapped plans fail closed

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

The UI event channel distinguishes the two per-file bursts that feed a
front-end's comparison state: the preview a window requested
(`preview_start` / `preview_end`) and the classification a serving device runs
on its own share (`status_pass_start` / `status_pass_end`, ADR 0041). The
individual `file_status` rows carry no burst id.

A P2P node that loses mastership detaches its serving read/write paths and then
starts the requester role. The status worker, however, is an independent thread.
`_MasterChannel.stop()` stopped the stdin reader and the change hooks but not
`MasterSyncStatus`; `MasterSyncStatus.stop()` joined for five seconds and then
dropped the handle even when the worker was still inside a pass. A pass that
outlived the yield could therefore emit `status_pass_start` while the new
requester role was running its preview. The desktop resets its comparison
counters on either start marker, so the late pass could erase a deletion (or a
directory verdict) from the preview before the confirmation decided whether to
send `SYNC`. The resulting plan could be applied without showing the deletion.
The same untagged-stream limitation means a consumer cannot attribute an
interleaved `file_status` row to its producer.

The protocol requires the *serving* role to disappear promptly on yield
(`hsync-common/docs/p2p-protocol.md`, leadership lease): the transition must not
delay the server shutdown or the announcement that the node no longer serves.

## Decision

### Client: drain the producer before the consumer changes role

1. `MasterSyncStatus.stop(timeout)` reports whether the worker actually
   terminated. If it is still alive after the timeout, the reference is kept so
   a later call can check again; the worker no longer drops into an untracked
   state. A `request()` racing the stop can create a worker after the stop
   returns, but the stop flag is terminal: that worker exits at the top of its
   loop without opening a bracket.
2. A retirement request wins over a pass that has not started: `run_now()` does
   not open a bracket after stop is observed.
3. `_MasterChannel.retire(timeout)` stops the reader and hooks (the existing
   `stop()`) and then drains the classification worker. It returns
   `True` only when no `status_pass_*` burst can be emitted after the call. The
   channel is single-use; a later master stint creates a fresh one, because its
   reader, worker and stop event are terminal.
4. A role transition revokes serving first (`_stop_p2p_serving`,
   `update_server_not_ready`) and only then waits for the drain. The protocol's
   prompt yield is preserved; the *requester* start is what waits.
5. If the drain does not complete within
   `p2p_master_channel.MASTER_STATUS_STOP_TIMEOUT_S`, the transition fails
   closed: the loop exits with `ExitCode.FATAL` instead of entering the requester
   role over a live producer. No preview, initial sync or new status worker is
   started.
6. A serving stint starts a channel only when its control plane is actually
   running; a failed watcher return retires a channel from a previous stint
   instead of starting a producer that cannot serve.

### Desktop: defense in depth for untagged bursts

A front-end still cannot attribute a row to a producer, so it refuses to act on
a plan that overlaps another burst:

- The comparison remembers its `kind` (`preview` or `pass`). A start of the
  other kind marks it **contaminated**; an end of the other kind is ignored and
  cannot close it.
- A pass that starts during a preview is not adopted as the comparison. A
  `_stray_pass_active` latch stays set until that pass emits its end, and every
  preview that starts while it is set is contaminated: without it, a still
  emitting producer could contaminate the *next* preview after the first one is
  discarded, because the foreign end is dropped.
- A preview that is contaminated is discarded at its end: counters, buffered
  verdicts, device stats and pending inventory are cleared, the comparison ends
  without `mark_verified`/`stamp_last_check`/`record_cycle_outcome`, and no
  summary is shown. A dry-run or scoped operation stops; a running session keeps
  its process for the next comparison.
- The plan dialog sets `_plan_dialog_open` around its nested event loop, and the
  app's own automatic previews (`_on_connected_refresh`, `_on_sync_completed`,
  `_on_files_added_on_disk`) are suppressed while it is set. A self-inflicted
  refresh is not a foreign comparison and must not invalidate the plan on screen.
- A dialog applies its plan only if no foreign comparison started while it was
  open (`_comparison_seq` unchanged, not contaminated, no stray pass active). A
  stale confirmed plan is discarded and reported, never applied.

This guard is expected to stay dormant after the client barrier; it protects the
confirmation contract if a future producer or platform path emits an overlapping
burst.

## Alternatives rejected

- **Suppress only the stray `status_pass_*` markers**: the rows are untagged;
  some of them have already been counted, and suppressing the end would leave an
  unmatched bracket.
- **Synthesize an end for a partial pass**: the front-end would treat the
  partial pass as a verified classification.
- **Add a burst id / producer field to `file_status`**: a protocol change for
  every consumer, while a producer drain plus a fail-closed consumer is local and
  preserves the wire contract.
- **Block the yield until the worker stops**: violates the protocol's prompt
  serving withdrawal. Revoke serving first, then wait.

## Consequences

- The requester role may start a few seconds later when a pass was mid-flight;
  the node is already withdrawn from serving during that wait.
- A pathological scan that prevents the drain stops the client with `FATAL`
  instead of risking an unconfirmed deletion. The user can restart; the next run
  produces a clean preview.
- The Windows master stdin reader can still outlive `stop_thread()` and compete
  with the requester reader; it cannot schedule status passes because the status
  object is terminal, but that separate transition issue is not resolved here.
- The event schema is unchanged (`EVENTS_SCHEMA_VERSION` stays); the barrier is
  implemented by ordering and by a fail-closed consumer.

## References

- Protocol: `hsync-common/docs/p2p-protocol.md` (leadership lease and prompt yield)
- Producer: `hsync-client/hsync_client/master_status.py::MasterSyncStatus.stop`
  and `hsync-client/hsync_client/p2p_master_channel.py::_MasterChannel.retire`
- Transition: `hsync-client/hsync_client/p2p_handler.py::_retire_master_channel`,
  `::_handle_mastership_yield`, `::_serve_slave_stint`
- Consumer guard: `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._discard_contaminated_comparison`
  and `hsync-desktop/hsync_desktop/main_window/actions.py::ActionsMixin._show_preview_summary`
- Prior art: [ADR 0041](0041-serving-side-status-pass-events.md)
