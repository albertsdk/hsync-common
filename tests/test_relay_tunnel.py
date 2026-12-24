"""Tests for the p2p tunnel substream framing (``relay_tunnel``)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from hsync_common.protocol import FIXTURES_DIR
from hsync_common.protocol.relay_tunnel import (
    SUBSTREAM_CLOSE,
    SUBSTREAM_DATA,
    SUBSTREAM_HEADER,
    SUBSTREAM_MAX_PAYLOAD,
    SUBSTREAM_PING,
    decode_substream_header,
    encode_substream,
)


def _fixture() -> dict[str, Any]:
    path = FIXTURES_DIR / "p2p-relay-substream.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _payload(frame: dict[str, Any]) -> bytes:
    if frame["encoded_hex"] is not None:
        return bytes.fromhex(frame["encoded_hex"])[SUBSTREAM_HEADER.size :]
    return bytes.fromhex(frame["payload_fill_hex"]) * frame["payload_len"]


def test_fixture_pins_the_header_layout() -> None:
    data = _fixture()
    assert data["header_size"] == SUBSTREAM_HEADER.size == 9
    assert data["max_payload"] == SUBSTREAM_MAX_PAYLOAD
    assert data["kinds"] == {
        "data": SUBSTREAM_DATA,
        "close": SUBSTREAM_CLOSE,
        "ping": SUBSTREAM_PING,
    }


@pytest.mark.parametrize("frame", _fixture()["frames"], ids=lambda f: f["name"])
def test_fixture_frames_encode_and_decode(frame: dict[str, Any]) -> None:
    payload = _payload(frame)
    assert len(payload) == frame["payload_len"]
    assert hashlib.sha256(payload).hexdigest() == frame["payload_sha256"]
    encoded = encode_substream(frame["kind"], frame["stream_id"], payload)
    assert encoded[: SUBSTREAM_HEADER.size].hex() == frame["header_hex"]
    if frame["encoded_hex"] is not None:
        assert encoded.hex() == frame["encoded_hex"]
    decoded = decode_substream_header(bytes.fromhex(frame["header_hex"]))
    assert decoded == (frame["kind"], frame["stream_id"], frame["payload_len"])


@pytest.mark.parametrize("header", _fixture()["invalid_headers"], ids=lambda h: h["name"])
def test_fixture_invalid_headers_tear_the_tunnel_down(header: dict[str, Any]) -> None:
    assert decode_substream_header(bytes.fromhex(header["header_hex"])) is None


def test_encode_refuses_an_oversize_payload() -> None:
    with pytest.raises(ValueError):
        encode_substream(SUBSTREAM_DATA, 1, b"x" * (SUBSTREAM_MAX_PAYLOAD + 1))


@pytest.mark.parametrize(("kind", "stream_id"), [(256, 0), (-1, 0), (SUBSTREAM_DATA, 2**32)])
def test_encode_refuses_fields_outside_the_header(kind: int, stream_id: int) -> None:
    with pytest.raises(ValueError):
        encode_substream(kind, stream_id)
