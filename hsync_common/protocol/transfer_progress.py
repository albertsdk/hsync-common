# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Delivery-progress frame of the p2p control plane.

A transfer's progress belongs to the **receiver**: the sender hands bytes to its
transport (the socket, TLS, a relay's buffers), which says nothing about what the
peer holds. The ``file_progress`` frame carries the receiver's delivered bytes
and is bidirectional on ``p2p/1``:

- ``masterToSlave``: the master publishes the bytes it stored for a file a peer
  is **uploading**, unicast on that peer's WebSocket session; the uploading side
  renders them instead of its own transport counter.
- ``slaveToMaster``: the slave publishes the bytes it received for a file the
  master is **serving**; the serving side renders them instead of its own
  transport counter.

Consumers: ``hsync-client`` (the master's receive/serve paths and the slave's
event loop and download path), the Android protocol mirror, the generated JSON
Schema and golden fixtures, and the shared protocol contract tests.
"""

from __future__ import annotations

from typing import Final, Literal, NotRequired, TypedDict, cast

from hsync_common.path_validation import validate_remote_relpath
from hsync_common.protocol.peer_download import P2P_WIRE_INT_MAX

__all__ = [
    "P2P_FILE_PROGRESS_TYPE",
    "P2P_TRANSFER_ID_HEADER",
    "P2PFileProgressFrame",
    "build_p2p_file_progress",
    "validate_p2p_file_progress",
]

# Frame discriminator on the master⇄slave WebSocket control plane.
P2P_FILE_PROGRESS_TYPE: Final[Literal["file_progress"]] = "file_progress"
# HTTP header carrying the serving attempt id on a served download, so the
# receiver can echo it back in ``file_progress`` and both sides address the same
# activity row.
P2P_TRANSFER_ID_HEADER: Final[str] = "X-Hsync-Transfer-Id"

_FILE_PROGRESS_KEYS = frozenset({"type", "file", "transferred", "total", "transfer_id"})
_TRANSFER_ID_MAX = 64


class P2PFileProgressFrame(TypedDict):
    """Bytes the receiver holds for a file crossing the peer link.

    ``total`` is the *file* total the receiver can measure, or ``0`` when it
    cannot know it (a streamed body carries no per-part length): the sender keeps
    its own total then.
    """

    type: Literal["file_progress"]
    file: str
    transferred: int
    total: int
    transfer_id: NotRequired[str]


def _is_byte_count(value: object) -> bool:
    """True for a non-negative wire integer (never a bool or a float)."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= P2P_WIRE_INT_MAX


def validate_p2p_file_progress(value: object) -> P2PFileProgressFrame | None:
    """Strictly validate a ``file_progress`` frame, or return ``None``.

    ``file`` is a bucket-relative path (the uploader's own key), validated like
    any other peer-supplied path; the byte counts are non-negative wire
    integers, and a known ``total`` must bound ``transferred``.
    """
    if not isinstance(value, dict) or not set(value).issubset(_FILE_PROGRESS_KEYS):
        return None
    if "transfer_id" not in value and set(value) != _FILE_PROGRESS_KEYS - {"transfer_id"}:
        return None
    if "transfer_id" in value and set(value) != _FILE_PROGRESS_KEYS:
        return None
    if value.get("type") != P2P_FILE_PROGRESS_TYPE:
        return None
    transfer_id = value.get("transfer_id")
    if transfer_id is not None and (
        not isinstance(transfer_id, str)
        or not transfer_id
        or len(transfer_id) > _TRANSFER_ID_MAX
        or not transfer_id.isascii()
    ):
        return None
    raw_file = value.get("file")
    if not isinstance(raw_file, str):
        return None
    file = validate_remote_relpath(raw_file)
    if file is None:
        return None
    transferred = value.get("transferred")
    total = value.get("total")
    if not _is_byte_count(transferred) or not _is_byte_count(total):
        return None
    if total and transferred > total:
        return None
    frame: P2PFileProgressFrame = P2PFileProgressFrame(
        type=P2P_FILE_PROGRESS_TYPE,
        file=file,
        transferred=cast(int, transferred),
        total=cast(int, total),
    )
    if transfer_id is not None:
        frame["transfer_id"] = cast(str, transfer_id)
    return frame


def build_p2p_file_progress(
    *, file: str, transferred: int, total: int = 0, transfer_id: str | None = None
) -> P2PFileProgressFrame:
    """Build a canonical ``file_progress`` frame or raise ``ValueError``.

    ``transfer_id`` is the reported attempt's stable id: the uploader's id on an
    upload echo, the serving attempt's id on a served-download echo. It lets the
    front-end close the exact attempt row instead of a path.
    """
    payload: dict[str, object] = {
        "type": P2P_FILE_PROGRESS_TYPE,
        "file": file,
        "transferred": transferred,
        "total": total,
    }
    if transfer_id is not None:
        payload["transfer_id"] = transfer_id
    frame = validate_p2p_file_progress(payload)
    if frame is None:
        raise ValueError("invalid p2p file progress frame")
    return frame
