# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Wire contract of the early-transfer sessions (ADR-0070).

A session receives a file that is still being written: blocks at multiples of
:data:`STREAM_BLOCK_SIZE` first, the size and SHA-256 of the file only with the
commit. The central server and the p2p master expose the same endpoints
(``hsync_common.protocol.rest``, ``REST_FILES_STREAMS_SUFFIX``) and exchange the
models below; the block body itself is raw or one zstd frame and is described by
the query of the request.

Consumers: ``hsync-server`` (``api/files/streams.py``), ``hsync-client`` (the
sender and the p2p master endpoints) and the ``hsync-android`` mirror.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "STREAM_BLOCK_SIZE",
    "STREAM_LEASE_S",
    "STREAM_MAX_JSON_BYTES",
    "STREAM_MAX_WRITE_BYTES",
    "StreamCommitRequest",
    "StreamOpenRequest",
    "StreamOpenResponse",
    "StreamProgressResponse",
]

# Unit of addressing, digest comparison and resend.
STREAM_BLOCK_SIZE = 4 * 1024 * 1024
# Largest decoded body of one block write (consecutive blocks travel together).
STREAM_MAX_WRITE_BYTES = 4 * STREAM_BLOCK_SIZE
# A session without requests for this long is removed; every request renews it.
STREAM_LEASE_S = 120
# Ceiling of the JSON bodies (open, commit), enforced before decoding.
STREAM_MAX_JSON_BYTES = 256 * 1024

_WireInt = Annotated[int, Field(ge=0, le=(1 << 63) - 1)]


class _StreamModel(BaseModel):
    """Strict, closed model: an unknown or mistyped field is a refusal."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class StreamOpenRequest(_StreamModel):
    """Body of ``POST /files/streams``."""

    path: Annotated[str, Field(min_length=1)]


class StreamOpenResponse(_StreamModel):
    """``201`` answer to an accepted open."""

    stream_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    block_size: Annotated[int, Field(gt=0)]
    lease_s: Annotated[int, Field(gt=0)]


class StreamProgressResponse(_StreamModel):
    """``200`` answer to a block write and to a status request.

    ``received`` counts complete blocks only, so a write that was interrupted, or
    a short last block, is sent again from there.
    """

    received: _WireInt


class StreamCommitRequest(_StreamModel):
    """Body of ``POST /files/streams/{stream_id}/commit``.

    The metadata and version fields have the names and formats of the ordinary
    upload form; ``path`` is the final one, which a local rename may have changed
    since the open.
    """

    path: Annotated[str, Field(min_length=1)]
    size: _WireInt
    sha256sum: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    mtime: _WireInt = 0
    permissions: Annotated[str, Field(pattern=r"^[0-7]{3,4}$")] = "644"
    vclock: str = ""
    version_id: str = ""
    corrected_mtime: _WireInt = 0
