"""
File model for HSYNC.

This module defines the File class representing a file with its metadata
(path, timestamps, size, checksum, permissions) used for file synchronization.
"""

import os
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from hsync_common.constants import (
    PARTIAL_DELTA_LIT_SUFFIX,
    PARTIAL_DOWNLOAD_SUFFIX,
)
from hsync_common.fs_identity import content_identity
from hsync_common.hashing import compute_block_digests, compute_sha256_stream
from hsync_common.path_validation import basename
from hsync_common.permissions import canonical_permissions
from hsync_common.time_utils import to_epoch

from ._util import _resolve_prefixed_path

if TYPE_CHECKING:
    # Imported only for type checking to avoid a circular import: version.py
    # imports is_valid_cid from event.py, which imports File from this module.
    from .version import VersionInfo

# =============================================================================
# SHA-256 Cache
# =============================================================================

# Maximum number of entries kept in the SHA-256 LRU cache.
# At ~200 bytes/entry (path + sha256 hex + identity ints) this caps RAM usage at
# roughly 2 MB even on a client with hundreds of thousands of files.
SHA256_CACHE_MAX_SIZE: int = 10_000

# In-memory LRU cache for SHA-256 checksums to avoid redundant computation
# across sync cycles. Key: filepath, Value: ``(sha256sum, *content_identity)``
# (flat, so the entry keeps the same arity regardless of the filesystem). The
# identity is the filesystem-aware tuple from
# ``hsync_common.fs_identity.content_identity`` (see ``hsync_common.fs_profile``
# for the fields each filesystem uses). A hit requires the identity to match
# exactly, so any rewrite or replace the filesystem can observe evicts the stale
# digest. Callers additionally invalidate single entries on observed mutations
# (watcher events, post-download/post-upload writes).
# OrderedDict is used so we can evict the least-recently-used entry when the
# cache is full (move-to-end on hit, pop-first on overflow).
_sha256_cache: OrderedDict[str, tuple[str | int, ...]] = OrderedDict()

# Guards every access to ``_sha256_cache``. Readers are multi-threaded by
# design: hsync-client reads metadata from scan/transfer pool threads and
# hsync-server offloads listing metadata (hash-on-miss) to asyncio worker
# threads, so the LRU's check-then-act sequences (hit check + move-to-end,
# stale drop, overflow eviction) must never interleave.
_sha256_cache_lock = Lock()

# Optional process-wide provider for the same cache, installed by a host that
# already owns one (consumer: ``hsync-server``, whose lifespan preloads
# ``hsync_server.hashes.FILE_HASHES``). Without it the listing would consult the
# 10k client LRU instead of the preloaded 100k server cache, so every start (and
# every eviction past 10k) re-hashed whole files. The tuple is swapped
# atomically: readers observe either the old or the new provider, never a mix.
Sha256CacheProvider = tuple[
    Callable[[str, tuple[int, ...]], "str | None"],  # get(path, identity)
    Callable[[str, str, tuple[int, ...]], None],  # set(path, sha, identity)
    Callable[[str], None],  # invalidate(path)
    Callable[[], None],  # clear()
]
_sha256_provider: Sha256CacheProvider | None = None


def set_sha256_cache_provider(
    get: Callable[[str, tuple[int, ...]], "str | None"],
    set_: Callable[[str, str, tuple[int, ...]], None],
    invalidate: Callable[[str], None],
    clear: Callable[[], None],
) -> None:
    """Route ``File.get``'s checksum cache through a host-owned cache.

    Consumer: ``hsync-server`` (``hsync_server.hashes.register_sha256_cache_provider``)
    so the listing shares the cache the lifespan preloads; the client never
    installs one and keeps its local LRU.
    """
    global _sha256_provider
    _sha256_provider = (get, set_, invalidate, clear)


def reset_sha256_cache_provider() -> None:
    """Drop the installed provider and return to the local LRU (tests/embedded hosts)."""
    global _sha256_provider
    _sha256_provider = None


def clear_sha256_cache() -> None:
    """Clear the entire SHA-256 cache (the local LRU and any installed provider)."""
    provider = _sha256_provider
    if provider is not None:
        provider[3]()
    with _sha256_cache_lock:
        _sha256_cache.clear()


def invalidate_sha256_cache(file_path: str) -> None:
    """Remove a single entry from the SHA-256 cache.

    Should be called when a file is known to have been modified
    (e.g. after a download, upload, or watchdog event) so that
    the next ``File.get()`` recomputes the checksum.

    Args:
        file_path: Path of the file to invalidate.
    """
    provider = _sha256_provider
    if provider is not None:
        provider[2](file_path)
    with _sha256_cache_lock:
        _sha256_cache.pop(file_path, None)


