# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Shared resumable-upload status probe (server + P2P master).

The upload-status endpoint answers one question the two transports must answer
identically: is the complete file already on disk, is there a valid ``.hsync-part``
to resume, or must the sender start from zero? The decision order, the message
strings and the invalid-partial cleanup live here so the FastAPI route and the
stdlib LAN master cannot drift.

Consumers: ``hsync-server`` (``api/files/list.py`` upload status) and
``hsync-client`` (``p2p_server._handle_upload_status``).

The ``offset``/``size`` form fields of the upload itself are decoded by
:func:`parse_upload_byte_count`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Literal, TypedDict

from .constants import PARTIAL_DOWNLOAD_SUFFIX
from .hashing import compute_sha256, is_sha256_hex, verify_sha256_digest
from .transfer_paths import transfer_sidecar

__all__ = [
    "UploadOffset",
    "UploadStatus",
    "parse_upload_byte_count",
    "partial_upload_body",
    "probe_resumable_upload",
    "resync_upload_body",
]


class UploadStatus(TypedDict):
    """Wire body of ``GET .../files/upload-status``."""

    status: Literal["complete", "resumable", "new"]
    offset: int
    message: str


class UploadOffset(TypedDict):
    """Wire body of the 202 answer to an upload that is not complete yet."""

    info: str
    offset: int
    remaining: int


def partial_upload_body(received: int, size: int) -> UploadOffset:
    """202 body of a stored chunk: the sender continues from *received*.

    Consumers: ``hsync-server`` (upload endpoint) and ``hsync-client`` (P2P master).
    """
    return {"info": "Partial upload received", "offset": received, "remaining": size - received}


def resync_upload_body(offset: int, size: int) -> UploadOffset:
    """202 body when the stored ``.hsync-part`` no longer matches the probed offset.

    The received body was not stored: the sender re-probes ``upload-status`` and
    resumes from *offset*. *size* is 0 when the sender did not declare it.

    Consumers: ``hsync-server`` (upload endpoint) and ``hsync-client`` (P2P master).
    """
    return {
        "info": "Partial upload offset resync",
        "offset": offset,
        "remaining": max(0, size - offset),
    }


def probe_resumable_upload(
    file_path: str | Path,
    *,
    sha256sum: str = "",
    size: int = 0,
    hash_fn: Callable[[str], str | None] = compute_sha256,
    resume_disabled: bool = False,
) -> UploadStatus:
    """Return the resumable-upload status for *file_path*.

    *hash_fn* lets the server use its freshness cache while the LAN master
    hashes directly; *resume_disabled* implements a receive-only share that
    never resumes a partial body. A partial at or beyond the expected size is
    invalid and is removed before reporting a fresh start.
    """
    path = Path(file_path)

    if sha256sum and is_sha256_hex(sha256sum) and path.exists():
        actual = hash_fn(str(path))
        if actual and verify_sha256_digest(sha256sum, actual):
            return {
                "status": "complete",
                "offset": 0,
                "message": "File already exists with same checksum",
            }

    if resume_disabled:
        return {
            "status": "new",
            "offset": 0,
            "message": "Resume disabled for this share",
        }

    partial = Path(transfer_sidecar(path, PARTIAL_DOWNLOAD_SUFFIX))
    try:
        partial_size = partial.stat().st_size
    except OSError:
        partial_size = None

    if partial_size is not None:
        if size > 0 and partial_size >= size:
            with suppress(OSError):
                partial.unlink()
            return {
                "status": "new",
                "offset": 0,
                "message": "Previous partial file was invalid, starting fresh",
            }
        return {
            "status": "resumable",
            "offset": partial_size,
            "message": f"Can resume from byte {partial_size}",
        }

    return {
        "status": "new",
        "offset": 0,
        "message": "No partial file exists",
    }


_BYTE_COUNT = re.compile(r"[0-9]+")


def parse_upload_byte_count(raw: str | None, field: str) -> int:
    """Decode the ``offset`` or ``size`` form field of an upload; absent or empty is 0.

    Anything but ASCII decimal digits raises ``ValueError`` naming *field*: a
    malformed offset must not silently restart a resumable upload, nor a
    malformed size silently drop the declared-size cap. The server enforces the
    same domain through its typed ``Form(ge=0)`` fields.

    Consumers: ``hsync-client`` (P2P master ``_open_upload_destination``);
    mirrored by ``hsync-android`` (``P2PUploadForm.kt::parseUploadByteCount``).
    """
    if not raw:
        return 0
    if _BYTE_COUNT.fullmatch(raw) is not None:
        try:
            return int(raw)
        except ValueError:  # beyond the interpreter's int-from-str digit limit
            pass
    raise ValueError(f"invalid '{field}' field")
