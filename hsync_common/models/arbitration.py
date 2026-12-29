# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Causal upload arbitration shared by the sync server and the P2P master.

The receiver of an upload is a transport hub, not an authority (ADR-0022): every
incoming version is compared causally against the version last stored for the
path, and the result tells the caller whether to write the incoming bytes,
reject them as stale, or preserve them as a conflicted copy.

The module is persistence-free: each consumer reads its own store (per-bucket on
the server, per-folder on the client), calls :func:`apply_self_record` so a file
that drifted behind the stored base is recorded under the receiver's own cid,
then passes the resulting record to :func:`decide_arbitration`. Keeping both
steps here is what makes the server and the elected LAN master byte-for-byte
equivalent; only the store/CID binding stays project-specific.

Consumers: ``hsync-server`` (``arbitration.py``: REST upload and delta apply),
``hsync-client`` (``arbitration.py``: P2P master uploads), shared tests.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from hsync_common.constants import CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS
from hsync_common.hashing import sha256_hex
from hsync_common.time_utils import conflict_timestamp
from hsync_common.transfer_paths import needs_compact_name

from .version import (
    FileVersion,
    SyncDecision,
    merge_vclocks,
    parse_version_info,
    resolve_three_way,
    tick_vclock,
)

__all__ = [
    "ArbitrationOutcome",
    "ArbitrationResult",
    "SelfRecord",
    "VersionStoreLike",
    "apply_self_record",
    "arbitrate_upload_for_store",
    "conflicted_copy_name",
    "decide_arbitration",
    "is_conflicted_copy",
    "plan_self_record",
    "unused_conflicted_copy_name",
]


class ArbitrationOutcome(StrEnum):
    """Outcome of arbitrating an incoming upload against the stored version."""

    accepted = "accepted"  # incoming is causally ahead or at parity: write it
    accepted_conflict_won = "accepted_conflict_won"  # concurrent: incoming wins tie-break
    superseded = "superseded"  # incoming is causally dominated (stale): reject, no copy
    conflict_lost = "conflict_lost"  # concurrent: incoming loses tie-break: preserve it


@dataclass(frozen=True)
class ArbitrationResult:
    """Result of causal arbitration for an upload.

    ``record_vclock`` is the clock the receiver should record on accept
    (``merge_vclocks(incoming_vclock, stored_vclock)`` per the convergence
    invariant, ADR-0022 §5).
    ``record_corrected_mtime`` is the corrected mtime (ADR-0023) the receiver
    records alongside: the incoming value on accept, the stored value on
    reject, 0 when unknown.
    ``loser_cid`` is the author of the losing content for conflict-copy naming.
    """

    outcome: ArbitrationOutcome
    record_vclock: dict[str, int]
    record_corrected_mtime: int = 0
    loser_cid: str | None = None


@dataclass(frozen=True)
class SelfRecord:
    """Version advance to persist for an out-of-band edit of the stored base."""

    base_hash: str
    vclock: dict[str, int]


def plan_self_record(
    stored: FileVersion | None,
    disk_hash: str | None,
    cid: str | None,
) -> SelfRecord | None:
    """Return the self-record advance an out-of-band edit requires, if any.

    A write the receiver did not observe leaves the stored ``base_hash`` behind
    the file on disk; recording that content under the receiver's own cid before
    comparing keeps its clock honest (anti-aliasing invariant, ADR-0022 §6).

    Returns ``None`` when there is nothing to record: no stored version, unknown
    disk content, content already equal to the base, or no cid to attribute the
    edit to.
    """
    if stored is None or disk_hash is None or not cid:
        return None
    if stored["base_hash"] == disk_hash:
        return None
    return SelfRecord(base_hash=disk_hash, vclock=tick_vclock(stored["vclock"], cid))


class VersionStoreLike(Protocol):
    """The slice of a version store :func:`apply_self_record` needs.

    Structural, not a base class: the server's per-bucket store and the client's
    per-folder store are the same ``SyncStateStore``, and only these three
    methods take part in the self-record advance.
    """

    def get(self, relpath: str) -> FileVersion | None: ...

    def record_local_edit(
        self,
        relpath: str,
        base_hash: str,
        *,
        vclock: dict[str, int],
        origin_cid: str | None,
        corrected_mtime: int = 0,
    ) -> None: ...

    def save(self) -> None: ...


