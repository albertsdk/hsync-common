# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Paths for same-directory transfer artifacts, including full-length filenames.

Every HSYNC transfer streams bytes to a sibling artifact before the atomic
commit: ``<final>.part`` for a full upload or download, ``<final>.delta.part``
plus its parked ``<final>.delta.part.lit`` payload for a delta rebuild, and the
server's ``<final>.backup`` overwrite snapshot. A filename already at the
255-byte component limit leaves no room for that suffix, so the artifact name
itself would fail with ``ENAMETOOLONG`` — the transfer could never start, resume
or finalize even though the final path is legal.

This module owns the naming once: the legacy sibling name is kept while it fits
(and while an in-flight artifact from an older version still exists), otherwise
the artifact is named after the destination's filename digest with a reserved
double ``.part`` suffix. Both properties matter:

- the compact name is bounded by the digest length, not by the user's filename;
- it always ends in ``.part``, so :func:`hsync_common.path_validation.is_internal_name`
  keeps it out of listings, scans and the wire (``PARTIAL_DOWNLOAD_SUFFIX``).

The compact name is derived, never guessed: every reader (upload status,
download fallback, delta apply, history, maintenance sweeps) resolves the same
path from the destination.

Consumers:
- ``hsync-server``: upload, download fallback, upload status, delta apply,
  history capture and maintenance.
- ``hsync-client``: full/compressed download, delta rebuild and the P2P master's
  upload/status endpoints.
"""

from __future__ import annotations

import errno
import hashlib
from pathlib import Path

from .path_validation import MAX_PATH_COMPONENT_BYTES

__all__ = ["needs_compact_name", "transfer_sidecar"]


def needs_compact_name(name: str, suffix: str = "") -> bool:
    """Whether *name* plus *suffix* exceeds the portable component limit.

    The name is measured as UTF-8 bytes (with ``surrogateescape`` for undecodable
    bytes from a local filesystem), which is what the kernel enforces.
    """
    return (
        len(name.encode("utf-8", "surrogateescape")) + len(suffix.encode("utf-8"))
        > MAX_PATH_COMPONENT_BYTES
    )


def transfer_sidecar(destination: str | Path, suffix: str) -> str:
    """Return the artifact path for *destination* with *suffix*, bounded in length.

    Keeps the legacy ``<destination><suffix>`` shape whenever it fits, so names,
    tooling and crash leftovers from earlier releases keep working. When it does
    not fit, derives ``.<digest><suffix>.part.part`` in the same directory.
    """
    path = Path(destination)
    legacy = str(path) + suffix
    if not needs_compact_name(path.name, suffix):
        return legacy

    # Some filesystems can store a multibyte legacy name beyond the UTF-8 cap.
    # Reuse any such in-flight artifact after an upgrade.
    try:
        Path(legacy).lstat()
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG):
            raise
    else:
        return legacy

    digest = hashlib.sha256(path.name.encode("utf-8", "surrogateescape")).hexdigest()
    # Two .part suffixes cannot be produced by a normal resumable upload:
    # its user-visible name would itself end in the reserved .part suffix.
    return str(path.with_name(f".hsync-{digest}{suffix}.part.part"))
