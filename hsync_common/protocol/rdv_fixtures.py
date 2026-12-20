# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Golden fixtures of the ``rdv/1`` rendezvous contract.

Every valid frame is validated by its :mod:`.rendezvous` model before it is
written, so a fixture can never disagree with the contract. The
``rendezvous-invalid-frames`` conformance vectors are mutations of those
frames that every implementation must reject; generation fails if the models
accept one of them. The vectors are shared with the ``hsync-rendezvous``
black-box suite (and through it the C node) and the Android mirror.

Consumers: :func:`hsync_common.protocol.fixtures.build_fixtures`.
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import TypeAdapter, ValidationError

from .pairing import fingerprint_matches, parse_fingerprint
from .rdv_tokens import advertisement_mac
from .rendezvous import PROTOCOL_VERSION_RDV, RDV_FRAME_ADAPTER, RDV_REPLY_ADAPTER

__all__ = ["FIXTURE_ADV_KEY", "REGISTER_ADVERTISEMENT", "build_rdv_fixtures"]

# Group key behind the fixtures' ``adv_mac`` (also the first
# ``p2p-rendezvous-adv-mac`` vector).
FIXTURE_ADV_KEY = "0123456789abcdef" * 4

_CID = "A1b2C3d4E5f6G7h8I9j0K"
_REQUESTER_CID = "L0m1N2o3P4q5R6s7T8u9V"
_CERT_FP = ":".join(["AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99"] * 2)
_RELAY_ID = "0123456789abcdef" * 2
_ENDPOINTS = [
    {"proto": "udp", "host": "198.51.100.7", "port": 52000},
    {"proto": "tcp", "host": "198.51.100.7", "port": 443},
]

# The identity and election advertisement of the ``register`` fixture: the
# input of its ``adv_mac``.
REGISTER_ADVERTISEMENT: dict[str, Any] = {
    "cid": _CID,
    "bucket": "shared",
    "group": "home",
    "cert_fp": _CERT_FP,
    "server_ready": True,
    "prefer_master": False,
    "never_master": False,
    "inbound": True,
    "epoch": 5,
    "sync_direction": "bidirectional",
}


def _envelope(frame_type: str, **fields: Any) -> dict[str, Any]:
    return {"protocol_version": PROTOCOL_VERSION_RDV, "type": frame_type, **fields}


def _valid_frames() -> dict[str, tuple[TypeAdapter[Any], dict[str, Any]]]:
    adv_mac = advertisement_mac(FIXTURE_ADV_KEY.encode("utf-8"), **REGISTER_ADVERTISEMENT)
    advertised = {**REGISTER_ADVERTISEMENT, "version": "1.0.0", "capacity": 20, "adv_mac": adv_mac}
    request, reply = RDV_FRAME_ADAPTER, RDV_REPLY_ADAPTER
    return {
        "register": (
            request,
            _envelope("register", **advertised, endpoints=_ENDPOINTS, connected=3),
        ),
        "query": (request, _envelope("query", bucket="shared", group="home", limit=20)),
        "relay-listen": (
            request,
            _envelope("relay_listen", cid=_CID, bucket="shared", group="home"),
        ),
        "relay-ping": (request, _envelope("relay_ping", cid=_CID, bucket="shared")),
        "relay-connect": (
            request,
            _envelope(
                "relay_connect",
                cid=_REQUESTER_CID,
                bucket="shared",
                group="home",
                target_cid=_CID,
            ),
        ),
        "relay-attach": (
            request,
            _envelope("relay_attach", cid=_CID, bucket="shared", relay_id=_RELAY_ID),
        ),
        "ack": (
            reply,
            _envelope(
                "ack",
                observed_endpoint={"proto": "udp", "ip": "198.51.100.7", "port": 54321},
                ttl=60,
                server_time="2026-10-09T10:00:00Z",
                retry_after=None,
            ),
        ),
        "response": (
            reply,
            _envelope(
                "response",
                peers=[
                    {
                        **advertised,
                        "endpoints": _ENDPOINTS,
                        "connected": 2,
                        "reachable": True,
                    }
                ],
                count=1,
                ttl=60,
                error=None,
                retry_after=None,
            ),
        ),
        "relay-listening": (reply, _envelope("relay_listening", ttl=60)),
        "relay-incoming": (
            reply,
            _envelope("relay_incoming", relay_id=_RELAY_ID, cid=_REQUESTER_CID, expires_in=10),
        ),
        "relay-ok": (reply, _envelope("relay_ok", relay_id=_RELAY_ID)),
        "relay-error": (
            reply,
            _envelope("relay_error", error="relay_unavailable", retry_after=None),
        ),
    }