def apply_self_record(
    store: VersionStoreLike,
    relpath: str,
    disk_hash: str | None,
    cid: str | None,
    *,
    persist: bool = False,
) -> FileVersion | None:
    """Advance the stored version for an out-of-band edit; return the fresh record.

    Runs the :func:`plan_self_record` → ``store.record_local_edit`` → re-read
    sequence every receiver performs before arbitrating an upload, so the two
    hubs cannot diverge on the anti-aliasing invariant (ADR-0022 §6). The caller
    keeps what is genuinely local: which store, which cid, and the surrounding lock.

    Args:
        store: The receiver's version store for the path.
        relpath: Bucket-relative path of the uploaded file.
        disk_hash: SHA-256 of the content currently on disk (``None`` if absent).
        cid: The receiver's own cid, used to tick the advanced clock.
        persist: Flush the version DB immediately. The server passes ``True``: a
            ``reset_cache()`` or a restart must not lose the advance, because
            listings and events keep advertising it. The P2P master keeps the
            default ``False`` and flushes on its cycle boundary
            (``hsync_client.state.sync_state.flush``), like every other version it
            records.

    Returns:
        The stored version to arbitrate against — the re-read record when an
        advance was written, the existing one (possibly ``None``) otherwise.

    Consumers: ``hsync-server/arbitration.py`` and ``hsync-client/arbitration.py``.
    """
    stored = store.get(relpath)
    advance = plan_self_record(stored, disk_hash, cid)
    if advance is None:
        return stored
    store.record_local_edit(relpath, advance.base_hash, vclock=advance.vclock, origin_cid=cid)
    if persist:
        store.save()
    return store.get(relpath)


def arbitrate_upload_for_store(
    store: VersionStoreLike,
    relpath: str | None,
    *,
    cid: str | None,
    disk_hash: str | None,
    incoming_hash: str,
    incoming_vclock_raw: object,
    incoming_version_id: str,
    incoming_origin_cid: str | None,
    incoming_corrected_mtime: int = 0,
    persist: bool = False,
) -> ArbitrationResult:
    """Run the receiver's self-record + decision pipeline in one call.

    This is the store-bound entry point both upload hubs use: it applies the
    anti-aliasing self-record for *relpath* (when the receiver knows one) and
    then arbitrates the incoming version against the refreshed record.

    Args:
        store: The receiver's version store.
        relpath: Bucket-relative path of the uploaded file, or ``None`` when the
            receiver cannot derive one (the self-record step is then skipped).
        cid: The receiver's own cid, used to attribute an out-of-band advance.
        disk_hash: SHA-256 of the content currently on disk (``None`` if absent).
        persist: Flush the version DB immediately (server) or leave the write to
            the caller's cycle boundary (P2P master).
        incoming_hash: SHA-256 of the incoming content.
        incoming_vclock_raw: Raw parsed ``vclock`` payload (validated here).
        incoming_version_id: Version id from the uploader.
        incoming_origin_cid: Origin cid from the uploader (may be None).
        incoming_corrected_mtime: ADR-0023 corrected mtime advertised by the
            uploader (0 ⇒ unknown ⇒ the hash fallback applies).

    Consumers: ``hsync-server/arbitration.py`` and
    ``hsync-client/arbitration.py``.
    """
    stored = apply_self_record(store, relpath, disk_hash, cid, persist=persist) if relpath else None
    return decide_arbitration(
        stored=stored,
        incoming_hash=incoming_hash,
        incoming_vclock_raw=incoming_vclock_raw,
        incoming_version_id=incoming_version_id,
        incoming_origin_cid=incoming_origin_cid,
        incoming_corrected_mtime=incoming_corrected_mtime,
    )


