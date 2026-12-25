# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Cross-platform advisory file locks for HSYNC's on-disk state.

The consumers need the same primitive with different waiting semantics: the
per-directory :class:`hsync_client.runtime.identity.InstanceLock` and the server's
state-directory lock must fail immediately when another process holds them, while
the JSON trust stores
(:class:`hsync_client.trust.store.JsonStore`) wait for the writer.

POSIX uses ``flock``. Windows has no ``flock``, so both backends lock the same
one-byte ``msvcrt.locking`` range at offset 0 — different holders contend on the
same byte, which is what makes the Windows lock behave like the POSIX one. The
module is imported (and ``fcntl``/``msvcrt`` are loaded) lazily, so importing
``hsync_client.runtime.identity`` works on every platform.

Consumers: ``hsync-client`` (`identity.py`, `_trust_store.py`), ``hsync-server``
(`instance_lock.py`) and
``hsync-desktop`` (temporary-share orphan quiescence), so both sides use one
lock algorithm and one canonical path naming.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from hsync_common.hashing import sha256_hex

__all__ = ["exclusive_lock", "lock_blocking", "lock_path_for", "try_lock", "unlock"]


def lock_path_for(locks_dir: Path, root: str) -> Path:
    """Canonical lock path for *root* inside *locks_dir*.

    The client's ``InstanceLock`` and the Desktop's recovery probe must agree on
    this name; it is derived from the real path so a symlinked root maps to the
    same lock, and only the first 32 hex digits are kept.
    """
    digest = sha256_hex(os.path.realpath(root))[:32]
    return Path(locks_dir) / f"{digest}.lock"


def _windows() -> bool:
    """Whether this host needs the ``msvcrt`` backend (a seam for tests)."""
    return os.name == "nt"


def _msvcrt() -> dict[str, Any]:
    """Return the ``msvcrt`` namespace (imported lazily: Windows only)."""
    import msvcrt

    return vars(msvcrt)


def _seek_locked_byte(fd: int) -> None:
    """Position *fd* at offset 0 and make sure the locked byte exists.

    ``msvcrt.locking`` locks a byte *range*; a zero-length file has none, so a
    NUL is written first (callers hold the file open for writing).
    """
    if os.fstat(fd).st_size == 0:
        os.write(fd, b"\0")
    os.lseek(fd, 0, os.SEEK_SET)


def lock_blocking(fd: int) -> None:
    """Wait until this process owns the lock on *fd*."""
    if _windows():  # pragma: no cover - exercised by Windows packaging
        api = _msvcrt()
        _seek_locked_byte(fd)
        api["locking"](fd, api["LK_LOCK"], 1)
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_EX)


def try_lock(fd: int) -> bool:
    """Take the lock on *fd* without waiting; False when another holder has it.

    Raises:
        OSError: the filesystem cannot lock the file (POSIX), so the answer is
            unknown; it must not be reported as a running holder.
    """
    if _windows():  # pragma: no cover - exercised by Windows packaging
        api = _msvcrt()
        _seek_locked_byte(fd)
        try:
            api["locking"](fd, api["LK_NBLCK"], 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def unlock(fd: int) -> None:
    """Release the lock held on *fd*; best-effort (a stale fd never raises)."""
    try:
        if _windows():  # pragma: no cover - exercised by Windows packaging
            api = _msvcrt()
            os.lseek(fd, 0, os.SEEK_SET)
            api["locking"](fd, api["LK_UNLCK"], 1)
            return
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Hold the lock on *lock_path*, waiting for any other thread or process.

    The file is created owner-only and left in place: removing it would let two
    holders lock different files. Not reentrant.

    Consumers: ``hsync_common.ssl_utils`` and ``hsync-client`` (``identity.py``),
    so two processes on their first start agree on one identity.
    """
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        lock_blocking(fd)
        try:
            yield
        finally:
            unlock(fd)
    finally:
        os.close(fd)
