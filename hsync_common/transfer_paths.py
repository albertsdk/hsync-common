# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Paths for same-directory transfer artifacts, including full-length filenames.

Every HSYNC transfer streams bytes to a sibling artifact before the atomic
commit: ``<final>.hsync-part`` for a full upload or download,
``<final>.delta.hsync-part`` plus its parked ``<final>.delta.lit.hsync-part``
payload for a delta rebuild, and the server's
``<final>.backup.hsync-part`` overwrite snapshot (a reserved name, so no peer can
upload a file the server would take for its snapshot). A filename already at the
255-byte component limit leaves no room for that suffix, so the artifact name
itself would fail with ``ENAMETOOLONG``: the transfer could never start, resume
or finalize even though the final path is legal.

This module owns the naming: the artifact keeps the readable
``<destination><suffix>`` shape while it fits, and otherwise is named after the
destination's filename digest, followed by the suffix and a second
``.hsync-part``. Both properties matter:

- the compact name is bounded by the digest length, not by the user's filename;
- it ends in ``.hsync-part``, so
  :func:`hsync_common.path_validation.is_internal_name` keeps it out of listings,
  scans and the wire (``PARTIAL_DOWNLOAD_SUFFIX``).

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

import hashlib
from pathlib import Path

from .constants import PARTIAL_DOWNLOAD_SUFFIX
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

    The readable ``<destination><suffix>`` name is used while it fits; a filename
    that already reaches the component limit gets a bounded
    ``.hsync-<digest><suffix>.hsync-part`` sibling in the same directory instead.
    """
    path = Path(destination)
    if not needs_compact_name(path.name, suffix):
        return str(path) + suffix
    digest = hashlib.sha256(path.name.encode("utf-8", "surrogateescape")).hexdigest()
    # The extra suffix keeps the compact name apart from the ordinary sidecar of
    # any user file: that file's name would itself end in the reserved suffix.
    return str(path.with_name(f".hsync-{digest}{suffix}{PARTIAL_DOWNLOAD_SUFFIX}"))
