"""Tests for the shared SQLite state backend (ADR-0025)."""

import gc
import sqlite3
import warnings
from concurrent.futures import ThreadPoolExecutor, wait

import pytest

from hsync_common.models.sqlstore import (
    SCHEMA_USER_VERSION,
    StateDb,
    close_state_db,
    get_state_db,
    incremental_vacuum_state_db,
    open_state_db,
    remove_state_db,
    reset_state_db_cache,
    state_db_freelist_count,
    vacuum_state_db,
)


@pytest.fixture
def state_db(tmp_path):
    """A directly-created ``StateDb`` closed after the test.

    Only connections obtained through ``get_state_db`` live in the module cache
    that the conftest fixture resets; a ``StateDb(...)`` built here is not
    cached, so it must be closed explicitly or the connection is collected (and
    reported as ``ResourceWarning: unclosed database``) during a later test.
    """
    db = StateDb(tmp_path / "state DB")
    try:
        yield db
    finally:
        db.close()


class TestOpenStateDb:
    def test_creates_schema_and_wal(self, tmp_path):
        conn = open_state_db(tmp_path / "state DB")
        try:
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            assert {
                "folders",
                "buckets",
                "versions",
                "unconfirmed_edits",
                "tombstones",
                "counters",
            } <= tables
            assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_USER_VERSION
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "wal"
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        finally:
            conn.close()

    def test_corrupt_db_raises_without_leaking_the_connection(self, tmp_path):
        """A failed schema setup must close the handle it opened.

        An unclosed connection is collected, and reported as ``ResourceWarning:
        unclosed database``, in whichever unrelated test triggers a GC pass.
        """
        path = tmp_path / "corrupt state DB"
        path.write_bytes(b"not a sqlite database")

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            with pytest.raises(sqlite3.DatabaseError):
                open_state_db(path)
            gc.collect()

        assert [w for w in caught if issubclass(w.category, ResourceWarning)] == []

    def test_wal_failure_falls_back_to_delete(self, tmp_path, monkeypatch):
        real_connect = sqlite3.connect

        class _Conn:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, *args, **kwargs):
                if "journal_mode=WAL" in sql.replace(" ", ""):
                    raise sqlite3.Error("wal unsupported")
                return self._inner.execute(sql, *args, **kwargs)

            def executescript(self, sql):
                return self._inner.executescript(sql)

            def close(self):
                return self._inner.close()

            def __getattr__(self, name):
                return getattr(self._inner, name)

        def _connect(path, **kwargs):
            return _Conn(real_connect(path, **kwargs))

        monkeypatch.setattr(sqlite3, "connect", _connect)
        conn = open_state_db(tmp_path / "state DB")
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "delete"
        finally:
            conn.close()


