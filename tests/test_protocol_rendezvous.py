# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the ``rdv/1`` rendezvous wire contract (``protocol.rendezvous``).

The models are the source of truth for both the client and the node. These
tests pin their strict-typing rules, the generated conformance vectors and the
mirrors copied into the sibling ``hsync-rendezvous`` repository.
"""

import json
from typing import Any, get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from hsync_common.protocol import (
    FIXTURES_DIR,
    RDV_SCHEMA_PATH,
    RENDEZVOUS_FIXTURES_DIR,
    RENDEZVOUS_SCHEMA_MIRROR_PATH,
    dump_contract,
    rdv_fixtures,
)
from hsync_common.protocol.pairing import SYNC_DIRECTIONS, fingerprint_matches, parse_fingerprint
from hsync_common.protocol.rdv_fixtures import build_rdv_fixtures
from hsync_common.protocol.rdv_tokens import (
    BUCKET_TOKEN_LEN,
    MIN_GROUP_KEY_CHARS,
    MIN_GROUP_PASSPHRASE_CHARS,
    WeakGroupPassphrase,
    derive_bucket_token,
    derive_group_key,
    passphrase_warning,
    validate_group_key,
    validate_group_passphrase,
    verify_bucket_token,
)
from hsync_common.protocol.rendezvous import (
    CAPACITY_MAX,
    CONNECTED_MAX,
    PROTOCOL_VERSION_RDV,
    RDV_FRAME_ADAPTER,
    RDV_REPLY_ADAPTER,
    RdvError,
    RdvQuery,
    RdvQueryError,
    RdvRegister,
    RdvResponse,
    SyncDirection,
    build_rdv_schema,
)

_REGEN_HINT = "Regenerate with: poetry run python scripts/sync_protocol_mirrors.py"

# A canonical SHA-256 certificate fingerprint (the pin format of ADR-0037).
_FP_HEX = "aabbccddeeff00112233445566778899aabbccddeeff00112233445566778899"
_CID = "A1b2C3d4E5f6G7h8I9j0K"

_ADAPTERS: dict[str, TypeAdapter[Any]] = {
    "request": RDV_FRAME_ADAPTER,
    "reply": RDV_REPLY_ADAPTER,
}
_VALID = {
    name: doc
    for name, doc in build_rdv_fixtures().items()
    if name not in {"rendezvous-invalid-frames", "rendezvous-fingerprint"}
}


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _accepts(adapter: TypeAdapter[Any], frame: dict[str, Any]) -> bool:
    """Whether ``frame`` parses as production does: from JSON bytes."""
    try:
        adapter.validate_json(json.dumps(frame))
    except ValidationError:
        return False
    return True


def _register(**fields: Any) -> dict[str, Any]:
    return {
        "protocol_version": "rdv/1",
        "type": "register",
        "cid": _CID,
        "bucket": "shared",
        "cert_fp": _FP_HEX,
        "version": "1.0.0",
        **fields,
    }


def _peer(**fields: Any) -> dict[str, Any]:
    return {
        "cid": _CID,
        "endpoints": [{"proto": "tcp", "host": "198.51.100.7", "port": 443}],
        "cert_fp": _FP_HEX,
        "bucket": "shared",
        "group": None,
        "version": "1.0.0",
        "capacity": 0,
        "connected": 0,
        "reachable": True,
        "server_ready": False,
        "prefer_master": False,
        "never_master": True,
        "inbound": True,
        "epoch": 5,
        "sync_direction": "bidirectional",
        "adv_mac": None,
        **fields,
    }


def _response(*peers: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "protocol_version": "rdv/1",
        "type": "response",
        "peers": list(peers),
        "count": len(peers),
        "ttl": 60,
        "error": None,
        "retry_after": None,
        **fields,
    }


class TestConformanceVectors:
    """The generated valid/invalid frames are what every implementation replays."""

    @pytest.mark.parametrize("name", sorted(_VALID))
    def test_valid_frame_parses_and_round_trips(self, name: str) -> None:
        doc = _load(name)
        adapter = RDV_FRAME_ADAPTER if _accepts(RDV_FRAME_ADAPTER, doc) else RDV_REPLY_ADAPTER
        model = adapter.validate_json(json.dumps(doc))
        assert model.protocol_version == PROTOCOL_VERSION_RDV
        assert json.loads(model.model_dump_json(exclude_none=True)) == {
            key: value for key, value in doc.items() if value is not None
        }

    def test_every_valid_frame_belongs_to_exactly_one_direction(self) -> None:
        for name in _VALID:
            doc = _load(name)
            assert _accepts(RDV_FRAME_ADAPTER, doc) != _accepts(RDV_REPLY_ADAPTER, doc), name

    @pytest.mark.parametrize(
        "vector", _load("rendezvous-invalid-frames")["frames"], ids=lambda vector: vector["name"]
    )
    def test_invalid_frame_is_rejected(self, vector: dict[str, Any]) -> None:
        assert not _accepts(_ADAPTERS[vector["direction"]], vector["frame"])

    def test_every_frame_type_has_a_valid_vector(self) -> None:
        types = {_load(name)["type"] for name in _VALID}
        assert types == {
            "register",
            "query",
            "relay_listen",
            "relay_ping",
            "relay_connect",
            "relay_attach",
            "ack",
            "response",
            "relay_listening",
            "relay_incoming",
            "relay_ok",
            "relay_error",
        }

    def test_generation_refuses_a_vector_the_models_accept(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vector = ("capacity-at-max", "register", "capacity", CAPACITY_MAX)
        monkeypatch.setattr(rdv_fixtures, "_INVALID", (vector,))
        with pytest.raises(AssertionError, match="'capacity-at-max' is accepted"):
            build_rdv_fixtures()


class TestStrictTyping:
    """No coercion, no undeclared field, ``null`` only where declared nullable."""

    @pytest.mark.parametrize(
        ("field", "bad"),
        [
            ("server_ready", 1),
            ("server_ready", "true"),
            ("server_ready", None),
            ("prefer_master", "true"),
            ("never_master", None),
            ("epoch", -1),
            ("epoch", "5"),
            ("epoch", True),
            ("epoch", None),
            ("capacity", None),
            ("capacity", CAPACITY_MAX + 1),
            ("endpoints", None),
            ("sync_direction", "sideways"),
            ("sync_direction", 3),
            ("target_file", "secret.txt"),
        ],
    )
    def test_register_rejects_a_malformed_value(self, field: str, bad: object) -> None:
        assert not _accepts(RDV_FRAME_ADAPTER, _register(**{field: bad}))

    def test_register_applies_the_documented_defaults(self) -> None:
        model = RDV_FRAME_ADAPTER.validate_json(json.dumps(_register()))
        assert isinstance(model, RdvRegister)
        assert (model.capacity, model.endpoints, model.connected) == (0, [], None)
        assert (model.server_ready, model.prefer_master, model.never_master) == (
            False,
            False,
            False,
        )
        assert (model.inbound, model.epoch, model.sync_direction) == (False, 0, "bidirectional")

    def test_absent_optional_values_may_be_null(self) -> None:
        frame = _register(group=None, bucket_token=None, connected=None, adv_mac=None)
        assert _accepts(RDV_FRAME_ADAPTER, frame)

    def test_query_limit_is_bounded_and_never_null(self) -> None:
        query = {"protocol_version": "rdv/1", "type": "query", "bucket": "shared"}
        model = RDV_FRAME_ADAPTER.validate_json(json.dumps(query))
        assert isinstance(model, RdvQuery)
        assert model.limit == 20
        for limit in (None, 0, 51, "5"):
            assert not _accepts(RDV_FRAME_ADAPTER, {**query, "limit": limit}), limit

    def test_group_is_bounded(self) -> None:
        assert _accepts(RDV_FRAME_ADAPTER, _register(group="g" * 128))
        assert not _accepts(RDV_FRAME_ADAPTER, _register(group="g" * 129))
        assert not _accepts(RDV_FRAME_ADAPTER, _register(group=""))

    def test_connected_count_domain_bounds(self) -> None:
        refresh = {"protocol_version": "rdv/1", "type": "refresh", "cid": _CID, "bucket": "shared"}
        for frame, adapter, wrap in (
            (_register(), RDV_FRAME_ADAPTER, lambda f: f),
            (refresh, RDV_FRAME_ADAPTER, lambda f: f),
            (_peer(), RDV_REPLY_ADAPTER, _response),
        ):
            assert _accepts(adapter, wrap({**frame, "connected": CONNECTED_MAX}))
            assert not _accepts(adapter, wrap({**frame, "connected": CONNECTED_MAX + 1}))
            assert not _accepts(adapter, wrap({**frame, "connected": -1}))

    def test_missing_protocol_version_or_type_is_rejected(self) -> None:
        for key in ("protocol_version", "type"):
            frame = {k: v for k, v in _register().items() if k != key}
            assert not _accepts(RDV_FRAME_ADAPTER, frame), key

    def test_sync_direction_vocabulary_is_the_pairing_one(self) -> None:
        assert get_args(SyncDirection) == SYNC_DIRECTIONS

    def test_response_refusals_are_the_relay_ones_without_relay_unavailable(self) -> None:
        assert get_args(RdvError) == (*get_args(RdvQueryError), "relay_unavailable")


class TestResponse:
    """A relayed peer always carries the full advertisement."""

    @pytest.mark.parametrize(
        "key",
        [
            "server_ready",
            "prefer_master",
            "never_master",
            "inbound",
            "epoch",
            "sync_direction",
            "connected",
            "capacity",
            "reachable",
        ],
    )
    def test_peer_requires_every_advertised_key(self, key: str) -> None:
        partial = {name: value for name, value in _peer().items() if name != key}
        assert not _accepts(RDV_REPLY_ADAPTER, _response(partial))

    def test_unreachable_peer_has_no_endpoints(self) -> None:
        assert _accepts(RDV_REPLY_ADAPTER, _response(_peer(endpoints=[], reachable=False)))

    @pytest.mark.parametrize(
        "endpoints",
        [
            None,
            [{"proto": "tcp", "host": "198.51.100.7", "port": 443}] * 17,
            [{"proto": "tcp", "host": "198.51.100.7", "port": 0}],
            [{"proto": "tcp", "host": "127.0.0.1", "port": 443}],
            [{"proto": "tcp", "host": "../elsewhere", "port": 443}],
        ],
    )
    def test_peer_rejects_malformed_endpoints(self, endpoints: object) -> None:
        assert not _accepts(RDV_REPLY_ADAPTER, _response(_peer(endpoints=endpoints)))

    def test_count_must_match_the_sample(self) -> None:
        assert not _accepts(RDV_REPLY_ADAPTER, _response(_peer(), count=2))
        assert not _accepts(RDV_REPLY_ADAPTER, _response(count=1))

    @pytest.mark.parametrize("code", ["token_required", "rate_limited", "overloaded"])
    def test_refusal_codes(self, code: str) -> None:
        model = RDV_REPLY_ADAPTER.validate_json(json.dumps(_response(error=code, retry_after=5)))
        assert isinstance(model, RdvResponse)
        assert (model.error, model.retry_after) == (code, 5)

    def test_unknown_refusal_code_is_rejected(self) -> None:
        assert not _accepts(RDV_REPLY_ADAPTER, _response(error="throttled"))


class TestEndpointsAndFingerprints:
    @pytest.mark.parametrize(
        "host", ["198.51.100.7", "peer.example", "2001:db8::1", "[2001:db8::1]"]
    )
    def test_register_accepts_a_dialable_host(self, host: str) -> None:
        endpoints = [{"proto": "tcp", "host": host, "port": 443}]
        assert _accepts(RDV_FRAME_ADAPTER, _register(endpoints=endpoints))

    @pytest.mark.parametrize(
        "host", ["", "..\\..", "../elsewhere", "a b", "a\x00b", "999.1.1.1", "a..b", "x" * 64]
    )
    def test_register_rejects_a_non_dialable_host(self, host: str) -> None:
        endpoints = [{"proto": "tcp", "host": host, "port": 443}]
        assert not _accepts(RDV_FRAME_ADAPTER, _register(endpoints=endpoints))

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
    def test_register_rejects_a_malformed_fingerprint(self, cert_fp: str) -> None:
        assert not _accepts(RDV_FRAME_ADAPTER, _register(cert_fp=cert_fp))

    @pytest.mark.parametrize(
        "cert_fp",
        [
            _FP_HEX,
            "sha256:" + _FP_HEX,
            _FP_HEX.upper(),
            ":".join(_FP_HEX[index : index + 2] for index in range(0, 64, 2)),
        ],
    )
    def test_register_accepts_a_sha256_fingerprint(self, cert_fp: str) -> None:
        assert _accepts(RDV_FRAME_ADAPTER, _register(cert_fp=cert_fp))

    def test_rendezvous_fingerprint_vectors(self) -> None:
        doc = _load("rendezvous-fingerprint")
        for scenario in doc["parse_scenarios"]:
            assert parse_fingerprint(scenario["input"]) == scenario["normalized"], scenario
        for scenario in doc["match_scenarios"]:
            matches = fingerprint_matches(scenario["observed"], scenario["pins"])
            assert matches is scenario["matches"], scenario
        assert parse_fingerprint(doc["canonical"]) == doc["hex"]
        assert parse_fingerprint(doc["hex"]) == doc["hex"]


class TestSchema:
    def test_snapshot_matches_source(self) -> None:
        committed = RDV_SCHEMA_PATH.read_text(encoding="utf-8")
        assert dump_contract(build_rdv_schema()) == committed, f"rdv schema drift. {_REGEN_HINT}"

    def test_frame_and_reply_unions_are_discriminated_on_type(self) -> None:
        defs = build_rdv_schema()["$defs"]
        for union in ("RdvFrame", "RdvReply"):
            assert defs[union]["discriminator"]["propertyName"] == "type"

    def test_every_model_forbids_undeclared_fields(self) -> None:
        defs = build_rdv_schema()["$defs"]
        for name, definition in defs.items():
            if definition.get("type") == "object":
                assert definition["additionalProperties"] is False, name


_SIBLING = pytest.mark.skipif(
    not RENDEZVOUS_FIXTURES_DIR.parent.is_dir(),
    reason="hsync-rendezvous checkout not present",
)


@_SIBLING
class TestRendezvousMirror:
    """hsync-rendezvous carries verbatim copies for its black-box suite and C node."""

    @pytest.mark.parametrize("name", sorted(build_rdv_fixtures()))
    def test_fixture_copy_matches(self, name: str) -> None:
        mirrored = RENDEZVOUS_FIXTURES_DIR / f"{name}.json"
        assert mirrored.is_file(), f"Missing {mirrored}. {_REGEN_HINT}"
        canonical = (FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")
        assert mirrored.read_text(encoding="utf-8") == canonical, f"{name} drift. {_REGEN_HINT}"

    def test_no_extra_fixture(self) -> None:
        mirrored = {p.stem for p in RENDEZVOUS_FIXTURES_DIR.glob("*.json")}
        assert mirrored == set(build_rdv_fixtures()), _REGEN_HINT

    def test_schema_copy_matches(self) -> None:
        assert RENDEZVOUS_SCHEMA_MIRROR_PATH.read_text(encoding="utf-8") == (
            RDV_SCHEMA_PATH.read_text(encoding="utf-8")
        ), _REGEN_HINT


class TestTokens:
    """Bucket tokens and group keys (``protocol.rdv_tokens``)."""

    NODE_FP = "sha256:" + "ab" * 32
    OTHER_NODE_FP = "sha256:" + "cd" * 32

    def test_bucket_token_derivation_and_verify(self) -> None:
        token = derive_bucket_token(b"secret", "shared", self.NODE_FP)
        assert len(token) == BUCKET_TOKEN_LEN
        assert verify_bucket_token(token, token) is True
        assert verify_bucket_token(token, None) is False
        assert verify_bucket_token(token, "not-a-token") is False
        assert derive_bucket_token(b"secret", "other", self.NODE_FP) != token

    def test_a_bucket_token_is_bound_to_one_node(self) -> None:
        token = derive_bucket_token(b"secret", "shared", self.NODE_FP)
        assert derive_bucket_token(b"secret", "shared", self.OTHER_NODE_FP) != token

    def test_a_bucket_token_ignores_the_fingerprint_spelling(self) -> None:
        colon = ":".join(["AB"] * 32)
        assert derive_bucket_token(b"secret", "shared", colon) == derive_bucket_token(
            b"secret", "shared", self.NODE_FP
        )

    def test_a_bucket_token_needs_a_node_fingerprint(self) -> None:
        with pytest.raises(ValueError):
            derive_bucket_token(b"secret", "shared", "not-a-fingerprint")

    def test_group_key_strength_floor(self) -> None:
        validate_group_key("k" * MIN_GROUP_KEY_CHARS)
        with pytest.raises(ValueError):
            validate_group_key("k" * (MIN_GROUP_KEY_CHARS - 1))
        assert MIN_GROUP_KEY_CHARS == 32

    def test_group_key_derivation_is_pinned(self) -> None:
        """Python and Kotlin must derive this exact key (cross-language vector)."""
        assert (
            derive_group_key("correct horse battery", "demo")
            == "88fe0dbdaf6376bad4ec2f1185b4b58b69586693d63fecbce1d9ad761a32267e"
        )

    def test_group_key_is_specific_to_the_bucket(self) -> None:
        assert derive_group_key("correct horse battery", "demo") != derive_group_key(
            "correct horse battery", "other"
        )

    def test_passphrase_normalization_is_nfkc_and_trimmed(self) -> None:
        assert derive_group_key("caf\u00e9-abcdwxyz1234", "demo") == derive_group_key(
            "cafe\u0301-abcdwxyz1234", "demo"
        )
        assert derive_group_key("  correct horse battery  ", "demo") == derive_group_key(
            "correct horse battery", "demo"
        )

    @pytest.mark.parametrize(
        ("passphrase", "code"),
        [
            ("short", "too_short"),
            ("abcdefghijk", "too_short"),
            ("aaaaaaaaaaaaaaaa", "too_weak"),
            ("abcdefghijklmnop", "too_weak"),
            ("password1234", "too_weak"),
        ],
    )
    def test_weak_passphrase_is_rejected(self, passphrase: str, code: str) -> None:
        with pytest.raises(WeakGroupPassphrase) as exc:
            validate_group_passphrase(passphrase)
        assert exc.value.code == code

    def test_passphrase_floor_is_accepted(self) -> None:
        validate_group_passphrase("abcdwxyz1234")
        assert MIN_GROUP_PASSPHRASE_CHARS == 12
        assert passphrase_warning("abcdwxyz1234") == "short"
        validate_group_passphrase("abcdwxyz12345678")
        assert passphrase_warning("abcdwxyz12345678") is None
