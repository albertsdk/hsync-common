# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Unit tests for the shared early-transfer session registry (ADR-0070)."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import pytest
from pydantic import ValidationError

from hsync_common.compression import compress_data
from hsync_common.models.file import File, clear_sha256_cache
from hsync_common.protocol.stream_sessions import (
    STREAM_BLOCK_SIZE,
    STREAM_MAX_WRITE_BYTES,
    StreamCommitRequest,
    StreamOpenRequest,
)
from hsync_common.stream_store import (
    StreamBusyError,
    StreamLimitError,
    StreamNotFoundError,
    StreamStore,
    StreamWriteError,
    remove_stream_staging,
    seal_staging,
)

BS = STREAM_BLOCK_SIZE


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def ended() -> list[str]:
    return []


@pytest.fixture
def store(clock, ended):
    registry = StreamStore(
        max_per_owner=2,
        max_per_bucket=3,
        clock=clock,
        on_end=lambda session, reason: ended.append(reason),
    )
    yield registry
    registry.reset()


def _open(store, tmp_path, owner="a", bucket="b", path="f.bin"):
    return store.open(owner=owner, bucket=bucket, path=path, directory=str(tmp_path))


def _write(store, session, offset, data, *, body=None, compressed=False):
    with store.writing(session, offset=offset, length=len(data), compressed=compressed) as writer:
        writer.feed(data if body is None else body)


class TestWriting:
    def test_blocks_append_replace_and_seal(self, store, tmp_path):
        session = _open(store, tmp_path)
        first, second = b"a" * BS, b"b" * BS
        _write(store, session, 0, first + second)
        assert session.received == 2 * BS
        _write(store, session, 0, b"c" * BS)
        _write(store, session, 2 * BS, b"tail")
        assert session.received == 2 * BS

        taken = store.take(session.stream_id, owner="a", bucket="b")
        seal_staging(taken, 2 * BS + 2)
        assert Path(taken.staging).read_bytes() == b"c" * BS + second + b"ta"
        assert len(store) == 0

    def test_repeating_a_write_is_safe(self, store, tmp_path):
        session = _open(store, tmp_path)
        for _ in range(2):
            _write(store, session, 0, b"x" * BS)
            _write(store, session, BS, b"end")
        assert session.size == BS + 3

    def test_compressed_body(self, store, tmp_path):
        session = _open(store, tmp_path)
        data = b"z" * (2 * BS)
        _write(store, session, 0, data, body=compress_data(data), compressed=True)
        assert Path(session.staging).read_bytes() == data

    @pytest.mark.parametrize(
        ("offset", "length"),
        [(1, 10), (BS, 10), (-BS, 10), (0, 0), (0, STREAM_MAX_WRITE_BYTES + 1)],
    )
    def test_bad_addressing_is_refused(self, store, tmp_path, offset, length):
        session = _open(store, tmp_path)
        with (
            pytest.raises(StreamWriteError),
            store.writing(session, offset=offset, length=length, compressed=False),
        ):
            pytest.fail("the write must be refused before the body")

    def test_a_short_block_inside_the_file_is_refused(self, store, tmp_path):
        session = _open(store, tmp_path)
        _write(store, session, 0, b"a" * (2 * BS))
        with pytest.raises(StreamWriteError):
            _write(store, session, 0, b"short")

    @pytest.mark.parametrize("body", [b"a" * (BS - 1), b"a" * (BS + 1)])
    def test_a_body_of_another_length_does_not_advance(self, store, tmp_path, body):
        session = _open(store, tmp_path)
        with pytest.raises(StreamWriteError):
            _write(store, session, 0, b"a" * BS, body=body)
        assert session.received == 0
        assert store.staged_bytes("b") == 0

    def test_a_decompression_bomb_stops_at_the_declared_size(self, store, tmp_path):
        session = _open(store, tmp_path)
        bomb = compress_data(b"\0" * (32 * BS))
        with pytest.raises(StreamWriteError):
            _write(store, session, 0, b"a" * BS, body=bomb, compressed=True)
        assert os.path.getsize(session.staging) <= BS

    def test_an_invalid_frame_is_a_write_error(self, store, tmp_path):
        session = _open(store, tmp_path)
        with pytest.raises(StreamWriteError):
            _write(store, session, 0, b"a" * BS, body=b"not zstd", compressed=True)

    def test_a_second_request_finds_the_session_busy(self, store, tmp_path):
        session = _open(store, tmp_path)
        with store.writing(session, offset=0, length=3, compressed=False) as writer:
            assert store.staged_bytes("b") == 3
            with (
                pytest.raises(StreamBusyError),
                store.writing(session, offset=0, length=3, compressed=False),
            ):
                pytest.fail("two writers at once")
            with pytest.raises(StreamBusyError):
                store.take(session.stream_id, owner="a", bucket="b")
            writer.feed(b"abc")
        assert session.size == 3

    def test_seal_refuses_a_size_never_received(self, store, tmp_path):
        session = _open(store, tmp_path)
        _write(store, session, 0, b"abc")
        with pytest.raises(StreamWriteError):
            seal_staging(session, 4)


