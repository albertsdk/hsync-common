# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Filesystem materialisation of a structural symlink (path + target).

Every transport that recreates a symlink from the wire follows the same rules:
the link location is already confined by the caller, the target must stay inside
the bucket, a link that already points at the target is a converged echo, an
existing file/link is replaced, an empty directory is removed, a non-empty
directory is refused, and a host without symlink support skips the link instead
of failing the whole transfer.

Consumers: ``hsync-client`` (transfer apply, inbound event, LAN master) and
``hsync-server`` (``POST /symlinks``).
"""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path

from .fs import create_symlink_or_skip, remove_with_retry
from .path_validation import is_safe_symlink_target

__all__ = ["SymlinkResult", "materialize_symlink"]


class SymlinkResult(StrEnum):
    """Outcome of :func:`materialize_symlink` (mapped to transport responses)."""

    CREATED = "created"
    UNCHANGED = "unchanged"
    SKIPPED_UNSUPPORTED = "skipped"
    REFUSED_NON_EMPTY = "refused-non-empty"
    UNSAFE_TARGET = "unsafe-target"
    MISSING_TARGET = "missing-target"


def materialize_symlink(
    link_path: str | Path,
    target: str,
    bucket_root: str | Path,
) -> SymlinkResult:
    """Recreate *target* as the symlink *link_path*, confined to *bucket_root*.

    The caller confines *link_path* without dereferencing its final component;
    this helper validates the target and owns the mutation policy shared by
    every transport.
    """
    if not target:
        return SymlinkResult.MISSING_TARGET

    path = Path(link_path)
    if not is_safe_symlink_target(str(path), target, str(bucket_root)):
        return SymlinkResult.UNSAFE_TARGET

    if path.is_symlink():
        try:
            if os.readlink(path) == target:
                return SymlinkResult.UNCHANGED
        except OSError:
            pass

    parent = path.parent
    if not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)

    if path.is_dir() and not path.is_symlink():
        try:
            path.rmdir()
        except OSError:
            return SymlinkResult.REFUSED_NON_EMPTY
    elif path.is_symlink() or path.exists():
        remove_with_retry(str(path))

    if create_symlink_or_skip(target, str(path)):
        return SymlinkResult.CREATED
    return SymlinkResult.SKIPPED_UNSUPPORTED
