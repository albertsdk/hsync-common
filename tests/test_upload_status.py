# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Contract of the shared resumable-upload status probe."""

from __future__ import annotations

from pathlib import Path

import pytest

from hsync_common.constants import PARTIAL_DOWNLOAD_SUFFIX
from hsync_common.transfer_paths import transfer_sidecar
from hsync_common.upload_status import (
    parse_upload_byte_count,
    partial_upload_body,
    probe_resumable_upload,
    resync_upload_body,
)


class TestProbeResumableUpload:
    def test_no_partial_reports_a_fresh_start(self, tmp_path):
        target = tmp_path / "file.bin"
        assert probe_resumable_upload(target) == {
            "status": "new",
            "offset": 0,
            "message": "No partial file exists",
        }

    def test_existing_partial_reports_the_offset(self, tmp_path):
        target = tmp_path / "file.bin"
        partial = transfer_sidecar(target, PARTIAL_DOWNLOAD_SUFFIX)
        with open(partial, "wb") as handle:
            handle.write(b"x" * 12)
        assert probe_resumable_upload(target, size=100) == {
            "status": "resumable",
            "offset": 12,
            "message": "Can resume from byte 12",
        }

    def test_partial_at_the_expected_size_is_removed(self, tmp_path):
        target = tmp_path / "file.bin"
        partial = transfer_sidecar(target, PARTIAL_DOWNLOAD_SUFFIX)
        with open(partial, "wb") as handle:
            handle.write(b"x" * 100)
        status = probe_resumable_upload(target, size=100)
        assert status["status"] == "new"
        assert status["message"] == "Previous partial file was invalid, starting fresh"
        assert not Path(partial).exists()

    def test_complete_file_matches_the_checksum(self, tmp_path):
        target = tmp_path / "file.bin"
        target.write_bytes(b"payload")
        checksum = "a" * 64
        status = probe_resumable_upload(
            target,
            sha256sum=checksum,
            hash_fn=lambda _path: checksum,
        )
        assert status == {
            "status": "complete",
            "offset": 0,
            "message": "File already exists with same checksum",
        }

    def test_invalid_checksum_is_ignored(self, tmp_path):
        target = tmp_path / "file.bin"
        target.write_bytes(b"payload")
        assert probe_resumable_upload(target, sha256sum="not-a-sha")["status"] == "new"

    def test_resume_disabled_reports_a_fresh_start(self, tmp_path):
        target = tmp_path / "file.bin"
        partial = transfer_sidecar(target, PARTIAL_DOWNLOAD_SUFFIX)
        with open(partial, "wb") as handle:
            handle.write(b"x" * 12)
        assert probe_resumable_upload(target, resume_disabled=True) == {
            "status": "new",
            "offset": 0,
            "message": "Resume disabled for this share",
        }


class TestParseUploadByteCount:
    @pytest.mark.parametrize(("raw", "expected"), [(None, 0), ("", 0), ("0", 0), ("4096", 4096)])
    def test_valid_values(self, raw: str | None, expected: int) -> None:
        assert parse_upload_byte_count(raw, "offset") == expected

    @pytest.mark.parametrize("raw", ["-1", "abc", "1.5", " 7", "+7", "１２", "9" * 5000])
    def test_malformed_values_are_refused(self, raw: str) -> None:
        with pytest.raises(ValueError, match="invalid 'size' field"):
            parse_upload_byte_count(raw, "size")


class TestUploadOffsetBodies:
    """The 202 bodies the server and the P2P master both answer."""

    def test_a_stored_chunk_reports_what_is_missing(self):
        assert partial_upload_body(3, 10) == {
            "info": "Partial upload received",
            "offset": 3,
            "remaining": 7,
        }

    @pytest.mark.parametrize(("size", "remaining"), [(10, 7), (0, 0)])
    def test_a_resync_never_reports_a_negative_remainder(self, size, remaining):
        assert resync_upload_body(3, size) == {
            "info": "Partial upload offset resync",
            "offset": 3,
            "remaining": remaining,
        }
