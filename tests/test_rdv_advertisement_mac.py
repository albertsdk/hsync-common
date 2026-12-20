"""Tests for the ``rdv/1`` election-advertisement MAC (``adv_mac``).

The MAC lets a key-holding client tell a group member's election claims from a
forged ``register`` injected through an open bucket; the node only relays it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from hsync_common.protocol import FIXTURES_DIR
from hsync_common.protocol.p2p import EPOCH_MAX
from hsync_common.protocol.rdv_fixtures import FIXTURE_ADV_KEY
from hsync_common.protocol.rdv_tokens import advertisement_mac, verify_advertisement_mac
from hsync_common.protocol.rendezvous import RDV_FRAME_ADAPTER, RDV_REPLY_ADAPTER

KEY = FIXTURE_ADV_KEY.encode("utf-8")
_ADV_KEYS = (
    "cid",
    "bucket",
    "group",
    "cert_fp",
    "server_ready",
    "prefer_master",
    "never_master",
    "inbound",
    "epoch",
    "sync_direction",
)


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _fields(frame: dict[str, Any]) -> dict[str, Any]:
    return {key: frame.get(key) for key in _ADV_KEYS}


@pytest.mark.parametrize(
    "vector", _load("p2p-rendezvous-adv-mac")["vectors"], ids=lambda v: v["name"]
)
def test_vectors_reproduce(vector: dict[str, Any]) -> None:
    assert advertisement_mac(KEY, **vector["fields"]) == vector["mac"]
    assert verify_advertisement_mac(KEY, vector["mac"], **vector["fields"])


def test_absent_and_empty_group_are_distinct() -> None:
    vectors = {v["name"]: v["mac"] for v in _load("p2p-rendezvous-adv-mac")["vectors"]}
    assert vectors["no-group"] != vectors["empty-group"]


@pytest.mark.parametrize("name", ["rendezvous-register", "rendezvous-response"])
def test_relayed_fixture_mac_verifies_with_the_fixture_key(name: str) -> None:
    frame = _load(name)
    advert = frame if name == "rendezvous-register" else frame["peers"][0]
    assert verify_advertisement_mac(KEY, advert["adv_mac"], **_fields(advert))


def test_every_spelling_of_one_fingerprint_yields_one_mac() -> None:
    fields = _fields(_load("rendezvous-register"))
    colon = advertisement_mac(KEY, **fields)
    fields["cert_fp"] = "sha256:" + fields["cert_fp"].replace(":", "").lower()
    assert advertisement_mac(KEY, **fields) == colon


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cid", "Z" * 21),
        ("bucket", "other"),
        ("group", None),
        ("cert_fp", "sha256:" + "00" * 32),
        ("server_ready", False),
        ("prefer_master", True),
        ("never_master", True),
        ("inbound", False),
        ("epoch", EPOCH_MAX),
        ("sync_direction", "download-only"),
    ],
)
def test_any_covered_field_change_breaks_the_mac(key: str, value: Any) -> None:
    register = _load("rendezvous-register")
    fields = _fields(register)
    fields[key] = value
    assert not verify_advertisement_mac(KEY, register["adv_mac"], **fields)


def test_another_key_does_not_verify() -> None:
    register = _load("rendezvous-register")
    assert not verify_advertisement_mac(b"x" * 64, register["adv_mac"], **_fields(register))


@pytest.mark.parametrize("mac", [None, "", "A" * 64, "0" * 63, 42])
def test_malformed_mac_never_verifies(mac: Any) -> None:
    register = _load("rendezvous-register")
    assert not verify_advertisement_mac(KEY, mac, **_fields(register))


def test_out_of_domain_inputs_never_verify() -> None:
    register = _load("rendezvous-register")
    fields = _fields(register)
    fields["epoch"] = 2**64
    assert not verify_advertisement_mac(KEY, register["adv_mac"], **fields)
    fields = _fields(register)
    fields["cert_fp"] = "not-a-fingerprint"
    assert not verify_advertisement_mac(KEY, register["adv_mac"], **fields)


@pytest.mark.parametrize("bad", ["A" * 64, "0" * 63, 7, True])
def test_models_reject_a_malformed_adv_mac(bad: Any) -> None:
    register = _load("rendezvous-register")
    register["adv_mac"] = bad
    with pytest.raises(ValidationError):
        RDV_FRAME_ADAPTER.validate_json(json.dumps(register))
    response = _load("rendezvous-response")
    response["peers"][0]["adv_mac"] = bad
    with pytest.raises(ValidationError):
        RDV_REPLY_ADAPTER.validate_json(json.dumps(response))


def test_models_treat_null_as_absent() -> None:
    response = _load("rendezvous-response")
    response["peers"][0]["adv_mac"] = None
    model = RDV_REPLY_ADAPTER.validate_json(json.dumps(response))
    assert model.peers[0].adv_mac is None
