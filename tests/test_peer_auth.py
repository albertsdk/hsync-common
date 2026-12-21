# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the p2p peer token (``hsync_common.protocol.peer_auth``)."""

import hashlib
import hmac

import pytest

from hsync_common.protocol.peer_auth import (
    PEER_TOKEN_LEN,
    derive_peer_token,
    is_valid_peer_token,
    peer_bearer,
    verify_peer_token,
)

KEY = "0123456789abcdef" * 4
FP_A = "sha256:" + "ab" * 32
FP_B = "cd" * 32


class TestDerivePeerToken:
    def test_is_hmac_sha256_over_domain_and_fingerprint(self):
        expected = hmac.new(
            KEY.encode(), b"p2p/2-peer-token" + bytes.fromhex("ab" * 32), hashlib.sha256
        ).hexdigest()
        assert derive_peer_token(KEY, FP_A) == expected
        assert len(expected) == PEER_TOKEN_LEN

    def test_fingerprint_spelling_does_not_change_the_token(self):
        colon = ":".join(["AB"] * 32)
        assert derive_peer_token(KEY, colon) == derive_peer_token(KEY, FP_A)

    def test_token_is_bound_to_the_receiving_certificate(self):
        assert derive_peer_token(KEY, FP_A) != derive_peer_token(KEY, FP_B)

    def test_token_never_equals_or_contains_the_group_key(self):
        token = derive_peer_token(KEY, FP_A)
        assert KEY not in token

    def test_invalid_fingerprint_raises(self):
        with pytest.raises(ValueError):
            derive_peer_token(KEY, "not-a-fingerprint")


class TestVerifyPeerToken:
    def test_accepts_the_token_for_its_own_certificate(self):
        assert verify_peer_token(KEY, FP_A, derive_peer_token(KEY, FP_A))

    def test_refuses_a_token_minted_for_another_certificate(self):
        """An impostor's token (its own fingerprint) is useless on the real peer."""
        assert not verify_peer_token(KEY, FP_A, derive_peer_token(KEY, FP_B))

    def test_refuses_another_group_key(self):
        assert not verify_peer_token(KEY, FP_A, derive_peer_token("f" * 64, FP_A))

    @pytest.mark.parametrize("value", [None, "", KEY, "A" * 64, "a" * 63, 42])
    def test_refuses_raw_key_and_malformed_values(self, value):
        assert not verify_peer_token(KEY, FP_A, value)


def test_is_valid_peer_token_grammar():
    assert is_valid_peer_token("0" * 64)
    assert not is_valid_peer_token("0" * 65)
    assert not is_valid_peer_token(b"0" * 64)


def test_peer_bearer_header():
    assert peer_bearer(KEY, FP_A) == f"Bearer {derive_peer_token(KEY, FP_A)}"
