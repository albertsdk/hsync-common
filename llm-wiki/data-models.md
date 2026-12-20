# HSYNC Common Library — Data Models (`hsync_common/models/`)

Canonical sync types. All are plain dataclasses with a paired `TypedDict` for the
wire shape. Re-exported from `hsync_common/models/__init__.py`.

## Types

| Type | Location | Wire dict | Notes |
| ---- | -------- | --------- | ----- |
| `File` | `hsync_common/models/file.py::File` | `FileDict` (`hsync_common/models/file.py::FileDict`) | sync metadata + content hash |
| `Dir` | `hsync_common/models/dir.py::Dir` | — | `path`, octal `permissions` |
| `Symlink` | `hsync_common/models/symlink.py::Symlink` | — | `filepath`, `target`, `name`, times |
| `Event` | `hsync_common/models/event.py::Event` | `EventDict` (`hsync_common/models/event.py::EventDict`) | FS change; `EventName` enum `hsync_common/models/event.py::EventName`; `is_valid_cid` wire validator `hsync_common/ids.py::is_valid_cid` |
| `SyncAction` | `hsync_common/models/sync_action.py::SyncAction` | — | decision; `SyncActionName` enum `hsync_common/models/sync_action.py::SyncActionName` |
| `TombstoneStore` | `hsync_common/models/tombstone_store.py::TombstoneStore` | `TombstoneEntry` (`hsync_common/models/tombstone.py::TombstoneEntry`) | causal deletion markers (vclock merge); SQLite-backed; re-exported from `models/tombstone.py`; inherits `CausalStoreBase` (`hsync_common/models/_store_base.py::CausalStoreBase`); record/clear glue shared by both hubs: `record_deletion_marker` (`hsync_common/models/tombstone_store.py::record_deletion_marker`) / `clear_deletion_marker` (`hsync_common/models/tombstone_store.py::clear_deletion_marker`) |
| `SyncStateStore` / `FileVersion` | `hsync_common/models/version_store.py::SyncStateStore` / `hsync_common/models/version.py::FileVersion` | `FileVersion` TypedDict | 3-way merge state; SQLite-backed; `SyncStateStore` re-exported from `models/version.py`; inherits `CausalStoreBase` |
| `PerKeyStores` | `models/store_registry.py::PerKeyStores` | — | fork/thread-safe memoized store cache; consumers: client `SyncStateStore`/`TombstoneStore` caches and server per-bucket stores; `evict(key)` drops one cached store (its lock survives) for server bucket deletion |
| `StateDb` | `models/sqlstore.py::StateDb` | — | per-folder SQLite DB (ADR-0025); `open_sqlite_connection`/`apply_sqlite_pragmas`/`sqlite_transaction` are the shared open+PRAGMA+transaction recipe (client inventory uses them; the server auth store uses `sqlite_transaction`); `auto_vacuum=INCREMENTAL`; `vacuum()` / `incremental_vacuum(pages)` + `vacuum_state_db` / `incremental_vacuum_state_db` maintenance helpers; `reset_folder(folder_id)` drops one folder's `versions`+`tombstones` in one transaction (used by `hsync state reset`) while keeping the `folders`/`buckets` rows; `forget_bucket(name)` drops a server bucket's binding and `folders` row (the cascade removes its versions/tombstones; `counters` stay) so a re-created bucket mints a fresh UUID; `ensure_bucket_id` re-checks and inserts inside `BEGIN IMMEDIATE`, so concurrent first use across processes binds one UUID; `transaction()` joins a transaction already open on the connection and otherwise lets a failed `BEGIN IMMEDIATE` (busy timeout) propagate, rolling back on any exception; `models/_store_base.py::CausalStoreBase.save` writes the `folders` row inside its transaction (one fsync per save); `get_state_db` caches one connection per DB path behind a lock (thread-safe first use), `close_state_db` closes one of them (before its file is moved), `remove_state_db` closes it and deletes the file plus `SQLITE_SIDECAR_SUFFIXES`, and `reset_state_db_cache` closes them all; the installation-wide `counters(name, value)` table backs the monotonic clock floor (ADR-0022 §6) through `next_counter(name)` (atomic reserve), `raise_counter(name, value)` and `counter(name)`; every write to that table only raises a value, so each `StateDb` keeps the last committed value it saw per counter (`StateDb._counter_floors`, noted by `models/sqlstore.py::StateDb._note_counter_floor` only outside a transaction, since a raise inside one may be rolled back) and `raise_counter` skips the upsert a covered value would make a no-op — the stored value is the same, one write transaction per re-recorded clock is saved |
| folder marker | `models/folder.py` | — | `.hsyncfolder` UUIDv4 + `default_state_dir` / `state_path` (state-dir layout shared by client and rendezvous) |
| `TimeSyncReply` | `hsync_common/models/time.py::TimeSyncReply` | wire dict (`to_wire`) | body of `GET /api/v1/time` shared by the sync server and the p2p master: `timestamp`, `reference` (`WireReference` — its own wire vocabulary, no `master`), `uncertainty_s`, `age_s` (both present exactly for a measured anchor). `local` is the serving node's own clock basis and carries no measurement. `parse_time_sync_reply` validates an inbound body, and `time_sync_reply_schema` (`hsync_common/models/time.py::time_sync_reply_schema`) publishes the JSON Schema the server attaches to its OpenAPI snapshot |
| `WireReference` | `hsync_common/models/time.py::WireReference` | `StrEnum` | what a `/api/v1/time` reply may name as its own anchor (`server`/`local`/`ntp`/`rendezvous`); strictly smaller than the store's `ClockSource` (`hsync_common/clock.py::ClockSource`), whose `MASTER` names a consumer that adopted a peer's clock and is therefore not representable on the wire. `LOCAL` is a serving node's own clock basis. Values match `ClockSource` one-to-one |
| `GroupPresence` | `hsync_common/models/presence.py::GroupPresence` | wire dict / `group_presence` UI event | authoritative p2p roster: authority CID/instance, generation/revision, devices with independent connection/activity/inventory axes, bounded offline grace. Counts derive from the roster; no transfer paths or rates travel in it |
| `DevicePresence` | `hsync_common/models/presence.py::DevicePresence` | dataclass | one roster entry: CID/label/role, connection, activity, inventory, last seen and optional backlog |

