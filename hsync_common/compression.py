# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Core compression utilities for HSYNC.

This module provides shared file compression/decompression using Zstandard (zstd),
with intelligent decision-making on when compression is beneficial.

Both hsync-client and hsync-server import from this module for the base
compression functionality, and may extend it with project-specific logic.
"""

import os
from collections.abc import Callable, Iterator
from contextlib import suppress
from io import BytesIO
from os import close, remove
from os.path import getsize, splitext
from tempfile import mkstemp
from threading import local
from typing import IO

import zstandard as zstd
from loguru import logger as log

# Compression level (1-22, default 3 is a good balance of speed/ratio).
COMPRESSION_LEVEL = 3

# "Fast" level for the directions where the *client* pays the compression CPU
# (upload to the server, LAN master/seeder serving peers): on semi-compressible
# input it is ~5x cheaper in CPU for ±2% output size (L1 compression benchmark,
# `bench/bench_compression.py`). Pick it through `compression_level()`.
COMPRESSION_LEVEL_FAST = 1

# Staging written beside its destination is reserved in slabs of this size: a
# free-space check per chunk would cost a statvfs every few KiB.
# Consumers: `decompress_file_to_file`, hsync-server (delta literal staging).
STAGING_SPACE_CHECK_BYTES = 8 * 1024 * 1024

# Content-Encoding header value for zstd compression.
# Consumed by hsync-server (api/files/download.py) for the HTTP Content-Encoding
# response header when serving compressed file downloads.
CONTENT_ENCODING_ZSTD = "zstd"

# =============================================================================
# Compression Thresholds
# =============================================================================

# Base threshold: 10KB
# Below 10KB, compression overhead often exceeds transfer time savings.
# Above 10KB, compression benefits clearly outweigh overhead.
MIN_SIZE_FOR_COMPRESSION = 10 * 1024  # 10 KB

# Upload threshold: 32KB
# Client CPU is more precious than server CPU; only compress medium-large
# files where the benefit is clear.
MIN_SIZE_FOR_UPLOAD = 32 * 1024  # 32 KB

# p2p mode threshold: 100KB
# Local network is very fast (1Gbps+); below 100KB the compression time
# exceeds the transfer time saved.
MIN_SIZE_FOR_P2P = 100 * 1024  # 100 KB

# File extensions that are already compressed (compression won't help).
#
# NOTE: only the *last* extension is extracted by os.path.splitext, so compound
# suffixes like ".tar.gz" or ".tgz" must appear here as their final component
# (i.e. ".gz", ".bz2", ".xz" — which are already present).  Compound strings
# such as ".tar.gz" would never be matched and have been removed to avoid
# confusion.
PRECOMPRESSED_EXTENSIONS = frozenset(
    {
        # ── Archives / compressed streams ────────────────────────────────────
        ".zip",
        ".gz",
        ".gzip",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".zst",
        ".zstd",
        ".lz4",
        ".lzma",
        ".lz",  # lz = lzip
        ".br",  # Brotli
        ".cab",
        ".dmg",
        ".pkg",
        ".msi",
        ".deb",
        ".rpm",
        # ── Application packages (zip/apk/jar-based, already compressed) ─────
        ".apk",
        ".ipa",
        ".jar",
        ".war",
        ".ear",
        ".nupkg",
        ".whl",  # Python wheel (zip)
        ".snap",  # Linux Snap (squashfs)
        # ── Images ───────────────────────────────────────────────────────────
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".avif",
        ".heic",
        ".heif",
        ".jp2",
        ".j2k",
        ".jpf",
        ".jpm",
        ".jpx",
        ".tiff",
        ".tif",
        ".psd",
        ".ico",
        ".icns",
        ".raw",
        ".cr2",
        ".nef",
        ".arw",
        ".dng",
        ".orf",
        ".rw2",
        # ── Audio ────────────────────────────────────────────────────────────
        ".mp3",
        ".aac",
        ".ogg",
        ".opus",
        ".flac",
        ".m4a",
        ".wma",
        ".alac",
        # ── Video ────────────────────────────────────────────────────────────
        ".mp4",
        ".mkv",
        ".avi",
        ".mov",
        ".wmv",
        ".flv",
        ".webm",
        ".m4v",
        ".mpeg",
        ".mpg",
        ".3gp",
        ".m2ts",
        ".mts",
        ".vob",
        ".ogv",
        # ── Documents (compressed internally by their container format) ───────
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
        ".odt",
        ".ods",
        ".odp",
        ".epub",
        ".pages",
        ".numbers",
        ".keynote",
        ".xps",
        ".cbz",
        ".cbr",
        # ── Fonts ────────────────────────────────────────────────────────────
        ".woff",
        ".woff2",
        ".eot",
        ".ttc",
        # ── Other ────────────────────────────────────────────────────────────
        ".sqlite",
        ".db",
    }
)


# Compressor/decompressor instances are NOT safe to share across threads on
# python-zstandard: concurrent use of a single instance — one-shot
# compress() included — corrupts streams and can segfault the process
# (reproduced empirically; see the concurrency
# regression test). Construction is the expensive part (tables + context),
# so instances are cached per *thread* instead of per call: the common
# pattern (a worker pool where each thread performs many compress or
# decompress operations) amortizes construction fully while never sharing
# an instance between two threads.
class _ThreadLocalZstd(local):
    """Per-thread zstd compressor/decompressor instances."""

    def __init__(self) -> None:
        self.compressors: dict[int, zstd.ZstdCompressor] = {}
        self.decompressor = zstd.ZstdDecompressor()


_zstd_tls = _ThreadLocalZstd()


def _compressor_for(level: int) -> zstd.ZstdCompressor:
    """Return the calling thread's compressor for *level*, built on first use."""
    compressors = _zstd_tls.compressors
    compressor = compressors.get(level)
    if compressor is None:
        compressor = zstd.ZstdCompressor(level=level)
        compressors[level] = compressor
    return compressor