def _get_cached_sha256(file_path: str, identity: tuple[int, ...]) -> str | None:
    """Get cached SHA-256 if the stored identity still matches (LRU: move to end)."""
    provider = _sha256_provider
    if provider is not None:
        return provider[0](file_path, identity)
    with _sha256_cache_lock:
        try:
            entry = _sha256_cache[file_path]
        except KeyError:
            return None
        if entry[1:] == identity:
            _sha256_cache.move_to_end(file_path)
            cached = entry[0]
            return cached if isinstance(cached, str) else None
        _sha256_cache.pop(file_path, None)
        return None


def _set_cached_sha256(file_path: str, sha256sum: str, identity: tuple[int, ...]) -> None:
    """Store SHA-256 with its identity; evict the LRU entry at capacity."""
    provider = _sha256_provider
    if provider is not None:
        provider[1](file_path, sha256sum, identity)
        return
    with _sha256_cache_lock:
        _sha256_cache[file_path] = (sha256sum, *identity)
        _sha256_cache.move_to_end(file_path)
        if len(_sha256_cache) > SHA256_CACHE_MAX_SIZE:
            _sha256_cache.popitem(last=False)  # evict oldest (least recently used)


# Attempts at a coherent (fstat, digest) snapshot before ``File.get`` reports
# the entry as unavailable. One retry absorbs a one-shot race (a write, chmod or
# touch landing exactly while the file is read); a file that is actively being
# written fails every attempt, so a larger budget would only re-read it for
# nothing — the next scan or watcher event picks it up once the writer settles.
_SNAPSHOT_MAX_ATTEMPTS = 2


def _read_coherent_snapshot(file_path: str) -> tuple[tuple[os.stat_result, str] | None, bool]:
    """Read one ``(fstat, digest)`` pair that describes a single content version.

    The digest is computed from the descriptor that is ``fstat``-ed before and
    after the read, so a concurrent in-place write is *observed* instead of
    producing a size from one version and a digest from another. A replace
    (atomic rename) is not an incoherence: the descriptor pins the old inode, so
    the pair stays self-consistent and the caller publishes a slightly older but
    truthful version.

    Returns:
        ``((stat, digest), False)`` when the pair is coherent, ``(None, True)``
        when the file changed while it was being read (retryable), and
        ``(None, False)`` when it cannot be opened or read at all.
    """
    try:
        with open(file_path, "rb") as stream:
            before = os.fstat(stream.fileno())
            identity = content_identity(before, file_path)
            cached = _get_cached_sha256(file_path, identity)
            digest = cached if cached is not None else compute_sha256_stream(stream)
            after = os.fstat(stream.fileno())
    except OSError:
        return None, False
    if content_identity(after, file_path) != identity:
        return None, True
    if cached is None:
        # Cache under the *verified* identity: the digest describes the content
        # this identity pinned, never a later version of the same path.
        _set_cached_sha256(file_path, digest, content_identity(after, file_path))
    return (after, digest), False


# =============================================================================
# TypedDicts for type-safe serialization
# =============================================================================


class FileDict(TypedDict):
    """Type-safe dictionary representation of a File."""

    filepath: str | None
    name: str | None
    ctime: int | None
    mtime: int | None
    size: int
    sha256sum: str | None
    permissions: str | None
    # Causal version metadata joined from the version store by producers
    # (server/master listings, events). Optional: absent ⇒ empty clock.
    # Consumers: hsync-server (list JOIN), hsync-client (remote decode),
    # hsync-android (FileInfo.version mirror).
    version: NotRequired["VersionInfo"]


# Keys always emitted by the production wire shape (``to_dict`` / server
# listing). A single C-level set-containment test decides the ``from_dict``
# fast path instead of rebuilding a tuple and running a Python ``all()``
# generator per decode.
_FILE_REQUIRED_KEYS = frozenset({"filepath", "ctime", "mtime", "size", "sha256sum", "permissions"})


def is_partial_file(file_path: str) -> bool:
    """Return True if *file_path* is an in-progress hsync transfer artifact.

    Bytes are streamed to ``<final>.part`` and atomically renamed to the final
    name only after the SHA-256 checksum is verified, so a ``.part`` file is
    always a transient internal artifact that must be excluded from
    synchronisation regardless of
    ``.hsyncignore`` rules. The same applies to delta-transfer artifacts:
    ``<final>.delta.part`` (already covered by the ``.part`` suffix) and the
    parked literal payload ``<final>.delta.part.lit``.

    Args:
        file_path: Path (or bare filename) to check.

    Returns:
        True if the basename ends with a partial-transfer suffix.
    """
    name = basename(file_path)
    return name.endswith((PARTIAL_DOWNLOAD_SUFFIX, PARTIAL_DELTA_LIT_SUFFIX))


