# ADR 0025 — SQLite external state store

- **Status:** Accepted
- **Date:** 2026-08-18

## Context

Every peer must persist causal version metadata (ADR-0022) and deletion markers
(ADR-0003) for every path it tracks. The store has to be crash-safe, cost O(1)
per mutation rather than rewriting the whole map, and stay bounded in memory and
disk as peers multiply (each ``vclock`` holds up to 256 entries). It is local
persistence only: the wire carries its own JSON ``vclock`` / ``version`` dicts.

Alternatives considered:

| Option | Verdict |
|---|---|
| JSON side-car in the bucket | No WAL, no checksums, no lock of its own; O(N) per flush; crash-unsafe beyond the rename; engine files inside user data |
| SQLite co-located in the bucket | ACID, but WAL/SHM artifacts inside user data, copy-consistency risk, exotic-FS failures |
| Native KV (LevelDB / RocksDB / LMDB) | Native deps and operational burden with no benefit for this workload |
| External SQLite + folder-ID marker (Syncthing model) | **Chosen**: WAL+FULL on the system FS, zero engine artifacts in user data, same shape on Python and Android |

Industry reference: Syncthing keeps a single external index and only a small
``.stfolder`` marker inside the folder; Dropbox/Nextcloud journals live
outside user folders.

## Decision

We will persist causal versions and tombstones in **SQLite databases stored
outside the synced bucket**, keyed by a **folder UUID** recorded in a small
marker file inside the bucket. The Python client keeps one DB per folder under
its device directory plus a small per-device index; the server keeps one DB per
bucket plus a global auth DB; Android keeps a single DB for all folders. A
process-wide ``HSYNC_STATE_DB`` override collapses the Python layout to a single
DB for that process (used by tests and manual isolation).

### Storage locations

| Platform | DB location | Marker in bucket |
|---|---|---|
| Client / p2p master (Python) | ``<device_dir>/syncstate/<folder_uuid>.db`` (``<device_dir>`` = ``$HSYNC_DEVICE_DIR`` or ``$XDG_STATE_HOME/hsync/device``); ``<device_dir>/syncstate/index.db`` maps ``canonical_path`` → UUID for re-anchoring | ``.hsyncfolder`` (UUIDv4 text + newline) |
| Server (Python) | ``{state_dir}/server/<bucket>.db`` (``get_state_dir()``; env ``HSYNC_STATE_DIR``); ``{state_dir}/server/_auth.db`` (global auth; the leading ``_`` keeps it outside the bucket-name space) | none; the file is named by the (validated) bucket name |
| Android | ``<filesDir>/syncstate.db`` (all folders, rows keyed by folder UUID) | same ``.hsyncfolder`` marker (SAF/path) |

``HSYNC_STATE_DB``, when set, is the whole DB path for that process (client or
server): the per-folder / per-bucket / index files are not opened. This keeps a
single-file mode available for tests and manual isolation without re-deriving
the layout.

### Schema

The DBs share the tables ``folders`` (the client index DB holds only this
mapping), ``buckets`` (server), ``versions`` / ``tombstones`` keyed by
``folder_id``, ``unconfirmed_edits`` (the last agreed content hash of every
version no other replica has confirmed, ADR-0022 §1), and ``counters`` (the installation-wide clock floor of ADR-0022
§6). ``vclock`` is a JSON string validated by the shared parsers
(``parse_version_info`` / ``parse_vclock`` in Python; ``parseStoredVclock`` on
Android). ``ts`` and ``corrected_mtime`` are ``REAL`` so int|float JSON parity
is preserved. Version and tombstone
keys are the ``tombstone_key(relpath)`` hashes (privacy-preserving, shared with
Android).

### Folder ID lifecycle

1. First run: no marker → generate UUIDv4, write atomically (tmp+rename),
   create ``<device_dir>/syncstate/<uuid>.db`` and record the
   ``canonical_path`` in the per-device index.
2. Normal run: read marker → open ``<device_dir>/syncstate/<uuid>.db`` (state
   re-anchors across rename/move because the marker travels with the folder).
3. Copied directory (duplicated marker, both paths still exist): treat the
   copy as a new folder (new UUID, new DB, full rescan). Content identity is
   preserved by hashes and ``_conflicted_copy_``.
4. Marker missing, index has the path: re-anchor only when the folder tracks no
   state (no ``versions`` row). A dummy mount point left behind by an unmounted
   drive looks exactly like this, so writing the marker back there would reopen
   the old DB against an empty directory and turn every tracked path into an
   offline deletion (ADR-0015). The folder therefore stays **unavailable**: no
   cycle, preview or serving pass runs until the marker returns (the drive is
   remounted) or ``hsync state reset`` clears the merge bases, after which the
   re-anchor is safe. The check reads the marker on disk every cycle because the
   resolved folder is memoized per process and cannot see an unmount. If the path
   is unknown, treat as new. A corrupt index fails closed (a new UUID is
   minted); do not guess by similarity.
