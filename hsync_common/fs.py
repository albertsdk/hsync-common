# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Durable, owner-only filesystem writes shared across HSYNC projects.

Every HSYNC component that persists a small state file (service identity, trust
store, ready file, stats) must guarantee the same two properties: a reader never
observes a partially written file, and the file is owner-only. This module owns
the write-through-temp + ``fsync`` + atomic-``replace`` recipe once, so a change
to the durability policy cannot silently leave one component behind.

The temp file lives in the destination directory (so ``os.replace`` is atomic on
the same filesystem) and is removed on every failure path.

Consumers: ``hsync-client`` (ready file, persistent device identity, trust
stores; ``replace_with_retry``/``remove_with_retry``/``clear_read_only`` for the
sync engine and trash), ``hsync-rendezvous`` (node identity, stats file).
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

from hsync_common.constants import PARTIAL_DOWNLOAD_SUFFIX

__all__ = [
    "DEFAULT_FILE_MODE",
    "atomic_copy",
    "atomic_write_bytes",
    "atomic_write_text",
    "clear_read_only",
    "remove_with_retry",
    "replace_with_retry",
]

DEFAULT_FILE_MODE = 0o600


def _fsync_dir(directory: str) -> None:
    """Best-effort fsync of *directory* so a rename survives a crash."""
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def atomic_write_bytes(
    path: str | Path,
    payload: bytes,
    *,
    mode: int = DEFAULT_FILE_MODE,
    fsync_dir: bool = False,
    unique_temp: bool = True,
    nofollow: bool = False,
) -> None:
    """Write *payload* to *path* atomically, owner-only by default.

    Args:
        path: Destination file.
        payload: Bytes to persist.
        mode: Permission bits for the destination (default ``0o600``).
        fsync_dir: Also fsync the parent directory after the rename, so the
            rename itself survives a crash (slower; used by durable stores).
        unique_temp: Use ``tempfile.mkstemp`` (default) so concurrent writers
            never share a temp path; when ``False`` a fixed ``.<name>.tmp`` is
            used with ``O_CREAT|O_TRUNC`` (plus ``O_NOFOLLOW`` when *nofollow*).
        nofollow: Add ``O_NOFOLLOW`` to the fixed-temp ``os.open`` (ignored when
            *unique_temp* is set).
    """
    target = Path(path)
    parent = target.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    if unique_temp:
        fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
        os.chmod(tmp, mode)
    else:
        tmp = str(target.with_name(f".{target.name}.tmp"))
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        if nofollow:
            flags |= os.O_NOFOLLOW
        fd = os.open(tmp, flags, mode)

    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        if fsync_dir:
            _fsync_dir(str(parent))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(
    path: str | Path,
    text: str,
    *,
    mode: int = DEFAULT_FILE_MODE,
    fsync_dir: bool = False,
    unique_temp: bool = True,
    nofollow: bool = False,
) -> None:
    """UTF-8 text sibling of :func:`atomic_write_bytes`."""
    atomic_write_bytes(
        path,
        text.encode("utf-8"),
        mode=mode,
        fsync_dir=fsync_dir,
        unique_temp=unique_temp,
        nofollow=nofollow,
    )


_IS_WINDOWS = os.name == "nt"  # test seam
_RETRY_ATTEMPTS = 5
_RETRY_DELAY_S = 0.05  # 5 attempts ≈ 0.2 s of backoff, well inside a cycle
_RETRYABLE_ERRNOS = (errno.EACCES, errno.EPERM, errno.EBUSY)


def clear_read_only(path: str) -> None:
    """Clear the Windows read-only attribute so *path* can be replaced/removed.

    No-op on POSIX (the mode never blocks replace/remove there) and on a missing
    path (the replace/remove reports the real error).
    """
    if not _IS_WINDOWS:
        return
    try:
        os.chmod(path, stat.S_IWRITE)
    except OSError:
        pass


def _retryable_replace(exc: OSError) -> bool:
    """Whether *exc* is a transient Windows sharing/permission violation."""
    if getattr(exc, "winerror", None) == 32:  # ERROR_SHARING_VIOLATION
        return True
    return _IS_WINDOWS and exc.errno in _RETRYABLE_ERRNOS


def replace_with_retry(src: str, dst: str) -> None:
    """``os.replace`` that survives the transient Windows sharing/read-only cases.

    Retries a bounded number of times with a short backoff when the destination
    is read-only or momentarily held open elsewhere (antivirus, indexer, an
    editor's temp handle); any other error, and the last attempt's error,
    propagates unchanged. POSIX succeeds on the first attempt.

    Consumers: ``hsync-client`` (sync engine, trash).
    """
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if attempt + 1 >= _RETRY_ATTEMPTS or not _retryable_replace(exc):
                raise
            # The read-only bit may block either end (a source copied from
            # read-only media, or a read-only destination); clearing both is a
            # no-op on an already-writable file.
            clear_read_only(src)
            clear_read_only(dst)
            time.sleep(_RETRY_DELAY_S)


def remove_with_retry(path: str) -> None:
    """``os.remove`` with the same Windows read-only/sharing handling.

    Consumer: ``hsync-client`` (sync engine, trash).
    """
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            os.remove(path)
            return
        except OSError as exc:
            if attempt + 1 >= _RETRY_ATTEMPTS or not _retryable_replace(exc):
                raise
            clear_read_only(path)
            time.sleep(_RETRY_DELAY_S)


def atomic_copy(src: str | Path, dst: str | Path, *, fsync: bool = True) -> None:
    """Copy *src* to *dst* atomically, never exposing a half-written destination.

    The bytes are staged in a ``<dst>.part`` sibling the scan and the wire already
    skip (``models.file::is_partial_file``), then renamed over *dst*, so a reader
    either sees the previous file or the complete new one. ``shutil.copy2`` keeps
    the source's mode and timestamps. The ``.part`` is removed on any failure.

    Args:
        src: Existing file to copy.
        dst: Destination path (its parent is created if missing).
        fsync: Flush the staged file before the rename (default); disable only
            where durability against a crash is unnecessary.

    Consumers: ``hsync-server`` (history snapshot, restore).
    """
    from hsync_common.transfer_paths import transfer_sidecar

    target = Path(dst)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    partial = transfer_sidecar(target, PARTIAL_DOWNLOAD_SUFFIX)
    try:
        shutil.copy2(src, partial)
        if fsync:
            with open(partial, "rb+") as handle:
                os.fsync(handle.fileno())
        replace_with_retry(partial, str(target))
    except BaseException:
        try:
            os.unlink(partial)
        except OSError:
            pass
        raise
