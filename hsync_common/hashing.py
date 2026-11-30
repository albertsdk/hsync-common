# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Shared SHA-256 hashing helpers for HSYNC projects.

Provides the canonical chunked checksum routines used by the client, the
server, and the shared :class:`hsync_common.models.file.File` model:

- :func:`adaptive_chunk_size` - pick a read chunk size from a file size.
- :func:`compute_sha256` - synchronous SHA-256 of a file (C-level streaming).
- :func:`compute_sha256_async` - asyncio variant (one executor hop).
"""

from __future__ import annotations

import re
from hashlib import file_digest, sha256
from typing import TypeGuard

from hsync_common.constants import (
    CHUNK_SIZE_LARGE,
    CHUNK_SIZE_MEDIUM,
    CHUNK_SIZE_SMALL,
    FILE_SIZE_MEDIUM,
    FILE_SIZE_SMALL,
)

# Precompiled hex-digest shape gate: a single C-level regex pass is far cheaper
# than a pure-Python ``all()`` generator over up to 64 characters.
_SHA256_HEX_RE = re.compile(r"[0-9a-fA-F]{64}\Z")


def is_sha256_hex(value: object) -> TypeGuard[str]:
    """Return True when *value* has the shape of a SHA-256 hex digest.

    Wire-supplied checksums must pass this before being compared with
    :func:`hmac.compare_digest`, which raises ``TypeError`` on non-ASCII
    strings — an unvalidated peer-supplied checksum would otherwise turn a
    routine integrity mismatch into an unhandled 500.
    """
    return isinstance(value, str) and bool(_SHA256_HEX_RE.fullmatch(value))


def is_lower_sha256_hex(value: object) -> TypeGuard[str]:
    """Return True when *value* is a lowercase SHA-256 hex digest.

    Some wire fields are canonically lowercase hex (tombstone keys, peer-download
    keys): ``hashlib.sha256(...).hexdigest()`` output. An uppercase variant is
    rejected because it could never match a locally computed key anyway.

    Consumers: ``hsync-common`` (``models.tombstone``, ``protocol.peer_download``);
    available to ``hsync-client``/``hsync-server`` through this shared module.
    """
    return is_sha256_hex(value) and value == value.lower()


def sha256_hex(text: str) -> str:
    """Return the lowercase SHA-256 hex digest of *text* (UTF-8).

    The privacy-preserving key derivation shared by the tombstones and the
    caches (a path, token or bucket name becomes an opaque fixed-length key);
    the producer twin of :func:`is_lower_sha256_hex`.

    Consumers: ``hsync-common`` (``models._util.tombstone_key``),
    ``hsync-server`` (``hashes``, ``arbitration``, ``auth``),
    ``hsync-client`` (``p2p_inventory``).
    """
    return sha256(text.encode("utf-8")).hexdigest()


def adaptive_chunk_size(file_size: int | None) -> int:
    """Pick an optimal read chunk size based on file size.

    Uses larger chunks for bigger files to improve throughput while keeping
    memory usage bounded.

    Args:
        file_size: Size of the file in bytes, or ``None`` if unknown.

    Returns:
        Chunk size in bytes (``CHUNK_SIZE_SMALL`` to ``CHUNK_SIZE_LARGE``).
    """
    if file_size is None:
        return CHUNK_SIZE_MEDIUM
    if file_size >= FILE_SIZE_MEDIUM:
        return CHUNK_SIZE_LARGE
    if file_size >= FILE_SIZE_SMALL:
        return CHUNK_SIZE_MEDIUM
    return CHUNK_SIZE_SMALL


def compute_sha256(filepath: str) -> str:
    """Compute the SHA-256 checksum of a file.

    Uses :func:`hashlib.file_digest`, which streams the file in C (single
    pass, zero per-chunk Python loop overhead), so memory stays bounded for
    large files.

    Args:
        filepath: Path to the file.

    Returns:
        Hexadecimal SHA-256 digest string.
    """
    with open(filepath, "rb") as f:
        return file_digest(f, sha256).hexdigest()


async def compute_sha256_async(filepath: str) -> str:
    """Asynchronously compute the SHA-256 checksum of a file.

    The digest is the sync :func:`compute_sha256` (C-level
    :func:`hashlib.file_digest`: single pass, memory bounded by the reader
    buffer) dispatched with a single ``asyncio.to_thread`` hop, so large files
    never block the event loop.

    Replaces the previous ``aiofiles`` implementation, which read the file in
    8 KB chunks and paid one executor round-trip per chunk: ~81 ms for a 16 MB
    file against ~11 ms here (7.2x, measured by the L1 hashing benchmark), with
    the same bounded-memory profile.

    Args:
        filepath: Path to the file.

    Returns:
        Hexadecimal SHA-256 digest string.
    """
    # Imported here rather than at module scope: ``hsync_common.hashing`` is
    # reachable from CLI startup paths (``hsync_common.protocol.pairing`` backs
    # the hsync-client flag validation), and a module-level ``asyncio`` import
    # would force that deep stdlib cost onto fast paths such as ``hsync
    # --version`` (guarded by ``hsync-client/tests/test_startup_imports.py``).
    # A coroutine only runs inside an active loop, so this is a ``sys.modules``
    # hit, not a real cost.
    import asyncio

    return await asyncio.to_thread(compute_sha256, filepath)
