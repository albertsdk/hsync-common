# HSYNC Common Library — Data Models (`hsync_common/models/`)

Canonical sync types: plain dataclasses, most with a paired `TypedDict` for the
wire shape, re-exported from `hsync_common/models/__init__.py`. Human attribute
tables: `../docs/models.md`.

## Map

| Component | Entry point | Role |
| --- | --- | --- |
| `File` / `FileDict` | `hsync_common/models/file.py::File` | sync metadata + content hash; SHA-256 cache |
| `Dir`, `Symlink` | `hsync_common/models/dir.py::Dir`, `hsync_common/models/symlink.py::Symlink` | octal `permissions`; link `target` |
| `Event` | `hsync_common/models/event.py::Event` | FS change (`EventName`); cid validator `hsync_common/ids.py::is_valid_cid` |
| `SyncAction` | `hsync_common/models/sync_action.py::SyncAction` | reconcile decision (`SyncActionName`) |
| versions | `hsync_common/models/version.py::FileVersion`, `::resolve_three_way`; `hsync_common/models/version_store.py::SyncStateStore` | causal per-file versions + 3-way resolver |
| arbitration | `hsync_common/models/arbitration.py::decide_arbitration` | causal upload gate (see [utilities](modules/utilities.md)) |
| tombstones | `hsync_common/models/tombstone.py::tombstone_merge_decision`; `hsync_common/models/tombstone_store.py::TombstoneStore` | causal deletion markers |
| store base | `hsync_common/models/_store_base.py::CausalStoreBase`; `hsync_common/models/store_registry.py::PerKeyStores` | shared persistence; fork/thread-safe memoised store cache (`evict(key)` for bucket deletion) |
| state DB | `hsync_common/models/sqlstore.py::StateDb`; `hsync_common/models/folder.py` | per-folder SQLite DB + `.hsyncfolder` UUID (ADR-0025) |
| trash / history | `hsync_common/models/trash.py::TrashEntry`; `hsync_common/models/history.py::HistoryEntry` | device-local deletion trash (ADR-0056); server overwrite/delete history (ADR-0057) |
| time | `hsync_common/models/time.py::TimeSyncReply`, `::WireReference` | `GET /api/v1/time` body |
| presence | `hsync_common/models/presence.py::GroupPresence`, `::DevicePresence` | authoritative p2p roster / `group_presence` event |
| delta | `hsync_common/models/delta.py` | rsync-style delta wire models + sanitizers |

## File & hash cache

- `permissions` is an **octal string** (`"644"`) from `permissions.canonical_permissions`.
- **SHA-256 cache** is keyed by `(path, content_identity)`; a hit needs an exact
  identity match, so any rewrite/replace the filesystem reports evicts the stale
  digest and the cache is safe **across sync cycles** (the client keeps it for the
  process lifetime). Identity fields depend on the filesystem:
  [modules/fs-profile.md](modules/fs-profile.md). Entries are stored flat
  `(sha256sum, *content_identity)`.
- **Thread-safe**: all cache access is serialised by `_sha256_cache_lock`; client
  scan/transfer threads and server `to_thread` workers read it concurrently.
- **Host-provided cache**: `set_sha256_cache_provider` / `reset_sha256_cache_provider`
  route get/set/invalidate/clear to a cache the host owns. The server installs one
  (`hsync-server/hsync_server/hashes.py::register_sha256_cache_provider`) so `File.get`
  shares its preloaded `FILE_HASHES`; the client never does.
- `hsync_common/models/file.py::_cached_from_stat` answers from the cache with a
  `stat` the caller already took and never opens the file (client scan:
  `hsync-client/hsync_client/sync/listings.py::get_files_local`).
- **Coherent snapshot** (ADR-0063): `File.get` opens one descriptor, `fstat`s,
  hashes *from the descriptor* (`hsync_common/hashing.py::compute_sha256_stream`),
  `fstat`s again, and publishes (and caches) the pair only while
  `content_identity` is unchanged. A file that keeps changing is retried
  (`hsync_common/models/file.py::_SNAPSHOT_MAX_ATTEMPTS`) then reported as `None`
  like a vanished one. Why: a torn `(size, sha256sum)` pair describes an entry
  that never existed and a consumer would refuse it
  (`RemoteVersionChangedError`). An atomic replace is not an incoherence (the
  descriptor pins the inode).
- `File.get` / `Dir.get` are **race-safe**: any `OSError` (file vanished
  mid-scan) degrades to `None`, never aborts the cycle.
- `.hsync-part` files are excluded by `is_partial_file` (and the ignore matcher).

## Event / SyncAction

