# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the mirrored ``rdv/1`` rendezvous protocol.

The canonical specification and fixtures live in the sibling ``hsync-rendezvous``
repository (the rendezvous never imports hsync-common). This module guards the
mirror under ``hsync_common/protocol``: every mirrored fixture must validate
against the mirrored validators and must stay byte-identical to the canonical
``hsync-rendezvous/fixtures/`` bytes, so the two copies cannot drift silently.
"""

import json
import typing

import pytest

from hsync_common.protocol import FIXTURES_DIR, RENDEZVOUS_FIXTURES_DIR
from hsync_common.protocol import rendezvous as rdv
from hsync_common.protocol.pairing import fingerprint_matches, parse_fingerprint
from hsync_common.protocol.rdv_tokens import (
    BUCKET_TOKEN_LEN,
    MIN_GROUP_KEY_CHARS,
    MIN_GROUP_PASSPHRASE_CHARS,
    WeakGroupPassphrase,
    derive_group_key,
    passphrase_warning,
    validate_group_key,
    validate_group_passphrase,
)
from hsync_common.protocol.rendezvous import (
    CAPACITY_MAX,
    CONNECTED_MAX,
    PROTOCOL_VERSION_RDV,
    derive_bucket_token,
    validate_rdv_ack,
    validate_rdv_frame,
    validate_rdv_relay_error,
    validate_rdv_relay_incoming,
    validate_rdv_relay_listening,
    validate_rdv_relay_ok,
    validate_rdv_response,
    verify_bucket_token,
)

_MIRRORED = {
    "rendezvous-register": validate_rdv_frame,
    "rendezvous-query": validate_rdv_frame,
    "rendezvous-ack": validate_rdv_ack,
    "rendezvous-response": validate_rdv_response,
    "rendezvous-relay-listen": validate_rdv_frame,
    "rendezvous-relay-ping": validate_rdv_frame,
    "rendezvous-relay-connect": validate_rdv_frame,
    "rendezvous-relay-attach": validate_rdv_frame,
    "rendezvous-relay-listening": validate_rdv_relay_listening,
    "rendezvous-relay-incoming": validate_rdv_relay_incoming,
    "rendezvous-relay-ok": validate_rdv_relay_ok,
    "rendezvous-relay-error": validate_rdv_relay_error,
}

# A canonical SHA-256 certificate fingerprint (the pin format of ADR-0037).
_FP_HEX = "aabbccddeeff00112233445566778899aabbccddeeff00112233445566778899"


def _load(name: str) -> dict:
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(_MIRRORED))
def test_mirrored_fixture_validates(name):
    """Each mirrored fixture validates against its mirrored rdv/1 validator."""
    validated = _MIRRORED[name](_load(name))
    assert validated is not None
    assert validated["protocol_version"] == PROTOCOL_VERSION_RDV


@pytest.mark.parametrize("name", sorted(_MIRRORED))
def test_mirror_matches_canonical_rendezvous_fixture(name):
    """The mirrored fixture is byte-identical to the canonical rendezvous one."""
    canonical = RENDEZVOUS_FIXTURES_DIR / f"{name}.json"
    if not canonical.is_file():
        pytest.skip(f"hsync-rendezvous fixtures not present at {RENDEZVOUS_FIXTURES_DIR}")
    mirrored = (FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")
    assert mirrored == canonical.read_text(encoding="utf-8"), (
        "Mirrored rdv/1 fixture drift: copy the canonical file from "
        "hsync-rendezvous/fixtures/ into hsync_common/protocol/fixtures/"
    )


def test_capacity_hint_domain_bounds():
    """The advisory capacity hint is 0..32 (0 = not a seeder); 33 is rejected."""
    register = {
        "protocol_version": "rdv/1",
        "type": "register",
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "bucket": "shared",
        "cert_fp": _FP_HEX,
        "version": "1.0.0",
        "capacity": 0,
        "endpoints": [],
    }
    assert validate_rdv_frame(register) is not None
    assert validate_rdv_frame({**register, "capacity": CAPACITY_MAX}) is not None
    assert validate_rdv_frame({**register, "capacity": CAPACITY_MAX + 1}) is None


def test_connected_count_domain_bounds():
    """``connected`` is ``0..2^53`` on register, refresh and every relayed peer."""
    refresh = {
        "protocol_version": "rdv/1",
        "type": "refresh",
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "bucket": "shared",
    }
    peer = {
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "endpoints": [{"proto": "tcp", "host": "198.51.100.7", "port": 443}],
        "cert_fp": _FP_HEX,
        "bucket": "shared",
        "version": "1.0.0",
        "capacity": 0,
        "reachable": True,
        "server_ready": False,
        "prefer_master": False,
        "never_master": False,
        "inbound": True,
        "epoch": 0,
        "sync_direction": "bidirectional",
    }
    for frame, validate in (
        (_minimal_register(), validate_rdv_frame),
        (refresh, validate_rdv_frame),
        (peer, lambda p: validate_rdv_response(_response_with_peer(p))),
    ):
        assert validate({**frame, "connected": CONNECTED_MAX}) is not None
        assert validate({**frame, "connected": CONNECTED_MAX + 1}) is None
        assert validate({**frame, "connected": -1}) is None


def test_register_without_capacity_or_endpoints_defaults():
    """A register may omit capacity/endpoints (first STUN register); null is invalid.

    Mirrors the rendezvous pydantic models (``capacity=0``, ``endpoints=[]``) and
    the spec rule that a register with no known public endpoint is valid.
    """
    minimal = {
        "protocol_version": "rdv/1",
        "type": "register",
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "bucket": "shared",
        "cert_fp": _FP_HEX,
        "version": "1.0.0",
    }
    validated = validate_rdv_frame(minimal)
    assert validated is not None
    assert validated["capacity"] == 0
    assert validated["endpoints"] == []
    assert validate_rdv_frame({**minimal, "capacity": None}) is None
    assert validate_rdv_frame({**minimal, "endpoints": None}) is None


def test_unknown_field_is_rejected():
    """The mirror is strict: an unknown frame field is rejected (extra=forbid)."""
    query = {
        "protocol_version": "rdv/1",
        "type": "query",
        "bucket": "shared",
        "target_file": "secret.txt",
    }
    assert validate_rdv_frame(query) is None


def _minimal_register() -> dict:
    return {
        "protocol_version": "rdv/1",
        "type": "register",
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "bucket": "shared",
        "cert_fp": _FP_HEX,
        "version": "1.0.0",
    }


def test_register_election_advert_defaults_and_bounds():
    """The election advertisement is optional (documented defaults) and strict.

    Mirrors the rendezvous models: booleans default to false, ``epoch`` to ``0``
    and ``sync_direction`` to ``bidirectional``. A malformed value (wrong type,
    null, out-of-range term, unknown direction)
    makes the whole frame invalid instead of being silently coerced, and the
    canonical vocabulary is the pairing/p2p SSOT pair. The advertisement
    carries no timestamp: the election never reads a clock (ADR-0054).
    """
    validated = validate_rdv_frame(_minimal_register())
    assert validated is not None
    assert validated["server_ready"] is False
    assert validated["prefer_master"] is False
    assert validated["never_master"] is False
    assert validated["epoch"] == 0
    assert validated["sync_direction"] == "bidirectional"

    advertised = validate_rdv_frame(
        {
            **_minimal_register(),
            "server_ready": True,
            "prefer_master": True,
            "epoch": 3,
            "sync_direction": "download-only",
        }
    )
    assert advertised is not None
    assert advertised["server_ready"] is True
    assert advertised["prefer_master"] is True
    assert advertised["never_master"] is False
    assert advertised["epoch"] == 3
    assert advertised["sync_direction"] == "download-only"

    for field, bad in (
        ("server_ready", 1),
        ("server_ready", None),
        ("prefer_master", "true"),
        ("never_master", None),
        ("epoch", -1),
        ("epoch", "5"),
        ("epoch", None),
        ("sync_direction", "sideways"),
        ("sync_direction", 3),
    ):
        assert validate_rdv_frame({**_minimal_register(), field: bad}) is None, field


def _response_with_peer(peer: dict) -> dict:
    return {
        "protocol_version": "rdv/1",
        "type": "response",
        "peers": [peer],
        "count": 1,
        "ttl": 60,
    }


def test_response_peer_requires_the_election_advert():
    """A relayed peer always carries the advertisement; a missing key is invalid.

    The rendezvous echoes every advertisement key on every peer, so the mirror
    rejects a peer that omits one instead of defaulting it client-side: a
    silently-defaulted ``server_ready``/``never_master`` is exactly what made a
    seeder look like an electable serving master.
    """
    peer = {
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "endpoints": [{"proto": "tcp", "host": "198.51.100.7", "port": 443}],
        "cert_fp": _FP_HEX,
        "bucket": "shared",
        "version": "1.0.0",
        "capacity": 0,
        "reachable": True,
        "server_ready": False,
        "prefer_master": False,
        "never_master": True,
        "inbound": True,
        "epoch": 5,
        "sync_direction": "bidirectional",
    }
    validated = validate_rdv_response(_response_with_peer(peer))
    assert validated is not None
    relayed = validated["peers"][0]
    assert relayed["never_master"] is True
    assert relayed["server_ready"] is False
    assert relayed["inbound"] is True

    for key in (
        "server_ready",
        "prefer_master",
        "never_master",
        "inbound",
        "sync_direction",
    ):
        partial = {name: value for name, value in peer.items() if name != key}
        assert validate_rdv_response(_response_with_peer(partial)) is None, key

    assert (
        validate_rdv_response(_response_with_peer({**peer, "sync_direction": "sideways"})) is None
    )


def test_response_peer_endpoints_list_is_bounded_and_optional():
    """A relayed peer carries 0..16 candidates; a missing/non-list field is malformed.

    An endpoint-less peer (a register that advertised nothing) is relayed with an
    empty list and ``reachable=false``: the node knows only that peer's source
    port, which is not a listen port a third party could dial.
    """
    peer = {
        "cid": "A1b2C3d4E5f6G7h8I9j0K",
        "endpoints": [{"proto": "tcp", "host": "198.51.100.7", "port": 443}],
        "cert_fp": _FP_HEX,
        "bucket": "shared",
        "version": "1.0.0",
        "capacity": 0,
        "reachable": True,
        "server_ready": False,
        "prefer_master": False,
        "never_master": True,
        "inbound": True,
        "epoch": 5,
        "sync_direction": "bidirectional",
    }
    assert validate_rdv_response(_response_with_peer(peer)) is not None
    unreachable = validate_rdv_response(
        _response_with_peer({**peer, "endpoints": [], "reachable": False})
    )
    assert unreachable is not None
    assert unreachable["peers"][0]["endpoints"] == []
    assert validate_rdv_response(_response_with_peer({**peer, "endpoints": None})) is None
    too_many = [{"proto": "tcp", "host": "198.51.100.7", "port": 443}] * 17
    assert validate_rdv_response(_response_with_peer({**peer, "endpoints": too_many})) is None
    bad_port = [{"proto": "tcp", "host": "198.51.100.7", "port": 0}]
    assert validate_rdv_response(_response_with_peer({**peer, "endpoints": bad_port})) is None
    loopback = [{"proto": "tcp", "host": "127.0.0.1", "port": 443}]
    assert validate_rdv_response(_response_with_peer({**peer, "endpoints": loopback})) is None


def test_response_refusal_error_domain():
    """Every refusal code in the spec is accepted; an unknown one is rejected.

    ``overloaded`` (node capacity) must validate like ``rate_limited`` and
    ``token_required`` so a capacity answer is not mistaken for a malformed frame.
    """
    for code in ("token_required", "rate_limited", "overloaded"):
        frame = {
            "protocol_version": "rdv/1",
            "type": "response",
            "peers": [],
            "count": 0,
            "ttl": 60,
            "error": code,
            "retry_after": 5,
        }
        validated = validate_rdv_response(frame)
        assert validated is not None, code
        assert validated["error"] == code
        assert validated["retry_after"] == 5

    unknown = {
        "protocol_version": "rdv/1",
        "type": "response",
        "peers": [],
        "count": 0,
        "ttl": 60,
        "error": "throttled",
    }
    assert validate_rdv_response(unknown) is None


NODE_FP = "sha256:" + "ab" * 32
OTHER_NODE_FP = "sha256:" + "cd" * 32


def test_bucket_token_derivation_and_verify():
    """The bucket token is a 64-char hex HMAC; verification is uniform."""
    token = derive_bucket_token(b"secret", "shared", NODE_FP)
    assert len(token) == 64
    assert verify_bucket_token(token, token) is True
    assert verify_bucket_token(token, None) is False
    assert verify_bucket_token(token, "not-a-token") is False
    assert derive_bucket_token(b"secret", "other", NODE_FP) != token


def test_a_bucket_token_is_bound_to_one_node():
    """A token a node collected authorizes nothing on another node."""
    token = derive_bucket_token(b"secret", "shared", NODE_FP)
    assert derive_bucket_token(b"secret", "shared", OTHER_NODE_FP) != token


def test_a_bucket_token_ignores_the_fingerprint_spelling():
    colon = ":".join(["AB"] * 32)
    assert derive_bucket_token(b"secret", "shared", colon) == derive_bucket_token(
        b"secret", "shared", NODE_FP
    )


def test_a_bucket_token_needs_a_node_fingerprint():
    with pytest.raises(ValueError):
        derive_bucket_token(b"secret", "shared", "not-a-fingerprint")


def test_rendezvous_fingerprint_fixture_vectors():
    """The golden rendezvous-fingerprint scenarios pin the shared trust contract.

    The fixture lives in the canonical ``hsync-rendezvous/fixtures/`` (SSOT); the
    shared ``parse_fingerprint``/``fingerprint_matches`` in
    ``hsync_common.protocol.pairing`` must normalize and match every vector
    identically, so the future C/Android ports replay the same inputs.
    """
    canonical = RENDEZVOUS_FIXTURES_DIR / "rendezvous-fingerprint.json"
    if not canonical.is_file():
        pytest.skip(f"hsync-rendezvous fixtures not present at {RENDEZVOUS_FIXTURES_DIR}")
    doc = json.loads(canonical.read_text(encoding="utf-8"))

    for scenario in doc["parse_scenarios"]:
        assert parse_fingerprint(scenario["input"]) == scenario["normalized"], scenario

    for scenario in doc["match_scenarios"]:
        assert fingerprint_matches(scenario["observed"], scenario["pins"]) is scenario["matches"], (
            scenario
        )

    # The canonical form round-trips to the bare hex digest and back.
    assert parse_fingerprint(doc["canonical"]) == doc["hex"]
    assert parse_fingerprint(doc["hex"]) == doc["hex"]


@pytest.mark.parametrize("host", ["198.51.100.7", "peer.example", "2001:db8::1", "[2001:db8::1]"])
def test_register_accepts_a_dialable_endpoint_host(host: str):
    frame = _load("rendezvous-register")
    frame["endpoints"] = [{"proto": "tcp", "host": host, "port": 443}]
    assert validate_rdv_frame(frame) is not None


@pytest.mark.parametrize(
    "host", ["", "..\\..", "../elsewhere", "a b", "a\x00b", "999.1.1.1", "a..b", "x" * 64]
)
def test_register_rejects_a_non_dialable_endpoint_host(host: str):
    frame = _load("rendezvous-register")
    frame["endpoints"] = [{"proto": "tcp", "host": host, "port": 443}]
    assert validate_rdv_frame(frame) is None


def test_response_peer_rejects_a_non_dialable_endpoint_host():
    doc = _load("rendezvous-response")
    doc["peers"][0]["endpoints"][0]["host"] = "../elsewhere"
    assert validate_rdv_response(doc) is None


@pytest.mark.parametrize(
    "cert_fp",
    [
        "",
        "f",
        "not-a-fingerprint",
        "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99",
        "sha256:zz",
    ],
)
def test_register_rejects_a_malformed_certificate_fingerprint(cert_fp: str):
    frame = _load("rendezvous-register")
    frame["cert_fp"] = cert_fp
    assert validate_rdv_frame(frame) is None


@pytest.mark.parametrize(
    "cert_fp",
    [
        _FP_HEX,
        "sha256:" + _FP_HEX,
        _FP_HEX.upper(),
        ":".join(_FP_HEX[index : index + 2] for index in range(0, 64, 2)),
    ],
)
def test_register_accepts_a_sha256_certificate_fingerprint(cert_fp: str):
    frame = _load("rendezvous-register")
    frame["cert_fp"] = cert_fp
    assert validate_rdv_frame(frame) is not None


def test_group_key_strength_floor():
    """The token's only entropy is the group key, so a short key is refused."""
    validate_group_key("k" * MIN_GROUP_KEY_CHARS)
    with pytest.raises(ValueError):
        validate_group_key("k" * (MIN_GROUP_KEY_CHARS - 1))
    assert MIN_GROUP_KEY_CHARS == 32


