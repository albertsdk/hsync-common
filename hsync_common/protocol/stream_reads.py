# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Wire contract of early downloads (ADR-0071).

The source (the central server or the p2p master) announces its transfer sessions
with three WebSocket frames, only on connections that advertise
``Capability.early_download``, and serves their blocks and, after the commit, the
manifest a reader repairs its copy with (``hsync_common.protocol.rest``,
``REST_FILES_STREAM_READS_SUFFIX``).

Consumers: ``hsync_common.stream_reads`` (source), ``hsync-client`` (reader) and
the ``hsync-android`` mirror.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from hsync_common.path_validation import validate_remote_relpath

__all__ = [
    "STREAM_FRAME_TYPES",
    "STREAM_MANIFEST_RETENTION_S",
    "STREAM_READ_MAX_BYTES",
    "StreamClosedFrame",
    "StreamFrame",
    "StreamManifest",
    "StreamOpenFrame",
    "StreamProgressFrame",
    "parse_stream_frame",
]

# Largest body of one block read.
STREAM_READ_MAX_BYTES = 16 * 1024 * 1024
# How long the source answers manifest requests after a commit.
STREAM_MANIFEST_RETENTION_S = 15 * 60

STREAM_FRAME_TYPES = frozenset({"stream_open", "stream_progress", "stream_closed"})


def _canonical(value: str) -> str:
    if validate_remote_relpath(value) != value:
        raise ValueError("not a canonical bucket-relative path")
    return value


_RelPath = Annotated[str, Field(min_length=1), AfterValidator(_canonical)]
_ReadId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_WireInt = Annotated[int, Field(ge=0, le=(1 << 63) - 1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    def to_wire(self) -> dict[str, Any]:
        """The JSON object to send; optional fields that are unset are omitted."""
        return self.model_dump(exclude_none=True)


class StreamOpenFrame(_Strict):
    """A session can be read; sent again to a reader that reconnects."""

    type: Literal["stream_open"] = "stream_open"
    read_id: _ReadId
    path: _RelPath
    block_size: Annotated[int, Field(gt=0, le=STREAM_READ_MAX_BYTES)]
    available: _WireInt
    # Known at open only for an ordinary upload, whose file is already complete.
    size: _WireInt | None = None
    sha256sum: _Sha256 | None = None


class StreamProgressFrame(_Strict):
    """More blocks are available, or the session is just still alive."""

    type: Literal["stream_progress"] = "stream_progress"
    read_id: _ReadId
    available: _WireInt


class StreamClosedFrame(_Strict):
    """The session ended; ``path``, ``size`` and ``sha256sum`` only if committed."""

    type: Literal["stream_closed"] = "stream_closed"
    read_id: _ReadId
    outcome: Literal["committed", "discarded"]
    path: _RelPath | None = None
    size: _WireInt | None = None
    sha256sum: _Sha256 | None = None

    @model_validator(mode="after")
    def _file_iff_committed(self) -> StreamClosedFrame:
        described = [v is not None for v in (self.path, self.size, self.sha256sum)]
        if any(described) != all(described) or all(described) != (self.outcome == "committed"):
            raise ValueError("a committed session, and only that, names its file")
        return self


StreamFrame = StreamOpenFrame | StreamProgressFrame | StreamClosedFrame
_FRAME: TypeAdapter[StreamFrame] = TypeAdapter(Annotated[StreamFrame, Field(discriminator="type")])


def parse_stream_frame(value: object) -> StreamFrame | None:
    """Validate one session frame; ``None`` when it is malformed.

    Consumer: the event loops of ``hsync-client``, for the frames whose ``type``
    is in :data:`STREAM_FRAME_TYPES`.
    """
    try:
        return _FRAME.validate_python(value)
    except ValidationError:
        return None


class StreamManifest(_Strict):
    """``200`` answer to a manifest request: what was committed, block by block."""

    path: _RelPath
    size: _WireInt
    sha256sum: _Sha256
    block_size: Annotated[int, Field(gt=0, le=STREAM_READ_MAX_BYTES)]
    blocks: list[_Sha256]

    @model_validator(mode="after")
    def _covers_the_file(self) -> StreamManifest:
        if len(self.blocks) != -(-self.size // self.block_size):
            raise ValueError("the digests do not cover the file")
        return self
