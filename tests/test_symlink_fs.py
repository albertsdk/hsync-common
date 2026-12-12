# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Contract of the shared symlink materialiser."""

from __future__ import annotations

import os
from pathlib import Path

from hsync_common.symlink_fs import SymlinkResult, materialize_symlink


def _bucket(tmp_path: Path) -> Path:
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    return bucket


class TestMaterializeSymlink:
    def test_creates_the_link(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        result = materialize_symlink(link, "target.txt", bucket)
        assert result is SymlinkResult.CREATED
        assert link.is_symlink()
        assert os.readlink(link) == "target.txt"

    def test_same_target_is_a_converged_no_op(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        os.symlink("target.txt", link)
        inode = link.lstat().st_ino
        result = materialize_symlink(link, "target.txt", bucket)
        assert result is SymlinkResult.UNCHANGED
        assert link.lstat().st_ino == inode

    def test_different_target_replaces_the_link(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        os.symlink("old.txt", link)
        result = materialize_symlink(link, "new.txt", bucket)
        assert result is SymlinkResult.CREATED
        assert os.readlink(link) == "new.txt"

    def test_replaces_an_existing_file(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        link.write_text("content", encoding="utf-8")
        result = materialize_symlink(link, "target.txt", bucket)
        assert result is SymlinkResult.CREATED
        assert link.is_symlink()

    def test_removes_an_empty_directory(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        link.mkdir()
        result = materialize_symlink(link, "target.txt", bucket)
        assert result is SymlinkResult.CREATED
        assert link.is_symlink()

    def test_refuses_a_non_empty_directory(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        link.mkdir()
        (link / "child").write_text("x", encoding="utf-8")
        result = materialize_symlink(link, "target.txt", bucket)
        assert result is SymlinkResult.REFUSED_NON_EMPTY
        assert link.is_dir() and not link.is_symlink()

    def test_unsafe_target_is_refused_before_touching_the_path(self, tmp_path):
        bucket = _bucket(tmp_path)
        link = bucket / "link"
        link.write_text("content", encoding="utf-8")
        result = materialize_symlink(link, "../escape.txt", bucket)
        assert result is SymlinkResult.UNSAFE_TARGET
        assert link.is_file() and not link.is_symlink()

    def test_missing_target(self, tmp_path):
        bucket = _bucket(tmp_path)
        assert materialize_symlink(bucket / "link", "", bucket) is SymlinkResult.MISSING_TARGET

    def test_unsupported_host_skips_the_link(self, tmp_path, monkeypatch):
        bucket = _bucket(tmp_path)
        monkeypatch.setattr("hsync_common.symlink_fs.create_symlink_or_skip", lambda *_: False)
        result = materialize_symlink(bucket / "link", "target.txt", bucket)
        assert result is SymlinkResult.SKIPPED_UNSUPPORTED
