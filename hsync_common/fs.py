# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Durable, owner-only filesystem writes shared across HSYNC projects.

Every HSYNC component that persists a small state file (service identity, trust
store, ready file, stats, a recovery record) must guarantee the same two
properties: a reader never observes a partially written file, and the file is
owner-only. This module owns the write-through-temp + ``fsync`` +
atomic-``replace`` recipe once, so a change to the durability policy cannot
silently leave one component behind.

The temp file lives in the destination directory (so ``os.replace`` is atomic on
the same filesystem) and is removed on every failure path.

It also owns the three recipes the two recovery stores (the client trash and the
server history) and both delete paths share: the JSON record envelope
(:func:`read_json_record` / :func:`write_json_record`), the post-restore metadata
re-application (:func:`apply_recorded_metadata`) and the retrying recursive
delete (:func:`rmtree_converging`).

Consumers: ``hsync-client`` (ready file, persistent device identity, trust
stores, trash; ``replace_with_retry``/``remove_with_retry``/``clear_read_only``
for the sync engine and trash), ``hsync-server`` (history records and restore,
``deleted`` event handler), ``hsync-rendezvous`` (node identity, stats file).
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import BinaryIO

from .constants import PARTIAL_DOWNLOAD_SUFFIX
from .labels import ActionLabel

