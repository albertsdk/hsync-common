# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""The best-effort vacuum pass the client and the server share (ADR-0025)."""

from __future__ import annotations

import sqlite3

import pytest

from hsync_common.models import state_maintenance
from hsync_common.models.sqlstore import get_state_db, reset_state_db_cache
from hsync_common.models.state_maintenance import (
    incremental_vacuum_state_dbs,
    vacuum_state_dbs,
)


@pytest.fixture
def fragmented_db(tmp_path):
    """A real state DB whose freelist holds pages to reclaim."""
    path = tmp_path / "state.db"
    db = get_state_db(path)
    db.conn.execute("CREATE TABLE filler (data BLOB)")
    db.conn.executemany("INSERT INTO filler VALUES (?)", [(b"x" * 4000,) for _ in range(50)])
    db.conn.commit()
    db.conn.execute("DELETE FROM filler")
    db.conn.commit()
    assert db.freelist_count() > 0
    yield path
    reset_state_db_cache()


def _full(paths):
    vacuum_state_dbs(paths, when="test")


@pytest.mark.parametrize("vacuum", [_full, incremental_vacuum_state_dbs])
class TestVacuumPass:
    def test_free_pages_are_reclaimed(self, fragmented_db, vacuum):
        vacuum([fragmented_db])
        assert get_state_db(fragmented_db).freelist_count() == 0

    def test_a_missing_file_is_not_created(self, tmp_path, vacuum):
        vacuum([tmp_path / "missing.db"])
        assert not (tmp_path / "missing.db").exists()

    def test_a_failing_db_does_not_stop_the_pass(
        self, tmp_path, fragmented_db, monkeypatch, vacuum
    ):
        broken = tmp_path / "broken.db"

        def failing(name):
            original = getattr(state_maintenance, name)

            def run(path):
                if path == broken:
                    raise sqlite3.DatabaseError("malformed")
                return original(path)

            return run

        for name in ("vacuum_state_db", "incremental_vacuum_state_db"):
            monkeypatch.setattr(state_maintenance, name, failing(name))
        vacuum([broken, fragmented_db])
        assert get_state_db(fragmented_db).freelist_count() == 0