## File

- Attributes: `filepath, name, ctime, mtime, size, sha256sum, permissions`
  (constructor `models/file.py`); `filepath` is a required `str`, like
  `Symlink.filepath` (`name` is `None` only for an empty path). `permissions` is an **octal string**
  (e.g. `"644"`), produced via `permissions.canonical_permissions`
  (`File.get`/`Dir.get`, see utilities).
- SHA-256 cache keyed by `(file_path, content_identity)`: `_get_cached_sha256`
  (`models/file.py`), `_set_cached_sha256`, invalidation
  `invalidate_sha256_cache`, full clear `clear_sha256_cache`. The cache-only
  lookup `hsync_common/models/file.py::File.get_cached` (one `stat`, never an
  `open`; shares `File._cached_from_stat` with `File.get`'s fast path) answers a
  current entry or `None`; consumer: the client scan
  (`hsync-client/hsync_client/sync/listings.py::get_files_local`). A stored entry is
  flat — `(sha256sum, *content_identity)` — so its arity is stable regardless of
  the filesystem. `content_identity` (`hsync_common/fs_identity.py::content_identity`)
  derives the fields from `profile_for` (`hsync_common/fs_profile.py::profile_for`):
  `(size, mtime_ns, ctime_ns)` on POSIX filesystems and network mounts, the file
  ID (`st_ino`) instead of `ctime_ns` on Windows NTFS/ReFS, and `(size, mtime_ns)`
  on FAT (see [modules/fs-profile.md](modules/fs-profile.md)). A hit requires the
  identity to match exactly, so any rewrite or replace the filesystem reports
  evicts the stale digest, and the cache stays safe to reuse **across sync
  cycles** (hsync-client keeps it for the process lifetime, so a continuous-mode
  resync re-hashes nothing unchanged; a one-shot run never clears it).
  **Thread-safe**: every access
  is serialized by `_sha256_cache_lock` (`models/file.py`), so multi-thread
  callers are legal by design — hsync-client scan/transfer pool threads and
  hsync-server worker threads (`asyncio.to_thread` offloads) both read the
  cache concurrently.
  **Host-provided cache**: `set_sha256_cache_provider` /
  `reset_sha256_cache_provider` (`models/file.py`) route the same four
  operations (get/set/invalidate/clear) to a cache the host already owns, taking
  the same `(path, identity)` / `(path, sha, identity)` arguments.
  Consumer: `hsync-server` (`hsync_server/hashes.py::register_sha256_cache_provider`),
  so `File.get` reads the preloaded server cache (`FILE_HASHES`, capped by
  `FILE_HASHES_MAX_SIZE`) instead of this LRU (`SHA256_CACHE_MAX_SIZE`) and the
  listing shares the startup preload. The client never installs one.
- `File.get` publishes a **coherent snapshot** (ADR-0063): one descriptor is
  opened, `fstat`-ed, hashed *from the descriptor*
  (`hsync_common/hashing.py::compute_sha256_stream`), and `fstat`-ed again;
  `size`/`mtime`/`ctime`/`permissions`/`sha256sum` all describe that one
  descriptor, and the pair is published only while
  `hsync_common/fs_identity.py::content_identity` is unchanged between the two
  `fstat`s. The digest is cached under the verified identity, and a cache hit is
  served after a single `stat` (no `open`) because a hit proves the path still
  carries the identity the digest was verified for. A file that keeps
  changing under the read is retried once
  (`hsync_common/models/file.py::_SNAPSHOT_MAX_ATTEMPTS`) and then reported as
  `None`, like a vanished file: the next scan/watcher event retries once the
  writer settles. A torn `(size, sha256sum)` pair is never published or cached —
  it would describe an entry that never existed on disk, which a consumer
  refuses as a version it cannot serve (`RemoteVersionChangedError` in
  `hsync-client`). An atomic replace is not an incoherence: the descriptor pins
  the inode, so the published pair is the previous complete version.
- `File.get` / `Dir.get` are **race-safe**: any `OSError` from
  open/hash/`fstat`/permission reads (file vanished mid-scan) degrades to `None`
  instead of aborting the sync cycle.
- Partial-download exclusion: `is_partial_file` (`hsync_common/models/file.py::is_partial_file`) matches the
  `PARTIAL_DOWNLOAD_SUFFIX = ".part"` constant (`hsync_common/constants.py::PARTIAL_DOWNLOAD_SUFFIX`); applied in
  the ignore matcher (`hsync_common.ignore.IgnoreMatcher`).
- Hidden detection: `is_hidden_file` (`hsync_common/models/file.py::is_hidden_file`).

## Exclusion verdicts (`hsync_common/ignore.py::ExclusionReason`)

- `ExclusionReason(kind, pattern, line)` — frozen dataclass returned by
  `IgnoreMatcher.explain` (`hsync_common/ignore.py::IgnoreMatcher.explain`): which
  layer excluded a path and, for a `.hsyncignore` rule, its 1-based line.
  `kind` is `internal` (engine-owned name, incl. the `.part` suffix that
  `is_internal_name` folds in), `default` (a built-in pattern), `hsyncignore` or
  `extra` (a programmatic pattern). A synchronised path has **no** reason.
- The `line` is only meaningful for `hsyncignore`: `reload` records provenance
  per rule line (`_CompiledSpec`, `hsync_common/ignore.py::_CompiledSpec`) and
  `explain` maps pathspec's `CheckResult.index` back through it; a comment or a
  blank line consumes an index but never matches (blank lines are dropped the
  same way `PathSpec.from_lines` drops them).
- Consumers: hsync-desktop only. The sync engines still call `matches`.

## Event / SyncAction

- `EventName` (`hsync_common/models/event.py::EventName`): `added, modified, renamed, deleted, symlink`.
- `is_valid_cid` (`hsync_common/ids.py::is_valid_cid`): strictly-alphanumeric client-ID check
  (`^[A-Za-z0-9]{21}$`) for peer-supplied client IDs — no `-`/`_`, so a cid
  always starts with a letter/digit (`fullmatch` — a trailing `\n` is rejected).
- `Event.__init__` normalizes src/dst paths **in place** (the caller's objects
  are rewritten). Stripping `localpath` is component-aware via
  `Path.relative_to`: a path merely sharing the string prefix (e.g. `/base2`
  vs `/base`) is kept verbatim instead of being mangled (`2/x`).
- `SyncActionName` (`hsync_common/models/sync_action.py::SyncActionName`): `download, upload, delete,
  delete_remote, upload_symlink, download_symlink, nothing`. The two
  symlink actions replicate the LINK STRUCTURALLY (pair path+target) during
  the full-sync reconcile — never file content; they are transport-agnostic
  (server `/symlinks` and p2p master share the same surface).
- `SyncAction.to_dict` (`hsync_common/models/sync_action.py::SyncAction.to_dict`) serializes
  `file, name, timedelta, conflict, tombstone_confirmed, permissions_only` —
  `conflict` is the "preserve the local copy first" signal; `tombstone_confirmed`
  marks a delete backed by a matching deletion marker (mass-deletion guard
  exemption); `permissions_only` marks an upload whose content hash already
  matches the peer (only permissions changed): the transfer layer resolves it
  through the metadata-only `PATCH …/files/permissions` surface (falling back
  to the same-SHA upload branch) so no bytes cross the wire.

## TombstoneStore (causal deletion markers)

- Key derivation hashed for privacy: `tombstone_key`/`relpath_in_bucket`
  live in `models/_util.py` and are re-exported from `models/tombstone.py`.
  `relpath_in_bucket` returns **`None`** for a path outside the bucket
  (component-aware `relative_to`; a sibling-prefix path like `/base2/x` vs
  `/base` is never mangled), never the bucket-root identity `""`: mapping an
  outside path to `tombstone_key("")` would corrupt the root's causal state.
  Callers skip `None`/`""` relpaths (`if not relpath`).
- `TombstoneEntry`: `{sha256: str|None, version_id: str, origin_cid: str|None,
  ts: int, vclock: dict[str,int]}` (`hsync_common/models/tombstone.py::TombstoneEntry`).
- **Causal record** (`record`/`record_by_key`): the marker inherits the stored
  version clock for the path (`prev_vclock`) and is ticked by the deleter cid
  (`tick_vclock`) — the deletion is an operation in the same causal history as
  edits (ADR-0003). Without an origin cid the inherited clock is recorded
  un-ticked.
- **Batched record** (`record_many_by_key`): records many markers with a single
  installation counter raise (to the batch maximum) instead of one per marker —
  the same markers and floor as `record_by_key` per item, but one `raise_counter`
  SQLite write for the whole batch (used by the client offline-deletion mint).
- **Causal merge** (`merge`, pure decision in `tombstone_merge_decision`,
  `hsync_common/models/tombstone.py::tombstone_merge_decision`): dominance decides `adopt`/`keep`
  (`compare_vclocks`); true concurrency resolves via deterministic content
  tie-break (content hash → version_id → origin_cid); **`ts` never decides**.
- TTL GC via `prune()` bounded by `TOMBSTONE_TTL_DAYS_DEFAULT = 90`
  (`hsync_common/models/tombstone.py::TOMBSTONE_TTL_DAYS_DEFAULT`) — a **storage bound only**, correctness does not
  depend on it.
- **Sync trash** (`hsync_common/models/trash.py::TrashEntry`, ADR-0056): the
  device-local record of one deletion this node applied —
  `{relpath, sha256, size, mtime_ns, mode, deleted_at, origin, cid, bucket}`
  inside `<trash root>/<folder id>/<entry id>/entry.json`, with the bytes under
  `payload/<relpath>`. The entry id is `<unix seconds>-<hex>`, the hex starting
  with a nanosecond field, so entries order by creation even for two deletions of
  one path inside the same second. It is not a wire model: the deletion itself
  still travels as a tombstone, and the store's bounds are
  `TRASH_RETENTION_DAYS_DEFAULT` / `TRASH_QUOTA_PERCENT_DEFAULT` /
  `TRASH_QUOTA_FLOOR_MB_DEFAULT` (`hsync_common/defaults.py`).
  `TrashSettings` / `resolve_trash_settings` (`hsync_common/models/trash.py::resolve_trash_settings`)
  are the shared enabled/retention/budget policy: the client adapter and the
  desktop settings read the same `HSYNC_TRASH_*` vocabulary and bounds. Validation
  (`parse_trash_entry`, `is_safe_relpath`) treats a damaged or hand-edited entry
  as absent, so nothing outside the store can be reached through it. The record
  vocabulary the trash shares with the history — relpath safety
  (`is_safe_relpath`), payload containment (`entry_payload_path`, re-exported as
  `models/trash.py::entry_payload_path` / `history_entry_payload_path`) and the
  `entry.json` field coercions (`as_str_field` / `as_int_field`) — has one
  definition in `hsync_common/models/_util.py` (`hsync_common/models/_util.py::is_safe_relpath`,
  `hsync_common/models/_util.py::entry_payload_path`, `hsync_common/models/_util.py::as_str_field`,
  `hsync_common/models/_util.py::as_int_field`), so the two parsers cannot accept a
  different shape.
  `trash_root_inside_folder` (`hsync_common/models/trash.py::trash_root_inside_folder`)
  is the layout rule the store cannot recover from: a root inside the synced
  folder would be uploaded to every peer, so the client refuses it at startup and
  when it builds the cycle's store. The client's sweep discards a record whose
  payload is missing or whose size no longer matches `size` (a crash between the
  record and the move leaves nothing a restore could write back).
  The cross-language half of the contract lives in the same module and is
  published as the `trash-contract` fixture
  (`hsync_common/models/trash.py::build_trash_contract`): the id patterns, the
  restore vocabulary (`TRASH_RESTORE_STATUSES`, `TRASH_UNRECOVERABLE_RESTORE`,
  `TRASH_RESTORE_ALL_STATUSES`), the tree park caps (`TREE_TRASH_MAX_FILES`,
  `TREE_TRASH_MAX_BYTES`), the sweep interval
  (`TRASH_SWEEP_INTERVAL_SECONDS`) and the sweep rule itself
  (`hsync_common/models/trash.py::plan_trash_sweep`, whose `prune_cases` in the
  fixture carry retention-window, eviction-order and tie-break outcomes). The
  client applies that plan instead of re-deriving it, and Android asserts its own
  copy against the fixture.
- **Server history** (`hsync_common/models/history.py::HistoryEntry`, ADR-0057):
  the server's counterpart of the trash, for the two losses a client cannot undo —
  an overwrite it accepted and a deletion it applied. Same shapes as the trash
  (one payload convention, shared safety helpers) with a **distinct identity**:
  `{relpath, sha256, size, mtime_ns, mode, recorded_at, reason, cid, bucket}`
  under `<state dir>/history/<bucket>/<entry id>/`, `reason` being `overwrite` or
  `delete`. Bounded by `HISTORY_RETENTION_DAYS_DEFAULT` /
  `HISTORY_QUOTA_PERCENT_DEFAULT` / `HISTORY_QUOTA_FLOOR_MB_DEFAULT`
  (`hsync_common/defaults.py`); `parse_history_entry` refuses an unknown reason
  and any unsafe path.
- Strict wire validation (`merge()`/`load()` via `_sanitize_entry`,
  `hsync_common/models/tombstone.py::_sanitize_entry`): keys and `sha256` must be sha256 hex (64),
  `ts` must be `0 < ts ≤ now + TOMBSTONE_MAX_CLOCK_SKEW_SECONDS` (300 s),
  the `vclock` must parse strictly (`parse_vclock`, `models/version.py`: dict, ≤
  `VCLOCK_MAX_ENTRIES` entries, non-negative int counters with `bool`
  rejected, valid cids only) — an entry without a valid clock is dropped,
  never loaded with a fabricated empty clock. Store capped at
  `TOMBSTONE_MAX_ENTRIES` (100 000) — anti-poisoning for p2p gossip payloads.
  Raw `ts` is also type-hardened: `bool` rejected outright, `int()` guarded
  against `OverflowError` from non-finite floats (JSON `Infinity`/`NaN` are
  accepted by `json.loads`).
- Cross-language parity: `protocol/fixtures.py` builds
  `causal-tombstone-scenarios` from `tombstone_merge_decision` (never
  hand-written); the committed JSON is replayed by the Android parity test.
- Persisted in the per-folder SQLite DB (`models/sqlstore.py`, ADR-0025), keyed
  by folder UUID from `.hsyncfolder` (`models/folder.py`). The wire
  payload (`to_payload`) is unchanged.   The store class lives in
  `hsync_common/models/tombstone_store.py::TombstoneStore` (re-exported from `models/tombstone.py`);
  shared persistence plumbing is `CausalStoreBase` (`hsync_common/models/_store_base.py::CausalStoreBase`).

## Version / causal merge

- `FileVersion` TypedDict (`hsync_common/models/version.py::FileVersion`) carries per-file `base_hash`,
  `version_id`, `origin_cid`, `ts` (informational), `corrected_mtime`
  (ADR-0023) and the causal `vclock` (`dict[str, int]` mapping node cid →
  logical counter).
- `VersionInfo` TypedDict is the wire form (carried in `FileDict["version"]`):
  `vclock`, `version_id`, `origin_cid`, `ts`, `corrected_mtime` — no
  `base_hash` (the content hash is the enclosing `sha256sum`).
  `parse_version_info` tolerantly drops malformed payloads; an absent/malformed
  `corrected_mtime` parses as 0 (unknown ⇒ hash fallback).
- Vector-clock ops: `compare_vclocks` (`VClockOrder`), `tick_vclock`,
  `merge_vclocks`.
- Core resolver: `resolve_three_way(local_hash, local_vclock, remote_hash,
  remote_vclock, base_hash, *, local_corrected_mtime=0,
  remote_corrected_mtime=0)` — content identity first, then causal dominance,
  then the **corrected-mtime tie-break** (higher corrected_mtime wins the path;
  a missing side or a tie falls back to highest SHA-256); never raw wall clock
  ([ADR-0022](../docs/internal/adr/0022-causal-vector-clock-conflict-model.md),
  [ADR-0023](../docs/internal/adr/0023-corrected-mtime-tie-break.md)).
- `SyncDecision`: `in_sync`, `upload`, `download`, `conflict_upload`,
  `conflict_download` (tie-break loser preserved as a conflicted copy).
- Version-id minting: `new_version_id` (`_VERSION_ID_BYTES = 16`).
- `SyncStateStore` persists per-file versions for the next reconciliation in
  the per-folder SQLite DB (`models/sqlstore.py`, ADR-0025), keyed by folder UUID
  (`models/folder.py`). Constructor is `db_path=` + `folder_id=`;
  method semantics (`record`/`clear`/`retain`/`get`/`load`/`save`) are
  unchanged. The model is strictly causal: `load()` drops rows without a
  structurally valid `vclock` (no fabricated empty clocks) — a corrupted row
  degrades entry-by-entry instead of crashing startup. `corrected_mtime` is
  persisted alongside and defaulted to 0 when NULL.   The store class lives in
  `hsync_common/models/version_store.py::SyncStateStore` (re-exported from `models/version.py`);
  shared persistence plumbing is `CausalStoreBase` (`hsync_common/models/_store_base.py::CausalStoreBase`).
  Renames move the entry verbatim (no clock tick) through
  `SyncStateStore.move` (`hsync_common/models/version_store.py::SyncStateStore.move`)
  and the batch `move_many` (`hsync_common/models/version_store.py::SyncStateStore.move_many`),
  which clears all sources before writing destinations. Consumers: client
  `sync_state.move_base` and server `versions.move_version` /
  `move_version_prefix`.

## Delta Transfer Models (`models/delta.py`)

Wire models for rsync-style delta transfer (block-level sync):

- `BlockSignature` / `BlockSignatureDict` (`hsync_common/models/delta.py::BlockSignature`): signature of a
  single base-file block (index, offset, length, weak Adler32, strong SHA-256)
- `DeltaOp` / `DeltaOpDict` (`hsync_common/models/delta.py::DeltaOp`): reconstruction operation
  (copy from base or data from literal payload)
- `DeltaInstructions` / `DeltaInstructionsDict` (`hsync_common/models/delta.py::DeltaInstructions`): ordered
  operations to rebuild the new file from base + literals
- `DeltaApplyMetadata` / `DeltaApplyMetadataDict` (`hsync_common/models/delta.py::DeltaApplyMetadata`):
  metadata for POST /delta/apply (upload delta) — includes cid, base/new SHA-256,
  new_size, block_size, compressed flag, `payload_size` (the literal payload's
  wire bytes, the total both ends report progress on), ops, optional
  mtime/permissions
- Response bodies are built by `delta_signatures_payload`
  (`hsync_common/models/delta.py::delta_signatures_payload`) and `delta_download_payload`
  (`hsync_common/models/delta.py::delta_download_payload`), typed as `DeltaSignaturesDict`
  (`hsync_common/models/delta.py::DeltaSignaturesDict`) and `DeltaDownloadDict`
  (`hsync_common/models/delta.py::DeltaDownloadDict`; the nested
  `DeltaDownloadInstructionsDict` carries only `new_size` + `ops`, since the
  hash and block size are response-level). Consumers: server delta endpoints and
  the client P2P master, so the REST and P2P envelopes cannot drift.

Sanitizers: `sanitize_block_signature` (`hsync_common/models/delta.py::sanitize_block_signature`),
`sanitize_delta_op` (`hsync_common/models/delta.py::sanitize_delta_op`),
`sanitize_signature_list` (`hsync_common/models/delta.py::sanitize_signature_list`),
`sanitize_op_list` (`hsync_common/models/delta.py::sanitize_op_list`),
`parse_op_payload` (`hsync_common/models/delta.py::parse_op_payload`) — validate
untrusted payloads from peers, rejecting malformed shapes to prevent crashes
or poisoning. `parse_op_payload` additionally builds the executable `DeltaOp`
models, so both delta receivers (client download and P2P delta-apply) decode the
wire shape through one function instead of a per-module comprehension.
`parse_delta_apply_instructions` (`hsync_common/models/delta.py::parse_delta_apply_instructions`)
validates the rebuild instructions of a delta-apply metadata part (both SHA-256
digests, `new_size`, `payload_size`, `ops`, in that order; integers reject `bool`)
into `DeltaApplyInstructions` (`hsync_common/models/delta.py::DeltaApplyInstructions`),
raising `InvalidDeltaMetadata` (`hsync_common/models/delta.py::InvalidDeltaMetadata`)
with the first invalid `field`. Both delta-apply receivers — the server REST
endpoint and the client P2P master — call it and map `field` to their own 400
wording, so the rule cannot diverge between them (the Android master mirrors the
same order).

Policy resolution: `resolve_trust_policy`
(`hsync_common/protocol/tls_trust.py::resolve_trust_policy`) — the flag/env precedence shared
by every pinned transport (rendezvous, P2P master, sync server). Only the fallback
(`ask` vs `chain`) and the env source are transport-specific, so a new precedence
rule is implemented once. `evaluate_tls_trust` remains the pure decision.

## Serialization & protocol tie-in

`File`/`Dir`/`Symlink`/`Event` shapes are reflected into the WS and p2p JSON
Schemas by the builders in `protocol/schemas.py` (`_file_object`
`hsync_common/protocol/schemas.py::_file_object`, `_dir_object`
`hsync_common/protocol/schemas.py::_dir_object`, `_symlink_object`
`hsync_common/protocol/schemas.py::_symlink_object`, `_event_message`
`hsync_common/protocol/schemas.py::_event_message`), so a
model field change must regenerate the contract artifacts (see
[modules/protocol.md](modules/protocol.md)).

> Human-readable attribute tables and narrative: `../docs/models.md` and
> `../docs/internal/architecture.md` (Models).
