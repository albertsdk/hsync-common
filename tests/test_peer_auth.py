# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the p2p mutual authentication (``hsync_common.protocol.peer_auth``)."""

import hashlib
import hmac
from dataclasses import replace

import pytest

from hsync_common.protocol.peer_auth import (
    ElectionState,
    PeerAuthTranscript,
    build_challenge_request,
    build_challenge_response,
    build_session_request,
    build_session_response,
    client_proof,
    new_nonce,
    parse_challenge_request,
    parse_challenge_response,
    parse_session_request,
    parse_session_response,
    server_proof,
    verify_client_proof,
    verify_server_proof,
)

KEY = "0123456789abcdef" * 4
STATE = ElectionState(
    server_ready=True,
    epoch=3,
    prefer_master=False,
    never_master=False,
    inbound=True,
    sync_direction="bidirectional",
)
TRANSCRIPT = PeerAuthTranscript(
    client_nonce="11" * 32,
    server_nonce="22" * 32,
    bucket="demo",
    group="home",
    server_cid="TestMasterX1234567890",
    client_cid="TestClientX1234567890",
    server_fp="sha256:" + "ab" * 32,
)


def _field(value: bytes) -> bytes:
    return len(value).to_bytes(4, "big") + value


def test_client_proof_is_hmac_under_the_domain_separated_key():
    auth_key = hmac.new(KEY.encode(), b"p2p/3-peer-auth", hashlib.sha256).digest()
    message = b"".join(
        _field(value)
        for value in (
            b"p2p/3",
            b"client",
            bytes.fromhex("11" * 32),
            bytes.fromhex("22" * 32),
            b"demo",
            b"home",
            b"TestMasterX1234567890",
            b"TestClientX1234567890",
            bytes.fromhex("ab" * 32),
        )
    )
    expected = hmac.new(auth_key, message, hashlib.sha256).hexdigest()
    assert client_proof(KEY, TRANSCRIPT) == expected


def test_each_proof_verifies_only_in_its_own_role():
    from_server = server_proof(KEY, TRANSCRIPT, STATE)
    from_client = client_proof(KEY, TRANSCRIPT)
    assert verify_server_proof(KEY, TRANSCRIPT, STATE, from_server)
    assert verify_client_proof(KEY, TRANSCRIPT, from_client)
    assert not verify_server_proof(KEY, TRANSCRIPT, STATE, from_client)
    assert not verify_client_proof(KEY, TRANSCRIPT, from_server)


@pytest.mark.parametrize(
    "change",
    [
        {"client_nonce": "33" * 32},
        {"server_nonce": "33" * 32},
        {"bucket": "other"},
        {"group": None},
        {"group": ""},
        {"server_cid": "TestMasterY1234567890"},
        {"client_cid": "TestClientY1234567890"},
        {"server_fp": "cd" * 32},
    ],
)
def test_every_transcript_field_is_bound(change):
    other = replace(TRANSCRIPT, **change)
    assert not verify_client_proof(KEY, other, client_proof(KEY, TRANSCRIPT))
    assert not verify_server_proof(KEY, other, STATE, server_proof(KEY, TRANSCRIPT, STATE))


@pytest.mark.parametrize(
    "change",
    [
        {"server_ready": False},
        {"epoch": 4},
        {"prefer_master": True},
        {"never_master": True},
        {"inbound": False},
        {"sync_direction": "upload_only"},
    ],
)
def test_the_server_proof_binds_the_election_state(change):
    proof = server_proof(KEY, TRANSCRIPT, STATE)
    assert not verify_server_proof(KEY, TRANSCRIPT, replace(STATE, **change), proof)


def test_another_group_key_and_malformed_proofs_are_refused():
    assert not verify_client_proof("f" * 64, TRANSCRIPT, client_proof(KEY, TRANSCRIPT))
    for value in (None, "", KEY[:-1], "A" * 64, 42):
        assert not verify_client_proof(KEY, TRANSCRIPT, value)
        assert not verify_server_proof(KEY, TRANSCRIPT, STATE, value)


def test_wire_bodies_round_trip():
    cid, nonce = TRANSCRIPT.client_cid, new_nonce()
    assert parse_challenge_request(build_challenge_request(cid=cid, client_nonce=nonce)) == (
        cid,
        nonce,
    )
    response = build_challenge_response(
        cid=TRANSCRIPT.server_cid, server_nonce=nonce, state=STATE, proof="4" * 64
    )
    assert parse_challenge_response(response) == (
        TRANSCRIPT.server_cid,
        nonce,
        STATE,
        "4" * 64,
    )
    session = build_session_request(cid=cid, client_nonce=nonce, server_nonce=nonce, proof="5" * 64)
    assert parse_session_request(session) == (cid, nonce, nonce, "5" * 64)
    assert parse_session_response(build_session_response(session_token="6" * 64)) == "6" * 64


@pytest.mark.parametrize(
    "parser",
    [
        parse_challenge_request,
        parse_challenge_response,
        parse_session_request,
        parse_session_response,
    ],
)
def test_malformed_and_foreign_version_bodies_are_refused(parser):
    assert parser(None) is None
    assert parser([]) is None
    assert parser({}) is None
    assert parser({"protocol_version": "p2p/999", "session_token": "6" * 64}) is None
