# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Source side of early downloads (ADR-0071).

Tracks what other devices may read before a commit: the staging file of a
transfer session, a file that grows on the p2p master itself, or an ordinary
upload that is being received. The registry
decides which frames go out and when, serves whole blocks and keeps the manifest
of a committed file for a while. Delivering the frames and authorizing the
requests stay with the host.

Consumers: ``hsync_common.stream_store``, ``hsync-server`` and the p2p master in
``hsync-client``.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from hsync_common.fs import open_regular
from hsync_common.hashing import is_sha256_hex
from hsync_common.path_validation import validate_remote_relpath
from hsync_common.protocol.stream_reads import (
    STREAM_MANIFEST_RETENTION_S,
    STREAM_READ_MAX_BYTES,
    StreamClosedFrame,
    StreamManifest,
    StreamOpenFrame,
    StreamProgressFrame,
)
from hsync_common.protocol.stream_sessions import STREAM_BLOCK_SIZE, STREAM_LEASE_S

__all__ = [
    "UPLOAD_MIN_SIZE",
    "StreamReadLimitError",
    "StreamReadNotFoundError",
    "StreamReadOpenError",
    "StreamReads",
]

PROGRESS_INTERVAL_S = 1.0
# An idle session is still announced this often, or its readers would give up.
KEEPALIVE_INTERVAL_S = STREAM_LEASE_S / 4
# Smaller uploads end before reading them early would save anything noticeable.
UPLOAD_MIN_SIZE = 64 * 1024 * 1024


class StreamReadNotFoundError(LookupError):
    """Unknown or discarded session, or a manifest that is no longer kept (404)."""


class StreamReadOpenError(RuntimeError):
    """The session has no manifest yet (409)."""


class StreamReadLimitError(RuntimeError):
    """Too many early reads at the same time (503)."""


@dataclass(eq=False)
class _Read:
    read_id: str
    bucket: str
    path: str
    # The device that writes the file: it is never told about its own session.
    origin: str
    source: str
    available: int = 0
    announced: float = 0.0
    # Known from the start for an upload only.
    size: int | None = None
    sha256sum: str | None = None
    manifest: StreamManifest | None = None
    # The upload was interrupted; the sender may continue it until ``expires``.
    suspended: bool = False
    expires: float = 0.0


# (bucket, frame, origin CID to skip)
Publish = Callable[[str, dict[str, Any], str], None]
# (bucket, origin CID) -> whether any other device reads early
Audience = Callable[[str, str], bool]


