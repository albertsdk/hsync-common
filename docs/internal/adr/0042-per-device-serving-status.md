# ADR 0042 — The serving-side sync status is per device

- **Status:** Accepted
- **Date:** 2026-10-28

## Context

A serving device (p2p primary) classifies the share it holds against what the
connected devices published. The published inventories are a set of
``(path, sha256)`` identities per device, and reading them as one union answers a
different question than the one a status bar asks:

* the union answers "does **any** device hold this?" — enough for the per-file
  verdicts (``synced`` / ``to_upload`` / ``to_download``);
* a status bar has to answer "is **every** device converged?", and the union
  cannot: a file only one device holds reads ``synced`` while the others still
  need it, and an aggregate pending count mixes devices with no attribution.

With a single device connected the two questions collapse, which is why the
union view is correct in the two-node case and misleading from three devices on.
A second, independent gap: an opened inventory session that has not committed its
snapshot yet is indistinguishable from an empty share, so a partial group could
produce a verdict nobody verified.

## Decision

A serving pass reports **one row per expected or published device** and stamps
every per-file row with its coverage.

* ``device_status`` carries, per live device, ``held`` (identities it published),
  ``pending_here`` (its identities the share lacks) and ``pending_there`` (share
  identities it does not hold). It is emitted inside the
  ``comparison_start``/``comparison_end`` bracket, before the per-file rows.
  A one-way serving device reports ``0`` for the direction it does not apply
  (``pending_here`` under ``upload-only``, ``pending_there`` under
  ``download-only``) and marks those per-file rows ``to_download_blocked`` /
  ``to_upload_blocked``. A send-only device never fetches: its row says
  ``receives=false`` and its ``pending_there`` is ``0``.
* ``file_status`` carries ``holders`` and ``devices``: how many of the compared
  devices hold the identity. A send-only device is counted only for the files it
  holds, or it would keep every other row short of full coverage. A row is plain
  *in sync* only when
  ``holders == devices``. It also carries ``synced_at``: the moment this device
  last agreed on the path's shared version, read from the causal state store
  (``0`` when it holds no agreement). The engine owns that timestamp, so every
  front-end dates the row the same way and a restart does not erase it.
* ``comparison_end(outcome=awaiting_inventory|no_comparable_devices)`` carries
  ``expected``/``published``/``missing_cids``: a pass refuses to classify while
  an expected inventory publisher has no committed snapshot, so the front-end
  shows the waiting state and names the missing device instead of presenting a
  partial group as verified. A connected device that does not publish an
  inventory is ``not_applicable`` and never blocks the pass.

A front-end renders the **worst device** (largest ``pending_here +
pending_there``) in its aggregate and lists every device in the detail. With one
device the worst device is that device, so the rendering degenerates to the
single-device one.

The comparison is one pass over the holder table: the union, the per-identity
holder count and the per-device tallies come from the same read
(``P2PInventoryStore.compare_share``), never from a per-identity query.

## Consequences

### Benefits

- The aggregate answers the group question: "all in sync" means every device is.
- A lagging device is named with its own backlog instead of dissolving into a
  union count.
- A partial inventory produces the waiting outcome, never a verdict; the state
  carries how many expected publishers published and which are missing.
- Per-row coverage keeps the table honest without a new column (a numeric
  suffix, language-neutral).

### Costs and limits

- The wire carries one event per device per pass and two integers per file row.
- The pass keeps one small integer per distinct identity (the per-identity holder
  count); the per-device tallies stay O(devices).
- A serving pass carries no deletion or rename verdict
  ([ADR-0041](0041-serving-side-status-pass-events.md)).

## References

- Wire contract: `hsync-common/hsync_common/protocol/events.py::UiEventName.device_status`
- Producer: `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus._classify`
  over `hsync-client/hsync_client/p2p/inventory.py::P2PInventoryStore.compare_share`
- Consumer: `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._serving_sync_state`
