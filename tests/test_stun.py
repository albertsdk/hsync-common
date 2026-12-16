# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""The STUN binding wire codec shared by the node and the client.

Both sides of the direct data plane depend on this encoding, so it is pinned
here on its own: request shape, IPv4/IPv6 answers, the transaction-id correlation
that stops an off-path datagram from naming our request, and every malformed
variant the strict parsers must refuse.
"""

from __future__ import annotations

import struct
from ipaddress import IPv4Address, IPv6Address

import pytest

from hsync_common.stun import (
    BINDING_REQUEST,
    BINDING_SUCCESS,
    MAGIC_COOKIE,
    STUN_HEADER_BYTES,
    TRANSACTION_ID_BYTES,
    MappedAddress,
    binding_response,
    build_binding_request,
    is_binding_request,
    new_transaction_id,
    parse_binding_response,
)

COOKIE = MAGIC_COOKIE.to_bytes(4, "big")
TXID = bytes(range(TRANSACTION_ID_BYTES))
MAX_REQUEST = 64


def test_a_request_is_the_bare_header_carrying_the_transaction_id():
    assert build_binding_request(TXID) == (struct.pack("!HH", BINDING_REQUEST, 0) + COOKIE + TXID)
    assert len(build_binding_request(TXID)) == STUN_HEADER_BYTES


def test_a_transaction_id_must_be_twelve_bytes():
    with pytest.raises(ValueError):
        build_binding_request(b"short")


def test_a_fresh_transaction_id_is_random():
    assert len(new_transaction_id()) == TRANSACTION_ID_BYTES
    assert new_transaction_id() != new_transaction_id()


class TestIsBindingRequest:
    def test_a_minimal_request_is_recognized(self):
        assert is_binding_request(build_binding_request(TXID), max_request_bytes=MAX_REQUEST)

    def test_an_attribute_length_must_be_aligned_and_bounded(self):
        unaligned = struct.pack("!HH", BINDING_REQUEST, 2) + COOKIE + TXID + b"\x00\x00"
        assert not is_binding_request(unaligned, max_request_bytes=MAX_REQUEST)
        oversized = struct.pack("!HH", BINDING_REQUEST, 100) + COOKIE + TXID + b"\x00" * 100
        assert not is_binding_request(oversized, max_request_bytes=MAX_REQUEST)

    @pytest.mark.parametrize(
        "data",
        [
            b"",
            b"\x00\x01" + b"\x00" * 10,
            struct.pack("!HH", 0x0002, 0) + COOKIE + TXID,
            struct.pack("!HH", BINDING_REQUEST, 0) + b"\xde\xad\xbe\xef" + TXID,
            build_binding_request(TXID) + b"\x00",
        ],
    )
    def test_malformed_datagrams_are_refused(self, data):
        assert not is_binding_request(data, max_request_bytes=MAX_REQUEST)


class TestBindingResponse:
    def test_ipv4_answer_reports_the_source_endpoint(self):
        answer = binding_response(
            build_binding_request(TXID), "203.0.113.7", 51820, max_request_bytes=MAX_REQUEST
        )
        assert answer is not None
        assert len(answer) == 32
        assert parse_binding_response(answer, TXID) is not None
        mapped = parse_binding_response(answer, TXID)
        assert (mapped.host, mapped.port) == ("203.0.113.7", 51820)

    def test_ipv6_answer_round_trips(self):
        answer = binding_response(
            build_binding_request(TXID), "2001:db8::7", 51820, max_request_bytes=MAX_REQUEST
        )
        mapped = parse_binding_response(answer, TXID)
        assert mapped is not None
        assert (mapped.host, mapped.port) == ("2001:db8::7", 51820)

    def test_an_ipv4_mapped_source_is_answered_as_ipv4(self):
        answer = binding_response(
            build_binding_request(TXID), "::ffff:198.51.100.9", 4000, max_request_bytes=MAX_REQUEST
        )
        mapped = parse_binding_response(answer, TXID)
        assert mapped is not None
        assert (mapped.host, mapped.port) == ("198.51.100.9", 4000)

    @pytest.mark.parametrize("host", ["", "not-an-ip", "1.2.3.4.5"])
    def test_an_unusable_source_is_not_answered(self, host):
        assert (
            binding_response(build_binding_request(TXID), host, 4000, max_request_bytes=MAX_REQUEST)
            is None
        )

    def test_a_response_for_another_transaction_id_is_refused(self):
        answer = binding_response(
            build_binding_request(TXID), "203.0.113.7", 51820, max_request_bytes=MAX_REQUEST
        )
        assert answer is not None
        assert parse_binding_response(answer, b"\x00" * TRANSACTION_ID_BYTES) is None

    def test_malformed_answers_are_refused(self):
        assert parse_binding_response(b"", TXID) is None
        assert (
            parse_binding_response(struct.pack("!HH", BINDING_SUCCESS, 0) + COOKIE + TXID, TXID)
            is None
        ), "no XOR-MAPPED-ADDRESS attribute"


MAGIC = MAGIC_COOKIE
ATTR_XOR_MAPPED = 0x0020


def _attribute(attr_type: int, value: bytes) -> bytes:
    padded = value + b"\x00" * (-len(value) % 4)
    return struct.pack("!HH", attr_type, len(value)) + padded


def _xor_value(host: str, port: int, txid: bytes = TXID) -> bytes:
    address = IPv4Address(host) if ":" not in host else IPv6Address(host)
    x_port = port ^ (MAGIC >> 16)
    if address.version == 4:
        return struct.pack("!BBH", 0, 0x01, x_port) + (int(address) ^ MAGIC).to_bytes(4, "big")
    key = MAGIC.to_bytes(4, "big") + txid
    return struct.pack("!BBH", 0, 0x02, x_port) + bytes(
        byte ^ mask for byte, mask in zip(address.packed, key, strict=True)
    )


def _response(
    host: str = "198.51.100.7",
    port: int = 54321,
    *,
    txid: bytes = TXID,
    attributes: bytes | None = None,
) -> bytes:
    body = (
        attributes
        if attributes is not None
        else _attribute(ATTR_XOR_MAPPED, _xor_value(host, port, txid))
    )
    return struct.pack("!HH", 0x0101, len(body)) + COOKIE + txid + body


class TestParseBindingResponseWireVariants:
    """Every answer variant the client accepts or refuses on its data-plane socket."""

    def test_ipv4_answer(self):
        assert parse_binding_response(_response(), TXID) == MappedAddress(
            host="198.51.100.7", port=54321
        )

    def test_ipv6_answer(self):
        response = _response("2001:db8::7", 54321)
        assert parse_binding_response(response, TXID) == MappedAddress(
            host="2001:db8::7", port=54321
        )

    def test_an_unknown_attribute_before_the_answer_is_skipped(self):
        body = _attribute(0x8022, b"node") + _attribute(
            ATTR_XOR_MAPPED, _xor_value("198.51.100.7", 54321)
        )
        assert parse_binding_response(_response(attributes=body), TXID) == MappedAddress(
            host="198.51.100.7", port=54321
        )

    def test_an_unpadded_attribute_advances_by_the_padding(self):
        """A 3-byte attribute value is padded to 4 on the wire (RFC 5389 §15)."""
        body = _attribute(0x8022, b"abc") + _attribute(
            ATTR_XOR_MAPPED, _xor_value("198.51.100.7", 54321)
        )
        assert parse_binding_response(_response(attributes=body), TXID) is not None

    def test_a_response_echoing_another_transaction_id_is_ignored(self):
        """Anti-spoofing: an off-path datagram cannot name our request."""
        assert parse_binding_response(_response(), b"\x00" * 12) is None

    @pytest.mark.parametrize(
        "response",
        [
            b"",
            b"\x01\x01" + b"\x00" * 10,  # shorter than the header
            struct.pack("!HH", 0x0102, 0) + COOKIE + TXID,  # not a success
            struct.pack("!HH", 0x0101, 0) + b"\xde\xad\xbe\xef" + TXID,  # bad cookie
            _response(attributes=b""),  # no mapped address at all
            struct.pack("!HH", 0x0101, 8) + COOKIE + TXID + b"\x00\x20\x00\x08\x00\x01\x00\x00",
        ],
    )
    def test_malformed_answers_are_rejected(self, response):
        assert parse_binding_response(response, TXID) is None

    def test_a_truncated_attribute_is_rejected(self):
        body = struct.pack("!HH", ATTR_XOR_MAPPED, 8) + b"\x00\x01\x00\x00"
        response = struct.pack("!HH", 0x0101, len(body)) + COOKIE + TXID + body
        assert parse_binding_response(response, TXID) is None

    def test_a_zero_port_is_rejected(self):
        response = _response(port=0)
        assert parse_binding_response(response, TXID) is None

    def test_an_unknown_address_family_is_rejected(self):
        value = struct.pack("!BBH", 0, 0x05, 54321 ^ (MAGIC >> 16)) + b"\x01\x02\x03\x04"
        assert (
            parse_binding_response(_response(attributes=_attribute(ATTR_XOR_MAPPED, value)), TXID)
            is None
        )