class TestStateDb:
    def test_ensure_folder_and_bucket(self, state_db):
        db = state_db
        db.ensure_folder("11111111-1111-4111-8111-111111111111", "/bucket")
        assert db.folder_canonical_path("11111111-1111-4111-8111-111111111111") == "/bucket"
        assert db.find_folder_by_path("/bucket") == "11111111-1111-4111-8111-111111111111"
        first = db.ensure_bucket_id("photos")
        second = db.ensure_bucket_id("photos")
        assert first == second
        assert db.folder_canonical_path(first) == "bucket:photos"

    def test_delete_versions_chunked(self, state_db):
        db = state_db
        folder_id = "11111111-1111-4111-8111-111111111111"
        db.ensure_folder(folder_id, "/b")
        for i in range(1200):
            db.upsert_version(
                folder_id,
                f"k{i}",
                base_hash="h",
                version_id="v",
                origin_cid=None,
                ts=1.0,
                vclock="{}",
                corrected_mtime=0.0,
            )
        # 1100 keys spans more than one internal chunk (limit 500).
        deleted = db.delete_versions(folder_id, [f"k{i}" for i in range(100, 1200)])
        assert deleted == 1100
        assert db.count_versions(folder_id) == 100

    def test_reset_folder_drops_versions_and_tombstones(self, state_db):
        db = state_db
        kept = "11111111-1111-4111-8111-111111111111"
        reset = "22222222-2222-4222-8222-222222222222"
        for folder_id in (kept, reset):
            db.ensure_folder(folder_id, f"/{folder_id}")
            db.upsert_version(
                folder_id,
                "k",
                base_hash="h",
                version_id="v",
                origin_cid=None,
                ts=1.0,
                vclock="{}",
                corrected_mtime=0.0,
            )
            db.upsert_tombstone(
                folder_id,
                "k",
                sha256sum="h",
                version_id="v",
                origin_cid=None,
                ts=1.0,
                vclock="{}",
            )

        assert db.reset_folder(reset) == (1, 1)

        assert db.count_versions(reset) == 0
        assert db.iter_tombstones(reset) == []
        # The other folder is untouched.
        assert db.count_versions(kept) == 1
        assert len(db.iter_tombstones(kept)) == 1
        # The folder row survives, so the next sync re-opens the same DB
        # instead of minting a new folder UUID.
        assert db.find_folder_by_path(f"/{reset}") == reset

    def test_reset_folder_keeps_bucket_binding(self, state_db):
        db = state_db
        bucket_folder = db.ensure_bucket_id("photos")
        db.upsert_version(
            bucket_folder,
            "k",
            base_hash="h",
            version_id="v",
            origin_cid=None,
            ts=1.0,
            vclock="{}",
            corrected_mtime=0.0,
            synced_hash="older",
        )

        assert db.reset_folder(bucket_folder) == (1, 0)
        db.upsert_version(
            bucket_folder,
            "k",
            base_hash="h",
            version_id="v",
            origin_cid=None,
            ts=1.0,
            vclock="{}",
            corrected_mtime=0.0,
        )
        assert [row["synced_hash"] for row in db.iter_versions(bucket_folder)] == [None]
        assert db.folder_canonical_path(bucket_folder) == "bucket:photos"
        assert db.ensure_bucket_id("photos") == bucket_folder

    def test_reset_folder_unknown_is_noop(self, state_db):
        db = state_db
        assert db.reset_folder("33333333-3333-4333-8333-333333333333") == (0, 0)

    def test_get_state_db_caches_file_not_memory(self, tmp_path):
        path = tmp_path / "state DB"
        a = get_state_db(path)
        b = get_state_db(path)
        assert a is b
        mem_a = get_state_db(":memory:")
        mem_b = get_state_db(":memory:")
        assert mem_a is not mem_b
        # ``:memory:`` handles are not cached, so the conftest reset does not
        # reach them; close them here.
        mem_a.close()
        mem_b.close()
        reset_state_db_cache()

    def test_get_state_db_is_thread_safe(self, tmp_path):
        """Concurrent first-use shares one connection (no leaked duplicates)."""
        path = tmp_path / "state DB"
        with ThreadPoolExecutor(max_workers=16) as pool:
            dbs = list(pool.map(lambda _: get_state_db(path), range(32)))
        assert all(db is dbs[0] for db in dbs)
        reset_state_db_cache()


class TestStateDbMaintenance:
    def _fill_and_prune(self, db: StateDb, folder_id: str, n: int = 1200) -> None:
        db.ensure_folder(folder_id, "/b")
        for i in range(n):
            db.upsert_version(
                folder_id,
                f"k{i}",
                base_hash="h",
                version_id="v",
                origin_cid=None,
                ts=1.0,
                vclock="{}",
                corrected_mtime=0.0,
            )
        # Delete all but 100 rows -> leaves free pages in the file.
        db.delete_versions(folder_id, [f"k{i}" for i in range(100, n)])

    def test_fresh_db_is_incremental_auto_vacuum(self, tmp_path):
        conn = open_state_db(tmp_path / "state DB")
        try:
            assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
        finally:
            conn.close()

    def test_incremental_vacuum_reclaims_freelist(self, state_db):
        db = state_db
        folder_id = "11111111-1111-4111-8111-111111111111"
        self._fill_and_prune(db, folder_id)
        freelist_before = db.conn.execute("PRAGMA freelist_count").fetchone()[0]
        assert freelist_before > 0
        freed = db.incremental_vacuum(1000)
        assert freed > 0
        freelist_after = db.conn.execute("PRAGMA freelist_count").fetchone()[0]
        assert freelist_after < freelist_before

    def test_vacuum_clears_freelist(self, state_db):
        db = state_db
        folder_id = "11111111-1111-4111-8111-111111111111"
        self._fill_and_prune(db, folder_id)
        assert db.conn.execute("PRAGMA freelist_count").fetchone()[0] > 0
        db.vacuum()
        assert db.conn.execute("PRAGMA freelist_count").fetchone()[0] == 0

    def test_module_helpers_skip_missing_file(self, tmp_path):
        missing = tmp_path / "nested" / "state DB"
        assert incremental_vacuum_state_db(missing) == 0
        vacuum_state_db(missing)  # no-op, no exception
        assert not missing.exists()

    def test_module_helpers_operate_on_existing_file(self, state_db):
        db = state_db
        folder_id = "11111111-1111-4111-8111-111111111111"
        self._fill_and_prune(db, folder_id)
        freed = incremental_vacuum_state_db(db.db_path, pages=1000)
        assert freed > 0
        vacuum_state_db(db.db_path)
        assert db.conn.execute("PRAGMA freelist_count").fetchone()[0] == 0
        reset_state_db_cache()

    def test_one_incremental_batch_frees_every_requested_page(self, state_db):
        db = state_db
        self._fill_and_prune(db, "11111111-1111-4111-8111-111111111111")
        before = db.freelist_count()
        assert before > 2
        assert db.incremental_vacuum(2) == 2
        assert db.incremental_vacuum(1000) == before - 2
        assert db.freelist_count() == 0

    def test_incremental_vacuum_nonpositive_is_noop(self, state_db):
        db = state_db
        folder_id = "11111111-1111-4111-8111-111111111111"
        self._fill_and_prune(db, folder_id)
        freelist = db.freelist_count()
        assert freelist > 0
        assert db.incremental_vacuum(0) == 0
        assert db.incremental_vacuum(-5) == 0
        assert db.freelist_count() == freelist

    def test_state_db_freelist_count_guard_missing_file(self, tmp_path):
        assert state_db_freelist_count(tmp_path / "missing" / "state DB") == 0


