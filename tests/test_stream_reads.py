# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Unit tests for the source side and the frames of early downloads (ADR-0071)."""

from __future__ import annotations

import hashlib
import io
import time
from pathlib import Path

import pytest

from hsync_common import stream_reads as stream_reads_module
from hsync_common.hashing import BlockDigester, compute_block_digests
from hsync_common.protocol.fixtures import build_fixtures
from hsync_common.protocol.schemas import build_p2p_wss_schema, build_ws_schema
from hsync_common.protocol.stream_reads import (
    STREAM_MANIFEST_RETENTION_S,
    STREAM_READ_MAX_BYTES,
    StreamManifest,
    parse_stream_frame,
)
from hsync_common.protocol.stream_sessions import STREAM_BLOCK_SIZE as BS
from hsync_common.protocol.stream_sessions import STREAM_LEASE_S
from hsync_common.stream_reads import (
    UPLOAD_MIN_SIZE,
    StreamReadLimitError,
    StreamReadNotFoundError,
    StreamReadOpenError,
    StreamReads,
)
from hsync_common.stream_store import StreamStore

SHA = "ab" * 32


class _Source:
    """A registry with its clock and the frames it published."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.frames: list[dict] = []
        self.skipped: set[str] = set()
        self.reads = StreamReads(self._publish, max_concurrent=1, clock=lambda: self.now)

    def _publish(self, _bucket: str, frame: dict, origin: str) -> None:
        assert parse_stream_frame(frame) is not None
        self.frames.append(frame)
        self.skipped.add(origin)

    def types(self) -> list[str]:
        return [frame["type"] for frame in self.frames]


@pytest.fixture
def source() -> _Source:
    return _Source()


@pytest.fixture
def staged(tmp_path: Path) -> Path:
    path = tmp_path / "staging"
    path.write_bytes(b"a" * BS + b"b" * BS + b"tail")
    return path


def _open(source: _Source, staged: Path, available: int = 2 * BS) -> str:
    return source.reads.open(
        bucket="b", path="d/f.ts", origin="writer", source=str(staged), available=available
    )


def test_only_whole_available_blocks_are_served(source, staged):
    read_id = _open(source, staged, available=BS)
    assert source.reads.read_blocks(read_id, bucket="b", offset=0) == b"a" * BS
    assert source.reads.read_blocks(read_id, bucket="b", offset=BS) == b""
    source.reads.advance(read_id, 3 * BS)  # more than the file really holds
    assert source.reads.read_blocks(read_id, bucket="b", offset=BS) == b"b" * BS


def test_a_read_is_bounded(source, tmp_path):
    path = tmp_path / "big"
    with open(path, "wb") as stream:
        stream.truncate(STREAM_READ_MAX_BYTES + BS)
    read_id = _open(source, path, available=STREAM_READ_MAX_BYTES + BS)
    assert len(source.reads.read_blocks(read_id, bucket="b", offset=0)) == STREAM_READ_MAX_BYTES


@pytest.mark.parametrize("offset", [-BS, 1, BS - 1])
def test_an_unaligned_offset_is_refused(source, staged, offset):
    with pytest.raises(ValueError):
        source.reads.read_blocks(_open(source, staged), bucket="b", offset=offset)


def test_a_vanished_source_is_not_the_end_of_the_session(source, staged):
    read_id = _open(source, staged)
    staged.unlink()
    assert source.reads.read_blocks(read_id, bucket="b", offset=0) == b""


def test_another_bucket_cannot_read(source, staged):
    read_id = _open(source, staged)
    with pytest.raises(StreamReadNotFoundError):
        source.reads.read_blocks(read_id, bucket="other", offset=0)


def test_progress_is_limited_and_kept_alive(source, staged):
    read_id = _open(source, staged, available=0)
    source.reads.advance(read_id, BS)
    assert source.types() == ["stream_open"]
    source.now += 1
    source.reads.advance(read_id, 2 * BS)
    source.reads.advance(read_id, 2 * BS)
    assert source.types() == ["stream_open", "stream_progress"]
    source.now += STREAM_LEASE_S / 2
    source.reads.advance(read_id, 2 * BS)
    assert source.types()[-1] == "stream_progress" and len(source.frames) == 3


def test_a_commit_serves_the_manifest_until_it_expires(source, staged):
    read_id = _open(source, staged)
    with pytest.raises(StreamReadOpenError):
        source.reads.manifest(read_id, bucket="b")
    digest = hashlib.sha256(b"x").digest()
    source.reads.commit(read_id, path="d/new.ts", size=1, sha256sum=SHA, blocks=[digest])
    source.reads.discard(read_id)  # too late: the outcome is final
    assert source.frames[-1] == {
        "type": "stream_closed",
        "read_id": read_id,
        "outcome": "committed",
        "path": "d/new.ts",
        "size": 1,
        "sha256sum": SHA,
    }
    assert source.reads.manifest(read_id, bucket="b").blocks == [digest.hex()]
    assert source.reads.open_frames("b", "late") == []
    source.now += STREAM_MANIFEST_RETENTION_S
    with pytest.raises(StreamReadNotFoundError):
        source.reads.manifest(read_id, bucket="b")


def test_a_late_reader_is_told_what_is_open_but_the_writer_is_not(source, staged):
    read_id = _open(source, staged)
    assert [f["read_id"] for f in source.reads.open_frames("b", "late")] == [read_id]
    assert source.reads.open_frames("b", "writer") == []
    assert source.reads.open_frames("other", "late") == []
    assert source.skipped == {"writer"}


def test_concurrent_reads_are_limited(source):
    with source.reads.slot(), pytest.raises(StreamReadLimitError), source.reads.slot():
        pass
    with source.reads.slot():
        pass


def test_a_transfer_session_announces_itself(source, tmp_path):
    store = StreamStore(max_per_owner=2, max_per_bucket=2, reads=source.reads)
    session = store.open(owner="o", bucket="b", path="f", directory=str(tmp_path), cid="writer")
    source.now += 1
    with store.writing(session, offset=0, length=BS, compressed=False) as writer:
        writer.feed(b"z" * BS)
    assert source.reads.read_blocks(session.read_id, bucket="b", offset=0) == b"z" * BS
    # The writing id never leaves the opener: it would allow a write or a commit.
    assert session.stream_id not in str(source.frames)
    store.discard(session.stream_id, owner="o", bucket="b", reason="test")
    store.reset()
    assert source.types() == ["stream_open", "stream_progress", "stream_closed"]
    assert source.frames[-1]["outcome"] == "discarded"


@pytest.mark.parametrize(
    "change",
    [
        {"read_id": "short"},
        {"path": "../f"},
        {"path": "/f"},
        {"available": -1},
        {"available": True},
        {"block_size": 0},
        {"extra": 1},
        {"type": "stream_other"},
        {"sha256sum": "AB" * 32},
    ],
)
def test_malformed_frames_are_refused(change):
    frame = build_fixtures()["stream-read-scenarios"]["open_growing"]
    assert parse_stream_frame(frame) is not None
    assert parse_stream_frame({**frame, **change}) is None
    assert parse_stream_frame([frame]) is None


def test_only_a_committed_close_names_the_file():
    scenarios = build_fixtures()["stream-read-scenarios"]
    committed = scenarios["closed_committed"]
    assert parse_stream_frame({**committed, "outcome": "discarded"}) is None
    assert parse_stream_frame({k: v for k, v in committed.items() if k != "size"}) is None


def test_a_manifest_must_cover_the_file():
    manifest = build_fixtures()["stream-read-scenarios"]["manifest"]
    with pytest.raises(ValueError):
        StreamManifest.model_validate({**manifest, "blocks": manifest["blocks"][:1]})


@pytest.mark.parametrize(
    ("schema", "direction"),
    [(build_ws_schema(), "serverToClient"), (build_p2p_wss_schema(), "masterToSlave")],
)
def test_the_schemas_describe_the_frames(schema, direction):
    scenarios = build_fixtures()["stream-read-scenarios"]
    for name in ("streamOpen", "streamProgress", "streamClosed"):
        assert {"$ref": f"#/$defs/{name}"} in schema[direction]["oneOf"]
    committed, discarded = schema["$defs"]["streamClosed"]["oneOf"]
    assert set(schema["$defs"]["streamOpen"]["properties"]) == set(scenarios["open_complete"])
    assert set(schema["$defs"]["streamOpen"]["required"]) == set(scenarios["open_growing"])
    assert set(schema["$defs"]["streamProgress"]["required"]) == set(scenarios["progress"])
    assert set(committed["required"]) == set(scenarios["closed_committed"])
    assert set(discarded["required"]) == set(scenarios["closed_discarded"])


def _open_upload(source: _Source, staged: Path, **changes) -> str | None:
    values = {
        "bucket": "b",
        "path": "d/f.ts",
        "origin": "writer",
        "source": str(staged),
        "size": UPLOAD_MIN_SIZE,
        "sha256sum": SHA.upper(),
    }
    return source.reads.open_upload(**(values | changes))


def test_an_upload_is_announced_with_its_size_and_digest(source, staged):
    read_id = _open_upload(source, staged)
    assert source.frames == [
        {
            "type": "stream_open",
            "read_id": read_id,
            "path": "d/f.ts",
            "block_size": BS,
            "available": 0,
            "size": UPLOAD_MIN_SIZE,
            "sha256sum": SHA,
        }
    ]


@pytest.mark.parametrize(
    "changes", [{"size": UPLOAD_MIN_SIZE - 1}, {"sha256sum": "x"}, {"path": "../f"}]
)
def test_an_upload_that_does_not_qualify_is_not_announced(source, staged, changes):
    assert _open_upload(source, staged, **changes) is None
    assert source.frames == []


def test_an_upload_without_readers_is_not_announced(staged):
    asked = []
    frames = []
    reads = StreamReads(
        lambda *frame: frames.append(frame),
        max_concurrent=1,
        audience=lambda *who: bool(asked.append(who)),
    )
    source = _Source()
    source.reads = reads
    assert _open_upload(source, staged) is None
    assert asked == [("b", "writer")] and frames == []


def test_an_interrupted_upload_continues_under_its_read_id(source, staged):
    read_id = _open_upload(source, staged)
    source.reads.suspend(read_id)
    assert source.reads.open_frames("b", "late") == []
    # Another version, or another device, does not continue it.
    assert _open_upload(source, staged, sha256sum="cd" * 32) != read_id
    assert _open_upload(source, staged, origin="other") != read_id
    assert _open_upload(source, staged, available=BS) == read_id
    assert source.frames[-1]["available"] == BS
    source.now += STREAM_LEASE_S
    assert source.reads.read_blocks(read_id, bucket="b", offset=0) == b"a" * BS


def test_an_interrupted_upload_is_forgotten_with_its_readers(source, staged):
    read_id = _open_upload(source, staged)
    source.reads.suspend(read_id)
    source.now += STREAM_LEASE_S
    assert _open_upload(source, staged) != read_id
    with pytest.raises(StreamReadNotFoundError):
        source.reads.read_blocks(read_id, bucket="b", offset=0)


def test_readers_are_kept_waiting_during_a_long_verification(source, staged, monkeypatch):
    monkeypatch.setattr(stream_reads_module, "KEEPALIVE_INTERVAL_S", 0.01)
    read_id = _open_upload(source, staged)
    source.now += 1
    deadline = time.monotonic() + 5
    with source.reads.kept_alive(read_id):
        while len(source.frames) < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
    assert source.types() == ["stream_open", "stream_progress"]
    with source.reads.kept_alive(None):
        pass


@pytest.mark.parametrize("size", [0, 1, 7, 8, 9, 40, 41])
def test_block_digests_of_arriving_bytes_match_those_of_the_file(size):
    data = bytes(range(size))
    for step in (1, 5, 8, 100):
        digester = BlockDigester(8)
        for start in range(0, size, step):
            digester.update(data[start : start + step])
        assert digester.digests() == compute_block_digests(io.BytesIO(data), 8)[1]


def test_a_link_in_place_of_the_source_is_not_followed(source, staged, tmp_path):
    read_id = _open(source, staged)
    secret = tmp_path / "secret"
    secret.write_bytes(b"s" * 2 * BS)
    staged.unlink()
    staged.symlink_to(secret)
    assert source.reads.read_blocks(read_id, bucket="b", offset=0) == b""