def test_group_key_derivation_is_pinned():
    """Python and Kotlin must derive this exact key (cross-language vector)."""
    assert (
        derive_group_key("correct horse battery")
        == "02d6cc2221b988cd84b9ccc08d8c894a36e51f31917b0cffcd238a7ba67c3a92"
    )
    token = derive_bucket_token(
        derive_group_key("correct horse battery").encode("utf-8"), "shared", NODE_FP
    )
    assert len(token) == BUCKET_TOKEN_LEN


def test_passphrase_normalization_is_nfkc_and_trimmed():
    """Composed/decomposed accents and padding must derive the same key."""
    composed = "caf\u00e9-abcdwxyz1234"
    decomposed = "cafe\u0301-abcdwxyz1234"
    assert derive_group_key(composed) == derive_group_key(decomposed)
    assert derive_group_key("  correct horse battery  ") == derive_group_key(
        "correct horse battery"
    )


@pytest.mark.parametrize(
    ("passphrase", "code"),
    [
        ("short", "too_short"),
        ("abcdefghijk", "too_short"),  # 11 chars
        ("aaaaaaaaaaaaaaaa", "too_weak"),
        ("abcdefghijklmnop", "too_weak"),  # consecutive run
        ("password1234", "too_weak"),
    ],
)
def test_validate_group_passphrase_rejects_weak_input(passphrase, code):
    with pytest.raises(WeakGroupPassphrase) as exc:
        validate_group_passphrase(passphrase)
    assert exc.value.code == code


