# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso
# Contributors: 2026 Stefan Hirshi

"""
Filesystem profile detection for change detection.

Every change-detection decision is derived from the filesystem backing a file:
which ``stat`` fields form a stable identity, and whether the native watcher can
observe every change. This module maps a file's ``st_dev`` to an
:class:`FsProfile` by probing the platform:

* Linux — ``/proc/self/mountinfo`` (matched by device, then by the longest
  mount-point prefix for btrfs subvolumes and bind mounts).
* Windows — the volume filesystem name (``GetVolumeInformationW``) and drive
  type (``GetDriveTypeW``); a UNC root is a network share.
* macOS — ``statfs`` (``f_fstypename``).

A probe failure yields the ``UNKNOWN`` profile, whose identity equals the one
used before profiles existed, so an unrecognised filesystem is never worse than
the previous behaviour.

Identity is always built from an ``os.stat``/``os.fstat`` result: only those
populate ``st_dev``/``st_ino`` (``os.scandir`` ``DirEntry.stat()`` reports 0).

Consumers: ``hsync_common.models.file`` (SHA-256 cache identity),
``hsync_common.fs_identity`` (which the client p2p server and the server hash
cache consume), and ``hsync_client.net.autotune`` (reuses the mountinfo parser).
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from loguru import logger as log

__all__ = [
    "FsKind",
    "FsProfile",
    "MountEntry",
    "classify_fstype",
    "mountinfo_source_from_text",
    "parse_mountinfo",
    "profile_for",
    "profile_from_fstype",
    "unescape_mountinfo",
]


class FsKind(StrEnum):
    """Change-detection class of a filesystem."""

    LOCAL = "local"
    WINDOWS_NTFS = "windows_ntfs"
    FAT = "fat"
    NETWORK = "network"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FsProfile:
    """Change-detection profile of one device (``st_dev``).

    Attributes:
        kind: The filesystem class.
        fstype: Raw filesystem name (for logs); empty when unknown.
        identity_fields: ``stat`` fields forming the content identity, in order.
        content_reader: Direct reader returning the identity tuple from a stat
            result (one per field shape, so the per-file hot path pays no
            per-field dispatch).
        realtime_complete: True when the native watcher observes every change
            (False for network/FUSE mounts, which see only this host's writes).
    """

    kind: FsKind
    fstype: str
    identity_fields: tuple[str, ...]
    content_reader: Callable[[os.stat_result], tuple[int, ...]]
    realtime_complete: bool


# LOCAL/NETWORK/UNKNOWN keep ``ctime_ns`` (the POSIX change time, which detects
# rewrites and rename-over). WINDOWS_NTFS replaces it with the file ID
# (``st_ino``) — on Windows ``st_ctime`` is the creation time, restored by file
# tunneling on a same-name replace, while the file ID changes on every replace.
# FAT has no on-disk change time and an unstable inode, so both are dropped
# (mtime + size only).
_IDENTITY_POSIX: Final[tuple[str, ...]] = ("size", "mtime_ns", "ctime_ns")
_IDENTITY_NTFS: Final[tuple[str, ...]] = ("size", "mtime_ns", "ino")
_IDENTITY_FAT: Final[tuple[str, ...]] = ("size", "mtime_ns")


def _read_posix(st: os.stat_result) -> tuple[int, ...]:
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _read_ntfs(st: os.stat_result) -> tuple[int, ...]:
    return (st.st_size, st.st_mtime_ns, st.st_ino)


def _read_fat(st: os.stat_result) -> tuple[int, ...]:
    return (st.st_size, st.st_mtime_ns)


# One direct reader per identity shape; kept beside the field tuples so the two
# cannot drift (a test asserts the reader output matches ``identity_fields``).
_READERS: Final[dict[tuple[str, ...], Callable[[os.stat_result], tuple[int, ...]]]] = {
    _IDENTITY_POSIX: _read_posix,
    _IDENTITY_NTFS: _read_ntfs,
    _IDENTITY_FAT: _read_fat,
}

_KIND_TEMPLATE: Final[dict[FsKind, tuple[tuple[str, ...], bool]]] = {
    FsKind.LOCAL: (_IDENTITY_POSIX, True),
    FsKind.WINDOWS_NTFS: (_IDENTITY_NTFS, True),
    FsKind.FAT: (_IDENTITY_FAT, True),
    FsKind.NETWORK: (_IDENTITY_POSIX, False),
    FsKind.UNKNOWN: (_IDENTITY_POSIX, True),
}

_FAT_TYPES: Final[frozenset[str]] = frozenset(
    {"vfat", "msdos", "umsdos", "fat", "fat12", "fat16", "fat32", "exfat"}
)
_NTFS_TYPES: Final[frozenset[str]] = frozenset({"ntfs", "refs"})
_NETWORK_TYPES: Final[frozenset[str]] = frozenset(
    {
        "nfs",
        "nfs4",
        "nfsd",
        "cifs",
        "smb",
        "smb3",
        "smbfs",
        "afpfs",
        "afp",
        "webdav",
        "davfs",
        "davfs2",
        "9p",
        "ceph",
        "glusterfs",
        "gfs",
        "gfs2",
        "ocfs2",
        "lustre",
        "sshfs",
    }
)
_LOCAL_TYPES: Final[frozenset[str]] = frozenset(
    {
        "ext2",
        "ext3",
        "ext4",
        "xfs",
        "btrfs",
        "zfs",
        "f2fs",
        "jfs",
        "reiserfs",
        "tmpfs",
        "ramfs",
        "devtmpfs",
        "overlay",
        "aufs",
        "ecryptfs",
        "squashfs",
        "bcachefs",
        "ntfs3",
        "fuseblk",
        "apfs",
        "hfs",
        "hfsplus",
        "ufs",
        "iso9660",
        "udf",
        "vboxsf",
        "virtiofs",
    }
)


def classify_fstype(fstype: str, *, platform: str) -> FsKind:
    """Classify a raw filesystem name into an :class:`FsKind`.

    Args:
        fstype: Filesystem name as reported by the platform probe.
        platform: ``sys.platform`` value (``ntfs``/``refs`` are the local
            Windows profile only on ``win32``; elsewhere they are POSIX mounts).
    """
    name = fstype.strip().lower()
    if not name:
        return FsKind.UNKNOWN
    if name in _FAT_TYPES:
        return FsKind.FAT
    if name in _NTFS_TYPES:
        return FsKind.WINDOWS_NTFS if platform == "win32" else FsKind.LOCAL
    if name in ("ntfs3", "fuseblk"):
        # Linux ntfs3 / FUSE ntfs-3g and exfat-fuse (fuseblk) are local block
        # devices: inotify observes every write, and their inode is stable.
        return FsKind.LOCAL
    if name in _NETWORK_TYPES or name.startswith("fuse."):
        return FsKind.NETWORK
    if name in _LOCAL_TYPES:
        return FsKind.LOCAL
    return FsKind.UNKNOWN


def profile_from_fstype(fstype: str | None, *, platform: str) -> FsProfile:
    """Build the :class:`FsProfile` for a raw filesystem name (*None* ⇒ UNKNOWN)."""
    kind = classify_fstype(fstype, platform=platform) if fstype else FsKind.UNKNOWN
    fields, realtime = _KIND_TEMPLATE[kind]
    return FsProfile(
        kind=kind,
        fstype=fstype or "",
        identity_fields=fields,
        content_reader=_READERS[fields],
        realtime_complete=realtime,
    )


# ── mountinfo parsing (Linux; shared with hsync_client.net.autotune) ─────────

_OCTAL_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True)
class MountEntry:
    """One ``/proc/self/mountinfo`` line."""

    major: int
    minor: int
    mount_point: str
    fstype: str
    source: str


def unescape_mountinfo(value: str) -> str:
    """Decode the octal escapes mountinfo uses for spaces/tabs/newlines."""
    return _OCTAL_ESCAPE_RE.sub(lambda match: chr(int(match.group(1), 8)), value)


def parse_mountinfo(text: str) -> list[MountEntry]:
    """Parse ``/proc/self/mountinfo`` text into entries."""
    entries: list[MountEntry] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 7 or "-" not in fields:
            continue
        separator = fields.index("-")
        if len(fields) < separator + 3:
            continue
        try:
            major_str, minor_str = fields[2].split(":")
            major, minor = int(major_str), int(minor_str)
        except ValueError:
            continue
        entries.append(
            MountEntry(
                major=major,
                minor=minor,
                mount_point=unescape_mountinfo(fields[4]),
                fstype=unescape_mountinfo(fields[separator + 1]),
                source=unescape_mountinfo(fields[separator + 2]),
            )
        )
    return entries


def mountinfo_source_from_text(text: str, path: str) -> str | None:
    """Return the mount *source* for *path* (longest matching mount point).

    The source is the field after the ``-`` separator, never the mount point
    (field 4); reading the mount point would turn ``/home/<user>`` into a device
    named after the user.
    """
    target = os.path.realpath(path)
    best: tuple[int, str] | None = None
    for entry in parse_mountinfo(text):
        mount_point = entry.mount_point
        if target != mount_point and not target.startswith(mount_point.rstrip("/") + "/"):
            continue
        if best is None or len(mount_point) > best[0]:
            best = (len(mount_point), entry.source)
    return best[1] if best else None


# ── device probe + profile cache ─────────────────────────────────────────

_MOUNTINFO: Final[Path] = Path("/proc/self/mountinfo")
# The parsed table is reused for a short window so a burst of unknown devices
# (btrfs subvolumes) does not re-read the file once per device; a new USB mount
# is picked up on the next miss after the window.
_MOUNTINFO_TTL_S: Final[float] = 10.0

_DRIVE_REMOTE = 4

_mount_table_cache: list[MountEntry] | None = None
_mount_table_at: float = 0.0

_profile_cache: dict[object, FsProfile] = {}
_profile_lock = threading.Lock()
_logged_devices: set[object] = set()


def _read_mountinfo_text() -> str:
    try:
        return _MOUNTINFO.read_text()
    except OSError:
        return ""


def _mount_table() -> list[MountEntry]:
    global _mount_table_cache, _mount_table_at
    now = time.monotonic()
    if _mount_table_cache is None or now - _mount_table_at > _MOUNTINFO_TTL_S:
        _mount_table_cache = parse_mountinfo(_read_mountinfo_text())
        _mount_table_at = now
    return _mount_table_cache


def _linux_fstype(path: str, dev: int) -> str | None:
    entries = _mount_table()
    target_major, target_minor = os.major(dev), os.minor(dev)
    for entry in entries:
        if entry.major == target_major and entry.minor == target_minor:
            return entry.fstype
    # btrfs subvolumes and bind mounts carry a synthetic device number with no
    # mountinfo line: fall back to the longest mount point that prefixes the path.
    target = os.path.realpath(path)
    best: MountEntry | None = None
    for entry in entries:
        mount_point = entry.mount_point
        if target != mount_point and not target.startswith(mount_point.rstrip("/") + "/"):
            continue
        if best is None or len(mount_point) > len(best.mount_point):
            best = entry
    return best.fstype if best else None


def _windows_fstype(path: str) -> str | None:  # pragma: no cover - Windows-only
    if path.startswith("\\\\"):
        return "cifs"  # UNC path: a network share
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    root = ctypes.create_unicode_buffer(261)
    if not kernel32.GetVolumePathNameW(path, root, len(root)):
        return None
    if kernel32.GetDriveTypeW(root.value) == _DRIVE_REMOTE:
        return "cifs"
    name = ctypes.create_unicode_buffer(261)
    if not kernel32.GetVolumeInformationW(root.value, None, 0, None, None, None, name, len(name)):
        return None
    return name.value or None


def _macos_fstype(path: str) -> str | None:  # pragma: no cover - macOS-only
    import ctypes
    import ctypes.util

    class _Statfs(ctypes.Structure):
        _fields_ = [
            ("f_bsize", ctypes.c_uint32),
            ("f_iosize", ctypes.c_int32),
            ("f_blocks", ctypes.c_uint64),
            ("f_bfree", ctypes.c_uint64),
            ("f_bavail", ctypes.c_uint64),
            ("f_files", ctypes.c_uint64),
            ("f_ffree", ctypes.c_uint64),
            ("f_fsid", ctypes.c_int32 * 2),
            ("f_owner", ctypes.c_uint32),
            ("f_type", ctypes.c_uint32),
            ("f_flags", ctypes.c_uint32),
            ("f_fssubtype", ctypes.c_uint32),
            ("f_fstypename", ctypes.c_char * 16),
            ("f_mntonname", ctypes.c_char * 1024),
            ("f_mntfromname", ctypes.c_char * 1024),
            ("f_reserved", ctypes.c_uint32 * 8),
        ]

    libc = ctypes.CDLL(
        ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib", use_errno=True
    )
    # x86_64 keeps the pre-10.5 ABI under the plain name, which writes the legacy
    # (shorter) struct; arm64 never had that ABI, so only the plain name exists.
    try:
        statfs = libc["statfs$INODE64"]
    except AttributeError:
        statfs = libc.statfs
    buffer = _Statfs()
    if statfs(os.fsencode(path), ctypes.byref(buffer)) != 0:
        return None
    name = bytes(buffer.f_fstypename).split(b"\x00", 1)[0].decode("utf-8", "replace")
    return name or None


def _probe_fstype(path: str, dev: int) -> str | None:
    try:
        if sys.platform.startswith("linux"):
            return _linux_fstype(path, dev)
        if sys.platform == "win32":
            return _windows_fstype(path)
        if sys.platform == "darwin":
            return _macos_fstype(path)
    except (OSError, ValueError, AttributeError, ImportError) as exc:
        log.debug(f"fs_profile: filesystem probe failed for {path!r} ({exc})")
    return None


def _anchor(path: str) -> str:
    """Return a per-volume key used when ``st_dev`` is 0 (drive/UNC/root)."""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    return drive or os.sep


def profile_for(st: os.stat_result, path: str) -> FsProfile:
    """Return (cached) the :class:`FsProfile` for the filesystem backing *path*.

    Cached by ``st.st_dev``; when ``st_dev`` is 0 the volume anchor is used so
    distinct volumes never share an entry. A probe failure yields ``UNKNOWN``.
    """
    key = st.st_dev or _anchor(path)
    cached = _profile_cache.get(key)
    if cached is not None:
        return cached
    profile = profile_from_fstype(_probe_fstype(path, st.st_dev), platform=sys.platform)
    with _profile_lock:
        _profile_cache[key] = profile
        if key not in _logged_devices:
            _logged_devices.add(key)
            log.info(
                f"change detection: {path!r} on device {key!r} is "
                f"{profile.kind.value} ({profile.fstype or 'unknown filesystem'})"
            )
    return profile
