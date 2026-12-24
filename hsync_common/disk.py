# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Free-space guards shared by every HSYNC receiver.

Both sides of a transfer must refuse a write that would break the configured
free-space reserve: the server before spooling an upload, and the client before
starting a download (or the LAN master before accepting one). The *rule* — free
space must cover the reserve plus the bytes about to be written — is the same
everywhere; only the reaction differs (HTTP 507, logged skip, raised error).

:func:`check_free_space` owns the rule and returns a decision object, so a
change to the formula cannot leave one receiver behind. It takes the reserve in
**bytes** — the unit ``shutil.disk_usage`` reports and the unit every consumer
stores — and one operator surface exists for it: a human-readable size string
(``"500MB"``) parsed by :func:`hsync_common.format.parse_size` into those bytes
(``--min-free-disk-space`` for the client, ``HSYNC_MIN_FREE_DISK_SPACE`` for the
server, the settings field for the desktop and WD OS5).

Consumers: ``hsync-server`` (``api/utils.py::ensure_disk_space``),
``hsync-client`` (``transfer.py`` download guard, ``p2p_server.py`` upload
guard, ``main_logic.py`` startup check), shared tests.

The guard runs before a write; the disk can still fill *during* one (another
writer, a quota, a payload larger than announced). :func:`is_disk_full`
recognises that failure, so a receiver reports it as the same storage refusal
instead of a generic error.
"""

from __future__ import annotations

import errno
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from shutil import disk_usage

__all__ = [
    "BYTES_PER_MB",
    "FreeSpaceCheck",
    "check_free_space",
    "is_disk_full",
    "share_of_volume_bytes",
]

BYTES_PER_MB = 1024 * 1024  # consumers: hsync-desktop (MB spin-box bounds), tests


@dataclass(frozen=True, slots=True)
class FreeSpaceCheck:
    """Outcome of a free-space probe.

    Attributes:
        ok: Whether the write may proceed. Always ``True`` when the guard is
            disabled (``reserve_bytes <= 0``) or when the probe itself failed —
            an unreadable path is a warning, never a rejection.
        free_bytes: Free space reported by the probe (``0`` when it failed).
        required_bytes: Reserve plus the incoming payload, in bytes.
        error: The ``OSError`` text when the probe failed, else ``None``;
            callers log it as a warning.
    """

    ok: bool
    free_bytes: int
    required_bytes: int
    error: str | None

    @property
    def free_mb(self) -> int:
        """Free space in whole MB (for operator-facing messages)."""
        return int(self.free_bytes / BYTES_PER_MB)

    @property
    def required_mb(self) -> int:
        """Required space in whole MB (for operator-facing messages)."""
        return int(self.required_bytes / BYTES_PER_MB)


def share_of_volume_bytes(directory: str | Path, *, percent: int, floor_mb: int) -> int:
    """Byte budget for a store living under *directory*: a share of its volume.

    Both recovery stores (the client trash and the server history) size
    themselves from the filesystem that hosts them — the recycle-bin model —
    rather than from a fixed number, so a large volume gets a proportional
    allowance. The floor keeps a small volume usable, and an unreadable path
    falls back to the floor alone.

    Args:
        directory: Store root; a missing path probes its nearest existing ancestor.
        percent: Share of the volume's total size, in whole percent.
        floor_mb: Minimum budget in MB.

    Returns:
        The budget in bytes. Consumers: `hsync-client` (trash budget) and
        `hsync-server` (history retention).
    """
    floor = floor_mb * BYTES_PER_MB
    probe = Path(directory)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        total = disk_usage(probe).total
    except OSError:
        return floor
    return max(total * max(percent, 0) // 100, floor)


def check_free_space(
    path: str,
    *,
    reserve_bytes: int = 0,
    incoming_bytes: int = 0,
) -> FreeSpaceCheck:
    """Decide whether *path*'s filesystem can hold a write.

    Args:
        path: Filesystem location the write targets (a directory, or any path
            on the filesystem — ``disk_usage`` resolves to its mount).
        reserve_bytes: Free space to keep spare, in bytes. ``<= 0`` disables the
            check (returns ``ok=True`` without probing).
        incoming_bytes: Payload about to be written. ``0`` checks the reserve
            alone (startup guard).

    Returns:
        The :class:`FreeSpaceCheck` decision; never raises on a probe failure.
    """
    if reserve_bytes <= 0:
        return FreeSpaceCheck(ok=True, free_bytes=0, required_bytes=0, error=None)
    required = reserve_bytes + max(incoming_bytes, 0)
    try:
        free = disk_usage(path).free
    except OSError as exc:
        return FreeSpaceCheck(ok=True, free_bytes=0, required_bytes=required, error=str(exc))
    return FreeSpaceCheck(
        ok=free >= required,
        free_bytes=free,
        required_bytes=required,
        error=None,
    )


# ``EDQUOT`` is POSIX but absent on some platforms (Windows).
_DISK_FULL_ERRNOS = frozenset(
    code for code in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) if code is not None
)


def is_disk_full(exc: BaseException) -> bool:
    """Whether *exc*, or an exception it was raised from, is a full disk.

    A full filesystem (``ENOSPC``), an exhausted user quota (``EDQUOT``) and a
    full SQLite database (``SQLITE_FULL``) are one condition for a receiver:
    out of storage. The cause and context chain is walked because callers
    commonly wrap the ``OSError`` in their own error, even ``from None``
    (which hides the context from tracebacks but keeps it on the exception).

    Args:
        exc: The exception to classify.

    Returns:
        ``True`` when any exception in the chain reports a full disk.

    Consumers: ``hsync-server`` (``error_handlers``: 507 instead of 500).
    """
    seen: set[int] = set()
    pending: list[BaseException] = [exc]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, OSError) and current.errno in _DISK_FULL_ERRNOS:
            return True
        if isinstance(current, sqlite3.Error) and (
            getattr(current, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
        ):
            return True
        pending.extend(e for e in (current.__cause__, current.__context__) if e is not None)
    return False
