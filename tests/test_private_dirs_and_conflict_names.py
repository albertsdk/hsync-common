# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Owner-only state directories and conflict copies that never replace one another."""

from __future__ import annotations

import stat
import sys

import pytest

from hsync_common.models.arbitration import is_conflicted_copy, unused_conflicted_copy_name
from hsync_common.models.sqlstore import open_sqlite_connection

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")


@posix_only
def test_database_directories_are_created_owner_only(tmp_path):
    open_sqlite_connection(tmp_path / "state" / "device" / "a.db").close()

    for directory in (tmp_path / "state", tmp_path / "state" / "device"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@posix_only
def test_existing_directory_keeps_its_permissions(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o750)

    open_sqlite_connection(shared / "a.db").close()

    assert stat.S_IMODE(shared.stat().st_mode) == 0o750


def test_two_losers_in_one_second_get_distinct_names(tmp_path, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1_700_000_000.0)
    target = str(tmp_path / "a.txt")

    first = unused_conflicted_copy_name(target, "peer")
    (tmp_path / first).write_text("first")
    second = unused_conflicted_copy_name(target, "peer")

    assert second != first
    assert is_conflicted_copy(second)
