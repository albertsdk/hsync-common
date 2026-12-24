# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.disk (free-space guard shared by every receiver)."""

import errno
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hsync_common.disk import (
    BYTES_PER_MB,
    FreeSpaceCheck,
    check_free_space,
    is_disk_full,
    share_of_volume_bytes,
)

_DISK_FULL_CODES = {errno.ENOSPC} | ({errno.EDQUOT} if hasattr(errno, "EDQUOT") else set())


def _usage(free: int) -> SimpleNamespace:
    """Minimal ``shutil.disk_usage`` result."""
    return SimpleNamespace(total=free * 2, used=free, free=free)


class TestCheckFreeSpace:
    def test_disabled_reserve_never_probes(self):
        with patch("hsync_common.disk.disk_usage") as probe:
            result = check_free_space("/nowhere", reserve_bytes=0, incoming_bytes=10)

        assert result.ok is True
        assert result.error is None
        probe.assert_not_called()

    def test_ok_when_free_covers_reserve_plus_incoming(self):
        with patch("hsync_common.disk.disk_usage", return_value=_usage(1000)):
            result = check_free_space("/x", reserve_bytes=400, incoming_bytes=600)

        assert result.ok is True
        assert result.free_bytes == 1000
        assert result.required_bytes == 1000

    def test_rejects_when_incoming_breaks_the_reserve(self):
        # The reserve alone fits; reserve + payload does not.
        with patch("hsync_common.disk.disk_usage", return_value=_usage(1000)):
            result = check_free_space("/x", reserve_bytes=900, incoming_bytes=200)

        assert result.ok is False
        assert result.required_bytes == 1100

    def test_negative_incoming_is_clamped(self):
        with patch("hsync_common.disk.disk_usage", return_value=_usage(1000)):
            result = check_free_space("/x", reserve_bytes=500, incoming_bytes=-100)

        assert result.required_bytes == 500
        assert result.ok is True

    def test_probe_failure_is_a_warning_not_a_rejection(self):
        with patch("hsync_common.disk.disk_usage", side_effect=OSError("nope")):
            result = check_free_space("/x", reserve_bytes=10**18, incoming_bytes=1)

        assert result.ok is True
        assert result.error == "nope"
        assert result.free_bytes == 0

    def test_mb_properties_are_whole_megabytes(self):
        with patch("hsync_common.disk.disk_usage", return_value=_usage(3 * BYTES_PER_MB + 7)):
            result = check_free_space("/x", reserve_bytes=BYTES_PER_MB, incoming_bytes=0)

        assert result.free_mb == 3
        assert result.required_mb == 1


@pytest.mark.parametrize("disabled", [0, -1])
def test_non_positive_reserve_is_disabled(disabled):
    result = check_free_space("/x", reserve_bytes=disabled, incoming_bytes=10**9)
    assert isinstance(result, FreeSpaceCheck)
    assert result.ok is True


def test_module_does_not_require_the_path_to_exist(tmp_path):
    """``shutil.disk_usage`` resolves the mount, so a real dir works too."""
    result = check_free_space(str(tmp_path), reserve_bytes=1, incoming_bytes=0)

    assert result.error is None
    assert result.ok is True
    # The exact free byte count moves while other tests write to the same
    # filesystem, so only the decision and the plausibility are asserted.
    assert result.free_bytes > 0
    assert result.required_bytes == 1


def _volume(total_mb: int) -> SimpleNamespace:
    """``shutil.disk_usage`` result for a volume of *total_mb* MB."""
    return SimpleNamespace(total=total_mb * BYTES_PER_MB, used=0, free=0)


class TestShareOfVolumeBytes:
    def test_a_recovery_store_gets_a_share_of_its_volume(self, tmp_path):
        with patch("hsync_common.disk.disk_usage", return_value=_volume(10_000)) as probe:
            budget = share_of_volume_bytes(tmp_path, percent=10, floor_mb=512)

        assert budget == 1_000 * BYTES_PER_MB
        probe.assert_called_once_with(tmp_path)

    def test_the_floor_wins_on_a_small_volume(self, tmp_path):
        with patch("hsync_common.disk.disk_usage", return_value=_volume(100)):
            assert share_of_volume_bytes(tmp_path, percent=10, floor_mb=512) == (512 * BYTES_PER_MB)

    def test_a_missing_store_probes_its_nearest_existing_ancestor(self, tmp_path):
        missing = tmp_path / "state" / "trash"
        with patch("hsync_common.disk.disk_usage", return_value=_volume(10_000)) as probe:
            share_of_volume_bytes(missing, percent=10, floor_mb=512)

        probe.assert_called_once_with(tmp_path)

    def test_a_failed_probe_falls_back_to_the_floor(self, tmp_path):
        with patch("hsync_common.disk.disk_usage", side_effect=OSError("nope")):
            assert share_of_volume_bytes(tmp_path, percent=10, floor_mb=7) == 7 * BYTES_PER_MB


class TestIsDiskFull:
    """A write that fills the disk is a storage refusal, not a generic error."""

    @pytest.mark.parametrize("code", sorted(_DISK_FULL_CODES))
    def test_full_disk_errnos(self, code):
        assert is_disk_full(OSError(code, os.strerror(code)))

    def test_other_os_errors_are_not_full(self):
        assert not is_disk_full(OSError(errno.EACCES, "denied"))
        assert not is_disk_full(FileNotFoundError(errno.ENOENT, "gone"))
        assert not is_disk_full(ValueError("nope"))

    def test_full_sqlite_database(self, tmp_path):
        db = sqlite3.connect(tmp_path / "small.db")
        db.execute("CREATE TABLE t (b BLOB)")
        page_count = db.execute("PRAGMA page_count").fetchone()[0]
        db.execute(f"PRAGMA max_page_count = {page_count + 1}")
        with pytest.raises(sqlite3.Error) as caught:
            for _ in range(100):
                db.execute("INSERT INTO t VALUES (?)", (b"x" * 4096,))
        db.close()

        assert is_disk_full(caught.value)

    def test_wrapped_error_is_found_through_its_cause(self):
        try:
            try:
                raise OSError(errno.ENOSPC, "no space left")
            except OSError as inner:
                raise RuntimeError("upload failed") from inner
        except RuntimeError as outer:
            assert is_disk_full(outer)

    def test_wrapped_error_is_found_through_a_suppressed_context(self):
        try:
            try:
                raise OSError(errno.ENOSPC, "no space left")
            except OSError:
                raise RuntimeError("upload failed") from None
        except RuntimeError as outer:
            assert is_disk_full(outer)

    def test_a_cyclic_chain_terminates(self):
        first, second = RuntimeError("a"), RuntimeError("b")
        first.__context__, second.__context__ = second, first

        assert not is_disk_full(first)