def should_compress(
    filepath: str,
    size: int,
    transfer_type: str = "download",
    is_p2p: bool = False,
) -> bool:
    """
    Determine if a file should be compressed before transfer.

    Uses different thresholds based on transfer direction and network type:
    - Download (server -> client): 10KB threshold
    - Upload (client -> server):   32KB threshold (client CPU is more precious)
    - p2p mode (P2P local):       100KB threshold (local network is very fast)

    Args:
        filepath: Path to the file.
        size: Size of the file in bytes.
        transfer_type: "download" or "upload" (default: "download").
        is_p2p: True if operating in p2p mode (default: False).

    Returns:
        True if file should be compressed, False otherwise.
    """
    if is_p2p:
        threshold = MIN_SIZE_FOR_P2P
        context = "LAN"
    elif transfer_type == "upload":
        threshold = MIN_SIZE_FOR_UPLOAD
        context = "upload"
    else:
        threshold = MIN_SIZE_FOR_COMPRESSION
        context = "download"

    if size < threshold:
        log.debug(
            "Skip compression ({}): {} below threshold ({} < {} bytes)",
            context,
            filepath,
            size,
            threshold,
        )
        return False

    ext = splitext(filepath)[1].lower()
    if ext in PRECOMPRESSED_EXTENSIONS:
        log.debug("Skip compression: {} already compressed ({})", filepath, ext)
        return False

    return True


def compression_level(transfer_type: str = "download", is_p2p: bool = False) -> int:
    """Return the direction-aware zstd level (SSOT alongside :func:`should_compress`).

    ``download`` keeps :data:`COMPRESSION_LEVEL`: the server compresses and can
    afford the ratio. ``upload`` and LAN return :data:`COMPRESSION_LEVEL_FAST`:
    a client pays the CPU there, which is the same rationale as the higher size
    thresholds in :func:`should_compress`.

    Args:
        transfer_type: ``"download"`` or ``"upload"`` (default ``"download"``).
        is_p2p: True when operating in p2p mode (default False).
    """
    if is_p2p or transfer_type == "upload":
        return COMPRESSION_LEVEL_FAST
    return COMPRESSION_LEVEL


def compress_data(data: bytes, *, level: int = COMPRESSION_LEVEL) -> bytes:
    """Compress data using Zstandard.

    Args:
        data: Payload to compress.
        level: zstd level. Pass the result of :func:`compression_level` for the
            direction being served; the default (:data:`COMPRESSION_LEVEL`) is
            the download/server side.
    """
    return _compressor_for(level).compress(data)


def decompress_data(data: bytes, max_output_size: int = 100 * 1024 * 1024) -> bytes:
    """Decompress Zstandard-compressed data.

    Consumers: the client, server and common test suites (payload oracle);
    production paths stream through the capped decoders instead.

    Args:
        data: Compressed bytes.
        max_output_size: Optional hard cap on the decompressed size in
            bytes. MUST be passed whenever *data* comes from a remote peer:
            without it a small crafted frame expands to an attacker-chosen
            size in memory (decompression bomb). Enforced via a capped
            streaming read (works for frames with or without an embedded
            content size) so memory stays bounded by the cap.

    Returns:
        The decompressed bytes.

    Raises:
        zstd.ZstdError: On malformed input or when the decompressed size
            exceeds *max_output_size*.
    """
    if max_output_size < 0:
        raise ValueError("max_output_size must be >= 0")

    with _zstd_tls.decompressor.stream_reader(BytesIO(data)) as reader:
        out = reader.read(max_output_size + 1)
    if len(out) > max_output_size:
        raise zstd.ZstdError(f"Decompressed data exceeds max_output_size ({max_output_size} bytes)")
    return out