# Mutations every implementation must reject: (name, base fixture, path, value).
# ``path`` addresses a key (dotted, list indices allowed); ``_DROP`` removes it.
_DROP = object()
_INVALID: tuple[tuple[str, str, str, Any], ...] = (
    ("unknown-field", "register", "zzz", 1),
    ("missing-protocol-version", "query", "protocol_version", _DROP),
    ("wrong-protocol-version", "query", "protocol_version", "rdv/2"),
    ("missing-type", "query", "type", _DROP),
    ("unknown-type", "query", "type", "lookup"),
    ("missing-required-field", "register", "cert_fp", _DROP),
    ("bool-for-integer", "register", "capacity", True),
    ("string-for-integer", "register", "epoch", "5"),
    ("float-for-integer", "query", "limit", 20.0),
    ("integer-for-bool", "register", "server_ready", 1),
    ("string-for-bool", "register", "inbound", "true"),
    ("null-for-non-nullable", "query", "limit", None),
    ("null-for-flag", "register", "prefer_master", None),
    ("empty-group", "query", "group", ""),
    ("group-too-long", "relay-listen", "group", "g" * 129),
    ("invalid-cid", "relay-ping", "cid", "short"),
    ("invalid-bucket", "query", "bucket", "-shared"),
    ("uppercase-bucket-token", "query", "bucket_token", "A" * 64),
    ("short-certificate-fingerprint", "register", "cert_fp", "sha256:abcd"),
    ("loopback-endpoint-host", "register", "endpoints.0.host", "127.0.0.1"),
    ("port-out-of-range", "register", "endpoints.0.port", 0),
    ("too-many-endpoints", "register", "endpoints", _ENDPOINTS * 9),
    ("capacity-above-max", "register", "capacity", 33),
    ("epoch-above-max", "register", "epoch", 2**53 + 1),
    ("unknown-sync-direction", "register", "sync_direction", "sideways"),
    ("empty-version", "register", "version", ""),
    ("query-limit-above-max", "query", "limit", 51),
    ("uppercase-relay-id", "relay-attach", "relay_id", "0123456789ABCDEF" * 2),
    ("ttl-zero", "ack", "ttl", 0),
    ("ttl-above-max", "relay-listening", "ttl", 3601),
    ("response-count-mismatch", "response", "count", 2),
    ("response-peer-missing-field", "response", "peers.0.reachable", _DROP),
    ("response-relay-error-code", "response", "error", "relay_unavailable"),
    ("unknown-error-code", "relay-error", "error", "denied"),
    ("retry-after-zero", "relay-error", "retry_after", 0),
)


def _mutate(frame: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    mutated = copy.deepcopy(frame)
    *parents, leaf = path.split(".")
    target: Any = mutated
    for key in parents:
        target = target[int(key)] if isinstance(target, list) else target[key]
    if value is _DROP:
        del target[leaf]
    else:
        target[leaf] = value
    return mutated


def _accepts(adapter: TypeAdapter[Any], frame: dict[str, Any]) -> bool:
    try:
        adapter.validate_python(frame)
    except ValidationError:
        return False
    return True


def _invalid_frames(
    valid: dict[str, tuple[TypeAdapter[Any], dict[str, Any]]],
) -> dict[str, Any]:
    vectors: list[dict[str, Any]] = []
    for name, base, path, value in _INVALID:
        adapter, frame = valid[base]
        mutated = _mutate(frame, path, value)
        if _accepts(adapter, mutated):
            raise AssertionError(f"rdv/1 conformance vector {name!r} is accepted by the models")
        direction = "request" if adapter is RDV_FRAME_ADAPTER else "reply"
        vectors.append({"name": name, "direction": direction, "frame": mutated})
    return {
        "description": (
            "rdv/1 frames every implementation must reject whole: a node drops an "
            "invalid request, a client discards an invalid reply."
        ),
        "frames": vectors,
    }


_FINGERPRINT_HEX = "0123456789abcdef" * 4
_FINGERPRINT_INPUTS = (
    f"sha256:{_FINGERPRINT_HEX}",
    _FINGERPRINT_HEX.upper(),
    ":".join(_FINGERPRINT_HEX[i : i + 2] for i in range(0, 64, 2)),
    f"SHA256:{_FINGERPRINT_HEX}",
    "short",
    "",
    _FINGERPRINT_HEX[:-1] + "g",
)
_FINGERPRINT_MATCHES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (_FINGERPRINT_HEX, (_FINGERPRINT_HEX,)),
    (_FINGERPRINT_HEX.upper(), (f"sha256:{_FINGERPRINT_HEX}",)),
    (_FINGERPRINT_HEX, ("fedcba9876543210" * 4,)),
    (_FINGERPRINT_HEX, ()),
)


def _fingerprint_vectors() -> dict[str, Any]:
    """The TLS pin fingerprint grammar (ADR-0034), expectations from the source."""
    return {
        "description": (
            "Rendezvous TLS trust fingerprint contract (ADR-0034): SHA-256 of the leaf "
            "certificate DER, lowercase hex, canonical form 'sha256:<hex>'. The scenario "
            "vectors below are replayed by a language-neutral parity test; every "
            "implementation must normalize and match these inputs identically."
        ),
        "hex": _FINGERPRINT_HEX,
        "canonical": f"sha256:{_FINGERPRINT_HEX}",
        "parse_scenarios": [
            {"input": raw, "normalized": parse_fingerprint(raw)} for raw in _FINGERPRINT_INPUTS
        ],
        "match_scenarios": [
            {
                "observed": observed,
                "pins": list(pins),
                "matches": fingerprint_matches(observed, pins),
            }
            for observed, pins in _FINGERPRINT_MATCHES
        ],
    }


def build_rdv_fixtures() -> dict[str, dict[str, Any]]:
    """Every ``rdv/1`` fixture, keyed by its ``rendezvous-<name>`` file stem."""
    valid = _valid_frames()
    fixtures: dict[str, dict[str, Any]] = {}
    for name, (adapter, frame) in valid.items():
        adapter.validate_python(frame)
        fixtures[f"rendezvous-{name}"] = frame
    fixtures["rendezvous-invalid-frames"] = _invalid_frames(valid)
    fixtures["rendezvous-fingerprint"] = _fingerprint_vectors()
    return fixtures
