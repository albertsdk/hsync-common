# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Recovery-store recipes shared by the trash, the history and both delete paths.

Pinned here because they are the *shared* half of each consumer: the JSON record
envelope (one canonical on-disk shape, a damaged record skipped, never trusted),
the best-effort metadata re-application after a restore, and the recursive delete
that converges when a writer was already past the in-flight window.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from unittest.mock import patch

import pytest

import hsync_common.fs as fs_mod


def _parse(payload: object) -> dict | None:
    """A stand-in record parser: a dict carrying ``relpath`` is valid."""
    return payload if isinstance(payload, dict) and "relpath" in payload else None


class TestJsonRecord:
    def test_a_written_record_round_trips(self, tmp_path):
        fs_mod.write_json_record(tmp_path, "entry.json", {"relpath": "a.txt", "size": 7})

        assert fs_mod.read_json_record(tmp_path, "entry.json", _parse) == {
            "relpath": "a.txt",
            "size": 7,
        }

    def test_the_on_disk_form_is_canonical(self, tmp_path):
        fs_mod.write_json_record(tmp_path, "entry.json", {"b": 1, "a": 2})

        text = (tmp_path / "entry.json").read_text(encoding="utf-8")

        assert text == '{\n  "a": 2,\n  "b": 1\n}\n'

    def test_the_mode_is_honoured(self, tmp_path):
        fs_mod.write_json_record(tmp_path, "entry.json", {"relpath": "a"}, mode=0o640)

        assert stat.S_IMODE((tmp_path / "entry.json").stat().st_mode) == 0o640

    def test_a_missing_record_is_skipped(self, tmp_path):
        assert fs_mod.read_json_record(tmp_path, "entry.json", _parse) is None

    def test_a_malformed_record_is_skipped(self, tmp_path):
        (tmp_path / "entry.json").write_text("{not json", encoding="utf-8")

        assert fs_mod.read_json_record(tmp_path, "entry.json", _parse) is None

    def test_a_structurally_invalid_record_is_skipped(self, tmp_path):
        (tmp_path / "entry.json").write_text(json.dumps({"other": 1}), encoding="utf-8")

        assert fs_mod.read_json_record(tmp_path, "entry.json", _parse) is None

    def test_the_write_error_propagates(self, tmp_path, monkeypatch):
        def _boom(*args, **kwargs):
            raise OSError(errno.ENOSPC, "no space left")

        monkeypatch.setattr(fs_mod, "atomic_write_text", _boom)

        with pytest.raises(OSError):
            fs_mod.write_json_record(tmp_path, "entry.json", {"relpath": "a"})


class TestApplyRecordedMetadata:
    def test_mtime_and_mode_are_applied(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        mtime_ns = 1_600_000_000_000_000_000

        fs_mod.apply_recorded_metadata(target, mtime_ns=mtime_ns, mode=0o640)

        info = target.stat()
        assert info.st_mtime_ns == mtime_ns
        assert stat.S_IMODE(info.st_mode) == 0o640

    def test_unknown_metadata_is_skipped(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        os.chmod(target, 0o600)
        before = target.stat()

        fs_mod.apply_recorded_metadata(target, mtime_ns=0, mode=0)

        after = target.stat()
        assert after.st_mtime_ns == before.st_mtime_ns
        assert stat.S_IMODE(after.st_mode) == 0o600

    def test_a_refused_change_never_raises(self, tmp_path, monkeypatch):
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        before = target.stat()

        def _refuse(*args, **kwargs):
            raise OSError(errno.EPERM, "immutable")

        monkeypatch.setattr(fs_mod.os, "utime", _refuse)
        monkeypatch.setattr(fs_mod.os, "chmod", _refuse)

        assert fs_mod.apply_recorded_metadata(target, mtime_ns=1, mode=0o755) is None
        after = target.stat()
        assert after.st_mtime_ns == before.st_mtime_ns
        assert stat.S_IMODE(after.st_mode) == stat.S_IMODE(before.st_mode)
        assert target.read_bytes() == b"x"


class TestRmtreeConverging:
    def test_a_transient_enotempty_is_retried(self, tmp_path):
        tree = tmp_path / "Music"
        (tree / "i_o").mkdir(parents=True)
        (tree / "i_o" / "1.mp3").write_text("x")
        real_rmtree = shutil.rmtree
        calls: list[str] = []

        def _flaky(path, ignore_errors=False):
            calls.append(path)
            if len(calls) == 1:
                raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))
            return real_rmtree(path, ignore_errors=ignore_errors)

        with patch("shutil.rmtree", _flaky):
            fs_mod.rmtree_converging(str(tree))

        assert len(calls) == 2
        assert not tree.exists()

    def test_a_persistent_failure_is_reported(self, tmp_path):
        tree = tmp_path / "Music"
        tree.mkdir()

        def _always_failing(path, ignore_errors=False):
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))

        with patch("shutil.rmtree", _always_failing), pytest.raises(OSError):
            fs_mod.rmtree_converging(str(tree))

    def test_a_missing_tree_is_a_noop(self, tmp_path):
        sibling = tmp_path / "keep.txt"
        sibling.write_text("keep")
        absent = tmp_path / "absent"
        assert fs_mod.rmtree_converging(str(absent)) is None
        assert not absent.exists()
        assert sibling.read_text() == "keep"


class TestMoveWithCrossDeviceFallback:
    def test_copies_then_removes_when_replace_raises_exdev(self, tmp_path, monkeypatch):
        source = tmp_path / "source.bin"
        source.write_bytes(b"payload")
        target = tmp_path / "out" / "target.bin"
        real_replace = fs_mod.replace_with_retry
        calls: list[int] = []

        def fake_replace(src, dst):
            calls.append(1)
            if len(calls) == 1:
                raise OSError(errno.EXDEV, "cross-device link")
            return real_replace(src, dst)

        monkeypatch.setattr(fs_mod, "replace_with_retry", fake_replace)
        fs_mod.move_with_cross_device_fallback(source, target)

        assert target.read_bytes() == b"payload"
        assert not source.exists()
        assert not target.with_name(target.name + ".hsync-part").exists()