__all__ = [
    "DEFAULT_FILE_MODE",
    "apply_recorded_metadata",
    "atomic_copy",
    "atomic_write_bytes",
    "atomic_write_text",
    "clear_read_only",
    "file_signature",
    "move_with_cross_device_fallback",
    "open_regular",
    "read_json_record",
    "remove_with_retry",
    "replace_with_retry",
    "rmtree_converging",
    "write_json_record",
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


_SYMLINK_UNSUPPORTED_ERRNOS = (errno.EPERM, errno.EACCES, errno.ENOTSUP)
_SYMLINK_UNSUPPORTED_POSIX_ERRNOS = (errno.ENOTSUP,)
_SYMLINK_UNSUPPORTED_WINERRORS = (1314,)  # ERROR_PRIVILEGE_NOT_HELD
_SYMLINK_WARNED: set[str] = set()
_SYMLINK_WARNED_CAP = 4096


def _symlink_unsupported(exc: OSError) -> bool:
    """Whether *exc* means the host cannot create a symlink at all."""
    if getattr(exc, "winerror", None) in _SYMLINK_UNSUPPORTED_WINERRORS:
        return True
    if _IS_WINDOWS:
        return exc.errno in _SYMLINK_UNSUPPORTED_ERRNOS
    return exc.errno in _SYMLINK_UNSUPPORTED_POSIX_ERRNOS


def create_symlink_or_skip(target: str, link_path: str) -> bool:
    """Create a symlink, or log once and skip when the host cannot.

    Windows only creates symlinks with Developer Mode (or elevation); a synced
    symlink is then skipped with one warning per path (bounded set) instead of
    failing the cycle. Returns True when the link exists.

    Consumers: ``hsync-client`` (event apply, transfer, LAN master) and
    ``hsync-server`` (symlink endpoint).
    """
    try:
        os.symlink(target, link_path)
        return True
    except OSError as exc:
        if not _symlink_unsupported(exc):
            raise
        if link_path not in _SYMLINK_WARNED:
            if len(_SYMLINK_WARNED) >= _SYMLINK_WARNED_CAP:
                _SYMLINK_WARNED.clear()
            _SYMLINK_WARNED.add(link_path)
            from loguru import logger as log

            log.warning(
                f"{ActionLabel.SYMLINK} {ActionLabel.SKIP} Cannot create symlink "
                f'"{link_path}" ({exc}); enable Windows Developer Mode to sync symlinks'
            )
        return False


def make_private_dirs(path: str | Path) -> None:
    """Create *path*, giving every directory this call creates owner-only access.

    Directories that already exist keep the permissions their owner chose.

    Consumers: the state DB and the trash (``models/``, ``hsync-client``).
    """
    target = Path(path)
    missing = [part for part in (target, *target.parents) if not part.exists()]
    for part in reversed(missing):
        part.mkdir(mode=0o700, exist_ok=True)
    target.mkdir(exist_ok=True)


def atomic_copy(src: str | Path, dst: str | Path, *, fsync: bool = True) -> None:
    """Copy *src* to *dst* atomically, never exposing a half-written destination.

    The bytes are staged in a ``<dst>.hsync-part`` sibling the scan and the wire already
    skip (``models.file::is_partial_file``), then renamed over *dst*, so a reader
    either sees the previous file or the complete new one. ``shutil.copy2`` keeps
    the source's mode and timestamps. The ``.hsync-part`` is removed on any failure.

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


def move_with_cross_device_fallback(
    src: str | Path,
    dst: str | Path,
    *,
    partial_suffix: str = PARTIAL_DOWNLOAD_SUFFIX,
) -> None:
    """Move *src* to *dst*, copying through a temporary sibling across devices.

    ``os.replace`` is atomic but cannot cross filesystems (``EXDEV``). The
    fallback copies the bytes to ``<dst><partial_suffix>``, flushes them, and
    renames the staged file over *dst*, so a reader never observes a partial
    destination. The source is removed only after the destination is in place.

    Args:
        src: Existing file to move.
        dst: Destination path.
        partial_suffix: Suffix of the staged file (defaults to the shared
            ``.hsync-part`` suffix; the client trash uses its own restore suffix).

    Consumers: ``hsync-client`` (trash move/restore).
    """
    source = Path(src)
    target = Path(dst)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        replace_with_retry(str(source), str(target))
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise

    partial = target.with_name(target.name + partial_suffix)
    try:
        with source.open("rb") as reader, partial.open("wb") as writer:
            shutil.copyfileobj(reader, writer, 1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        replace_with_retry(str(partial), str(target))
    except BaseException:
        try:
            os.unlink(partial)
        except OSError:
            pass
        raise

    clear_read_only(str(source))
    source.unlink()


# =============================================================================
# Recovery-store records (trash / history)
# =============================================================================


def read_json_record[T](
    directory: str | Path,
    filename: str,
    parse: Callable[[object], T | None],
) -> T | None:
    """Read and validate the JSON record *filename* inside *directory*.

    A missing, unreadable or malformed record is a *skipped* one, never an
    exception: both recovery stores walk directories a crash or an operator may
    have left half-written, and one damaged record must not abort a sweep. The
    caller supplies its own parser, which returns ``None`` for a payload that is
    structurally invalid.

    Consumers: ``hsync-client`` (trash ``entry.json``) and ``hsync-server``
    (history ``entry.json``).
    """
    try:
        payload = json.loads((Path(directory) / filename).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parse(payload)


def write_json_record(
    directory: str | Path,
    filename: str,
    record: Mapping[str, object],
    *,
    mode: int = DEFAULT_FILE_MODE,
) -> None:
    """Write one JSON record atomically in the canonical on-disk form.

    ``indent=2``, sorted keys and a trailing newline are the single shape, so the
    two recovery stores cannot write the same record differently (a diff of two
    entry files then shows record changes only). The write error propagates: each
    caller decides how to surface it (the server logs a failed restore and moves
    on, the client fails the operation).

    Consumers: ``hsync-client`` (trash ``entry.json``) and ``hsync-server``
    (history ``entry.json``).
    """
    target = Path(directory) / filename
    atomic_write_text(target, json.dumps(record, indent=2, sort_keys=True) + "\n", mode=mode)


def apply_recorded_metadata(destination: str | Path, *, mtime_ns: int, mode: int) -> None:
    """Re-apply a record's mtime and permission bits after a restore.

    Best effort by design: the bytes are already in place, so a filesystem without
    POSIX modes (FAT) or one that refuses the timestamp must not turn a completed
    restore into an error. ``mtime_ns <= 0`` means "unknown" and ``mode == 0``
    that the platform never represented the bits; both are skipped.

    Consumers: ``hsync-client`` (trash restore) and ``hsync-server`` (history
    restore).
    """
    target = Path(destination)
    if mtime_ns > 0:
        try:
            os.utime(target, ns=(mtime_ns, mtime_ns))
        except OSError:
            pass
    if mode and os.name == "posix":
        try:
            os.chmod(target, mode)
        except OSError:
            pass


# =============================================================================
# Recursive delete that converges under concurrent writes
# =============================================================================


def rmtree_converging(path: str | Path, *, attempts: int = 3) -> None:
    """Remove a tree even when content is written into it mid-removal.

    ``rmtree`` walks depth-first and raises ``ENOTEMPTY`` when an entry appears
    inside a directory after its children were removed. Both hubs keep new writers
    out with an in-flight window, but one already past that gate (a streaming
    upload on a worker thread, a local process) can still land a byte: the delete
    is the user's intent, so retry instead of reporting a half-deleted tree as an
    error. A tree that is already gone is a no-op; any other error, and the last
    attempt's error, propagate unchanged.

    Consumers: ``hsync-client`` (P2P endpoint delete) and ``hsync-server``
    (``deleted`` event handler).

    The retry line is logged through loguru, imported **inside** the branch: this
    module sits on the client CLI startup fast path, and a module-level loguru
    import drags ``asyncio`` with it (``tests/test_startup_imports.py`` pins that
    surface).
    """
    target = Path(path)
    for attempt in range(attempts):
        try:
            shutil.rmtree(str(target), ignore_errors=False)
            return
        except FileNotFoundError:
            # A concurrent request removed the tree (or part of it) first.
            return
        except OSError:
            if attempt == attempts - 1 or not target.exists():
                raise
            from loguru import logger as log

            log.debug(
                f"[TREE-DELETE] Retrying a recursive delete after a concurrent write: '{target}'"
            )


# =============================================================================
# Change identity for a local file
# =============================================================================


def open_regular(path: str | Path) -> BinaryIO:
    """Open *path* for reading only when it is itself a regular file.

    A path checked earlier may have been replaced by a link since then; following
    it would read a file outside the synchronized folder.

    Consumers: ``stream_reads`` and the early-transfer sender of ``hsync-client``.

    Raises:
        FileNotFoundError: No regular file is there.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise FileNotFoundError(errno.ENOENT, "Not a regular file", str(path))
    try:
        fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise FileNotFoundError(errno.ENOENT, "Not a regular file", str(path)) from exc
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise FileNotFoundError(errno.ENOENT, "Not a regular file", str(path))
    return os.fdopen(fd, "rb")


def file_signature(path: str | Path) -> tuple[int, int] | None:
    """Return ``(size, st_mtime_ns)`` for *path*, or ``None`` when unreadable.

    The TOCTOU identity both sides compare: a file whose size and nanosecond mtime
    are unchanged is treated as the same content, and ``None`` (deleted,
    unreadable) is the callers' "treat as gone" value, never an exception.

    Consumers: ``hsync-client`` (``transfer.upload_file`` guard) and
    ``hsync-desktop`` (``engine/cli.py`` probe-cache key).
    """
    try:
        info = Path(path).stat()
    except OSError:
        return None
    return (info.st_size, info.st_mtime_ns)
