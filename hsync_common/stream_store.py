# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Receiver side of the early-transfer sessions (ADR-0070).

One registry owns the life of a session (open, block writes, lease, end) and its
staging file, so the FastAPI server and the p2p master cannot drift on
addressing, ownership, expiry or cleanup. What a session is allowed to write
(authorization, quota, free space) and how the finished file is published stay
with the host.

Consumers: ``hsync-server`` (``stream_sessions.py``) and ``hsync-client``
(``p2p/endpoints/streams.py``).
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import zstandard as zstd

from hsync_common.constants import PARTIAL_DOWNLOAD_SUFFIX
from hsync_common.path_validation import validate_remote_relpath
from hsync_common.protocol.stream_sessions import (
    STREAM_BLOCK_SIZE,
    STREAM_LEASE_S,
    STREAM_MAX_WRITE_BYTES,
)
from hsync_common.stream_reads import StreamReads

__all__ = [
    "BlockWriter",
    "StreamBusyError",
    "StreamLimitError",
    "StreamNotFoundError",
    "StreamSession",
    "StreamStore",
    "StreamWriteError",
    "is_stream_staging",
    "new_staging_path",
    "remove_stream_staging",
    "seal_staging",
]

_STAGING_PREFIX = ".hsync-stream-"


class StreamNotFoundError(LookupError):
    """Unknown, ended or expired session, or one opened by somebody else (404)."""


class StreamLimitError(RuntimeError):
    """The owner or the bucket already holds its share of open sessions (429)."""


class StreamBusyError(RuntimeError):
    """Another request is using the session (409)."""


class StreamWriteError(ValueError):
    """A block write breaks the addressing or encoding rules (400)."""


def is_stream_staging(name: str) -> bool:
    """Whether *name* is the staging file of a session.

    Consumers: :func:`remove_stream_staging` and tests.
    """
    return name.startswith(_STAGING_PREFIX) and name.endswith(PARTIAL_DOWNLOAD_SUFFIX)


def new_staging_path(directory: str | Path) -> Path:
    """Return an unused staging name in *directory* (the bucket root).

    It never contains an id of the session: whoever can list the directory must
    not be able to use the session.

    Consumers: :meth:`StreamStore.open` and ``hsync-client``'s early downloads.
    """
    return Path(directory) / f"{_STAGING_PREFIX}{uuid.uuid4().hex}{PARTIAL_DOWNLOAD_SUFFIX}"


def remove_stream_staging(directory: str | Path) -> int:
    """Delete the staging files a previous process left in *directory*.

    Sessions do not survive a restart. Only the direct children are looked at,
    because staging lives in the bucket root, and the resumable ``.hsync-part`` files
    of ordinary uploads are left alone.

    Consumer: ``hsync-server`` startup (the client's leftover sweep already
    removes every ``.hsync-part`` that is not in flight).
    """
    removed = 0
    try:
        entries = [entry.path for entry in os.scandir(directory) if is_stream_staging(entry.name)]
    except OSError:
        return 0
    for path in entries:
        try:
            os.unlink(path)
        except OSError:
            continue
        removed += 1
    return removed


@dataclass(eq=False)
class StreamSession:
    """One open session. ``size`` is what the staging file holds so far."""

    stream_id: str
    owner: str
    bucket: str
    path: str
    staging: str
    deadline: float
    # Whatever the host must remember from the open until the commit.
    context: Any = None
    # Under which other devices may read the staging file (``StreamStore.reads``).
    read_id: str = ""
    size: int = 0
    # Bytes of a write in progress beyond ``size``: a quota sees them at once.
    reserved: int = 0
    ended: bool = False
    # Why the registry dropped the session while a write was using it.
    abandoned: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def received(self) -> int:
        """Bytes in complete blocks: where the sender continues."""
        return self.size - self.size % STREAM_BLOCK_SIZE


class BlockWriter:
    """Sink of one block write: decodes, bounds and places the body."""

    def __init__(self, raw: IO[bytes], length: int, *, compressed: bool) -> None:
        self._raw = raw
        self._left = length
        # ``stream_writer`` hands the output over in small pieces, so the bound is
        # enforced before a hostile frame can expand in memory.
        self._decoder = (
            zstd.ZstdDecompressor().stream_writer(self, closefd=False) if compressed else None
        )

    def feed(self, chunk: bytes) -> None:
        """Accept the next piece of the request body."""
        if self._decoder is None:
            self.write(chunk)
            return
        try:
            self._decoder.write(chunk)
        except zstd.ZstdError as exc:
            raise StreamWriteError(f"Invalid compressed payload: {exc}") from exc

    def write(self, data: bytes) -> int:
        """Store decoded bytes (the decoder's sink; callers use :meth:`feed`)."""
        if len(data) > self._left:
            raise StreamWriteError("The body is longer than the declared size")
        self._raw.write(data)
        self._left -= len(data)
        return len(data)

    def finish(self) -> None:
        """Refuse a body shorter than declared."""
        if self._left:
            raise StreamWriteError("The body is shorter than the declared size")


