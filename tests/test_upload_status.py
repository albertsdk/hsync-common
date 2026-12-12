# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Contract of the shared resumable-upload status probe."""

from __future__ import annotations

from pathlib import Path

from hsync_common.constants import PARTIAL_DOWNLOAD_SUFFIX
from hsync_common.transfer_paths import transfer_sidecar
from hsync_common.upload_status import probe_resumable_upload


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