class StreamReads:
    """Registry of the readable sessions of one source (thread-safe)."""

    def __init__(
        self,
        publish: Publish,
        *,
        max_concurrent: int,
        audience: Audience = lambda _bucket, _origin: True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a registry.

        Args:
            publish: Delivers one frame to the readers of a bucket. Called from
                any thread, never with the registry's lock held.
            max_concurrent: Block reads served at the same time.
            audience: Whether a bucket has readers besides the sending device.
            clock: Monotonic time source (tests).
        """
        self._publish = publish
        self._audience = audience
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._clock = clock
        self._lock = threading.Lock()
        self._reads: dict[str, _Read] = {}

    # ----- life of a session -----

    def open(self, *, bucket: str, path: str, origin: str, source: str, available: int = 0) -> str:
        """Announce a session whose bytes are in *source*; return its ``read_id``."""
        path = validate_remote_relpath(path) or path
        read = _Read(uuid.uuid4().hex, bucket, path, origin, source, available)
        read.announced = self._clock()
        with self._lock:
            self._purge_locked()
            self._reads[read.read_id] = read
        self._publish(bucket, self._open_frame(read), origin)
        return read.read_id

    def open_upload(
        self,
        *,
        bucket: str,
        path: str,
        origin: str,
        source: str,
        size: int,
        sha256sum: str,
        available: int = 0,
    ) -> str | None:
        """Announce an ordinary upload whose bytes arrive in order in *source*.

        Returns ``None`` when nobody would gain: the file is small or no other
        device reads early. An upload interrupted by :meth:`suspend` continues
        under its ``read_id``, so the readers keep what they hold.
        """
        canonical = validate_remote_relpath(path)
        sha256sum = sha256sum.lower()
        if (
            canonical is None
            or size < UPLOAD_MIN_SIZE
            or not is_sha256_hex(sha256sum)
            or not self._audience(bucket, origin)
        ):
            return None
        wanted = (bucket, canonical, origin, sha256sum)
        with self._lock:
            self._purge_locked()
            read = next(
                (
                    r
                    for r in self._reads.values()
                    if r.suspended and (r.bucket, r.path, r.origin, r.sha256sum) == wanted
                ),
                None,
            ) or _Read(uuid.uuid4().hex, bucket, canonical, origin, source)
            read.source, read.available, read.suspended = source, available, False
            read.size, read.sha256sum = size, sha256sum
            read.announced = self._clock()
            self._reads[read.read_id] = read
        self._publish(bucket, self._open_frame(read), origin)
        return read.read_id

    def suspend(self, read_id: str) -> None:
        """Keep an interrupted upload for as long as its readers wait for it."""
        with self._lock:
            read = self._reads.get(read_id)
            if read is not None and read.manifest is None:
                read.suspended = True
                read.expires = self._clock() + STREAM_LEASE_S

    @contextmanager
    def kept_alive(self, read_id: str | None) -> Iterator[None]:
        """Keep the readers waiting while the received file is verified and published.

        Hashing a very large file takes longer than the lease.
        """
        done = threading.Event()

        def run() -> None:
            while not done.wait(KEEPALIVE_INTERVAL_S / 2):
                with self._lock:
                    read = self._reads.get(read_id or "")
                if read is None:
                    return
                self.advance(read.read_id, read.available)

        if read_id is not None:
            threading.Thread(target=run, name="hsync-stream-keepalive", daemon=True).start()
        try:
            yield
        finally:
            done.set()

    def move(self, read_id: str, *, path: str, source: str) -> None:
        """Follow a rename of the file: announce the session again with its new path."""
        with self._lock:
            read = self._reads.get(read_id)
            canonical = validate_remote_relpath(path)
            if read is None or read.source == source or canonical is None:
                return
            read.path, read.source = canonical, source
        self._publish(read.bucket, self._open_frame(read), read.origin)

    def advance(self, read_id: str, available: int) -> None:
        """Record *available* readable bytes and tell the readers when it is due.

        Also the keep-alive of a session that does not grow.
        """
        now = self._clock()
        with self._lock:
            read = self._reads.get(read_id)
            if read is None or read.manifest is not None:
                return
            grew = available != read.available
            read.available = available
            if now - read.announced < (PROGRESS_INTERVAL_S if grew else KEEPALIVE_INTERVAL_S):
                return
            read.announced = now
        frame = StreamProgressFrame(read_id=read_id, available=available)
        self._publish(read.bucket, frame.to_wire(), read.origin)

    def commit(
        self, read_id: str, *, path: str, size: int, sha256sum: str, blocks: Sequence[bytes]
    ) -> None:
        """Announce the committed file and start serving its manifest.

        Call it before the ordinary file event, so that a reader that reacts to
        the event already finds the manifest.
        """
        canonical = validate_remote_relpath(path)
        if canonical is None:
            self.discard(read_id)
            return
        manifest = StreamManifest(
            path=canonical,
            size=size,
            sha256sum=sha256sum,
            block_size=STREAM_BLOCK_SIZE,
            blocks=[digest.hex() for digest in blocks],
        )
        with self._lock:
            read = self._reads.get(read_id)
            if read is None or read.manifest is not None:
                return
            read.manifest = manifest
            read.expires = self._clock() + STREAM_MANIFEST_RETENTION_S
        frame = StreamClosedFrame(
            read_id=read_id, outcome="committed", path=canonical, size=size, sha256sum=sha256sum
        )
        self._publish(read.bucket, frame.to_wire(), read.origin)

    def discard(self, read_id: str) -> None:
        """End a session that is not committed; without effect after a commit."""
        with self._lock:
            read = self._reads.get(read_id)
            if read is None or read.manifest is not None:
                return
            del self._reads[read_id]
        frame = StreamClosedFrame(read_id=read_id, outcome="discarded")
        self._publish(read.bucket, frame.to_wire(), read.origin)

    def reset(self) -> None:
        """Forget everything without telling anybody (role change, shutdown)."""
        with self._lock:
            self._reads.clear()

    # ----- requests -----

    def open_frames(self, bucket: str, reader: str) -> list[dict[str, Any]]:
        """The announcements a device that has just connected needs."""
        with self._lock:
            self._purge_locked()
            reads = [
                read
                for read in self._reads.values()
                if read.bucket == bucket
                and read.manifest is None
                and not read.suspended
                and read.origin != reader
            ]
        return [self._open_frame(read) for read in reads]

    def acquire_slot(self) -> None:
        """Take one of the concurrent block reads; it covers sending the body too."""
        if not self._slots.acquire(blocking=False):
            raise StreamReadLimitError("Too many early reads")

    def release_slot(self) -> None:
        """Return a slot of :meth:`acquire_slot`."""
        self._slots.release()

    @contextmanager
    def slot(self) -> Iterator[None]:
        """:meth:`acquire_slot` for a caller that sends the body itself."""
        self.acquire_slot()
        try:
            yield
        finally:
            self.release_slot()

    def read_blocks(self, read_id: str, *, bucket: str, offset: int) -> bytes:
        """Return available whole blocks from *offset*; empty when there are none yet.

        The file is opened for each read: on Windows an open handle would stop its
        writer from renaming or deleting it.

        Raises:
            ValueError: *offset* is not the start of a block.
        """
        if offset < 0 or offset % STREAM_BLOCK_SIZE:
            raise ValueError("The offset is not a multiple of the block size")
        read = self._find(read_id, bucket)
        length = min(read.available - offset, STREAM_READ_MAX_BYTES)
        if length <= 0 or read.manifest is not None:
            return b""
        try:
            with open_regular(read.source) as stream:
                stream.seek(offset)
                data = stream.read(length)
        except FileNotFoundError:
            return b""  # committed, discarded or replaced right now
        return data[: len(data) - len(data) % STREAM_BLOCK_SIZE]

    def manifest(self, read_id: str, *, bucket: str) -> StreamManifest:
        """Return the manifest of a committed session."""
        manifest = self._find(read_id, bucket).manifest
        if manifest is None:
            raise StreamReadOpenError("The transfer session is still open")
        return manifest

    # ----- internals -----

    def _find(self, read_id: str, bucket: str) -> _Read:
        with self._lock:
            self._purge_locked()
            read = self._reads.get(read_id)
        if read is None or read.bucket != bucket:
            raise StreamReadNotFoundError("Unknown transfer session")
        return read

    def _purge_locked(self) -> None:
        now = self._clock()
        ended = [
            r for r in self._reads.values() if (r.manifest or r.suspended) and r.expires <= now
        ]
        for read in ended:
            del self._reads[read.read_id]

    @staticmethod
    def _open_frame(read: _Read) -> dict[str, Any]:
        return StreamOpenFrame(
            read_id=read.read_id,
            path=read.path,
            block_size=STREAM_BLOCK_SIZE,
            available=read.available,
            size=read.size,
            sha256sum=read.sha256sum,
        ).to_wire()