5. Server: one DB per bucket named by the bucket; the UUID is minted at first
   bucket access and stored in that file's ``buckets`` table; never written
   into served bucket dirs.

### Transactions and PRAGMA

- ``sqlite3`` with ``isolation_level=None`` (autocommit); one statement per
  logical mutation. A sync-cycle ``flush()`` wraps pending writes in
  ``BEGIN IMMEDIATE … COMMIT``. Realtime single-row flushes (p2p delete)
  are one statement + commit.
- ``journal_mode=WAL``, ``synchronous=FULL``, ``busy_timeout=5000``,
  ``foreign_keys=ON``, ``auto_vacuum=INCREMENTAL``, ``user_version`` set from
  ``SCHEMA_USER_VERSION``. WAL probe falls back to ``journal_mode=DELETE`` on
  filesystems that reject WAL.
- Pruning deletes rows by key in bounded chunks, so SQLite's parameter limit is
  never hit.

### Maintenance

Row pruning (``retain`` and tombstone TTL) deletes rows but the freed pages
would linger in the file without auto-vacuum. ``auto_vacuum=INCREMENTAL`` is
set before the schema is created, and the freed space is reclaimed by:

- **Incremental vacuum** — ``StateDb.incremental_vacuum(pages)`` (and the
  best-effort ``incremental_vacuum_state_db`` / ``vacuum_state_db`` /
  ``state_db_freelist_count`` module helpers in ``models/sqlstore.py``, run over
  a set of DBs by ``models/state_maintenance.py``) removes
  up to *pages* free pages per call in place (no-op for ``pages <= 0``). The
  client invokes it throttled at the end of every sync cycle; the server runs
  it from a periodic background task
  (``hsync-server/hsync_server/state_maintenance.py``).
- **Full VACUUM at process boundaries** — ``StateDb.vacuum()`` rebuilds the
  file (autocommit, no in-flight statements). The server runs it at startup
  and graceful shutdown; the client at shutdown
  (``hsync-client/hsync_client/state/maintenance.py``). The server's startup
  VACUUM is **gated on the freelist size** (``state_db_freelist_count``) so a
  clean restart — whose shutdown VACUUM already reclaimed to zero — skips the
  redundant rebuild. The server is a single process per state directory, so the
  boundary VACUUM has no concurrent runner.

The cadence is a single policy in ``models/sqlstore.py``
(``INCREMENTAL_VACUUM_INTERVAL_S`` / ``INCREMENTAL_VACUUM_PAGES``); pruning
correctness never depends on it (space reclamation is purely a storage bound).

### Wire hardening

``.hsyncfolder`` is in ``INTERNAL_FILENAMES`` and must never be
accepted from the wire; ``.hsyncstate`` / ``.hsynctombstones`` are reserved
internal names, rejected the same way.

### Governed code

- ``hsync_common/constants.py`` — ``HSYNCFOLDER_FILENAME``,
  ``HSYNC_STATE_DIR_ENV``, ``SYNCSTATE_DIRNAME``,
  ``STATE_INDEX_DB_FILENAME``, ``AUTH_DB_FILENAME``
- ``hsync_common/models/folder.py`` — marker + state-dir helpers
- ``hsync_common/models/sqlstore.py`` — connection, schema, statements
- ``hsync_common/models/version_store.py`` — ``SyncStateStore`` SQLite backend (re-exported from ``models/version.py``)
- ``hsync_common/models/tombstone_store.py`` — ``TombstoneStore`` SQLite backend (re-exported from ``models/tombstone.py``)
- ``hsync_common/path_validation.py`` — ``INTERNAL_FILENAMES``
- Consumers: ``hsync-client`` ``sync_state.py`` / ``tombstones.py``,
  ``hsync-server`` ``versions.py`` / ``tombstones.py`` / ``config.py``,
  ``hsync-android`` ``SyncStateManager`` / ``Tombstones.kt``

## Consequences

- Crash-safety is SQLite ACID on the system filesystem; copying a bucket
  copies only user data and the marker.
- An unmarked folder unknown to the index is treated as new (full rescan):
  content converges by hash and conflict copies are preserved.
- Client, server and Android share the schema through their own wrappers, and the
  causal algorithms of ADR-0003 / ADR-0016 / ADR-0022 are independent of it.
