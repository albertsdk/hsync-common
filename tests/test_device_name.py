"""Device-name grammar, host-derived default and display form."""

from __future__ import annotations

import socket

import pytest

from hsync_common.device_name import (
    DEVICE_NAME_FALLBACK,
    DEVICE_NAME_MAX_LENGTH,
    default_device_name,
    device_display_name,
    is_valid_device_name,
    normalize_device_name,
    sanitize_device_name,
)
from hsync_common.protocol.fixtures import build_fixtures

CID = "AlphaMaster1234567890"
_SCENARIOS = build_fixtures()["device-name-scenarios"]["scenarios"]


@pytest.mark.parametrize("scenario", _SCENARIOS, ids=lambda s: s["name"])
def test_sanitized_form_is_valid_or_absent(scenario):
    sanitized = scenario["sanitized"]
    assert sanitized is None or is_valid_device_name(sanitized)
    if scenario["valid"]:
        assert sanitized == " ".join(scenario["value"].split())


@pytest.mark.parametrize("value", [None, 3, b"nas", ["nas"]])
def test_non_string_is_never_a_name(value):
    assert not is_valid_device_name(value)


@pytest.mark.parametrize(
    "value", ["a\nb", "a\x1b[0m", "a\u202eb", "a\u200bb", "\ud800", " a", "a "]
)
def test_forging_and_hidden_characters_are_refused(value):
    assert not is_valid_device_name(value)


def test_normalize_composes_and_collapses_whitespace():
    assert normalize_device_name("  caffe\u0300 \t PC ") == "caff\u00e8 PC"


@pytest.mark.parametrize("value", ["", "   ", "n" * (DEVICE_NAME_MAX_LENGTH + 1), "a\u200bb"])
def test_normalize_refuses_what_it_cannot_canonicalize(value):
    with pytest.raises(ValueError, match="device name"):
        normalize_device_name(value)


def test_sanitize_truncates_without_a_trailing_space():
    value = "n" * (DEVICE_NAME_MAX_LENGTH - 1) + " tail"
    assert sanitize_device_name(value) == "n" * (DEVICE_NAME_MAX_LENGTH - 1)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("nas-studio", "nas-studio"),
        ("nas.home.arpa", "nas"),
        ("", DEVICE_NAME_FALLBACK),
        ("\u200b", DEVICE_NAME_FALLBACK),
    ],
)
def test_default_name_comes_from_the_host(monkeypatch, host, expected):
    monkeypatch.setattr(socket, "gethostname", lambda: host)
    assert default_device_name() == expected


def test_default_name_survives_an_unreadable_host(monkeypatch):
    def _fail() -> str:
        raise OSError

    monkeypatch.setattr(socket, "gethostname", _fail)
    assert default_device_name() == DEVICE_NAME_FALLBACK


def test_display_name_disambiguates_only_when_asked():
    assert device_display_name(CID, "nas") == "nas"
    assert device_display_name(CID, "nas", ambiguous=True) == "nas \u00b7 AlphaMas"
    assert device_display_name(CID, None) == "AlphaMas"
    assert device_display_name(CID, "AlphaMas", ambiguous=True) == "AlphaMas"
