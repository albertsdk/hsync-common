# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""JSON payloads of the ``hsync`` CLI reports a front-end consumes.

The desktop app never imports ``hsync-client``: it drives the binary as a
subprocess and reads ``--json`` output. That made the payload shape a wire
contract with no single owner — the client built it inline and the desktop
re-declared the same fields and re-parsed them by hand, so a renamed field could
drift silently between the two.

Every class here is that contract: the client *produces* it (``to_payload`` or
``dataclasses.asdict``) and a front-end *consumes* it (``from_payload``).
``from_payload`` returns ``None`` for a payload that does not match, so a caller
reports an unparsable report instead of guessing.

Consumers: ``hsync-client`` (``hsync state reset``, ``hsync trash …`` reporting),
``hsync-desktop`` (``engine/cli.py`` parsing), shared tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "EmptyReport",
    "ResetReport",
    "RestoreAllReport",
    "RestoreReport",
    "TrashAddReport",
    "TrashListRow",
]


# =============================================================================
# Small typed accessors for payload validation
# =============================================================================


def _text(value: object, default: str = "") -> str:
    """Return *value* as a string, or *default* when it is not one."""
    return value if isinstance(value, str) else default


def _integer(value: object, default: int = 0) -> int:
    """Return *value* as an int (bools excluded: ``True`` is not a count)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value


def _boolean(value: object, default: bool = False) -> bool:
    """Return *value* as a bool, or *default* when it is not one."""
    return value if isinstance(value, bool) else default


# =============================================================================
# `hsync state reset --json`
# =============================================================================


# Keys the desktop (and any other consumer) may read: a payload carrying none of
# them is not a reset report, however well-formed it looks.
_KNOWN_STATE_RESET_KEYS = frozenset(
    {
        "folder",
        "folder_id",
        "db_path",
        "found",
        "versions_deleted",
        "tombstones_deleted",
        "quarantined",
    }
)


@dataclass(frozen=True)
class ResetReport:
    """Outcome of one ``hsync state reset`` run.

    ``found`` is False when the folder has no state yet (never synced, or the
    DB was already removed): the command is then a successful no-op.
    ``quarantined`` carries the new path when an unreadable DB was moved aside.
    """

    folder: str
    folder_id: str = ""
    db_path: str = ""
    found: bool = False
    versions_deleted: int = 0
    tombstones_deleted: int = 0
    quarantined: str = ""

    @classmethod
    def from_payload(cls, payload: object) -> ResetReport | None:
        """Parse the ``hsync state reset --json`` body, or ``None`` if malformed.

        A field the consumer does not read is tolerated (an older or newer client
        may add one); a payload with *none* of the known keys is not a report at
        all, so the caller reports a failed call instead of a fake empty success.
        """
        if not isinstance(payload, dict) or not _KNOWN_STATE_RESET_KEYS & payload.keys():
            return None
        return cls(
            folder=_text(payload.get("folder")),
            folder_id=_text(payload.get("folder_id")),
            db_path=_text(payload.get("db_path")),
            found=_boolean(payload.get("found")),
            versions_deleted=_integer(payload.get("versions_deleted")),
            tombstones_deleted=_integer(payload.get("tombstones_deleted")),
            quarantined=_text(payload.get("quarantined")),
        )


# =============================================================================
# `hsync trash list --json`
# =============================================================================


@dataclass(frozen=True)
class TrashListRow:
    """One ``hsync trash list --json`` row, with attribute access for a table.

    ``payload_present`` is False when the store kept the record but not the
    bytes (a crash or a hand-edit): the row is listed and cannot be restored.
    """

    entry_id: str
    path: str
    size: int = 0
    deleted_at: int = 0
    origin: str = "sync"
    cid: str = ""
    bucket: str = ""
    payload_present: bool = True

    @classmethod
    def from_record(
        cls, *, entry_id: str, record: dict[str, Any], payload_present: bool
    ) -> TrashListRow:
        """Build the row from a stored trash record (``TrashEntry``)."""
        return cls(
            entry_id=entry_id,
            path=_text(record.get("relpath")),
            size=_integer(record.get("size")),
            deleted_at=_integer(record.get("deleted_at")),
            origin=_text(record.get("origin"), "sync"),
            cid=_text(record.get("cid")),
            bucket=_text(record.get("bucket")),
            payload_present=payload_present,
        )

    def to_payload(self) -> dict[str, Any]:
        """The wire row (exactly the keys the client prints)."""
        return {
            "entry_id": self.entry_id,
            "path": self.path,
            "size": self.size,
            "deleted_at": self.deleted_at,
            "origin": self.origin,
            "cid": self.cid,
            "bucket": self.bucket,
            "payload_present": self.payload_present,
        }

    @classmethod
    def from_payload(cls, payload: object) -> TrashListRow | None:
        """Parse one wire row; ``None`` when it carries no usable path."""
        if not isinstance(payload, dict):
            return None
        path = _text(payload.get("path")).strip()
        if not path:
            return None
        return cls(
            entry_id=_text(payload.get("entry_id")),
            path=path,
            size=_integer(payload.get("size")),
            deleted_at=_integer(payload.get("deleted_at")),
            origin=_text(payload.get("origin"), "sync"),
            cid=_text(payload.get("cid")),
            bucket=_text(payload.get("bucket")),
            payload_present=_boolean(payload.get("payload_present"), True),
        )


# =============================================================================
# `hsync trash add --json`
# =============================================================================


@dataclass(frozen=True)
class TrashAddReport:
    """Outcome of moving a batch of paths into the trash.

    ``added`` lists the parked paths and ``failed`` carries the client's own
    wording per refusal, so a front-end drops exactly the rows that moved and
    shows the rest verbatim.
    """

    added: tuple[str, ...] = ()
    failed: tuple[tuple[str, str], ...] = ()

    def to_payload(self) -> dict[str, Any]:
        """The wire body: ``added`` plus one ``{"path","message"}`` per refusal."""
        return {
            "added": list(self.added),
            "failed": [{"path": path, "message": message} for path, message in self.failed],
        }

    @classmethod
    def from_payload(cls, payload: object) -> TrashAddReport | None:
        """Parse the ``hsync trash add --json`` body, or ``None`` if malformed."""
        if not isinstance(payload, dict):
            return None
        added_raw = payload.get("added")
        failed_raw = payload.get("failed")
        if not isinstance(added_raw, list) or not isinstance(failed_raw, list):
            return None
        added = tuple(item for item in added_raw if isinstance(item, str))
        failed: list[tuple[str, str]] = []
        for item in failed_raw:
            if not isinstance(item, dict):
                continue
            path = _text(item.get("path"))
            if path:
                failed.append((path, _text(item.get("message"))))
        return cls(added=added, failed=tuple(failed))


# =============================================================================
# `hsync trash restore|empty --json`
# =============================================================================


@dataclass(frozen=True)
class RestoreReport:
    """Outcome of one restore attempt.

    ``status`` is the machine-readable verdict a front-end branches on:
    ``restored``, ``no-entry``, ``destination-exists``, ``download-only``,
    ``payload-missing`` or ``payload-corrupt``. ``replaced`` says the path
    already existed and its copy was parked as its own entry first, so the
    forced restore lost nothing.
    """

    folder: str
    relpath: str
    status: str
    entry_id: str = ""
    size: int = 0
    destination: str = ""
    detail: str = ""
    replaced: bool = False

    @property
    def restored(self) -> bool:
        return self.status == "restored"

    @classmethod
    def from_payload(cls, payload: object) -> RestoreReport | None:
        """Parse the ``hsync trash restore --json`` body, or ``None``."""
        if not isinstance(payload, dict):
            return None
        status = payload.get("status")
        if not isinstance(status, str):
            return None
        return cls(
            folder=_text(payload.get("folder")),
            relpath=_text(payload.get("relpath")),
            status=status,
            entry_id=_text(payload.get("entry_id")),
            size=_integer(payload.get("size")),
            destination=_text(payload.get("destination")),
            detail=_text(payload.get("detail")),
            replaced=_boolean(payload.get("replaced")),
        )


@dataclass(frozen=True)
class RestoreAllReport:
    """Outcome of restoring a folder's entries in one call.

    ``status`` is ``ok`` or ``disabled`` (the store is off, so nothing was
    attempted). The counters split the rest: ``restored`` entries written back,
    ``skipped`` left in the store for a reason the user can fix (the path
    already exists, or the folder is download-only) and ``failed`` entries whose
    stored copy is unusable. ``problems`` maps each of those paths to its
    refusal, so a front-end shows *which* files were left and why.
    """

    folder: str
    status: str = "ok"
    restored: int = 0
    skipped: int = 0
    failed: int = 0
    bytes: int = 0
    dry_run: bool = False
    problems: dict[str, str] = field(default_factory=dict)

    @property
    def attempted(self) -> int:
        return self.restored + self.skipped + self.failed

    @classmethod
    def from_payload(cls, payload: object) -> RestoreAllReport | None:
        """Parse the ``hsync trash restore --all --json`` body, or ``None``."""
        if not isinstance(payload, dict):
            return None
        status = payload.get("status")
        if not isinstance(status, str):
            return None
        problems_raw = payload.get("problems")
        problems: dict[str, str] = {}
        if isinstance(problems_raw, dict):
            problems = {str(path): _text(message) for path, message in problems_raw.items() if path}
        return cls(
            folder=_text(payload.get("folder")),
            status=status,
            restored=_integer(payload.get("restored")),
            skipped=_integer(payload.get("skipped")),
            failed=_integer(payload.get("failed")),
            bytes=_integer(payload.get("bytes")),
            dry_run=_boolean(payload.get("dry_run")),
            problems=problems,
        )


@dataclass(frozen=True)
class EmptyReport:
    """Outcome of emptying the store (or one folder's part of it).

    ``dry_run`` says nothing was removed: the counts describe what a real run
    would have done.
    """

    removed: int = 0
    freed: int = 0
    dry_run: bool = False

    @classmethod
    def from_payload(cls, payload: object) -> EmptyReport | None:
        """Parse the ``hsync trash empty --json`` body, or ``None``."""
        if not isinstance(payload, dict):
            return None
        return cls(
            removed=_integer(payload.get("removed")),
            freed=_integer(payload.get("freed")),
            dry_run=_boolean(payload.get("dry_run")),
        )
