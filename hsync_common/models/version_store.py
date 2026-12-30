# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
SQLite-backed persistence for per-file version metadata (:class:`SyncStateStore`).

The causal model itself (vector clocks, :func:`~.version.resolve_three_way`)
lives in :mod:`.version`; this module owns only the storage layer: an in-memory
path→version map persisted in the installation SQLite database
(``state DB``, ADR-0025), keyed by a folder UUID. It is private to each
peer and never exchanged; the wire form is :class:`~.version.VersionInfo`.

The stored clock is validated as untrusted on load (structurally malformed
entries are dropped) so a corrupted row degrades entry-by-entry rather than
crashing startup or poisoning the merge base.

Consumers: ``hsync-client`` (``sync_state`` store wrapper), ``hsync-server``
(``versions.py`` per-bucket stores), ``hsync-android`` (``Version.kt``
``SyncStateStore`` mirror). Re-exported from :mod:`.version`.
"""

import sqlite3
import time
from collections.abc import Iterable

from hsync_common.coercion import coerce_int

from ._store_base import CausalStoreBase
from ._util import _parse_stored_vclock, _vclock_to_json, tombstone_key
from .sqlstore import StateDb
from .version import FileVersion, confirmed_hash, new_version_id, parse_vclock

__all__ = ["SyncStateStore"]


def _parse_version_row(row: sqlite3.Row, _now: int) -> tuple[str, FileVersion] | None:
    """Build a ``(key, FileVersion)`` pair from a SQLite row, or ``None`` if unusable.

    ``_now`` is unused (versions carry no future-timestamp check) but is part of
    the shared row-parser contract so both stores expose the same hook shape.
    """
    mapping = dict(row)
    key = mapping.get("key")
    base_hash = mapping.get("base_hash")
    if not isinstance(key, str) or not isinstance(base_hash, str) or not base_hash:
        return None
    ts = coerce_int(mapping.get("ts", 0))
    if ts is None:
        return None
    vclock = parse_vclock(_parse_stored_vclock(mapping.get("vclock")))
    if vclock is None:
        return None
    raw_corrected = mapping.get("corrected_mtime")
    corrected: int | None
    if raw_corrected is None:
        corrected = 0
    else:
        corrected = coerce_int(raw_corrected)
        if corrected is None:
            return None
    origin = mapping.get("origin_cid")
    version_id = mapping.get("version_id", "")
    version = FileVersion(
        base_hash=base_hash,
        version_id=str(version_id) if version_id is not None else "",
        origin_cid=origin if isinstance(origin, str) else None,
        ts=ts,
        vclock=vclock,
        corrected_mtime=corrected,
    )
    synced_hash = mapping.get("synced_hash")
    if isinstance(synced_hash, str):
        version["synced_hash"] = synced_hash
    return key, version


class SyncStateStore(CausalStoreBase[FileVersion]):
    """In-memory path→version map persisted in the installation SQLite DB."""

    # ── mutation ────────────────────────────────────────────────────
    def record(
        self,
        relpath: str,
        base_hash: str,
        version_id: str | None = None,
        origin_cid: str | None = None,
        timestamp: int | float | None = None,
        vclock: dict[str, int] | None = None,
        corrected_mtime: int = 0,
    ) -> None:
        """Record (overwrite) the version both sides agree on for a relative path."""
        ts = int(timestamp) if timestamp is not None else int(time.time())
        key = tombstone_key(relpath)
        self._data[key] = FileVersion(
            base_hash=base_hash,
            version_id=version_id or new_version_id(),
            origin_cid=origin_cid,
            ts=ts,
            vclock=dict(vclock) if vclock else {},
            corrected_mtime=corrected_mtime,
        )
        self._mark_dirty(key)
        if vclock:
            # Keep the installation counter floor above every clock this node
            # persists, so a later no-history mint cannot reuse a counter it
            # already published (ADR-0022).
            self.raise_clock_counter(max(vclock.values()))

    def record_local_edit(
        self,
        relpath: str,
        base_hash: str,
        *,
        vclock: dict[str, int],
        origin_cid: str | None,
        corrected_mtime: int = 0,
    ) -> None:
        """Record this node's own edit, which no other replica has confirmed yet.

        Keeps the last confirmed content hash as the common ancestor, so an edit
        whose upload fails is never mistaken for the version both sides hold.
        :meth:`record` and :meth:`confirm` end that state. Consumers:
        ``hsync-client`` (``sync_state.note_local_edit``) and
        ``arbitration.apply_self_record``.
        """
        synced = confirmed_hash(self.get(relpath)) or ""
        self.record(
            relpath,
            base_hash,
            origin_cid=origin_cid,
            vclock=vclock,
            corrected_mtime=corrected_mtime,
        )
        if synced != base_hash:
            self._data[tombstone_key(relpath)]["synced_hash"] = synced

    def replace_vclock(self, relpath: str, vclock: dict[str, int]) -> bool:
        """Replace the clock of a recorded version, which keeps its confirmed state.

        Returns False when there is no entry or it already has *vclock*.
        Consumers: ``hsync-client`` (``lineage``) and ``hsync-server`` (``tombstones``).
        """
        entry = self.get(relpath)
        if entry is None or entry["vclock"] == vclock:
            return False
        self.record_local_edit(
            relpath,
            entry["base_hash"],
            vclock=vclock,
            origin_cid=entry["origin_cid"],
            corrected_mtime=entry["corrected_mtime"],
        )
        return True

    def confirm(self, relpath: str, content_hash: str) -> bool:
        """Mark the recorded edit as held by the other side; False when it is not *content_hash*."""
        key = tombstone_key(relpath)
        entry = self._data.get(key)
        if entry is None or entry["base_hash"] != content_hash:
            return False
        if entry.pop("synced_hash", None) is not None:
            self._mark_dirty(key)
        return True

    def retain(self, relpaths: list[str]) -> int:
        """Drop entries for paths not in *relpaths*; return the drop count.

        Keeps the store bounded: a version is only useful while its file still
        participates in the sync, so stale entries are garbage-collected.
        """
        keep = {tombstone_key(rp) for rp in relpaths}
        stale = [k for k in self._data if k not in keep]
        for k in stale:
            del self._data[k]
            self._mark_deleted(k)
        return len(stale)

    def move(self, src_relpath: str, dst_relpath: str) -> bool:
        """Carry the stored version from *src_relpath* to *dst_relpath* unchanged.

        A rename is not a content edit: ``base_hash``, ``version_id``,
        ``origin_cid``, ``ts``, ``vclock``, ``corrected_mtime`` and ``synced_hash``
        move verbatim (no clock tick). Returns True when a source entry existed.
        """
        return self.move_many(((src_relpath, dst_relpath),)) == 1

    def move_many(self, moves: Iterable[tuple[str, str]]) -> int:
        """Carry several stored versions in one batch; return the moved count.

        Sources are removed before destinations are written, so a destination
        that is also a source (a chained batch such as ``a -> b, b -> c``) is
        preserved. Empty and identity moves are skipped. Consumers:
        ``hsync-client`` (``sync_state.move_base``) and ``hsync-server``
        (``versions.move_version`` / ``move_version_prefix``).
        """
        carried: list[tuple[str, str, FileVersion]] = []
        seen: set[str] = set()
        for src_relpath, dst_relpath in moves:
            if not src_relpath or not dst_relpath:
                continue
            src_key = tombstone_key(src_relpath)
            dst_key = tombstone_key(dst_relpath)
            if src_key == dst_key or src_key in seen:
                continue
            entry = self._data.get(src_key)
            if entry is None:
                continue
            seen.add(src_key)
            if not entry["version_id"]:
                # ``record`` mints an id for an entry that never had one; keep
                # that behaviour when carrying a legacy/partial row.
                entry["version_id"] = new_version_id()
            carried.append((src_key, dst_key, entry))
            if entry["vclock"]:
                # Keep the installation floor above every persisted clock
                # (ADR-0022), exactly as ``record`` does on the original write.
                self.raise_clock_counter(max(entry["vclock"].values()))
        for src_key, _dst_key, _entry in carried:
            del self._data[src_key]
            self._mark_deleted(src_key)
        for _src_key, dst_key, entry in carried:
            self._data[dst_key] = entry
            self._mark_dirty(dst_key)
        return len(carried)

    # ── query ───────────────────────────────────────────────────────
    def base_hash(self, relpath: str) -> str | None:
        """Return just the recorded content hash for a path, if any."""
        entry = self.get(relpath)
        return entry["base_hash"] if entry else None

    def iter_entries(self) -> list[tuple[str, FileVersion]]:
        """Return all (relpath, version) entries as a snapshot.

        Used by the sync engine to inspect the merge base so it can detect
        files that were deleted locally between one-shot sync cycles (the
        entry exists in the store but the file is no longer listed by
        get_files_local).
        """
        return list(self._data.items())

    # ── persistence hooks (see CausalStoreBase.load/save) ──────────
    def _iter_rows(self, db: StateDb, folder_id: str) -> list[sqlite3.Row]:
        return db.iter_versions(folder_id)

    def _parse_row(self, row: sqlite3.Row, now: int) -> tuple[str, FileVersion] | None:
        return _parse_version_row(row, now)

    def _delete_rows(self, db: StateDb, folder_id: str, keys: list[str]) -> int:
        return db.delete_versions(folder_id, keys)

    def _upsert_row(self, db: StateDb, folder_id: str, key: str, entry: FileVersion) -> None:
        db.upsert_version(
            folder_id,
            key,
            base_hash=entry["base_hash"],
            version_id=entry["version_id"],
            origin_cid=entry["origin_cid"],
            ts=float(entry["ts"]),
            vclock=_vclock_to_json(entry["vclock"]),
            corrected_mtime=float(entry["corrected_mtime"]),
            synced_hash=entry.get("synced_hash"),
        )
