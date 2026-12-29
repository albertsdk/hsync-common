# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Shared SQLite backend for causal version and tombstone persistence.

One SQLite database per folder (client) or per bucket (server) holds the
versions and tombstones, keyed by ``folder_id`` (ADR-0025). Connections use
autocommit; callers wrap a sync-cycle flush in :meth:`StateDb.begin_immediate`
/ :meth:`StateDb.commit`. WAL is preferred; filesystems that reject it fall
back to ``DELETE`` journal mode.

Consumers: ``hsync-common`` (``SyncStateStore``, ``TombstoneStore``),
``hsync-client`` and ``hsync-server`` (shared DB handle per installation).
Android mirrors the schema in ``SQLiteOpenHelper``, not this module.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from hsync_common.fs import make_private_dirs

__all__ = [
    "INCREMENTAL_VACUUM_INTERVAL_S",
    "INCREMENTAL_VACUUM_PAGES",
    "SCHEMA_USER_VERSION",
    "SQLITE_SIDECAR_SUFFIXES",
    "StateDb",
    "apply_sqlite_pragmas",
    "close_state_db",
    "get_state_db",
    "incremental_vacuum_state_db",
    "open_sqlite_connection",
    "open_state_db",
    "remove_state_db",
    "reset_state_db_cache",
    "sqlite_transaction",
    "state_db_freelist_count",
    "vacuum_state_db",
]

_db_cache: dict[str, StateDb] = {}
# Guards cache population: two workers opening the same file concurrently must
# share one StateDb. Without it both can see an empty slot, both open a
# connection, and the overwritten one is never closed (leaked handle).
_db_cache_lock = threading.Lock()

SCHEMA_USER_VERSION = 2

# Periodic maintenance cadence for the installation DB (ADR-0025). The
# ``retain``/tombstone-TTL pruning deletes rows but, without auto-vacuum, the
# freed pages stay in the file; consumers reclaim them incrementally at this
# cadence and with a full VACUUM at process boundaries. Consumers:
# ``hsync-client`` (end of sync cycle) and ``hsync-server`` (background task).
INCREMENTAL_VACUUM_INTERVAL_S = 3600.0
INCREMENTAL_VACUUM_PAGES = 1000

# Files SQLite keeps next to a database (WAL, shared-memory index, rollback
# journal). A DB moved or removed without them loses or corrupts committed
# data. Consumers: :func:`remove_state_db`, ``hsync-client`` (state quarantine).
SQLITE_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

