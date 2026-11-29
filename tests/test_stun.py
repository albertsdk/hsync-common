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

import pytest

from hsync_common.stun import (
    BINDING_REQUEST,
    BINDING_SUCCESS,
    MAGIC_COOKIE,
    STUN_HEADER_BYTES,
    TRANSACTION_ID_BYTES,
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