- `is_valid_cid`: strictly alphanumeric (`^[A-Za-z0-9]{21}$`, `fullmatch` so a
  trailing `\n` fails), so a cid always starts with a letter/digit.
- `Event.__init__` normalises src/dst paths **in place** (caller's objects are
  rewritten); stripping `localpath` is component-aware (`/base2` is not
  `/base` + `2`).
- The two symlink `SyncActionName`s replicate the link **structurally**
  (path + target), never content, and are transport-agnostic.
- `SyncAction.to_dict` flags: `conflict` = preserve the local copy first;
  `tombstone_confirmed` = delete backed by a deletion marker (exempt from the
  mass-deletion guard); `permissions_only` = same content, only mode changed →
  sent as metadata-only `PATCH …/files/permissions` (fallback: same-SHA upload)
  so no bytes cross the wire.

## Exclusion verdicts

`hsync_common/ignore.py::IgnoreMatcher.explain` returns an
`ExclusionReason` (`kind`: `internal`/`default`/`hsyncignore`/`extra`; 1-based
`line` only for `hsyncignore`); a synchronised path has no reason. The line is
mapped back from pathspec's `CheckResult.index` through the provenance table
published with the spec (`hsync_common/ignore.py::_CompiledSpec`; comment/blank
lines consume an index but never match). Consumer: hsync-desktop only; engines
still call `matches`.

## Causal versions (ADR-0022/0023)

- `FileVersion` (persisted, has `base_hash`) vs `VersionInfo` (wire, in
  `FileDict["version"]`, no `base_hash`: the content hash is the enclosing
  `sha256sum`). `parse_version_info` tolerantly drops malformed payloads; a
  missing `corrected_mtime` parses as 0 (unknown ⇒ hash fallback).
- `SyncStateStore.record_local_edit` marks this node's own edit as unconfirmed
  (`synced_hash`, table `unconfirmed_edits`); `record` and `confirm` end that.
  The ancestor to compare with is `confirmed_hash(entry)`, not `base_hash`.
- `resolve_three_way`: content identity first, then causal dominance, then the
  **corrected-mtime tie-break** (higher wins; a missing side or a tie falls back
  to highest SHA-256); **never raw wall clock**. A mtime difference within
  `mtime_uncertainty` is not an order.
- `SyncStateStore.load()` drops rows without a structurally valid `vclock`
  (never fabricates an empty clock): a corrupted row degrades entry-by-entry
  instead of crashing startup.
- Renames move the entry verbatim, **no clock tick**
  (`hsync_common/models/version_store.py::SyncStateStore.move`, `::move_many` which
  clears all sources before writing destinations). Consumers: client
  `sync_state.move_base`, server `versions.move_version`.

## Tombstones (ADR-0003)

- Keys are hashed for privacy (`tombstone_key`, `relpath_in_bucket` in
  `hsync_common/models/_util.py`). `relpath_in_bucket` returns **`None`** for a
  path outside the bucket (never `""`, which would corrupt the root's causal
  state); callers skip `None`/`""`.
- **Causal record**: the marker inherits the stored clock and is ticked by the
  deleter cid — a deletion is an operation in the same causal history as edits.
  `record_many_by_key` raises the installation counter once per batch.
- **Causal merge** (`tombstone_merge_decision`): dominance decides; true
  concurrency uses a deterministic content tie-break (hash → version_id →
  origin_cid); **`ts` never decides**.
- TTL prune (`TOMBSTONE_TTL_DAYS_DEFAULT`) is a **storage bound only**;
  correctness does not depend on it.
- **Strict wire validation** (`hsync_common/models/tombstone.py::_sanitize_entry`):
  sha256-hex keys, bounded `ts` (≤ now + `TOMBSTONE_MAX_CLOCK_SKEW_SECONDS`),
  strict `parse_vclock` (bounded size, `bool` rejected, valid cids), store capped
  at `TOMBSTONE_MAX_ENTRIES` — anti-poisoning for p2p gossip. An entry without a
  valid clock is dropped, never loaded with a fabricated one. `ts` is
  type-hardened (`bool`, non-finite floats from JSON `Infinity`/`NaN`).
- Parity: `causal-tombstone-scenarios` is generated from
  `tombstone_merge_decision` (never hand-written); Android replays it.

## Trash & history records (ADR-0056/0057)

- Trash = device-local record of a deletion this node applied
  (`<trash root>/<folder id>/<entry id>/entry.json` + `payload/<relpath>`); it is
  **not a wire model** (the deletion still travels as a tombstone). Entry ids
  order by creation. History is the server counterpart with a distinct identity
  (`reason` = `overwrite`/`delete`, under `<state dir>/history/<bucket>/`).
