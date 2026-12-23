# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Alberto Basso

"""Portable replace/remove helpers (Windows read-only/sharing hazards)."""

from __future__ import annotations

import errno
import os
import stat

import pytest

import hsync_common.fs as fs_mod


class TestClearReadOnly:
    def test_posix_is_a_noop(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", False)
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        os.chmod(target, 0o444)

        fs_mod.clear_read_only(str(target))

        assert stat.S_IMODE(target.stat().st_mode) == 0o444

    def test_windows_clears_the_read_only_attribute(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        os.chmod(target, 0o444)

        fs_mod.clear_read_only(str(target))

        assert target.stat().st_mode & stat.S_IWRITE

    def test_missing_path_is_ignored(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        absent = tmp_path / "absent"

        assert fs_mod.clear_read_only(str(absent)) is None
        assert not absent.exists()


class TestRetries:
    def test_replace_retries_a_transient_sharing_violation(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        monkeypatch.setattr(fs_mod.time, "sleep", lambda _seconds: None)
        monkeypatch.setattr(fs_mod, "clear_read_only", lambda _path: None)
        source = tmp_path / "a.bin"
        destination = tmp_path / "b.bin"
        source.write_bytes(b"payload")
        real_replace = os.replace
        calls: list[int] = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise OSError(errno.EACCES, "busy", None, 32)  # WinError 32
            real_replace(src, dst)

        monkeypatch.setattr(fs_mod.os, "replace", flaky)

        fs_mod.replace_with_retry(str(source), str(destination))

        assert len(calls) == 3
        assert destination.read_bytes() == b"payload"

    def test_replace_does_not_retry_a_missing_source(self, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        calls: list[int] = []

        def missing(_src, _dst):
            calls.append(1)
            raise FileNotFoundError(errno.ENOENT, "nope")

        monkeypatch.setattr(fs_mod.os, "replace", missing)

        with pytest.raises(FileNotFoundError):
            fs_mod.replace_with_retry("a", "b")
        assert len(calls) == 1

    def test_replace_raises_after_the_bounded_attempts(self, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        monkeypatch.setattr(fs_mod.time, "sleep", lambda _seconds: None)
        monkeypatch.setattr(fs_mod, "clear_read_only", lambda _path: None)
        calls: list[int] = []

        def always_busy(_src, _dst):
            calls.append(1)
            raise OSError(errno.EACCES, "busy", None, 32)

        monkeypatch.setattr(fs_mod.os, "replace", always_busy)

        with pytest.raises(OSError):
            fs_mod.replace_with_retry("a", "b")
        assert len(calls) == fs_mod._RETRY_ATTEMPTS

    def test_remove_retries_then_succeeds(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_mod, "_IS_WINDOWS", True)
        monkeypatch.setattr(fs_mod.time, "sleep", lambda _seconds: None)
        monkeypatch.setattr(fs_mod, "clear_read_only", lambda _path: None)
        target = tmp_path / "f.bin"
        target.write_bytes(b"x")
        real_remove = os.remove
        calls: list[int] = []

        def flaky(path):
            calls.append(1)
            if len(calls) < 2:
                raise OSError(errno.EACCES, "busy", None, 32)
            real_remove(path)

        monkeypatch.setattr(fs_mod.os, "remove", flaky)

        fs_mod.remove_with_retry(str(target))

        assert len(calls) == 2
        assert not target.exists()
