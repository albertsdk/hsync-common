"""Tests for hsync_common.fs_identity (profile-aware change identities)."""

import os
from types import SimpleNamespace

from hsync_common import fs_identity
from hsync_common.fs_identity import content_identity, open_file_identity
from hsync_common.fs_profile import _READERS, FsKind, FsProfile


def _stat(dev=1, ino=2, size=3, mtime_ns=4, ctime_ns=5):
    return SimpleNamespace(
        st_dev=dev, st_ino=ino, st_size=size, st_mtime_ns=mtime_ns, st_ctime_ns=ctime_ns
    )


def _profile(kind, fields):
    return FsProfile(
        kind=kind,
        fstype="fixture",
        identity_fields=fields,
        content_reader=_READERS[fields],
        realtime_complete=True,
    )


def _patch_profile(monkeypatch, kind, fields):
    monkeypatch.setattr(fs_identity, "profile_for", lambda st, path: _profile(kind, fields))


class TestContentIdentity:
    def test_posix_fields(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.LOCAL, ("size", "mtime_ns", "ctime_ns"))
        assert content_identity(_stat(), "/x") == (3, 4, 5)

    def test_windows_ntfs_uses_file_id(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.WINDOWS_NTFS, ("size", "mtime_ns", "ino"))
        assert content_identity(_stat(), "/x") == (3, 4, 2)

    def test_fat_drops_ctime(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.FAT, ("size", "mtime_ns"))
        assert content_identity(_stat(), "/x") == (3, 4)

    def test_inode_change_moves_ntfs_identity(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.WINDOWS_NTFS, ("size", "mtime_ns", "ino"))
        assert content_identity(_stat(ino=2), "/x") != content_identity(_stat(ino=99), "/x")

    def test_inode_change_ignored_on_posix(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.LOCAL, ("size", "mtime_ns", "ctime_ns"))
        assert content_identity(_stat(ino=2), "/x") == content_identity(_stat(ino=99), "/x")

    def test_identity_is_hashable(self, monkeypatch):
        _patch_profile(monkeypatch, FsKind.LOCAL, ("size", "mtime_ns", "ctime_ns"))
        assert {content_identity(_stat(), "/x"): "v"}[content_identity(_stat(), "/x")] == "v"


class TestOpenFileIdentity:
    def test_shape_and_order(self):
        assert open_file_identity(_stat()) == (1, 2, 3, 4, 5)

    def test_reacts_to_dev_and_ino(self):
        assert open_file_identity(_stat(dev=1, ino=2)) != open_file_identity(_stat(dev=1, ino=3))
        assert open_file_identity(_stat(dev=1, ino=2)) != open_file_identity(_stat(dev=9, ino=2))


class TestRealFileIntegration:
    def test_real_file_identity_uses_size_and_mtime_first(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"payload")
        st = os.stat(target)
        identity = content_identity(st, str(target))
        assert identity[0] == st.st_size
        assert identity[1] == st.st_mtime_ns
        assert len(identity) in (2, 3)