def decompress_stream(
    stream: IO[bytes],
    max_output_size: int,
    read_size: int = 1024 * 1024,
) -> Iterator[bytes]:
    """Yield decompressed chunks from a compressed byte stream, with a hard cap.

    Streams decompression so neither the compressed input nor the
    decompressed output is ever fully buffered in memory. MUST be used
    (with a meaningful *max_output_size*) whenever *stream* carries data
    from a remote peer (anti decompression-bomb).

    Args:
        stream: A readable binary stream of zstd-compressed data (e.g.
            ``response.raw`` of a streamed HTTP download).
        max_output_size: Hard cap on the total decompressed bytes.
        read_size: Maximum chunk size yielded at a time.

    Yields:
        Decompressed byte chunks, at most *read_size* each and at most
        *max_output_size* in total.

    Raises:
        zstd.ZstdError: On malformed input or when the decompressed size
            exceeds *max_output_size*.
        ValueError: If *max_output_size* is negative.
    """
    if max_output_size < 0:
        raise ValueError("max_output_size must be >= 0")

    produced = 0
    with _zstd_tls.decompressor.stream_reader(stream) as reader:
        while True:
            chunk = reader.read(read_size)
            if not chunk:
                return
            produced += len(chunk)
            if produced > max_output_size:
                raise zstd.ZstdError(
                    f"Decompressed data exceeds max_output_size ({max_output_size} bytes)"
                )
            yield chunk


def decompress_file_to_file(
    src_path: str,
    dst_path: str,
    max_output_size: int,
    space_guard: Callable[[int], None] | None = None,
) -> int:
    """Expand a zstd-compressed file into another file, streaming.

    Blocking (file I/O and CPU-bound decompression): async callers run it through
    ``asyncio.to_thread``. A failure leaves the partial output to the caller.

    Args:
        src_path: Path of the compressed input file.
        dst_path: Path of the output file to create/overwrite.
        max_output_size: Hard cap on the expanded bytes (anti
            decompression-bomb); a :class:`zstandard.ZstdError` is raised
            before the cap is exceeded.
        space_guard: Called with the bytes written since the last check, about
            once per ``STAGING_SPACE_CHECK_BYTES``, so the expanded copy is
            reserved as it grows (the source is still on disk meanwhile). It
            raises to abort the expansion.

    Returns:
        The number of decompressed bytes written (fsync'd before returning).

    Consumers: ``hsync-server`` (compressed uploads and delta literals) and
    ``hsync-client`` (delta literals of the P2P master).
    """
    total = 0
    since_guard = 0
    with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
        for chunk in decompress_stream(src, max_output_size=max_output_size):
            dst.write(chunk)
            total += len(chunk)
            since_guard += len(chunk)
            if space_guard is not None and since_guard >= STAGING_SPACE_CHECK_BYTES:
                space_guard(since_guard)
                since_guard = 0
        dst.flush()
        os.fsync(dst.fileno())
    return total


def compress_file_to_file(
    src: str, dst: str, read_size: int = 1024 * 1024, *, level: int = COMPRESSION_LEVEL
) -> int:
    """Stream-compress *src* into *dst*, returning the compressed size.

    Streaming file compressor for production upload paths: neither the
    source file nor the compressed frame is ever fully resident in memory
    (memory stays bounded by the *read_size* working chunks), so arbitrarily
    large files can be compressed for transfer without a RAM spike, and the
    first compressed bytes are available before the whole input has been read.

    Args:
        src: Path of the file to compress.
        dst: Path of the compressed output. Overwritten if it exists; the
            caller owns the file and must delete it when done.
        read_size: Source read chunk size.
        level: zstd level (see :func:`compression_level` for the
            direction-aware value).

    Returns:
        The compressed size in bytes (size of *dst* after the frame is
        finalized).

    Raises:
        OSError: Propagated from the underlying file operations.
        zstd.ZstdError: On compressor failure.
    """
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        # closefd=False: exiting the context finalizes (flushes) the zstd
        # frame into *fout* without closing it, so the enclosing with-block
        # stays the single owner of the output handle.
        with _compressor_for(level).stream_writer(fout, closefd=False) as writer:
            while chunk := fin.read(read_size):
                writer.write(chunk)
    return getsize(dst)


def compress_to_temp_file(
    src: str, *, level: int, prefix: str, directory: str | None = None
) -> str:
    """Stream-compress *src* into a new ``.zst`` temporary file; return its path.

    The caller owns the returned file and must delete it. On any failure the
    temporary file is removed before the error propagates, so a failed
    compression never leaks a partial frame.

    Consumers: ``hsync-client`` (compressed upload, delta literals on both the
    client and the p2p master side), tests.
    """
    fd, tmp_path = mkstemp(prefix=prefix, suffix=".zst", dir=directory)
    close(fd)
    try:
        compress_file_to_file(src, tmp_path, level=level)
    except BaseException:
        with suppress(OSError):
            remove(tmp_path)
        raise
    return tmp_path
