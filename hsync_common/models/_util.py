# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Internal shared helpers for the models package.

Houses the tiny utilities the model modules need in a module that imports from
none of them, so the causal models can cross-reference each other without
circular imports: path hashing/relativisation (for ``version.py`` /
``tombstone.py``), plus the recovery-record vocabulary the two stores share —
relpath safety, payload containment and the ``entry.json`` field coercions used
by ``trash.py`` and ``history.py``.

Lenient numeric coercions of untyped payloads live in
:mod:`hsync_common.coercion`, shared with the modules outside this package.
"""

import json
import os
import unicodedata
from pathlib import Path
from typing import TypedDict, cast

from hsync_common.coercion import is_strict_int
from hsync_common.hashing import is_lower_sha256_hex, sha256_hex

__all__ = [
    "BlobRecord",
    "_parse_stored_vclock",
    "_resolve_prefixed_path",
    "_vclock_to_json",
    "entry_payload_path",
    "is_safe_relpath",
    "parse_blob_record",
    "relpath_in_bucket",
    "tombstone_key",
]


def _vclock_to_json(vclock: dict[str, int]) -> str:
    """Serialize a validated vector clock for a ``vclock`` SQLite column."""
    return json.dumps(vclock, separators=(",", ":"), sort_keys=True)


def _parse_stored_vclock(raw: object) -> object:
    """Decode a persisted ``vclock`` column into a JSON-parseable object.

    The column is stored as a compact JSON string; a non-string value (a
    ``dict`` already parsed by the driver, or ``NULL``) is returned verbatim.
    Malformed JSON returns ``None`` so the caller's ``parse_vclock`` rejects
    the row instead of crashing on load.
    """
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _split_path_components(path: str) -> list[str]:
    """Split *path* into components the way ``PurePath`` parsing does.

    Duplicate separators are collapsed and ``.`` components are dropped, but
    ``..`` is **preserved**: resolving it would silently relocate a path, while
    ``Path.relative_to`` kept it verbatim. The leading separator of an absolute
    path is kept as an empty first component so absoluteness takes part in the
    prefix comparison. Uses ``os.sep``; on Windows the alternate separator
    (``/``) is folded in, exactly as ``WindowsPath`` does, while on POSIX a
    backslash stays a legal filename character.
    """
    if os.sep != "/":
        path = path.replace("/", os.sep)
    parts = [part for part in path.split(os.sep) if part and part != "."]
    return ["", *parts] if path.startswith(os.sep) else parts


# LRU-1 cache of the *prefix* component split: ``relpath_in_bucket`` / decoded
# models call :func:`_strip_prefix_components` once per scanned path with the
# same bucket root, so re-splitting the constant prefix per entry is pure waste.
# One tuple ``(prefix, parts, head)`` bound in a single assignment, so a thread
# never pairs one prefix with another prefix's parts; a concurrent miss just
# recomputes. ``head`` is ``prefix + "/"`` when the prefix is already in
# canonical form (the fast path below), else ``None``.
_last_prefix: tuple[str, list[str], str | None] | None = None


def _prefix_entry(prefix: str) -> tuple[str, list[str], str | None]:
    parts = _split_path_components(prefix)
    head = prefix + "/" if os.sep == "/" and "/".join(parts) == prefix else None
    return prefix, parts, head


def _strip_prefix_components(path: str, prefix: str) -> str | None:
    """Return the bucket-relative **identity** of *path* under *prefix*.

    Component-aware: ``/base2/x`` is never stripped against ``/base`` (a string
    prefix check would yield ``2/x``), the prefix itself maps to ``""``, and the
    result never carries a leading separator. An empty *prefix* means "nothing
    is inside" and yields ``None``.

    The result is the platform-independent identity used by the wire, the
    version/tombstone keys and the vclock history: **POSIX separators and NFC**,
    on every OS. On Windows the native separator is a backslash, so returning it
    would make a nested path never match the forward-slash form the server and
    POSIX peers use (every nested local file looked local-only, and
    tombstone/version keys diverged). NFC matches the inbound normalisation
    ``path_validation.validate_remote_relpath`` already enforces.

    Replaces ``Path(path).relative_to(prefix)`` on the hot path: pathlib
    parsing costs ~12.7 us per call against ~1.0 us here, and it is invoked once
    per path of every scan (``relpath_in_bucket``) and per decoded model.
    """
    global _last_prefix
    if not prefix:
        return None
    entry = _last_prefix
    if entry is None or entry[0] != prefix:
        entry = _last_prefix = _prefix_entry(prefix)
    _, prefix_parts, head = entry
    path = str(path)
    # Fast path: a canonical prefix followed by a tail with no empty or ``.``
    # component is exactly the component match below, without splitting and
    # re-joining the whole path.
    tail = path[len(head) :] if head is not None and path.startswith(head) else None
    if (
        tail is not None
        and "//" not in tail
        and "/./" not in tail
        and not tail.startswith(("/", "./"))
        and not tail.endswith(("/", "/."))
        and tail != "."
    ):
        relative = tail
    else:
        path_parts = _split_path_components(path)
        if len(path_parts) < len(prefix_parts) or path_parts[: len(prefix_parts)] != prefix_parts:
            return None
        relative = "/".join(path_parts[len(prefix_parts) :])
    if not unicodedata.is_normalized("NFC", relative):
        relative = unicodedata.normalize("NFC", relative)
    return relative


def _resolve_prefixed_path(data_filepath: str, prefix: str | None, *, strip: bool) -> str:
    """Resolve a filepath from a serialized dict with an optional prefix.

    Shared across :meth:`File.from_dict`, :meth:`Symlink.from_dict`,
    :meth:`Dir.from_dict` and :class:`Event` so the serialisation contract is
    defined once.

    Args:
        data_filepath: Raw ``filepath`` / ``path`` value from the dict.
        prefix: Base directory prefix (``dir_prefix`` / ``localpath``).
        strip: When ``True`` the prefix is stripped from *data_filepath*
            (making it bucket-relative, component-aware: a path outside
            *prefix* is kept verbatim); when ``False`` the prefix is
            prepended (making it absolute).

    Returns:
        The resolved path string.

    Raises:
        ValueError: When *strip* is ``True`` but *prefix* is falsy.
    """
    if strip and not prefix:
        raise ValueError("Set dir_prefix to strip it.")
    if strip and prefix:
        # Fast path: an already-relative path can never sit under an absolute
        # prefix, so it is returned verbatim — exactly what the component-aware
        # strip below would conclude after two list splits (it is a pure no-op).
        if not str(data_filepath).startswith(os.sep) and prefix.startswith(os.sep):
            return str(data_filepath)
        relative = _strip_prefix_components(data_filepath, prefix)
        # Not under prefix: keep the original path verbatim. Component-aware
        # stripping never mangles a sibling path that merely shares the
        # string prefix (e.g. "/base2/x" vs "/base" must not become "2/x").
        return str(data_filepath) if relative is None else relative
    if prefix:
        # String concat instead of Path(prefix) / rel: avoids pathlib parsing
        # (~2 us saved per decoded model on the prepend branch). String
        # equality with ``str(Path(prefix) / rel)`` is guaranteed only for
        # already-normalized inputs (no trailing slash on the prefix, no "."
        # / duplicate separators inside): that is the shape of every
        # production caller (bucket roots, dir_prefix, localpath) and of the
        # benchmark fixtures, and it is pinned by the prepend-equivalence
        # test in tests/test_models_file.py.
        return prefix.rstrip("/\\") + "/" + str(data_filepath).lstrip("/")
    return str(data_filepath)


def tombstone_key(relpath: str) -> str:
    """Return the stable, privacy-preserving key for a bucket-relative path."""
    return sha256_hex(relpath)


def relpath_in_bucket(abs_path: str, bucket_dir: str) -> str | None:
    """Return the bucket-relative **identity** used by the wire and the state.

    The identity is platform-independent: POSIX separators and NFC on every OS
    (see ``_strip_prefix_components``), so a Windows client and a POSIX
    server/peer derive the same version/tombstone key for the same file.

    Component-aware and never resolves ``..`` (a path that merely shares a
    string prefix with the bucket, e.g. ``/data/bucket2`` vs ``/data/bucket``,
    is not stripped into a bogus relative path such as ``2/x``).

    A path outside the bucket returns ``None`` (never the empty string of
    the bucket root): mapping it to the root key (``tombstone_key("")``)
    would corrupt the root's causal state, so callers must treat ``None``
    as "not in bucket" and skip the path. An empty *bucket_dir* means no path
    is inside, so the result is always ``None``.
    """
    return _strip_prefix_components(str(abs_path), str(bucket_dir))


# ── recovery-record vocabulary (trash / history) ────────────────────────────


def is_safe_relpath(relpath: object) -> bool:
    """True when *relpath* is a plain bucket-relative POSIX path.

    Rejects absolute paths, drive letters, ``..`` components, backslashes, NUL
    and empty components: a record's payload path is derived from it, so a
    crafted ``entry.json`` must never be able to reach outside the store.

    Consumers: ``models/trash.py`` and ``models/history.py`` (their parsers and
    payload paths; re-exported from ``trash.py`` for the public surface),
    ``hsync-server/hsync_server/history.py``, shared fixtures.
    """
    if not isinstance(relpath, str) or not relpath or "\x00" in relpath:
        return False
    if relpath.startswith(("/", "\\")) or "\\" in relpath:
        return False
    if len(relpath) > 1 and relpath[1] == ":":
        return False
    if relpath.startswith("./") or relpath.endswith("/"):
        return False
    return all(part not in ("", ".", "..") for part in relpath.split("/"))


def entry_payload_path(
    entry: Path | str,
    payload_dirname: str,
    relpath: str,
    *,
    subject: str,
) -> Path:
    """Return the payload path of *relpath* under *entry*/*payload_dirname*.

    The one containment rule for the recovery stores: the relpath must be safe
    **and** the joined path must survive ``normpath`` unchanged, so a crafted
    record can never address a file outside its own entry. The caller supplies
    its payload directory name and the noun its error message uses.

    Args:
        entry: The entry directory.
        payload_dirname: The store's payload subdirectory (e.g. ``payload``).
        relpath: Bucket-relative path recorded in the entry.
        subject: Store noun for the error message (``"trash"``/``"history"``).

    Raises:
        ValueError: The relpath is unsafe or does not survive normalisation.

    Consumers: ``models/trash.py::entry_payload_path`` and
    ``models/history.py::history_entry_payload_path``, which keep the public names.
    """
    if not is_safe_relpath(relpath):
        raise ValueError(f"unsafe {subject} relpath: {relpath!r}")
    base = Path(entry) / payload_dirname
    candidate = base / relpath
    normalised = Path(os.path.normpath(str(candidate)))
    if normalised != candidate:
        raise ValueError(f"unsafe {subject} relpath: {relpath!r}")
    return candidate


class BlobRecord(TypedDict):
    """Fields every recovery record holds about the bytes it preserves.

    ``TrashEntry`` and ``HistoryEntry`` extend it with when and why.
    """

    relpath: str  # bucket-relative path, POSIX separators
    sha256: str  # content hash of the preserved bytes
    size: int  # bytes
    mtime_ns: int  # mtime the file had when it was preserved
    mode: int  # permission bits; 0 where the platform does not represent them
    cid: str | None  # client whose operation caused the entry
    bucket: str  # bucket the file belonged to


def _as_int(value: object, *, minimum: int = 0) -> int | None:
    # ``bool`` is an ``int`` in Python, but ``true`` as a byte count is damage.
    return value if is_strict_int(value, minimum=minimum) else None


def parse_blob_record(payload: object, timestamp_key: str) -> tuple[BlobRecord, int] | None:
    """Validate the common fields of an ``entry.json`` payload and its timestamp.

    A damaged or hand-edited record is skipped rather than trusted: every field a
    restore needs (path, hash, size) must be structurally valid, the relpath must
    be safe and the time under *timestamp_key* positive. ``mtime_ns`` and ``mode``
    degrade to 0. Returns ``None`` when the payload is unusable.

    Consumers: ``models/trash.py::parse_trash_entry`` and
    ``models/history.py::parse_history_entry``.
    """
    if not isinstance(payload, dict):
        return None
    data = cast(dict[str, object], payload)
    relpath, sha256, cid, bucket = (data.get(k) for k in ("relpath", "sha256", "cid", "bucket"))
    size = _as_int(data.get("size"))
    timestamp = _as_int(data.get(timestamp_key), minimum=1)
    if (
        not isinstance(relpath, str)
        or not is_safe_relpath(relpath)
        or not isinstance(sha256, str)
        or not is_lower_sha256_hex(sha256)
        or size is None
        or timestamp is None
    ):
        return None
    return BlobRecord(
        relpath=relpath,
        sha256=sha256,
        size=size,
        mtime_ns=_as_int(data.get("mtime_ns")) or 0,
        mode=_as_int(data.get("mode")) or 0,
        cid=cid if isinstance(cid, str) and cid else None,
        bucket=bucket if isinstance(bucket, str) else "",
    ), timestamp
