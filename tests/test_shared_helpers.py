# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the shared helpers that centralize previously duplicated logic."""

import os
import ssl
import stat
from pathlib import Path

import pytest

from hsync_common.constants import HSYNCKEEP_FILENAME
from hsync_common.endpoint import normalize_server_url
from hsync_common.fs import atomic_copy, atomic_write_text
from hsync_common.ids import CID_ALPHABET, CID_PATTERN, is_valid_cid, mint_cid
from hsync_common.listing import folder_has_user_content
from hsync_common.models import history, trash
from hsync_common.models._util import (
    entry_payload_path,
    is_safe_relpath,
    parse_blob_record,
)
from hsync_common.models.version import decode_wire_vclock
from hsync_common.protocol.rest import PROMETHEUS_CONTENT_TYPE
from hsync_common.ratelimit import TokenBucket
from hsync_common.runtime import platform_tag
from hsync_common.tls_context import disable_certificate_verification, unverified_ssl_context


def test_atomic_write_text_writes_and_cleans_up(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "state.txt"
    atomic_write_text(target, "hello", fsync_dir=True)
    assert target.read_text(encoding="utf-8") == "hello"
    assert not list(target.parent.glob("*.tmp"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_atomic_write_text_is_owner_only(tmp_path: Path) -> None:
    target = tmp_path / "state.txt"
    atomic_write_text(target, "secret")
    assert (target.stat().st_mode & 0o777) == 0o600


def test_atomic_write_fixed_temp_with_nofollow(tmp_path: Path) -> None:
    target = tmp_path / "state.txt"
    atomic_write_text(target, "one", unique_temp=False, nofollow=True)
    assert target.read_text(encoding="utf-8") == "one"


def test_atomic_copy_publishes_and_leaves_no_partial(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")
    dst = tmp_path / "nested" / "dst.bin"

    atomic_copy(src, dst)

    assert dst.read_bytes() == b"payload"
    assert not list(dst.parent.glob("*.hsync-part"))


def test_atomic_copy_replaces_an_existing_destination(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"new")
    dst = tmp_path / "dst.bin"
    dst.write_bytes(b"old")

    atomic_copy(src, dst)

    assert dst.read_bytes() == b"new"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_atomic_copy_preserves_the_mode(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"x")
    os.chmod(src, 0o640)

    atomic_copy(src, tmp_path / "dst.bin")

    assert stat.S_IMODE((tmp_path / "dst.bin").stat().st_mode) == 0o640


def test_atomic_copy_cleans_the_partial_on_failure(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")
    dst = tmp_path / "dst.bin"

    def _boom(*_a, **_k):
        raise OSError("simulated copy failure")

    monkeypatch.setattr("hsync_common.fs.shutil.copy2", _boom)
    with pytest.raises(OSError):
        atomic_copy(src, dst)

    assert not dst.exists()
    assert not list(tmp_path.glob("*.hsync-part"))


def test_single_token_bucket_charge_semantics() -> None:
    bucket = TokenBucket(capacity=2, refill=2, window=1.0)
    start = bucket._stamp
    assert bucket.charge(2.0, now=start) is None
    # Empty: reports the wait and consumes nothing.
    wait = bucket.charge(1.0, now=start)
    assert wait is not None and wait > 0
    # At 2 tokens/s this refills 1.5 tokens; exactly one would depend on how
    # the clock value rounds.
    assert bucket.charge(1.0, now=start + 0.75) is None


def test_single_token_bucket_acquire() -> None:
    bucket = TokenBucket(capacity=1, refill=1)
    assert bucket.acquire() is True
    assert bucket.acquire() is False


def test_mint_cid_matches_wire_contract() -> None:
    cid = mint_cid()
    assert len(cid) == 21
    assert cid.isascii() and cid.isalnum()
    assert is_valid_cid(cid)
    assert len(CID_ALPHABET) == 62
    assert CID_PATTERN.startswith("^")


def test_normalize_server_url_bare_and_url() -> None:
    assert normalize_server_url(None, default_port=9753) is None
    assert normalize_server_url("   ", default_port=9753) is None
    assert normalize_server_url("host", default_port=9753) == "https://host:9753"
    assert normalize_server_url("host:1234", default_port=9753) == "https://host:1234"
    assert normalize_server_url("https://host", default_port=9753) == "https://host"


def test_normalize_server_url_rejects_non_https() -> None:
    with pytest.raises(ValueError):
        normalize_server_url("http://host", default_port=9753)


def test_platform_tag_shape() -> None:
    tag = platform_tag()
    assert tag.count("-") == 1


def test_folder_has_user_content(tmp_path: Path) -> None:
    assert folder_has_user_content(str(tmp_path)) is False
    (tmp_path / HSYNCKEEP_FILENAME).write_text("", encoding="utf-8")
    assert folder_has_user_content(str(tmp_path)) is False
    (tmp_path / "note.txt").write_text("data", encoding="utf-8")
    assert folder_has_user_content(str(tmp_path)) is True


def test_decode_wire_vclock() -> None:
    assert decode_wire_vclock('{"a":1}') == {"a": 1}
    assert decode_wire_vclock({"a": 1}) == {"a": 1}
    assert decode_wire_vclock(None) is None
    assert decode_wire_vclock("not json") is None


def test_prometheus_content_type_constant() -> None:
    assert PROMETHEUS_CONTENT_TYPE.startswith("text/plain")


def test_unverified_ssl_context() -> None:
    context = unverified_ssl_context()
    assert context.check_hostname is False
    assert context.verify_mode == ssl.CERT_NONE
    other = disable_certificate_verification(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    assert other.check_hostname is False


def _blob_payload(**overrides: object) -> dict[str, object]:
    return {
        "relpath": "a.txt",
        "sha256": "a" * 64,
        "size": 7,
        "mtime_ns": 5,
        "mode": 0o644,
        "recorded_at": 1_700_000_000,
        "cid": "DeviceCid123456",
        "bucket": "team",
        **overrides,
    }


class TestRecoveryRecordHelpers:
    """The record vocabulary shared by ``models.trash`` and ``models.history``."""

    def test_a_plain_relative_path_is_safe(self) -> None:
        assert is_safe_relpath("docs/report.txt") is True
        assert is_safe_relpath("single.txt") is True

    @pytest.mark.parametrize(
        "relpath",
        ["", "/abs/x", "C:/x", "docs\\x", "a/../b", "a//b", "./x", "x/", "a\x00b", None, 7],
    )
    def test_every_escaping_shape_is_rejected(self, relpath: object) -> None:
        assert is_safe_relpath(relpath) is False

    def test_the_payload_path_joins_the_store_directory(self, tmp_path: Path) -> None:
        path = entry_payload_path(tmp_path, "payload", "docs/a.txt", subject="trash")

        assert path == tmp_path / "payload" / "docs" / "a.txt"

    def test_an_escaping_relpath_is_refused_with_the_store_noun(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="unsafe history relpath"):
            entry_payload_path(tmp_path, "payload", "../outside", subject="history")

    def test_the_two_public_wrappers_keep_their_own_noun(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="unsafe trash relpath"):
            trash.entry_payload_path(tmp_path, "../outside")
        with pytest.raises(ValueError, match="unsafe history relpath"):
            history.history_entry_payload_path(tmp_path, "../outside")

    def test_the_common_fields_and_the_timestamp_are_returned(self) -> None:
        parsed = parse_blob_record(_blob_payload(), "recorded_at")

        assert parsed is not None
        record, timestamp = parsed
        assert timestamp == 1_700_000_000
        assert record == {
            "relpath": "a.txt",
            "sha256": "a" * 64,
            "size": 7,
            "mtime_ns": 5,
            "mode": 0o644,
            "cid": "DeviceCid123456",
            "bucket": "team",
        }

    def test_optional_fields_degrade(self) -> None:
        payload = _blob_payload(mtime_ns="x", mode=True, cid="", bucket=3)

        parsed = parse_blob_record(payload, "recorded_at")

        assert parsed is not None
        record = parsed[0]
        assert (record["mtime_ns"], record["mode"], record["cid"], record["bucket"]) == (
            0,
            0,
            None,
            "",
        )

    @pytest.mark.parametrize(
        "damage",
        [
            {"relpath": "../a"},
            {"relpath": 7},
            {"sha256": "A" * 64},
            {"sha256": None},
            {"size": -1},
            {"size": True},
            {"size": "7"},
            {"recorded_at": 0},
            {"recorded_at": None},
        ],
    )
    def test_a_damaged_required_field_makes_the_record_unusable(self, damage) -> None:
        assert parse_blob_record(_blob_payload(**damage), "recorded_at") is None

    def test_a_payload_that_is_not_an_object_is_unusable(self) -> None:
        assert parse_blob_record(["a.txt"], "recorded_at") is None
