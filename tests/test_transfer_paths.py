# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the shared transfer-artifact naming (full-length filenames)."""

import errno
from pathlib import Path

import pytest

from hsync_common import transfer_paths
from hsync_common.constants import PARTIAL_DELTA_SUFFIX, PARTIAL_DOWNLOAD_SUFFIX
from hsync_common.path_validation import (
    MAX_PATH_COMPONENT_BYTES,
    is_internal_name,
)
from hsync_common.transfer_paths import needs_compact_name, transfer_sidecar

BACKUP_SUFFIX = ".backup"


class TestNeedsCompactName:
    def test_the_limit_is_measured_on_utf8_bytes(self):
        assert not needs_compact_name("a" * MAX_PATH_COMPONENT_BYTES)
        assert needs_compact_name("a" * (MAX_PATH_COMPONENT_BYTES + 1))
        # 85 three-byte characters already reach the 255-byte limit.
        assert not needs_compact_name("界" * 85)
        assert needs_compact_name("界" * 85, PARTIAL_DOWNLOAD_SUFFIX)

    def test_the_suffix_counts(self):
        fits = "a" * (MAX_PATH_COMPONENT_BYTES - len(PARTIAL_DOWNLOAD_SUFFIX))
        assert not needs_compact_name(fits, PARTIAL_DOWNLOAD_SUFFIX)
        assert needs_compact_name(fits + "a", PARTIAL_DOWNLOAD_SUFFIX)


class TestTransferSidecar:
    def test_the_legacy_name_is_kept_while_it_fits(self, tmp_path):
        assert transfer_sidecar(tmp_path / "report.bin", BACKUP_SUFFIX) == str(
            tmp_path / "report.bin.backup"
        )

    @pytest.mark.parametrize(
        "suffix", [PARTIAL_DOWNLOAD_SUFFIX, PARTIAL_DELTA_SUFFIX, BACKUP_SUFFIX]
    )
    def test_the_switch_happens_at_each_suffix_limit(self, tmp_path, suffix):
        last_short = "a" * (MAX_PATH_COMPONENT_BYTES - len(suffix))
        assert transfer_sidecar(tmp_path / last_short, suffix) == str(
            tmp_path / (last_short + suffix)
        )
        first_long = tmp_path / (last_short + "a")
        compact = Path(transfer_sidecar(first_long, suffix))
        assert compact.parent == tmp_path
        assert len(compact.name.encode()) <= MAX_PATH_COMPONENT_BYTES
        assert is_internal_name(compact.name)
        assert is_internal_name(compact.stem)
        assert compact != Path(transfer_sidecar(tmp_path / (last_short + "b"), suffix))

    def test_each_suffix_gets_its_own_compact_name(self, tmp_path):
        target = tmp_path / ("a" * MAX_PATH_COMPONENT_BYTES)
        assert (
            len(
                {
                    transfer_sidecar(target, suffix)
                    for suffix in (PARTIAL_DOWNLOAD_SUFFIX, PARTIAL_DELTA_SUFFIX, BACKUP_SUFFIX)
                }
            )
            == 3
        )

    def test_a_multibyte_name_is_bounded_too(self, tmp_path):
        compact = Path(transfer_sidecar(tmp_path / ("界" * 85), PARTIAL_DOWNLOAD_SUFFIX))
        assert len(compact.name.encode()) <= MAX_PATH_COMPONENT_BYTES

    def test_an_existing_multibyte_legacy_partial_is_reused(self, tmp_path, monkeypatch):
        # Model a volume accepting more bytes than the portable component limit.
        monkeypatch.setattr(transfer_paths, "MAX_PATH_COMPONENT_BYTES", 240)
        destination = tmp_path / ("界" * 80)
        legacy = destination.with_name(destination.name + PARTIAL_DOWNLOAD_SUFFIX)
        legacy.write_bytes(b"partial")
        assert transfer_sidecar(destination, PARTIAL_DOWNLOAD_SUFFIX) == str(legacy)

    def test_an_unexpected_lstat_error_propagates(self, tmp_path, monkeypatch):
        target = tmp_path / ("a" * MAX_PATH_COMPONENT_BYTES)

        def denied(*_args, **_kwargs):
            raise PermissionError(errno.EACCES, "denied")

        monkeypatch.setattr(Path, "lstat", denied)
        with pytest.raises(PermissionError):
            transfer_sidecar(target, PARTIAL_DOWNLOAD_SUFFIX)