def is_hidden_file(file_path: str) -> bool:
    """Return True when *file_path* must be excluded from synchronisation.

    See :func:`hsync_common.ignore.should_skip` for the filtering rules
    (active IgnoreMatcher, then built-in default patterns).
    """
    from hsync_common.ignore import should_skip

    return should_skip(file_path, is_dir=False)


class File:
    """
    Represents a file with its metadata for synchronization.

    Attributes:
        filepath: Full path to the file.
        name: Base name of the file.
        ctime: Creation time as Unix timestamp.
        mtime: Modification time as Unix timestamp.
        size: File size in bytes.
        sha256sum: SHA-256 checksum of file content.
        permissions: Octal permission string (e.g., '644').
        version: Optional causal version metadata (joined from the store by
            producers; None for files read fresh from disk).
    """

    def __init__(
        self,
        filepath: str,
        ctime: str | int | float | datetime | None = None,
        mtime: str | int | float | datetime | None = None,
        size: int = 0,
        sha256sum: str | None = None,
        permissions: str | None = None,
        version: "VersionInfo | None" = None,
    ):
        self.filepath = filepath
        self.name = basename(filepath) if filepath else None
        if size < 0:
            raise ValueError(f"File size must be >= 0, got {size}")
        self.size = size
        self.sha256sum = sha256sum
        self.permissions = permissions
        self.version = version
        try:
            # int is the dominant wire shape (ctime/mtime arrive as epoch
            # seconds): skip the _parse_time/to_epoch call pair and return it
            # verbatim. ``type(...) is int`` keeps bool on the TypeError path
            # (bool is an int subclass) and any other int subclass unchanged.
            self.ctime = ctime if type(ctime) is int else self._parse_time(ctime)
            self.mtime = mtime if type(mtime) is int else self._parse_time(mtime)
        except (OverflowError, ValueError) as e:
            raise ValueError(f"Invalid timestamp: {e}") from e

    def __repr__(self) -> str:
        return (
            f"{self.__class__.__name__}("
            f"filepath={self.filepath}, "
            f"name={self.name}, "
            f"ctime={self.ctime}, "
            f"mtime={self.mtime}, "
            f"size={self.size}, "
            f"sha256sum={self.sha256sum}, "
            f"permissions={self.permissions}, "
            f"version={self.version})"
        )

    def _parse_time(self, value: str | int | float | datetime | None) -> int | None:
        """Parse various time formats to Unix timestamp.

        Delegates to :func:`hsync_common.time_utils.to_epoch` — the single
        source of truth for timestamp parsing.  Bools are silently mapped to
        ``None`` (Python ``bool`` is a subclass of ``int``, so ``True``/``False``
        would otherwise parse as epoch 0/1 — a common source of bugs).

        OverflowError and ValueError from malformed or extreme time values
        are allowed to propagate; callers must catch them (the __init__
        constructor wraps them in a ValueError for all init paths).
        """
        try:
            return to_epoch(value)
        except TypeError:
            # bool is not a valid timestamp (rejected by to_epoch).
            return None

    def to_dict(self) -> FileDict:
        """Convert the File instance to a FileDict."""
        result = FileDict(
            filepath=self.filepath,
            name=self.name,
            ctime=self.ctime,
            mtime=self.mtime,
            size=self.size,
            sha256sum=self.sha256sum,
            permissions=self.permissions,
        )
        if self.version is not None:
            result["version"] = self.version
        return result

    @classmethod
    def get(cls, file_path: str, buckets_dir: str | None = None) -> "File | None":
        """Get a File instance for an existing file.

        The returned ``size``/``sha256sum`` always describe the *same* content
        version: a cached digest was stored under the identity of the content it
        describes, and a fresh one is read from the descriptor that is
        ``fstat``-ed both before and after the read. A consumer identifies the
        version by that pair, so a torn one would describe an entry that never
        existed on disk (``RemoteVersionChangedError`` in ``hsync-client``). A
        file that keeps changing under the read is therefore reported as
        unavailable (``None``) and picked up by the next scan or watcher event
        once the writer settles.

        Any :class:`OSError` from ``stat``/``open``/hash/``fstat`` (the file
        vanished or became unreadable mid-scan) degrades to ``None`` instead of
        aborting the whole sync cycle.
        """
        file_path = _resolve_prefixed_path(file_path, buckets_dir, strip=False)
        try:
            file_stat = os.stat(file_path)
        except OSError:
            return None
        hit = cls._cached_from_stat(file_path, file_stat)
        if hit is not None:
            return hit

        snapshot: tuple[os.stat_result, str] | None = None
        for _ in range(_SNAPSHOT_MAX_ATTEMPTS):
            candidate, retryable = _read_coherent_snapshot(file_path)
            if candidate is not None:
                snapshot = candidate
                break
            if not retryable:
                return None
        if snapshot is None:
            return None
        file_stat, sha256sum = snapshot
        return cls._from_snapshot(file_path, file_stat, sha256sum)

    @classmethod
    def get_with_blocks(cls, file_path: str, block_size: int) -> "tuple[File, list[bytes]] | None":
        """Read *file_path* once into its metadata and its block digests.

        Coherent like :meth:`get`, whose digest cache it fills: a later ``get`` of
        the unchanged file costs no second read. ``None`` when the file cannot be
        read or changes meanwhile.

        Consumer: ``hsync-client``'s early-transfer sender (ADR-0070).
        """
        try:
            with open(file_path, "rb") as stream:
                identity = content_identity(os.fstat(stream.fileno()), file_path)
                digest, blocks = compute_block_digests(stream, block_size)
                after = os.fstat(stream.fileno())
        except OSError:
            return None
        if content_identity(after, file_path) != identity:
            return None
        _set_cached_sha256(file_path, digest, identity)
        return cls._from_snapshot(file_path, after, digest), blocks

    @classmethod
    def get_cached(cls, file_path: str) -> "File | None":
        """Return the :meth:`get` result only when the digest cache answers it.

        One ``stat`` and no ``open``: a hit is coherent because a digest is only
        ever stored under the identity it was verified with. ``None`` means the
        cache cannot answer (miss, stale identity, unstat-able path), never that
        the file is absent; the caller then falls back to :meth:`get`.
        """
        try:
            file_stat = os.stat(file_path)
        except OSError:
            return None
        return cls._cached_from_stat(file_path, file_stat)

    @classmethod
    def _cached_from_stat(cls, file_path: str, file_stat: os.stat_result) -> "File | None":
        """The File for *file_stat* if the cached digest matches its identity.

        Consumers: ``hsync-client``'s local scan
        (``hsync_client/sync/listings.py::_cached_file_metadata``), which passes
        the ``lstat`` it already took to reject symlinks, so a warm entry costs
        one syscall; it answers warm entries inline and sends only the misses to
        its hashing pool.
        """
        cached = _get_cached_sha256(file_path, content_identity(file_stat, file_path))
        if cached is None:
            return None
        return cls._from_snapshot(file_path, file_stat, cached)

    @classmethod
    def _from_snapshot(cls, file_path: str, file_stat: os.stat_result, sha256sum: str) -> "File":
        """Build a File from one stat result and the digest of that same version."""
        # Reuse the st_mode already read by the stat/fstat instead of a second
        # stat syscall (get_permissions would stat the path again).
        return cls(
            filepath=file_path,
            ctime=int(file_stat.st_ctime),
            mtime=int(file_stat.st_mtime),
            size=file_stat.st_size,
            sha256sum=sha256sum,
            permissions=canonical_permissions(file_stat),
        )

    @classmethod
    def from_dict(
        cls,
        data: dict | FileDict,
        dir_prefix: str | None = None,
        strip_dir_prefix: bool = True,
    ) -> "File":
        """Create a File instance from a dictionary.

        Fast path: the production wire shape (``to_dict`` / server listing)
        always emits ``filepath``, ``ctime``, ``mtime``, ``size``,
        ``sha256sum`` and ``permissions``, so the common case resolves every
        key with ``data[...]`` lookups (no ``dict.get`` default machinery):
        ~1.4x faster than ``get`` on a full dict. Partial dicts (hand-built
        test payloads with only a subset of keys) fall back to ``get``-based
        decode so ``KeyError`` is never raised on a legitimately optional
        field. The construction is shared by both paths: only the lookup
        strategy (and the ``size`` default) differ.
        """
        required = _FILE_REQUIRED_KEYS
        fast = required <= data.keys()
        lookup: Callable[[str], Any] = data.__getitem__ if fast else data.get
        filepath = _resolve_prefixed_path(
            str(data.get("filepath") or ""),
            dir_prefix,
            strip=strip_dir_prefix,
        )
        return cls(
            filepath=filepath,
            ctime=lookup("ctime"),
            mtime=lookup("mtime"),
            size=data["size"] if fast else data.get("size", 0),
            sha256sum=lookup("sha256sum"),
            permissions=lookup("permissions"),
            version=data.get("version"),
        )