- One shared vocabulary for relpath safety, payload containment and the common
  fields lives in `hsync_common/models/_util.py` (`is_safe_relpath`,
  `entry_payload_path`, `BlobRecord`, `parse_blob_record`) so the two parsers
  cannot accept different shapes; both stores mint ids with
  `hsync_common/models/trash.py::mint_entry_id`. A damaged/hand-edited entry parses as absent.
- `hsync_common/models/trash.py::trash_root_inside_folder`: a trash root inside
  the synced folder would be uploaded to every peer, so the client refuses it at
  startup and when building a cycle's store.
- A sweep discards a record whose payload is missing or wrong-sized (crash
  between record and move).
- Cross-language half: `build_trash_contract` publishes the `trash-contract`
  fixture (id patterns, restore vocabulary, tree-park caps, sweep rule
  `plan_trash_sweep` with `prune_cases`); the client applies the plan instead of
  re-deriving it and Android asserts its copy against the fixture.
- Bounds and the shared `TrashSettings` policy: `hsync_common/models/trash.py::resolve_trash_settings`,
  defaults in `hsync_common/defaults.py` (see [utilities](modules/utilities.md)).

## State DB (ADR-0025)

- One SQLite DB per state dir, keyed by the folder UUID from `.hsyncfolder`;
  `hsync_common/models/sqlstore.py::StateDb` is the open + PRAGMA + transaction
  recipe (WAL, `auto_vacuum=INCREMENTAL`); `hsync_common/models/state_maintenance.py::vacuum_state_dbs`
  is the best-effort vacuum pass of the client and the server.
- `transaction()` joins an open transaction, otherwise a failed `BEGIN IMMEDIATE`
  propagates and any exception rolls back. `ensure_bucket_id` re-checks inside
  `BEGIN IMMEDIATE`, so concurrent first use binds one UUID.
- `CausalStoreBase.save` writes the `folders` row inside its transaction (one
  fsync per save). `get_state_db` caches one connection per path (thread-safe);
  `close_state_db` must precede moving the file; `remove_state_db` also deletes
  `SQLITE_SIDECAR_SUFFIXES`.
- `forget_bucket` drops a server bucket's binding and `folders` row (cascade
  removes versions/tombstones, `counters` stay) so a re-created bucket gets a
  fresh UUID; `reset_folder` clears one folder's versions+unconfirmed edits+tombstones (`hsync state
  reset`).
- The installation-wide `counters` table backs the monotonic clock floor
  (ADR-0022 §6): writes only **raise** a value. `StateDb._counter_floors` caches
  the last committed value and is noted only *outside* a transaction (a raise
  inside one may roll back).

## Time & presence

- `TimeSyncReply` (`GET /api/v1/time`, shared by server and p2p master):
  `reference` is a `WireReference`, strictly smaller than the store's
  `hsync_common/clock.py::ClockSource` — `MASTER` names a consumer that adopted a
  peer's clock and is **not representable on the wire**. `uncertainty_s`/`age_s`
  are present exactly for a measured anchor; `local` carries no measurement.
- `GroupPresence` is the authoritative roster (counts derive from it); no
  transfer paths or rates travel in it. `DevicePresence.label` is the declared
  device name, or `hsync_common/ids.py::short_cid` when it is unknown.

## Delta wire models

- Shapes: `BlockSignature`, `DeltaOp`, `DeltaInstructions`, `DeltaApplyMetadata`
  (incl. `payload_size`, the literal payload's wire bytes both ends report
  progress on); response bodies via `delta_signatures_payload` /
  `delta_download_payload`, shared by server and p2p master so REST and p2p
  envelopes cannot drift.
- All peer payloads go through the `sanitize_*` / `parse_op_payload` helpers
  (reject malformed shapes; poisoning guard). `parse_delta_apply_instructions`
  validates in a fixed order (digests, `new_size`, `payload_size`, `ops`; ints
  reject `bool`) and raises `InvalidDeltaMetadata` with the first invalid `field`;
  both receivers (server REST, client master) map `field` to their own 400, and
  the Android master mirrors the order. They decode the whole `metadata` part with
  `hsync_common/models/delta.py::parse_delta_apply_request`, which leaves the `cid` and
  `permissions` policy to each of them.

## Serialization & protocol tie-in

`File`/`Dir`/`Symlink`/`Event` shapes are reflected into the WS and p2p schemas by
the builders in `hsync_common/protocol/schemas.py` (`_file_object`, `_dir_object`,
`_symlink_object`, `_event_message`): a model field change must regenerate the
contract artifacts — see [modules/protocol.md](modules/protocol.md).