# Keys per DELETE statement. Bounded so a large prune cannot exceed SQLite's
# statement-variable limit.
_DELETE_KEYS_CHUNK = 500

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS folders (
  folder_id      TEXT PRIMARY KEY,
  canonical_path TEXT NOT NULL,
  created_at     INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_folders_canonical_path ON folders(canonical_path);

CREATE TABLE IF NOT EXISTS buckets (
  bucket_name TEXT PRIMARY KEY,
  folder_id   TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS versions (
  folder_id TEXT NOT NULL REFERENCES folders(folder_id) ON DELETE CASCADE,
  key       TEXT NOT NULL,
  base_hash TEXT NOT NULL,
  version_id TEXT NOT NULL,
  origin_cid TEXT,
  ts        REAL NOT NULL,
  vclock    TEXT NOT NULL,
  corrected_mtime REAL,
  PRIMARY KEY (folder_id, key)
) WITHOUT ROWID;

-- Local edits no other replica has confirmed, with the content hash both sides
-- last agreed on ('' when there was none). A version without a row is confirmed.
CREATE TABLE IF NOT EXISTS unconfirmed_edits (
  folder_id   TEXT NOT NULL REFERENCES folders(folder_id) ON DELETE CASCADE,
  key         TEXT NOT NULL,
  synced_hash TEXT NOT NULL,
  PRIMARY KEY (folder_id, key)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS tombstones (
  folder_id  TEXT NOT NULL REFERENCES folders(folder_id) ON DELETE CASCADE,
  key        TEXT NOT NULL,
  sha256sum  TEXT,
  version_id TEXT NOT NULL,
  origin_cid TEXT,
  ts         REAL NOT NULL,
  vclock     TEXT NOT NULL,
  PRIMARY KEY (folder_id, key)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS counters (
  name  TEXT PRIMARY KEY,
  value INTEGER NOT NULL
);
"""


def apply_sqlite_pragmas(
    conn: sqlite3.Connection,
    *,
    timeout_ms: int = 5000,
    wal: str = "prefer",
    auto_vacuum: bool = False,
) -> None:
    """Apply the shared SQLite safety/locking PRAGMA set.

    ``wal`` is ``"prefer"`` (fall back to DELETE), ``"required"`` (raise when
    WAL cannot be enabled) or ``"off"``. ``auto_vacuum`` must be requested
    before the first table is created; it is stored in the database header.
    Consumers: :func:`open_state_db` and the client P2P inventory store.
    """
    conn.execute(f"PRAGMA busy_timeout={int(timeout_ms)}")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=FULL")
    if auto_vacuum:
        conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
    if wal == "off":
        return

    enabled = False
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        mode = conn.execute("PRAGMA journal_mode").fetchone()
        enabled = mode is not None and str(mode[0]).lower() == "wal"
    except sqlite3.Error:
        enabled = False
    if not enabled:
        if wal == "required":
            raise sqlite3.OperationalError("SQLite database could not enable WAL mode")
        conn.execute("PRAGMA journal_mode=DELETE")


def open_sqlite_connection(
    db_path: str | Path,
    *,
    timeout: float = 5.0,
    row_factory: type[sqlite3.Row] | None = None,
    wal: str = "prefer",
    auto_vacuum: bool = False,
) -> sqlite3.Connection:
    """Open a SQLite connection with the shared PRAGMA set.

    The handle is closed before propagating when setup fails, so a failed open
    never leaves an unclosed connection behind. Consumers: :func:`open_state_db`
    and the client P2P inventory store.
    """
    if str(db_path) == ":memory:":
        conn = sqlite3.connect(
            ":memory:", timeout=timeout, isolation_level=None, check_same_thread=False
        )
    else:
        path = Path(db_path)
        make_private_dirs(path.parent)
        conn = sqlite3.connect(
            str(path), timeout=timeout, isolation_level=None, check_same_thread=False
        )
    try:
        if row_factory is not None:
            conn.row_factory = row_factory
        apply_sqlite_pragmas(conn, wal=wal, auto_vacuum=auto_vacuum)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def sqlite_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Wrap *conn* in a reserved write transaction (``BEGIN IMMEDIATE``).

    Commits on clean exit and rolls back on any exception. Consumers: the
    client P2P inventory store and the server auth store.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def open_state_db(db_path: str | Path) -> sqlite3.Connection:
    """Open (or create) the installation DB with ADR-0025 PRAGMAs and schema.

    Consumers: :class:`StateDb` and tests that need a raw connection.
    """
    conn = open_sqlite_connection(db_path, row_factory=sqlite3.Row, auto_vacuum=True)
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.execute(f"PRAGMA user_version={SCHEMA_USER_VERSION}")
    except BaseException:
        conn.close()
        raise
    return conn


def get_state_db(db_path: str | Path) -> StateDb:
    """Return a cached :class:`StateDb` for *db_path* (one connection per file).

    ``:memory:`` is never cached: each caller gets an isolated database.
    Consumers: ``SyncStateStore``, ``TombstoneStore``, ``hsync-client`` /
    ``hsync-server`` wrappers.
    """
    if str(db_path) == ":memory:":
        return StateDb(db_path)
    key = str(Path(db_path).resolve())
    db = _db_cache.get(key)
    if db is not None:
        return db
    # Double-checked under the lock: concurrent first-use must not create (and
    # then overwrite, leaking) a second connection for the same file.
    with _db_cache_lock:
        db = _db_cache.get(key)
        if db is None:
            db = StateDb(db_path)
            _db_cache[key] = db
        return db


def reset_state_db_cache() -> None:
    """Close and drop every cached connection (tests; process teardown)."""
    with _db_cache_lock:
        for db in _db_cache.values():
            try:
                db.close()
            except sqlite3.Error:
                pass
        _db_cache.clear()


def close_state_db(db_path: str | Path) -> None:
    """Close and drop the cached connection for *db_path*, if any.

    Must run before the file is moved or removed: an open WAL connection
    checkpoints into, and deletes sidecars of, the path it was opened with.
    Consumers: :func:`remove_state_db`, ``hsync-client`` (state quarantine).
    """
    with _db_cache_lock:
        _close_cached(db_path)


def remove_state_db(db_path: str | Path) -> None:
    """Close *db_path*'s cached connection, then delete the file and sidecars.

    The cache lock is held throughout, so a concurrent :func:`get_state_db`
    cannot cache a connection to a file about to be unlinked.
    Consumers: ``hsync-server`` (bucket deletion drops the per-bucket DB).
    """
    with _db_cache_lock:
        _close_cached(db_path)
        for suffix in ("", *SQLITE_SIDECAR_SUFFIXES):
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def _close_cached(db_path: str | Path) -> None:
    """Pop and close *db_path*'s cached connection; caller holds the cache lock."""
    db = _db_cache.pop(str(Path(db_path).resolve()), None)
    if db is not None:
        db.close()


def incremental_vacuum_state_db(db_path: str | Path, pages: int = INCREMENTAL_VACUUM_PAGES) -> int:
    """Reclaim up to *pages* free pages from the installation DB (best-effort).

    No-op when the file does not exist yet (never creates one). Consumers:
    ``hsync-client`` (throttled, end of sync cycle) and ``hsync-server``
    (periodic background task).
    """
    if not Path(db_path).exists():
        return 0
    return get_state_db(db_path).incremental_vacuum(pages)


def vacuum_state_db(db_path: str | Path) -> int:
    """Fully rebuild the installation DB to reclaim all free space.

    Returns the number of free pages reclaimed, or 0 when the file does not
    exist yet (never creates one). Consumers: ``hsync-client`` (graceful
    shutdown) and ``hsync-server`` (startup/shutdown).
    """
    if not Path(db_path).exists():
        return 0
    return get_state_db(db_path).vacuum()


def state_db_freelist_count(db_path: str | Path) -> int:
    """Return the number of free pages in the installation DB (0 if absent).

    Consumers: ``hsync-server`` (gate the startup VACUUM so a clean restart
    never pays a redundant full rebuild).
    """
    if not Path(db_path).exists():
        return 0
    return get_state_db(db_path).freelist_count()


class StateDb:
    """Thin wrapper around a shared ``state DB`` connection.

    One instance is typically cached per ``db_path``. Folder rows are
    ensured on first use. Access to the underlying connection is
    serialized with an instance-level lock so independent stores
    (:class:`SyncStateStore`, :class:`TombstoneStore`) that share the
    same file do not interleave statements (temp-table collision, etc.).
    Consumers: ``SyncStateStore``, ``TombstoneStore``.
    """

    def __init__(self, db_path: str | Path, conn: sqlite3.Connection | None = None):
        self.db_path = Path(db_path)
        self._conn = conn if conn is not None else open_state_db(self.db_path)
        self._lock = threading.RLock()
        # A committed lower bound of each ``counters`` row, as this connection
        # last saw it. Every write to the table only raises a value (here or in
        # another process), so a raise to at most this bound is a no-op the
        # statement can be skipped for. Only values seen outside a transaction
        # are kept: a raise inside one could still be rolled back.
        self._counter_floors: dict[str, int] = {}

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        """Close the underlying connection."""
        with self._lock:
            self._conn.close()

    def begin_immediate(self) -> None:
        """Start a reserved write transaction (one per sync-cycle flush)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        """Commit the current transaction."""
        with self._lock:
            self._conn.execute("COMMIT")

    def rollback(self) -> None:
        """Roll back the current transaction, ignoring 'no transaction'."""
        with self._lock:
            try:
                self._conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Yield inside a reserved write transaction.

        Opens ``BEGIN IMMEDIATE``; when a transaction is already open on this
        connection (a nested flush inside a caller-held transaction) the
        caller's transaction is joined and left to the caller to finish. A
        ``BEGIN`` that fails for any other reason (e.g. ``database is locked``
        after the busy timeout) propagates: the body never runs unprotected.
        Commits on clean exit, rolls back on any exception.

        Consumers: ``SyncStateStore.save``, ``TombstoneStore.save``.
        """
        with self._lock:
            if self._conn.in_transaction:
                yield
                return
            self.begin_immediate()
            try:
                yield
                self.commit()
            except BaseException:
                self.rollback()
                raise

    def ensure_folder(self, folder_id: str, canonical_path: str = "") -> None:
        """Insert the ``folders`` row if missing; refresh ``canonical_path``."""
        with self._lock:
            now = int(time.time())
            self._conn.execute(
                """
                INSERT INTO folders (folder_id, canonical_path, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(folder_id) DO UPDATE SET
                  canonical_path = CASE
                    WHEN excluded.canonical_path = '' THEN folders.canonical_path
                    ELSE excluded.canonical_path
                  END
                """,
                (folder_id, canonical_path, now),
            )

    def folder_canonical_path(self, folder_id: str) -> str | None:
        """Return the stored canonical path for *folder_id*, if any."""
        with self._lock:
            row = self._conn.execute(
                "SELECT canonical_path FROM folders WHERE folder_id = ?",
                (folder_id,),
            ).fetchone()
            return None if row is None else str(row["canonical_path"])

    def find_folder_by_path(self, canonical_path: str) -> str | None:
        """Return the folder_id registered for *canonical_path*, if any."""
        with self._lock:
            row = self._conn.execute(
                "SELECT folder_id FROM folders WHERE canonical_path = ?",
                (canonical_path,),
            ).fetchone()
            return None if row is None else str(row["folder_id"])

    def ensure_bucket_id(self, bucket_name: str) -> str:
        """Return the server-side folder UUID for *bucket_name*, creating one.

        The miss path re-reads inside ``BEGIN IMMEDIATE`` and writes both rows
        in that transaction, so another process minting the same bucket can
        neither win a duplicate insert nor leave an orphan ``folders`` row.

        Consumers: ``hsync-server`` (``versions.py`` / ``tombstones.py``).
        """
        with self._lock:
            folder_id = self._bucket_folder_id(bucket_name)
            if folder_id is not None:
                return folder_id
            with self.transaction():
                folder_id = self._bucket_folder_id(bucket_name)
                if folder_id is not None:
                    return folder_id
                folder_id = str(uuid.uuid4())
                self.ensure_folder(folder_id, canonical_path=f"bucket:{bucket_name}")
                self._conn.execute(
                    "INSERT INTO buckets (bucket_name, folder_id) VALUES (?, ?)",
                    (bucket_name, folder_id),
                )
            return folder_id

    def _bucket_folder_id(self, bucket_name: str) -> str | None:
        """Return the folder UUID bound to *bucket_name*. Callers hold :attr:`_lock`."""
        row = self._conn.execute(
            "SELECT folder_id FROM buckets WHERE bucket_name = ?",
            (bucket_name,),
        ).fetchone()
        return None if row is None else str(row["folder_id"])

    def forget_bucket(self, bucket_name: str) -> None:
        """Drop *bucket_name*'s binding, folder row, versions and tombstones.

        A bucket re-created under the same name then mints a fresh folder UUID
        instead of inheriting the deleted bucket's history. The node-global
        ``counters`` rows are kept: they must never decrease (ADR-0022).
        One transaction; ``ON DELETE CASCADE`` removes the versions and
        tombstones. Consumers: ``hsync-server`` (bucket deletion on a shared
        ``HSYNC_STATE_DB``).
        """
        with self._lock, self.transaction():
            folder_id = self._bucket_folder_id(bucket_name)
            self._conn.execute("DELETE FROM buckets WHERE bucket_name = ?", (bucket_name,))
            if folder_id is not None:
                self._conn.execute("DELETE FROM folders WHERE folder_id = ?", (folder_id,))

    # ── node-global counters (ADR-0022) ─────────────────────────────
    def next_counter(self, name: str) -> int:
        """Reserve and return the next value of a strictly increasing counter.

        The increment and the read happen in one reserved transaction, so two
        concurrent reservations — even across processes sharing the installation
        DB — never obtain the same value. Consumers: the version mint's
        no-history branch
        (``hsync-common.models.version_store.SyncStateStore.next_clock_counter``),
        which needs a value that was never minted before.
        """
        with self._lock, self.transaction():
            self._conn.execute(
                """
                INSERT INTO counters (name, value) VALUES (?, 1)
                ON CONFLICT(name) DO UPDATE SET value = counters.value + 1
                """,
                (name,),
            )
            row = self._conn.execute(
                "SELECT value FROM counters WHERE name = ?", (name,)
            ).fetchone()
            value = int(row["value"])
        with self._lock:
            # After the commit: inside a caller-held transaction it stays
            # uncommitted, and the note is skipped.
            self._note_counter_floor(name, value)
        return value

    def _note_counter_floor(self, name: str, value: int) -> None:
        """Remember *value* as a floor of *name* if it is already committed."""
        if not self._conn.in_transaction and value > self._counter_floors.get(name, -1):
            self._counter_floors[name] = value

    def raise_counter(self, name: str, value: int) -> None:
        """Raise *name* to at least *value*; never lowers it.

        Consumers: every persisted clock (``version_store.SyncStateStore.record``,
        ``tombstone_store.TombstoneStore.record_by_key``), so the installation
        floor stays above every counter this node has ever published.
        """
        value = max(int(value), 0)
        with self._lock:
            # Per persisted clock and mostly a no-op (a steady-state cycle
            # re-records clocks the floor already covers): skipping it saves a
            # write transaction each time, and the stored value is the same.
            if value <= self._counter_floors.get(name, -1):
                return
            self._conn.execute(
                """
                INSERT INTO counters (name, value) VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE
                  SET value = MAX(counters.value, excluded.value)
                """,
                (name, value),
            )
            self._note_counter_floor(name, value)

    def counter(self, name: str) -> int:
        """Return the current *name* value (0 when never raised)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM counters WHERE name = ?", (name,)
            ).fetchone()
            if row is None:
                return 0
            value = int(row["value"])
            self._note_counter_floor(name, value)
            return value

    # ── maintenance ─────────────────────────────────────────────────
    def freelist_count(self) -> int:
        """Return the number of free pages in the database file.

        A proxy for how much space a VACUUM (or ``incremental_vacuum``) would
        reclaim; consumers use it to skip a full rebuild when there is nothing
        meaningful to reclaim.
        """
        with self._lock:
            row = self._conn.execute("PRAGMA freelist_count").fetchone()
            return int(row[0]) if row is not None else 0

    def incremental_vacuum(self, pages: int) -> int:
        """Reclaim up to *pages* free pages in place; return the freed count.

        A no-op (returns 0) when ``pages <= 0``, on a database not created with
        ``auto_vacuum=INCREMENTAL``, or with no free pages. The per-call bound
        keeps a periodic invocation lightweight (ADR-0025).
        """
        pages = int(pages)
        if pages <= 0:
            return 0
        with self._lock:
            before = self.freelist_count()
            # SQLite frees one page per step: the statement must run to its end.
            self._conn.execute(f"PRAGMA incremental_vacuum({pages})").fetchall()
            return max(0, before - self.freelist_count())

    def vacuum(self) -> int:
        """Rebuild the database file, reclaiming all free space.

        Returns the number of free pages reclaimed. Runs in autocommit (the
        connection never wraps a surrounding transaction) and requires that no
        other connection holds an active transaction, so callers invoke it at
        a process boundary (startup/shutdown) where no statement is in flight.
        """
        with self._lock:
            before = self.freelist_count()
            self._conn.execute("VACUUM")
            return max(0, before - self.freelist_count())

    # ── versions ────────────────────────────────────────────────────
    def upsert_version(
        self,
        folder_id: str,
        key: str,
        *,
        base_hash: str,
        version_id: str,
        origin_cid: str | None,
        ts: float,
        vclock: str,
        corrected_mtime: float | None,
        synced_hash: str | None = None,
    ) -> None:
        """Insert or replace one version row.

        *synced_hash* marks a local edit no other replica has confirmed; ``None``
        records a confirmed version.
        """
        with self._lock:
            self._conn.execute(
                """
            INSERT OR REPLACE INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime),
            )
            if synced_hash is None:
                self._delete_keys("unconfirmed_edits", folder_id, (key,))
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO unconfirmed_edits (folder_id, key, synced_hash)"
                    " VALUES (?, ?, ?)",
                    (folder_id, key, synced_hash),
                )

    def iter_versions(self, folder_id: str) -> list[sqlite3.Row]:
        """Return every version row for *folder_id*, with its ``synced_hash`` or NULL."""
        with self._lock:
            return list(
                self._conn.execute(
                    "SELECT v.*, u.synced_hash FROM versions AS v"
                    " LEFT JOIN unconfirmed_edits AS u USING (folder_id, key)"
                    " WHERE v.folder_id = ?",
                    (folder_id,),
                )
            )

    def count_versions(self, folder_id: str) -> int:
        """Return the number of version rows for *folder_id*."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM versions WHERE folder_id = ?",
                (folder_id,),
            ).fetchone()
            return 0 if row is None else int(row["n"])

    def delete_versions(self, folder_id: str, keys: Sequence[str]) -> int:
        """Delete the given version rows; return the number actually removed."""
        with self._lock:
            self._delete_keys("unconfirmed_edits", folder_id, keys)
            return self._delete_keys("versions", folder_id, keys)

    # ── tombstones ──────────────────────────────────────────────────
    def upsert_tombstone(
        self,
        folder_id: str,
        key: str,
        *,
        sha256sum: str | None,
        version_id: str,
        origin_cid: str | None,
        ts: float,
        vclock: str,
    ) -> None:
        """Insert or replace one tombstone row."""
        with self._lock:
            self._conn.execute(
                """
            INSERT OR REPLACE INTO tombstones
              (folder_id, key, sha256sum, version_id, origin_cid, ts, vclock)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (folder_id, key, sha256sum, version_id, origin_cid, ts, vclock),
            )

    def iter_tombstones(self, folder_id: str) -> list[sqlite3.Row]:
        """Return every tombstone row for *folder_id* as a list."""
        with self._lock:
            return self._iter_rows("tombstones", folder_id)

    def delete_tombstones(self, folder_id: str, keys: Sequence[str]) -> int:
        """Delete the given tombstone rows; return the number actually removed."""
        with self._lock:
            return self._delete_keys("tombstones", folder_id, keys)

    def reset_folder(self, folder_id: str) -> tuple[int, int]:
        """Forget one folder's sync history: drop its versions and tombstones.

        The ``folders``/``buckets`` rows survive, so the folder UUID, its
        canonical path and the bucket binding stay valid and the next sync
        re-opens the same DB. Only the merge bases and the deletion markers are
        discarded, which is what makes the next cycle reconcile from scratch.
        Both deletes share one transaction: an interruption never leaves a
        half-reset folder.

        Returns:
            ``(versions_deleted, tombstones_deleted)``.

        Consumers: ``hsync-client`` (``hsync state reset``).
        """
        with self.transaction():
            self._conn.execute("DELETE FROM unconfirmed_edits WHERE folder_id = ?", (folder_id,))
            versions = self._conn.execute(
                "DELETE FROM versions WHERE folder_id = ?", (folder_id,)
            ).rowcount
            tombstones = self._conn.execute(
                "DELETE FROM tombstones WHERE folder_id = ?", (folder_id,)
            ).rowcount
        return versions, tombstones

    def _iter_rows(self, table: str, folder_id: str) -> list[sqlite3.Row]:
        """Return every row for *folder_id* in one whitelisted table.

        The result set is fully consumed inside the instance lock so the
        cursor cannot outlive the critical section. Callers hold :attr:`_lock`.
        """
        if table not in {"versions", "tombstones"}:
            raise ValueError(f"unknown table: {table}")
        return list(
            self._conn.execute(
                f"SELECT * FROM {table} WHERE folder_id = ?",
                (folder_id,),
            )
        )

    def _delete_keys(self, table: str, folder_id: str, keys: Sequence[str]) -> int:
        """Delete rows for *keys* in bounded chunks; return the deleted count.

        Chunked so a large prune cannot exceed SQLite's statement-variable cap.
        Callers hold :attr:`_lock`.
        """
        if table not in {"versions", "unconfirmed_edits", "tombstones"}:
            raise ValueError(f"unknown table: {table}")
        deleted = 0
        key_list = list(keys)
        for start in range(0, len(key_list), _DELETE_KEYS_CHUNK):
            chunk = key_list[start : start + _DELETE_KEYS_CHUNK]
            placeholders = ",".join("?" * len(chunk))
            cur = self._conn.execute(
                f"DELETE FROM {table} WHERE folder_id = ? AND key IN ({placeholders})",
                (folder_id, *chunk),
            )
            deleted += cur.rowcount
        return deleted
