# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Shared SHA-256 hashing helpers for HSYNC projects.

Provides the canonical chunked checksum routines used by the client, the
server, and the shared :class:`hsync_common.models.file.File` model:

- :func:`adaptive_chunk_size` - pick a read chunk size from a file size.
- :func:`compute_sha256` - synchronous SHA-256 of a file (C-level streaming).
- :func:`compute_sha256_stream` - SHA-256 of an already-open descriptor.
- :func:`compute_sha256_async` - asyncio variant (one executor hop).
"""

from __future__ import annotations

import re
from hashlib import file_digest, sha256
from hmac import compare_digest
from typing import IO, Protocol, TypeGuard

from hsync_common.constants import (
    CHUNK_SIZE_LARGE,
    CHUNK_SIZE_MEDIUM,
    CHUNK_SIZE_SMALL,
    FILE_SIZE_MEDIUM,
    FILE_SIZE_SMALL,
)

# Precompiled hex-digest shape gate: a single C-level regex pass is far cheaper
# than a pure-Python ``all()`` generator over up to 64 characters.
_LOWER_HEX_RE = re.compile(r"[0-9a-f]+")
_SHA256_HEX_RE = re.compile(r"[0-9a-fA-F]{64}\Z")


def is_sha256_hex(value: object) -> TypeGuard[str]:
    """Return True when *value* has the shape of a SHA-256 hex digest.

    Wire-supplied checksums must pass this before being compared with
    :func:`hmac.compare_digest`, which raises ``TypeError`` on non-ASCII
    strings — an unvalidated peer-supplied checksum would otherwise turn a
    routine integrity mismatch into an unhandled 500.
    """
    return isinstance(value, str) and bool(_SHA256_HEX_RE.fullmatch(value))


def is_lower_hex(value: object, length: int) -> TypeGuard[str]:
    """Return True when *value* is exactly *length* lowercase hex characters.

    Consumers: ``hsync-common`` (``protocol.peer_auth``, ``protocol.rdv_tokens``)
    and ``hsync-server`` (admin key, account secrets).
    """
    return (
        isinstance(value, str)
        and len(value) == length
        and _LOWER_HEX_RE.fullmatch(value) is not None
    )


def is_lower_sha256_hex(value: object) -> TypeGuard[str]:
    """Return True when *value* is a lowercase SHA-256 hex digest.

    Some wire fields are canonically lowercase hex (tombstone keys, peer-download
    keys): ``hashlib.sha256(...).hexdigest()`` output. An uppercase variant is
    rejected because it could never match a locally computed key anyway.

    Consumers: ``hsync-common`` (``models.tombstone``, ``protocol.peer_download``);
    available to ``hsync-client``/``hsync-server`` through this shared module.
    """
    return is_lower_hex(value, 64)


def verify_sha256_digest(expected: object, actual: object) -> bool:
    """Compare two wire-supplied SHA-256 digests in constant time.

    Both operands must pass :func:`is_sha256_hex` first: ``compare_digest``
    raises ``TypeError`` on non-ASCII input, which would turn a routine integrity
    mismatch into an unhandled error. The comparison is case-sensitive; a caller
    whose wire field is case-insensitive normalises both sides before calling.

    Consumers: ``hsync-client`` upload integrity and ``hsync-server`` upload
    checksum verification.
    """
    if not is_sha256_hex(expected) or not is_sha256_hex(actual):
        return False
    return compare_digest(expected, actual)


def content_digest_matches(declared: object, actual: object) -> bool:
    """Whether a peer-declared ``expected_sha256`` names the content hashed as *actual*.

    The guard field accepts either hex case, so both sides are lowercased before
    :func:`verify_sha256_digest`. A malformed or missing digest never matches.

    Consumers: ``hsync-server`` (metadata and rename guards) and
    ``hsync-client`` (the same guards of the P2P master).
    """
    if not isinstance(declared, str) or not isinstance(actual, str):
        return False
    return verify_sha256_digest(declared.lower(), actual.lower())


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


class BinaryDigestSource(Protocol):
    """A binary stream the single-pass C hasher can read (`hashlib.file_digest`).

    Narrower than ``BinaryIO`` on purpose: :func:`compute_sha256_stream`
    promises one C-level pass, which requires ``readinto`` — a stream that only
    offers ``read`` would silently degrade to a per-chunk Python loop.
    """

    def readinto(self, buffer: bytearray, /) -> int: ...

    def readable(self) -> bool: ...


def compute_sha256_stream(stream: BinaryDigestSource) -> str:
    """Compute the SHA-256 checksum of an already-open binary *stream*.

    Reads from the stream's current position to EOF, so the digest describes
    the *open descriptor* rather than the path. A caller that pairs it with
    ``fstat`` results taken from that same descriptor publishes a size and a
    digest belonging to one content version; re-reading the path instead
    cannot guarantee that while a writer is active (the file can grow between
    the two reads, making the published size smaller than the content its
    digest describes).

    Consumers: ``hsync_common.models.file`` (``File.get``) and, through it,
    every metadata producer that publishes a ``(size, sha256sum)`` pair —
    ``hsync-client`` (watcher broadcast, bucket listing) and ``hsync-server``
    (file listing).

    Args:
        stream: File-like object opened in binary mode.

    Returns:
        Hexadecimal SHA-256 digest string.
    """
    return file_digest(stream, sha256).hexdigest()


def digest_of_descriptor(
    stream: IO[bytes],
    *,
    length: int | None = None,
    rewind: bool = True,
) -> str:
    """Compute SHA-256 over an open descriptor, optionally bounded and rewound.

    Reads at most *length* bytes (to EOF when ``None``) from the stream's
    current position. With ``rewind`` the stream is seeked back to offset 0
    before returning, so the caller can reuse the descriptor. This is the
    shared form of the "hash an open file, rewind, publish the digest" recipe
    used by the client P2P server and the server download path.

    Args:
        stream: Seekable binary stream.
        length: Maximum number of bytes to hash; ``None`` reads to EOF.
        rewind: Seek back to offset 0 after hashing.

    Returns:
        Hexadecimal SHA-256 digest string.
    """
    digest = sha256()
    remaining = length
    chunk_size = adaptive_chunk_size(length)
    while remaining is None or remaining > 0:
        read_size = chunk_size if remaining is None else min(remaining, chunk_size)
        chunk = stream.read(read_size)
        if not chunk:
            break
        digest.update(chunk)
        if remaining is not None:
            remaining -= len(chunk)
    if rewind:
        stream.seek(0)
    return digest.hexdigest()


def compute_block_digests(stream: IO[bytes], block_size: int) -> tuple[str, list[bytes]]:
    """Hash an open *stream* to EOF once, as a whole and block by block.

    The block digests tell the early-transfer sender which blocks changed after
    they were sent (ADR-0070); the first element is the ordinary file digest.

    Consumer: ``hsync_common.models.file::File.get_with_blocks``.
    """
    whole = sha256()
    blocks: list[bytes] = []
    while chunk := stream.read(block_size):
        whole.update(chunk)
        blocks.append(sha256(chunk).digest())
    return whole.hexdigest(), blocks


class BlockDigester:
    """The block digests of :func:`compute_block_digests` for bytes that arrive.

    Consumer: the upload endpoint of ``hsync-server``, whose fused checksum never
    reads the file again.
    """

    def __init__(self, block_size: int) -> None:
        """Create a digester for blocks of *block_size* bytes."""
        self._block_size = block_size
        self._filled = 0
        self._current = sha256()
        self._blocks: list[bytes] = []

    def update(self, data: bytes) -> None:
        """Add the next bytes of the file."""
        view = memoryview(data)
        while view:
            part = view[: self._block_size - self._filled]
            self._current.update(part)
            self._filled += len(part)
            view = view[len(part) :]
            if self._filled == self._block_size:
                self._blocks.append(self._current.digest())
                self._current, self._filled = sha256(), 0

    def digests(self) -> list[bytes]:
        """The digests so far, with the last block even if it is short."""
        return self._blocks + ([self._current.digest()] if self._filled else [])


def compute_sha256(filepath: str) -> str:
    """Compute the SHA-256 checksum of a file.

    Uses :func:`hashlib.file_digest`, which streams the file in C (single
    pass, zero per-chunk Python loop overhead), so memory stays bounded for
    large files. Delegates to :func:`compute_sha256_stream` so the two paths
    cannot drift.

    Args:
        filepath: Path to the file.

    Returns:
        Hexadecimal SHA-256 digest string.
    """
    with open(filepath, "rb") as f:
        return compute_sha256_stream(f)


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