def decide_arbitration(
    *,
    stored: FileVersion | None,
    incoming_hash: str,
    incoming_vclock_raw: object,
    incoming_version_id: str,
    incoming_origin_cid: str | None,
    incoming_corrected_mtime: int = 0,
) -> ArbitrationResult:
    """Decide what to do with an incoming version compared to the stored one.

    Args:
        stored: The stored version for the path after any self-record advance,
            or ``None`` when the path has no recorded version.
        incoming_hash: SHA-256 of the incoming content.
        incoming_vclock_raw: Raw parsed ``vclock`` payload (validated here).
        incoming_version_id: Version id from the uploader.
        incoming_origin_cid: Origin cid from the uploader (may be None).
        incoming_corrected_mtime: ADR-0023 corrected mtime advertised by the
            uploader (0 ⇒ unknown ⇒ the hash fallback applies).

    Returns:
        The :class:`ArbitrationResult`; the caller writes the file / conflicted
        copy / response based on ``outcome`` and records ``record_vclock`` on
        accept.
    """
    stored_hash = stored["base_hash"] if stored else None
    stored_vclock = stored["vclock"] if stored else None

    # Parse the incoming wire vclock tolerantly (malformed ⇒ empty clock).
    incoming_info = parse_version_info(
        {
            "vclock": incoming_vclock_raw,
            "version_id": incoming_version_id,
            "origin_cid": incoming_origin_cid,
            "ts": 0,
        }
    )
    incoming_vclock = incoming_info["vclock"] if incoming_info else {}
    effective_origin = incoming_info["origin_cid"] if incoming_info else incoming_origin_cid

    stored_corrected_mtime = int(stored.get("corrected_mtime", 0) or 0) if stored else 0
    # The comparator is a pure function of the replicated claims. The wire value
    # is already "0 when the producer could not vouch for its clock"
    # (``sync_state._corrected_mtime_of`` / Android ``advertisedCorrectedMtime``),
    # so trust MUST NOT be re-evaluated here from the receiver's own store: doing
    # so would make the winner depend on the evaluating host (server vs client,
    # fresh vs stale probe) and two replicas could disagree on the same conflict
    # (ADR-0054). The bound is the same fixed guard everywhere for that reason.
    decision = resolve_three_way(
        incoming_hash,
        incoming_vclock,
        stored_hash,
        stored_vclock,
        None,  # no base_hash: the receiver compares incoming vs stored directly
        # (the base-identity fast paths are a client-side concern; the receiver
        # has no independent knowledge of the common ancestor beyond the stored
        # version, which is already one of the two sides here).
        local_corrected_mtime=incoming_corrected_mtime,
        remote_corrected_mtime=stored_corrected_mtime,
        mtime_uncertainty=CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS,
    )

    match decision:
        case SyncDecision.in_sync:
            # Identical content already on disk: no-op accept (caller may 409 dup).
            return ArbitrationResult(
                outcome=ArbitrationOutcome.accepted,
                record_vclock=merge_vclocks(incoming_vclock, stored_vclock),
                record_corrected_mtime=incoming_corrected_mtime or stored_corrected_mtime,
            )
        case SyncDecision.upload:
            # Incoming causally ahead (or stored at base): accept.
            return ArbitrationResult(
                outcome=ArbitrationOutcome.accepted,
                record_vclock=merge_vclocks(incoming_vclock, stored_vclock),
                record_corrected_mtime=incoming_corrected_mtime,
            )
        case SyncDecision.download:
            # Stored dominates incoming: the upload is stale (an ancestor).
            return ArbitrationResult(
                outcome=ArbitrationOutcome.superseded,
                record_vclock=stored_vclock or {},
                record_corrected_mtime=stored_corrected_mtime,
                loser_cid=None,
            )
        case SyncDecision.conflict_upload:
            # Incoming wins the tie-break ⇒ accept, preserve the stored loser.
            loser_cid = (
                stored["origin_cid"] if stored and stored["origin_cid"] else effective_origin
            )
            return ArbitrationResult(
                outcome=ArbitrationOutcome.accepted_conflict_won,
                record_vclock=merge_vclocks(incoming_vclock, stored_vclock),
                record_corrected_mtime=incoming_corrected_mtime,
                loser_cid=loser_cid,
            )
        case _:
            # conflict_download: incoming loses ⇒ reject, preserve the incoming loser.
            return ArbitrationResult(
                outcome=ArbitrationOutcome.conflict_lost,
                record_vclock=stored_vclock or {},
                record_corrected_mtime=stored_corrected_mtime,
                loser_cid=effective_origin,
            )


def _canonical_copy_name(path: Path, safe_cid: str, ts: str) -> str:
    return f"{path.parent}/{path.stem}_conflicted_copy_{ts}_{safe_cid}{path.suffix}"


def conflicted_copy_name(file_location: str, cid: str | None, ts: str | None = None) -> str:
    """Build the canonical conflicted-copy path for a losing content.

    ``<stem>_conflicted_copy_<ts>_<cid>.<ext>`` (ADR-0021); *ts* defaults to
    :func:`hsync_common.time_utils.conflict_timestamp` of now. A stem too long to
    fit the marker within the component limit is replaced by its digest, so the
    copy keeps the marker ``is_conflicted_copy`` and the maintenance sweep rely
    on; the extension is dropped only when even the digest form cannot hold it.
    """
    if ts is None:
        ts = conflict_timestamp()
    safe_cid = "".join(c for c in (cid or "unknown") if c.isalnum() or c in "-_.")[:32] or "unknown"
    path = Path(file_location)
    proposed = _canonical_copy_name(path, safe_cid, ts)
    if not needs_compact_name(Path(proposed).name):
        return proposed
    compact = _canonical_copy_name(path.with_name(sha256_hex(path.name)), safe_cid, ts)
    if needs_compact_name(Path(compact).name, path.suffix):
        return compact
    return compact + path.suffix


def unused_conflicted_copy_name(file_location: str, cid: str | None) -> str:
    """Return a :func:`conflicted_copy_name` that names no existing file.

    The stamp has one-second resolution, so a second loser of the same peer
    within that second takes the next free second: a conflict copy never
    replaces another.

    Consumers: ``hsync-client`` and ``hsync-server`` (every site that writes a
    conflict copy).
    """
    moment = int(time.time())
    while True:
        candidate = conflicted_copy_name(file_location, cid, conflict_timestamp(moment))
        if not os.path.lexists(candidate):
            return candidate
        moment += 1


# The canonical marker the server emits, and the only thing a maintenance sweep
# may treat as reclaimable: ``_conflicted_copy_<YYYYMMDDTHHMMSSZ>_``.
_CONFLICTED_COPY_MARKER = re.compile(r"_conflicted_copy_\d{8}T\d{6}Z_")


def is_conflicted_copy(path: str | Path) -> bool:
    """True when *path* is a conflicted-copy sibling built by :func:`conflicted_copy_name`.

    Matches only the canonical ``_conflicted_copy_<YYYYMMDDTHHMMSSZ>_`` marker in
    the basename, so a maintenance sweep can reclaim these siblings without ever
    touching an ordinary user file. Pure string test: it never stats the path.

    Consumers: ``hsync-server admin maintenance prune-conflicts``.
    """
    return _CONFLICTED_COPY_MARKER.search(Path(path).name) is not None