def test_validate_group_passphrase_accepts_the_floor():
    validate_group_passphrase("abcdwxyz1234")
    assert MIN_GROUP_PASSPHRASE_CHARS == 12
    assert passphrase_warning("abcdwxyz1234") == "short"
    validate_group_passphrase("abcdwxyz12345678")
    assert passphrase_warning("abcdwxyz12345678") is None


def _typed_dict_keys(typed_dict: type) -> tuple[frozenset[str], frozenset[str]]:
    """(required, optional) keys from the resolved annotations.

    ``__optional_keys__`` is empty here: the module uses postponed annotations,
    so ``NotRequired`` is only visible once the hints are resolved.
    """
    hints = typing.get_type_hints(typed_dict, include_extras=True)
    optional = frozenset(k for k, v in hints.items() if typing.get_origin(v) is typing.NotRequired)
    return frozenset(hints) - optional, optional


# The validators' key windows, paired with the TypedDict each one returns.
_KEY_WINDOWS = {
    "REFRESH": "RdvRefresh",
    "LEAVE": "RdvLeave",
    "QUERY": "RdvQuery",
    "RELAY_LISTEN": "RdvRelayListen",
    "RELAY_PING": "RdvRelayPing",
    "RELAY_CONNECT": "RdvRelayConnect",
    "RELAY_ATTACH": "RdvRelayAttach",
    "RELAY_LISTENING": "RdvRelayListening",
    "RELAY_INCOMING": "RdvRelayIncoming",
    "RELAY_OK": "RdvRelayOk",
    "RELAY_ERROR": "RdvRelayError",
    "ACK": "RdvAck",
    "RESPONSE": "RdvResponse",
    "PEER": "RdvPeer",
}


