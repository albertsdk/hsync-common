# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Contract of the store-level tombstone glue shared by both hubs (ADR-0003).

``record_deletion_marker`` / ``clear_deletion_marker`` are the two sequences the
server (per-bucket) and the client (per-folder) used to duplicate. What is pinned
here: the marker reaches disk before the call returns, expired markers are pruned
on that same write, and a clear with nothing to drop performs no write at all.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from hsync_common.models.tombstone import (
    TombstoneStore,
    clear_deletion_marker,
    record_deletion_marker,
)

_SHA = "a" * 64
_CID = "TestClientA1234567890"


def _store(db_path: Path, folder_id: str, *, ttl_days: int = 90) -> TombstoneStore:
    """A store bound to *folder_id*: re-opening the same id reads what was written."""
    return TombstoneStore(db_path=db_path, folder_id=folder_id, ttl_days=ttl_days)


def _folder() -> str:
    """One fresh folder UUID per test, so no two tests share a row set."""
    return str(uuid.uuid4())


class TestRecordDeletionMarker:
    def test_the_marker_is_persisted_before_the_call_returns(self, tmp_path: Path):
        db_path = tmp_path / "state DB"
        folder = _folder()

        record_deletion_marker(
            _store(db_path, folder), "docs/a.txt", sha256sum=_SHA, origin_cid=_CID
        )

        reloaded = _store(db_path, folder)
        reloaded.load()
        entry = reloaded.get("docs/a.txt")
        assert entry is not None
        assert entry["sha256"] == _SHA
        assert entry["origin_cid"] == _CID
        assert entry["vclock"] == {_CID: 1}

    def test_expired_markers_are_pruned_by_the_same_write(self, tmp_path: Path):
        store = _store(tmp_path / "state DB", _folder(), ttl_days=1)
        expired_ts = int(time.time()) - 2 * 86400

        record_deletion_marker(store, "docs/old.txt", sha256sum=_SHA, timestamp=expired_ts)
        record_deletion_marker(store, "docs/new.txt", sha256sum=_SHA)

        assert store.get("docs/old.txt") is None
        assert store.get("docs/new.txt") is not None


class TestClearDeletionMarker:
    def test_an_existing_marker_is_dropped_and_persisted(self, tmp_path: Path):
        db_path = tmp_path / "state DB"
        folder = _folder()
        store = _store(db_path, folder)
        record_deletion_marker(store, "docs/a.txt", sha256sum=_SHA, origin_cid=_CID)

        assert clear_deletion_marker(store, "docs/a.txt") is True

        reloaded = _store(db_path, folder)
        reloaded.load()
        assert reloaded.get("docs/a.txt") is None

    def test_clearing_an_absent_marker_writes_nothing(self, tmp_path: Path):
        db_path = tmp_path / "state DB"
        store = _store(db_path, _folder())

        assert clear_deletion_marker(store, "docs/never-deleted.txt") is False
        # No save() ran, so not even the DB file exists yet.
        assert not db_path.exists()