class TestNodeCounters:
    """The installation-wide monotonic counters (ADR-0022 node-scope invariant)."""

    def test_next_counter_is_strictly_increasing(self, state_db):
        assert state_db.next_counter("vclock") == 1
        assert state_db.next_counter("vclock") == 2
        assert state_db.counter("vclock") == 2

    def test_raise_counter_never_lowers_and_creates(self, state_db):
        state_db.raise_counter("vclock", 7)
        assert state_db.counter("vclock") == 7
        state_db.raise_counter("vclock", 3)  # lower value: no-op
        assert state_db.counter("vclock") == 7

    def test_next_counter_resumes_above_a_raised_floor(self, state_db):
        state_db.raise_counter("vclock", 41)
        assert state_db.next_counter("vclock") == 42

    def test_counters_are_independent_by_name(self, state_db):
        assert state_db.next_counter("vclock") == 1
        assert state_db.counter("other") == 0

    def test_concurrent_reservations_never_repeat(self, state_db):
        """Two concurrent reservations must never return the same value."""
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(lambda _: state_db.next_counter("vclock"), range(200)))

        assert sorted(values) == list(range(1, 201))


def _counter_writes(db: StateDb) -> list[str]:
    """Record the ``counters`` writes *db* sends to SQLite from now on."""
    writes: list[str] = []
    db.conn.set_trace_callback(
        lambda sql: writes.append(sql) if "INSERT INTO counters" in sql else None
    )
    return writes


class TestCounterFloorCache:
    """A raise the committed floor already covers sends no statement."""

    def test_a_covered_raise_is_skipped_and_the_value_kept(self, state_db):
        state_db.raise_counter("vclock", 7)
        writes = _counter_writes(state_db)

        state_db.raise_counter("vclock", 7)
        state_db.raise_counter("vclock", 3)

        assert writes == []
        assert state_db.counter("vclock") == 7

    def test_a_higher_raise_is_still_written(self, state_db):
        state_db.raise_counter("vclock", 7)
        writes = _counter_writes(state_db)

        state_db.raise_counter("vclock", 9)

        assert len(writes) == 1
        assert state_db.counter("vclock") == 9

    def test_a_rolled_back_raise_is_not_trusted(self, state_db):
        state_db.raise_counter("vclock", 2)
        state_db.begin_immediate()
        state_db.raise_counter("vclock", 50)
        state_db.rollback()
        assert state_db.counter("vclock") == 2

        state_db.raise_counter("vclock", 50)

        assert state_db.counter("vclock") == 50

    def test_a_reservation_inside_a_rolled_back_transaction_is_not_trusted(self, state_db):
        state_db.begin_immediate()
        assert state_db.next_counter("vclock") == 1
        state_db.rollback()

        state_db.raise_counter("vclock", 1)

        assert state_db.counter("vclock") == 1

    def test_another_connection_raising_further_is_respected(self, tmp_path):
        first = StateDb(tmp_path / "shared.db")
        second = StateDb(tmp_path / "shared.db")
        try:
            first.raise_counter("vclock", 5)
            second.raise_counter("vclock", 20)

            first.raise_counter("vclock", 10)

            assert first.counter("vclock") == 20
            assert second.next_counter("vclock") == 21
        finally:
            first.close()
            second.close()