@pytest.mark.parametrize(("window", "typed_dict"), sorted(_KEY_WINDOWS.items()))
def test_validator_key_windows_match_their_typed_dict(window: str, typed_dict: str) -> None:
    required, optional = _typed_dict_keys(getattr(rdv, typed_dict))
    assert getattr(rdv, f"_{window}_REQUIRED") == required
    assert getattr(rdv, f"_{window}_OPTIONAL", frozenset()) == optional


def test_register_defaults_capacity_and_endpoints_on_the_wire() -> None:
    """The one deliberate gap: optional on the wire, always set in the validated frame."""
    required, optional = _typed_dict_keys(rdv.RdvRegister)
    defaulted = frozenset({"capacity", "endpoints"})
    assert required - defaulted == rdv._REGISTER_REQUIRED
    assert optional | defaulted == rdv._REGISTER_OPTIONAL


@pytest.mark.parametrize(
    ("keys", "typed_dict"), [("_ENDPOINT_KEYS", "Endpoint"), ("_OBSERVED_KEYS", "ObservedEndpoint")]
)
def test_endpoint_key_sets_match_their_typed_dict(keys: str, typed_dict: str) -> None:
    assert getattr(rdv, keys) == _typed_dict_keys(getattr(rdv, typed_dict))[0]