class StreamStore:
    """Registry of the open sessions of one receiver (thread-safe)."""

    def __init__(
        self,
        *,
        max_per_owner: int,
        max_per_bucket: int,
        lease_s: float = STREAM_LEASE_S,
        reads: StreamReads | None = None,
        on_open: Callable[[StreamSession], None] | None = None,
        on_end: Callable[[StreamSession, str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a registry.

        Args:
            max_per_owner: Sessions one account or device may hold per bucket.
            max_per_bucket: Sessions all of them may hold in one bucket.
            lease_s: Idle time after which a session is removed.
            reads: Announces the sessions to the devices that read early. A
                discard is announced here; the host announces the outcome of a
                session it took for a commit.
            on_open: Called before the staging file is created.
            on_end: Called once per session that ends without being taken for a
                commit, with the reason, after its staging file is gone.
            clock: Monotonic time source (tests).
        """
        self._max_per_owner = max_per_owner
        self._max_per_bucket = max_per_bucket
        self._lease_s = lease_s
        self.reads = reads
        self._on_open = on_open
        self._on_end = on_end
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, StreamSession] = {}
        self._timer: threading.Timer | None = None

    # ----- life of a session -----

    def open(
        self,
        *,
        owner: str,
        bucket: str,
        path: str,
        directory: str,
        cid: str = "",
        context: Any = None,
    ) -> StreamSession:
        """Create a session with an empty staging file in *directory*.

        *cid* is the device that sends the file; it gets no early-read frames.
        """
        if validate_remote_relpath(path) is None:
            raise StreamWriteError("Invalid path")
        self.expire()
        session = StreamSession(
            stream_id=uuid.uuid4().hex,
            owner=owner,
            bucket=bucket,
            path=path,
            staging=str(new_staging_path(directory)),
            deadline=self._clock() + self._lease_s,
            context=context,
        )
        with self._lock:
            in_bucket = [s for s in self._sessions.values() if s.bucket == bucket]
            if (
                len(in_bucket) >= self._max_per_bucket
                or sum(s.owner == owner for s in in_bucket) >= self._max_per_owner
            ):
                raise StreamLimitError("Too many open transfer sessions")
            self._sessions[session.stream_id] = session
            if self._on_open is not None:
                self._on_open(session)
            try:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                os.close(os.open(session.staging, flags, 0o600))
            except OSError:
                del self._sessions[session.stream_id]
                session.ended = True
                if self._on_end is not None:
                    self._on_end(session, "the staging file cannot be created")
                raise
            self._arm_timer_locked()
        if self.reads is not None:
            session.read_id = self.reads.open(
                bucket=bucket, path=path, origin=cid, source=session.staging
            )
            if session.ended:  # reset meanwhile: nobody else would withdraw it
                self.reads.discard(session.read_id)
        return session

    def get(self, stream_id: str, *, owner: str, bucket: str) -> StreamSession:
        """Return the live session and renew its lease."""
        with self._lock:
            session = self._sessions.get(stream_id)
            if session is None or session.owner != owner or session.bucket != bucket:
                raise StreamNotFoundError("Unknown transfer session")
            now = self._clock()
            if session.deadline > now or session.lock.locked():
                session.deadline = now + self._lease_s
                live = True
            else:
                live = False
        if live:
            if self.reads is not None:
                self.reads.advance(session.read_id, session.received)
            return session
        self.expire()
        raise StreamNotFoundError("Unknown transfer session")

    @contextmanager
    def writing(
        self, session: StreamSession, *, offset: int, length: int, compressed: bool
    ) -> Iterator[BlockWriter]:
        """Place one body of *length* decoded bytes at *offset*.

        The received length advances only when the whole body arrived, so an
        interrupted write is simply repeated.
        """
        if not session.lock.acquire(blocking=False):
            raise StreamBusyError("The transfer session is in use")
        try:
            self._require_live(session)
            self._check_write(session, offset, length)
            end = offset + length
            session.reserved = max(0, end - session.size)
            with _open_staging(session) as raw:
                raw.seek(offset)
                writer = BlockWriter(raw, length, compressed=compressed)
                yield writer
                writer.finish()
            session.size = max(session.size, end)
            if self.reads is not None:
                self.reads.advance(session.read_id, session.received)
        finally:
            session.reserved = 0
            session.deadline = self._clock() + self._lease_s
            session.lock.release()
            if session.abandoned:
                self._end_unless_busy(session, session.abandoned)

    @staticmethod
    def _check_write(session: StreamSession, offset: int, length: int) -> None:
        if not 0 < length <= STREAM_MAX_WRITE_BYTES:
            raise StreamWriteError("Invalid size of the block write")
        if offset < 0 or offset % STREAM_BLOCK_SIZE:
            raise StreamWriteError("The offset is not a multiple of the block size")
        if offset > session.received:
            raise StreamWriteError("The write would leave a gap")
        if length % STREAM_BLOCK_SIZE and offset + length < session.size:
            raise StreamWriteError("Only the last block may be short")

    def take(self, stream_id: str, *, owner: str, bucket: str) -> StreamSession:
        """End the session and hand its staging file to the caller (commit).

        The caller publishes or removes the file; ``on_end`` is not called.
        """
        session = self.get(stream_id, owner=owner, bucket=bucket)
        if not session.lock.acquire(blocking=False):
            raise StreamBusyError("The transfer session is in use")
        try:
            self._require_live(session)
            session.ended = True
            with self._lock:
                self._sessions.pop(stream_id, None)
        finally:
            session.lock.release()
        return session

    def discard(self, stream_id: str, *, owner: str, bucket: str, reason: str) -> None:
        """End the session and delete its staging file."""
        session = self.get(stream_id, owner=owner, bucket=bucket)
        # A write in progress finishes first: its handle must not outlive the file.
        with session.lock:
            self._end(session, reason)

    def expire(self) -> int:
        """Remove the sessions whose lease ran out; return how many."""
        now = self._clock()
        with self._lock:
            stale = [s for s in self._sessions.values() if s.deadline <= now]
        removed = 0
        for session in stale:
            if not session.lock.acquire(blocking=False):
                continue  # a slow body still renews the lease when it ends
            try:
                if session.deadline <= now:
                    removed += self._end(session, "the sender stopped responding")
            finally:
                session.lock.release()
        return removed

    def reset(self, reason: str = "the receiver stopped") -> None:
        """End every session (role change, shutdown, tests).

        A write in progress may wait for a slow sender, so it is not waited for:
        it ends its session itself.
        """
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        for session in sessions:
            session.abandoned = reason
            self._end_unless_busy(session, reason)

    def staged_bytes(self, bucket: str) -> int:
        """Bytes the open sessions of *bucket* hold, writes in progress included.

        Consumer: ``hsync-server``'s storage quota.
        """
        with self._lock:
            return sum(s.size + s.reserved for s in self._sessions.values() if s.bucket == bucket)

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    # ----- internals -----

    @staticmethod
    def _require_live(session: StreamSession) -> None:
        if session.ended or session.abandoned:
            raise StreamNotFoundError("Unknown transfer session")

    def _end_unless_busy(self, session: StreamSession, reason: str) -> None:
        if session.lock.acquire(blocking=False):
            try:
                self._end(session, reason)
            finally:
                session.lock.release()

    def _end(self, session: StreamSession, reason: str) -> bool:
        """Drop one session (its lock held); ``False`` when it already ended."""
        if session.ended:
            return False
        session.ended = True
        with self._lock:
            self._sessions.pop(session.stream_id, None)
        try:
            os.unlink(session.staging)
        except OSError:
            pass
        if self.reads is not None:
            self.reads.discard(session.read_id)
        if self._on_end is not None:
            self._on_end(session, reason)
        return True

    def _arm_timer_locked(self) -> None:
        """Sweep on a timer while sessions exist: no later request is guaranteed."""
        if self._timer is not None or not self._sessions:
            return
        timer = threading.Timer(self._lease_s, self._on_timer)
        timer.daemon = True
        timer.name = "hsync-stream-expiry"
        self._timer = timer
        timer.start()

    def _on_timer(self) -> None:
        try:
            self.expire()
        finally:
            with self._lock:
                self._timer = None
                self._arm_timer_locked()


def _open_staging(session: StreamSession) -> IO[bytes]:
    """Open the staging file; without it (bucket removed) the session is gone."""
    try:
        return open(session.staging, "r+b")
    except FileNotFoundError as exc:
        raise StreamNotFoundError("The transfer session lost its staging file") from exc


def seal_staging(session: StreamSession, size: int) -> None:
    """Cut the staging file of a taken session to *size* and flush it to disk.

    Raises:
        StreamWriteError: The file declares more bytes than the session holds.
        StreamNotFoundError: The staging file no longer exists.

    Consumers: the commit endpoints of ``hsync-server`` and ``hsync-client``.
    """
    if size > session.size:
        raise StreamWriteError("The session does not hold the whole file")
    with _open_staging(session) as raw:
        raw.truncate(size)
        raw.flush()
        os.fsync(raw.fileno())
