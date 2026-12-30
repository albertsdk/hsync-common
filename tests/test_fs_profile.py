"""Tests for hsync_common.fs_profile (filesystem detection + identity profile)."""

import os
import sys
from types import SimpleNamespace

import pytest

from hsync_common import fs_profile
from hsync_common.fs_profile import (
    FsKind,
    classify_fstype,
    mount_source,
    parse_mountinfo,
    profile_for,
    profile_from_fstype,
    unescape_mountinfo,
)

_MOUNTINFO_FIXTURE = "\n".join(
    [
        "36 35 98:0 / / rw,relatime - ext4 /dev/sda1 rw",
        "37 36 0:50 / /data rw,relatime - btrfs /dev/sdb1 rw,subvolid=5",
        "38 36 0:51 / /mnt/usb rw,relatime - vfat /dev/sdc1 rw",
        "39 36 0:52 / /mnt/net rw,relatime - nfs 192.168.1.1:/export rw",
        "40 36 0:60 / /mnt/my\\040disk rw,relatime - exfat /dev/sdd1 rw",
    ]
)


@pytest.fixture(autouse=True)
def _reset_profiles(monkeypatch):
    """Clean start/exit: the profile + mount-table caches are module globals."""
    monkeypatch.setattr(fs_profile, "_profile_cache", {})
    monkeypatch.setattr(fs_profile, "_logged_devices", set())
    monkeypatch.setattr(fs_profile, "_mount_table_cache", None)
    monkeypatch.setattr(fs_profile, "_mount_table_at", 0.0)


@pytest.fixture
def mountinfo_file(tmp_path, monkeypatch):
    path = tmp_path / "mountinfo"
    path.write_text(_MOUNTINFO_FIXTURE)
    monkeypatch.setattr(fs_profile, "_MOUNTINFO", path)
    return path


def _stat(dev=0, ino=0, size=0, mtime_ns=0, ctime_ns=0):
    return SimpleNamespace(
        st_dev=dev, st_ino=ino, st_size=size, st_mtime_ns=mtime_ns, st_ctime_ns=ctime_ns
    )


# The probe is dispatched on ``sys.platform`` (as in ``fs_profile._probe_fstype``):
# only Linux reads the mount table, so a mountinfo fixture says nothing about
# macOS/Windows, where ``statfs``/``GetVolumeInformationW`` answer instead.
_LINUX_ONLY = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the mountinfo probe is Linux-only",
)


class TestClassifyFstype:
    @pytest.mark.parametrize(
        ("fstype", "platform", "kind"),
        [
            ("ext4", "linux", FsKind.LOCAL),
            ("xfs", "linux", FsKind.LOCAL),
            ("btrfs", "linux", FsKind.LOCAL),
            ("ntfs3", "linux", FsKind.LOCAL),
            ("fuseblk", "linux", FsKind.LOCAL),
            ("vfat", "linux", FsKind.FAT),
            ("exfat", "linux", FsKind.FAT),
            ("msdos", "linux", FsKind.FAT),
            ("FAT32", "win32", FsKind.FAT),
            ("exFAT", "win32", FsKind.FAT),
            ("ntfs", "win32", FsKind.WINDOWS_NTFS),
            ("refs", "win32", FsKind.WINDOWS_NTFS),
            ("ntfs", "linux", FsKind.LOCAL),  # ntfs-3g-style POSIX mount
            ("nfs", "linux", FsKind.NETWORK),
            ("nfs4", "linux", FsKind.NETWORK),
            ("cifs", "linux", FsKind.NETWORK),
            ("smbfs", "darwin", FsKind.NETWORK),
            ("fuse.sshfs", "linux", FsKind.NETWORK),
            ("fuse.rclone", "linux", FsKind.NETWORK),
            ("apfs", "darwin", FsKind.LOCAL),
            ("weirdfs", "linux", FsKind.UNKNOWN),
            ("", "linux", FsKind.UNKNOWN),
        ],
    )
    def test_classification(self, fstype, platform, kind):
        assert classify_fstype(fstype, platform=platform) is kind


class TestProfileFromFstype:
    def test_unknown_when_no_fstype(self):
        profile = profile_from_fstype(None, platform="linux")
        assert profile.kind is FsKind.UNKNOWN
        assert profile.identity_fields == ("size", "mtime_ns", "ctime_ns")
        assert profile.realtime_complete is True

    def test_network_is_not_realtime_complete(self):
        profile = profile_from_fstype("cifs", platform="linux")
        assert profile.kind is FsKind.NETWORK
        assert profile.realtime_complete is False

    def test_fat_drops_ctime(self):
        profile = profile_from_fstype("vfat", platform="linux")
        assert profile.identity_fields == ("size", "mtime_ns")

    def test_windows_ntfs_uses_file_id(self):
        profile = profile_from_fstype("ntfs", platform="win32")
        assert profile.identity_fields == ("size", "mtime_ns", "ino")