class TestLifecycle:
    def test_only_the_opener_reaches_the_session(self, store, tmp_path):
        session = _open(store, tmp_path)
        for owner, bucket in (("other", "b"), ("a", "other")):
            with pytest.raises(StreamNotFoundError):
                store.get(session.stream_id, owner=owner, bucket=bucket)
        assert store.get(session.stream_id, owner="a", bucket="b") is session

    def test_the_staging_name_does_not_reveal_the_id(self, store, tmp_path):
        session = _open(store, tmp_path)
        assert session.stream_id not in session.staging
        assert session.staging.endswith(".hsync-part")

    def test_caps_per_owner_and_per_bucket(self, store, tmp_path):
        _open(store, tmp_path)
        _open(store, tmp_path)
        with pytest.raises(StreamLimitError):
            _open(store, tmp_path)
        _open(store, tmp_path, owner="c")
        with pytest.raises(StreamLimitError):
            _open(store, tmp_path, owner="d")
        _open(store, tmp_path, bucket="other")

    def test_requests_renew_the_lease_and_silence_ends_it(self, store, tmp_path, clock, ended):
        session = _open(store, tmp_path)
        clock.now += 100
        store.get(session.stream_id, owner="a", bucket="b")
        clock.now += 100
        store.get(session.stream_id, owner="a", bucket="b")
        clock.now += 121
        with pytest.raises(StreamNotFoundError):
            store.get(session.stream_id, owner="a", bucket="b")
        assert not Path(session.staging).exists()
        assert len(ended) == 1

    def test_a_write_in_progress_survives_the_sweep(self, store, tmp_path, clock):
        session = _open(store, tmp_path)
        with store.writing(session, offset=0, length=1, compressed=False) as writer:
            clock.now += 500
            assert store.expire() == 0
            writer.feed(b"x")
        assert store.expire() == 0

    def test_discard_and_reset_remove_the_staging(self, store, tmp_path, ended):
        first, second = _open(store, tmp_path), _open(store, tmp_path)
        store.discard(first.stream_id, owner="a", bucket="b", reason="gone")
        store.reset("closing")
        assert ended == ["gone", "closing"]
        assert not Path(second.staging).exists()
        with (
            pytest.raises(StreamNotFoundError),
            store.writing(second, offset=0, length=1, compressed=False),
        ):
            pytest.fail("an ended session accepts nothing")

    def test_reset_does_not_wait_for_a_slow_sender(self, store, tmp_path, ended):
        session = _open(store, tmp_path)
        with store.writing(session, offset=0, length=1, compressed=False) as writer:
            store.reset("closing")  # on this thread: waiting would never end
            assert len(store) == 0 and ended == []
            writer.feed(b"x")
        assert ended == ["closing"]
        assert not Path(session.staging).exists()

    def test_an_unusable_directory_leaves_no_session(self, store, tmp_path, ended):
        with pytest.raises(OSError):
            _open(store, tmp_path / "missing")
        assert len(store) == 0
        assert len(ended) == 1

    def test_the_timer_sweeps_without_requests(self, tmp_path):
        done = threading.Event()
        registry = StreamStore(
            max_per_owner=1, max_per_bucket=1, lease_s=0.05, on_end=lambda *_: done.set()
        )
        _open(registry, tmp_path)
        assert done.wait(5)
        assert list(tmp_path.iterdir()) == []

    def test_startup_cleanup_keeps_resumable_parts(self, store, tmp_path):
        session = _open(store, tmp_path)
        (tmp_path / "movie.mkv.hsync-part").write_bytes(b"resume me")
        assert remove_stream_staging(tmp_path) == 1
        assert not Path(session.staging).exists()
        assert (tmp_path / "movie.mkv.hsync-part").exists()


class TestModels:
    def test_unknown_and_mistyped_fields_are_refused(self):
        with pytest.raises(ValidationError):
            StreamOpenRequest.model_validate({"path": "a", "extra": 1})
        good = {"path": "a", "size": 1, "sha256sum": "0" * 64}
        StreamCommitRequest.model_validate(good)
        for bad in ({"size": "1"}, {"size": -1}, {"sha256sum": "0" * 63}, {"permissions": "9"}):
            with pytest.raises(ValidationError):
                StreamCommitRequest.model_validate(good | bad)


def test_get_with_blocks_matches_get_and_fills_its_cache(tmp_path, monkeypatch):
    path = tmp_path / "f"
    path.write_bytes(b"a" * 10 + b"b" * 10 + b"c")
    clear_sha256_cache()
    result = File.get_with_blocks(str(path), 10)
    assert result is not None
    file, blocks = result
    assert file.sha256sum == hashlib.sha256(path.read_bytes()).hexdigest()
    assert blocks == [hashlib.sha256(b).digest() for b in (b"a" * 10, b"b" * 10, b"c")]

    monkeypatch.setattr(
        "hsync_common.models.file.compute_sha256_stream",
        lambda stream: pytest.fail("the digest must come from the cache"),
    )
    cached = File.get(str(path))
    assert cached is not None
    assert cached.sha256sum == file.sha256sum
    assert File.get_with_blocks(str(tmp_path / "missing"), 10) is None