class TestTransaction:
    def test_lock_timeout_propagates_instead_of_running_unprotected(self, tmp_path):
        path = tmp_path / "state DB"
        holder = StateDb(path)
        waiter = StateDb(path)
        try:
            waiter.conn.execute("PRAGMA busy_timeout=0")
            holder.begin_immediate()
            ran = False
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                with waiter.transaction():
                    ran = True
            assert ran is False
            assert not waiter.conn.in_transaction
        finally:
            holder.rollback()
            holder.close()
            waiter.close()

    def test_nested_transaction_joins_and_outer_rollback_undoes_it(self, state_db):
        with pytest.raises(RuntimeError):
            with state_db.transaction():
                with state_db.transaction():
                    state_db.ensure_folder("f1")
                assert state_db.conn.in_transaction
                raise RuntimeError
        assert state_db.folder_canonical_path("f1") is None

    def test_interrupt_rolls_back_and_leaves_no_open_transaction(self, state_db):
        with pytest.raises(KeyboardInterrupt):
            with state_db.transaction():
                state_db.ensure_folder("f1")
                raise KeyboardInterrupt
        assert not state_db.conn.in_transaction
        with state_db.transaction():
            state_db.ensure_folder("f2")
        assert state_db.folder_canonical_path("f1") is None
        assert state_db.folder_canonical_path("f2") == ""


class TestBucketBinding:
    def test_concurrent_first_use_across_connections_mints_one_id(self, tmp_path):
        path = tmp_path / "state DB"
        dbs = [StateDb(path) for _ in range(4)]
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                ids = set(pool.map(lambda db: db.ensure_bucket_id("photos"), dbs * 5))
            assert len(ids) == 1
            folders = dbs[0].conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0]
            assert folders == 1
        finally:
            for db in dbs:
                db.close()

    def test_forget_bucket_drops_history_and_rebinds_fresh(self, state_db):
        old = state_db.ensure_bucket_id("photos")
        state_db.upsert_version(
            old,
            "a.txt",
            base_hash="h",
            version_id="v",
            origin_cid=None,
            ts=1.0,
            vclock="{}",
            corrected_mtime=0.0,
        )
        state_db.upsert_tombstone(
            old, "b.txt", sha256sum="h", version_id="v", origin_cid=None, ts=1.0, vclock="{}"
        )
        state_db.raise_counter("clock", 7)

        state_db.forget_bucket("photos")

        assert state_db.iter_versions(old) == []
        assert state_db.iter_tombstones(old) == []
        assert state_db.folder_canonical_path(old) is None
        assert state_db.ensure_bucket_id("photos") != old
        assert state_db.counter("clock") == 7

    def test_forget_unknown_bucket_is_a_no_op(self, state_db):
        kept = state_db.ensure_bucket_id("kept")
        state_db.forget_bucket("missing")
        assert state_db.ensure_bucket_id("kept") == kept


class TestStateDbFileLifecycle:
    def test_close_state_db_drops_the_cached_connection(self, tmp_path):
        path = tmp_path / "state DB"
        first = get_state_db(path)
        close_state_db(path)
        with pytest.raises(sqlite3.ProgrammingError):
            first.conn.execute("SELECT 1")
        assert get_state_db(path) is not first

    def test_close_state_db_without_a_cached_connection_is_a_no_op(self, tmp_path):
        path = tmp_path / "never opened.db"
        assert close_state_db(path) is None
        assert not path.exists()

    def test_remove_state_db_deletes_file_and_sidecars(self, tmp_path):
        path = tmp_path / "state DB"
        get_state_db(path).ensure_bucket_id("photos")
        (tmp_path / "state DB-journal").write_bytes(b"")
        remove_state_db(path)
        assert list(tmp_path.iterdir()) == []

    def test_open_racing_a_removal_never_caches_the_unlinked_file(self, tmp_path, monkeypatch):
        path = tmp_path / "state DB"
        doomed = get_state_db(path)
        doomed.ensure_bucket_id("photos")
        racer = ThreadPoolExecutor(max_workers=1)
        racing = []
        real_close = StateDb.close

        def close_while_another_thread_opens(self):
            racing.append(racer.submit(get_state_db, path))
            real_close(self)
            # Give the racer its chance to open before the unlink.
            wait(racing, timeout=0.5)

        monkeypatch.setattr(StateDb, "close", close_while_another_thread_opens)
        try:
            remove_state_db(path)
            reopened = racing[0].result(timeout=5)
        finally:
            racer.shutdown(wait=True)
        monkeypatch.undo()
        assert reopened is not doomed
        assert reopened._bucket_folder_id("photos") is None
        assert path.exists()
