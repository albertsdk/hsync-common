# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Server history: the record of one replaced or deleted blob (ADR-0057).

The server keeps a single blob per path, so an overwrite destroys the previous
content and a delete destroys the last one. This store keeps those bytes for a
retention window, per bucket, under the installation state dir — outside every
served bucket, so no peer sees it and the wire protocol is unchanged.

Layout, under the history root::

    <bucket>/<entry id>/entry.json          this record
    <bucket>/<entry id>/payload/<relpath>   the bytes, at their bucket path

The shape is the sync trash's (ADR-0056) on purpose — one payload convention,
one set of path-safety helpers — while the **entity** stays distinct: an
overwrite is not a deletion, so ``reason`` replaces the trash's ``origin`` and
``recorded_at`` replaces ``deleted_at``. Both front-ends read it through the
server's ``admin history list --json``; nobody re-derives the layout.

Consumers: ``hsync-server`` (store, admin CLI), shared fixtures/tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from hsync_common.constants import (
    HISTORY_DIRNAME,
    HISTORY_ENTRY_FILENAME,
    HISTORY_PAYLOAD_DIRNAME,
    HISTORY_REASON_DELETE,
    HISTORY_REASON_OVERWRITE,
    HISTORY_REASONS,
)
from hsync_common.models.trash import is_safe_entry_id, is_safe_folder_id
from hsync_common.state_paths import state_path

from ._util import BlobRecord, parse_blob_record
from ._util import entry_payload_path as _entry_payload_path

__all__ = [
    "HISTORY_ENTRY_FILENAME",
    "HISTORY_PAYLOAD_DIRNAME",
    "HISTORY_REASONS",
    "HISTORY_REASON_DELETE",
    "HISTORY_REASON_OVERWRITE",
    "HistoryEntry",
    "history_bucket_dir",
    "history_entry_dir",
    "history_entry_payload_path",
    "history_root",
    "parse_history_entry",
]


class HistoryEntry(BlobRecord):
    """Serialized record of one replaced or deleted blob (``entry.json``).

    Consumers: ``hsync-server`` (store, ``admin history list --json``), tests.
    """

    recorded_at: int  # unix seconds
    reason: str  # one of HISTORY_REASONS


def history_root(directory: str | Path | None = None) -> Path:
    """Return the history root: *directory*, else ``<state dir>/history``.

    Consumers: ``hsync-server`` (store, admin CLI), tests.
    """
    if directory is not None and str(directory).strip():
        return Path(directory).expanduser()
    return state_path(HISTORY_DIRNAME)


def history_bucket_dir(root: Path, bucket: str) -> Path:
    """Return one bucket's history directory, refusing an unsafe bucket name."""
    if not is_safe_folder_id(bucket):
        raise ValueError(f"unsafe bucket name for the history store: {bucket!r}")
    return root / bucket


def history_entry_dir(root: Path, bucket: str, entry_id: str) -> Path:
    """Return one entry's directory, refusing an unsafe entry id.

    The id has the trash's shape (minted by ``mint_entry_id``, validated by
    ``is_safe_entry_id``) so both stores sort by age as a plain string.
    """
    if not is_safe_entry_id(entry_id):
        raise ValueError(f"unsafe history entry id: {entry_id!r}")
    return history_bucket_dir(root, bucket) / entry_id


def history_entry_payload_path(entry: Path | str, relpath: str) -> Path:
    """Return the payload path of *relpath* inside *entry*, verified contained.

    Delegates to the shared containment rule
    (``hsync_common/models/_util.py::entry_payload_path``), so a history entry and
    a trash entry can never resolve a crafted relpath differently.

    Raises:
        ValueError: The relpath is unsafe or resolves outside the entry.
    """
    return _entry_payload_path(entry, HISTORY_PAYLOAD_DIRNAME, relpath, subject="history")


def parse_history_entry(payload: object) -> HistoryEntry | None:
    """Validate an ``entry.json`` payload read from disk; ``None`` when unusable.

    The reason must be one this store mints.

    Consumers: ``hsync-server`` (listing and restore), tests.
    """
    parsed = parse_blob_record(payload, "recorded_at")
    if parsed is None:
        return None
    record, recorded_at = parsed
    reason = cast(dict[str, object], payload).get("reason")
    if not isinstance(reason, str) or reason not in HISTORY_REASONS:
        return None
    return HistoryEntry(**record, recorded_at=recorded_at, reason=reason)
