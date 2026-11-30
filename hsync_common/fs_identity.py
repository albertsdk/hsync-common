# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso
# Contributors: 2026 Stefan Hirshi

"""
Change-detection identities derived from ``os.stat`` results.

An identity is the tuple of ``stat`` fields a caller stores next to a computed
value (a SHA-256 digest) so it can tell later whether the file it described has
changed. The fields depend on the filesystem (see
:mod:`hsync_common.fs_profile`): ``(size, mtime_ns, ctime_ns)`` on local POSIX
filesystems and network mounts, the file ID instead of ``ctime_ns`` on Windows
NTFS/ReFS, and only ``(size, mtime_ns)`` on FAT. The tuple is always built from
an ``os.stat``/``os.fstat`` result — never ``DirEntry.stat()``, which reports
``st_dev``/``st_ino`` as 0.

Consumers: ``hsync_common.models.file`` (SHA-256 cache),
``hsync_server.hashes`` (server hash cache), ``hsync_client.p2p_server``
(open-file comparison and served-checksum cache).
"""

from __future__ import annotations

import os

from hsync_common.fs_profile import profile_for

__all__ = [
    "ContentIdentity",
    "OpenFileIdentity",
    "content_identity",
    "open_file_identity",
]

# Variable arity (2 or 3 fields depending on the filesystem profile).
ContentIdentity = tuple[int, ...]
OpenFileIdentity = tuple[int, int, int, int, int]


def content_identity(st: os.stat_result, path: str) -> ContentIdentity:
    """Return the filesystem-aware content identity for *st*.

    The reader comes from :func:`hsync_common.fs_profile.profile_for` for the
    filesystem backing *path* (one direct reader per field shape, so the per-file
    hot path pays no per-field dispatch). A digest stored under an identity is
    only reused while the same fields still match, so a rewrite or replace the
    filesystem can report evicts it.
    """
    return profile_for(st, path).content_reader(st)


def open_file_identity(st: os.stat_result) -> OpenFileIdentity:
    """Return the identity used to compare two ``fstat`` of one open descriptor.

    Consumer: ``hsync_client.p2p_server`` (``_same_open_file`` and the served
    checksum cache). Includes ``st_dev``/``st_ino`` on every platform: the open
    descriptor keeps the inode pinned so the pair is stable even on filesystems
    with otherwise unstable inodes, and the checksum cache is keyed by identity
    alone (no path), so it needs the device/ino to stay collision-free.
    """
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