class TestContentReader:
    def test_reader_matches_identity_fields(self):
        """The direct reader and the field-name tuple must not drift."""
        st = SimpleNamespace(st_size=3, st_mtime_ns=4, st_ctime_ns=5, st_ino=2, st_dev=1)
        attr = {
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "ctime_ns": st.st_ctime_ns,
            "ino": st.st_ino,
            "dev": st.st_dev,
        }
        for fstype, platform in [("ext4", "linux"), ("ntfs", "win32"), ("vfat", "linux")]:
            profile = profile_from_fstype(fstype, platform=platform)
            expected = tuple(attr[field] for field in profile.identity_fields)
            assert profile.content_reader(st) == expected


class TestMountinfoParsing:
    def test_parse_entries(self):
        entries = parse_mountinfo(_MOUNTINFO_FIXTURE)
        by_mp = {e.mount_point: e for e in entries}
        assert by_mp["/data"].fstype == "btrfs"
        assert by_mp["/data"].major == 0 and by_mp["/data"].minor == 50
        assert by_mp["/mnt/usb"].fstype == "vfat"

    def test_unescape_space(self):
        assert unescape_mountinfo("/mnt/my\\040disk") == "/mnt/my disk"
        entries = {e.mount_point for e in parse_mountinfo(_MOUNTINFO_FIXTURE)}
        assert "/mnt/my disk" in entries

    def test_source_longest_mount_point_match(self, mountinfo_file):
        assert mount_source("/mnt/usb/x") == "/dev/sdc1"
        assert mount_source("/mnt/my disk/f") == "/dev/sdd1"
        # Any path is at least under the root mount.
        assert mount_source("/nowhere") == "/dev/sda1"

    def test_source_is_the_device_not_the_mount_point(self, mountinfo_file, monkeypatch):
        """Regression: the mount point turned ``/home/<user>`` into a device name."""
        # macOS realpath follows the system firmlinks under /home.
        monkeypatch.setattr(fs_profile.os.path, "realpath", lambda p: p)
        mountinfo_file.write_text(
            "486 42 0:63 / /home/alice rw,nosuid - ecryptfs /home/alice/.Private rw"
        )
        assert mount_source("/home/alice/projects") == "/home/alice/.Private"

    def test_source_without_a_mount_table_is_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_profile, "_MOUNTINFO", tmp_path / "missing")
        assert mount_source("/nowhere") is None

    @pytest.mark.parametrize(
        "line",
        [
            "",
            "not enough fields",
            "1 2 8:0 / /mnt rw",  # no '-' separator
        ],
    )
    def test_malformed_lines_ignored(self, line):
        assert parse_mountinfo(line) == []


@_LINUX_ONLY
class TestProfileForLinux:
    def test_device_match(self, mountinfo_file):
        st = _stat(dev=os.makedev(98, 0))
        profile = profile_for(st, "/data/some/file")
        assert profile.kind is FsKind.LOCAL
        assert profile.fstype == "ext4"

    def test_btrfs_subvolume_path_fallback(self, mountinfo_file):
        # A synthetic st_dev matches no mountinfo line; the longest mount-point
        # prefix (/data) resolves it.
        st = _stat(dev=os.makedev(0, 99))
        profile = profile_for(st, "/data/subvol/file")
        assert profile.kind is FsKind.LOCAL
        assert profile.fstype == "btrfs"

    def test_fat_device(self, mountinfo_file):
        st = _stat(dev=os.makedev(0, 51))
        assert profile_for(st, "/mnt/usb/a").kind is FsKind.FAT

    def test_network_device(self, mountinfo_file):
        st = _stat(dev=os.makedev(0, 52))
        profile = profile_for(st, "/mnt/net/a")
        assert profile.kind is FsKind.NETWORK

    def test_cache_returns_same_profile(self, mountinfo_file):
        st = _stat(dev=os.makedev(98, 0))
        first = profile_for(st, "/data/a")
        second = profile_for(st, "/data/b")
        assert first is second

    def test_missing_mountinfo_is_unknown(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fs_profile, "_MOUNTINFO", tmp_path / "does-not-exist")
        st = _stat(dev=os.makedev(8, 1))
        assert profile_for(st, "/data/a").kind is FsKind.UNKNOWN


class TestProfileForHostFilesystem:
    """Real probe, no fixture mount table.

    The only place where the ``statfs`` (macOS) and ``GetVolumeInformationW``
    (Windows) probes run for real; a plain temp file always lives on a local
    filesystem, so the profile must never fall back to ``UNKNOWN``.
    """

    def test_temporary_file_is_probed(self, tmp_path):
        file = tmp_path / "probe.bin"
        file.write_bytes(b"x")
        profile = profile_for(os.stat(file), str(file))
        assert profile.kind is not FsKind.UNKNOWN
        assert profile.fstype
