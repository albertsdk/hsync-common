# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Download-delta planning shared by the server and the P2P master."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hsync_common.compression import decompress_data
from hsync_common.constants import DELTA_BLOCK_SIZE_SMALL
from hsync_common.delta import (
    DeltaDownloadPlan,
    DeltaDownloadRefusal,
    apply_delta,
    compute_signatures,
    plan_delta_download,
)
from hsync_common.delta import literals as literals_module
from hsync_common.delta import plan as plan_module

BLOCK = DELTA_BLOCK_SIZE_SMALL


def _files(tmp_path: Path, base: bytes, new: bytes) -> tuple[Path, Path, Path]:
    base_path = tmp_path / "base.bin"
    new_path = tmp_path / "new.bin"
    base_path.write_bytes(base)
    new_path.write_bytes(new)
    return base_path, new_path, tmp_path / "literal.bin"


def test_a_small_edit_is_planned_and_rebuilds_the_new_file(tmp_path: Path) -> None:
    base = os.urandom(BLOCK * 8)
    new = base[: BLOCK * 3] + b"edited" + base[BLOCK * 3 :]
    base_path, new_path, literal = _files(tmp_path, base, new)

    plan = plan_delta_download(new_path, compute_signatures(str(base_path), BLOCK), BLOCK, literal)

    assert isinstance(plan, DeltaDownloadPlan)
    assert plan.literal_size == literal.stat().st_size
    assert 0 <= plan.ratio <= 0.5
    out = tmp_path / "out.bin"
    apply_delta(str(base_path), plan.ops, literal.read_bytes(), str(out))
    assert out.read_bytes() == new


def test_too_many_changed_blocks_is_refused_and_drops_the_literal(tmp_path: Path) -> None:
    base_path, new_path, literal = _files(tmp_path, os.urandom(BLOCK * 8), os.urandom(BLOCK * 8))

    plan = plan_delta_download(new_path, compute_signatures(str(base_path), BLOCK), BLOCK, literal)

    assert isinstance(plan, DeltaDownloadRefusal)
    assert plan.reason == "too_many_changed_blocks"
    assert plan.payload() == {
        "delta": False,
        "reason": "too_many_changed_blocks",
        "changed_percentage": 1.0,
    }
    assert not literal.exists()


def test_an_overflowing_literal_is_refused_without_a_ratio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def tiny_cap(*args, **kwargs):
        return literals_module.match_file_to_bounded_literal(*args, limit=1, **kwargs)

    monkeypatch.setattr(plan_module, "match_file_to_bounded_literal", tiny_cap)
    base_path, new_path, literal = _files(tmp_path, os.urandom(BLOCK), os.urandom(BLOCK * 2))

    plan = plan_delta_download(new_path, compute_signatures(str(base_path), BLOCK), BLOCK, literal)

    assert plan == DeltaDownloadRefusal("literal_payload_too_large")
    assert plan.payload() == {"delta": False, "reason": "literal_payload_too_large"}
    assert not literal.exists()


def test_compress_literal_payload_replaces_the_raw_file(tmp_path: Path) -> None:
    raw = tmp_path / "raw.bin"
    raw.write_bytes(b"literal " * 1000)

    packed = literals_module.compress_literal_payload(raw, level=3, directory=tmp_path)

    assert decompress_data(Path(packed).read_bytes()) == b"literal " * 1000
    assert list(tmp_path.iterdir()) == [Path(packed)]


def test_compress_literal_payload_leaves_nothing_behind_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = tmp_path / "raw.bin"
    raw.write_bytes(b"literal")

    def _full(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("hsync_common.compression.compress_file_to_file", _full)

    with pytest.raises(OSError, match="disk full"):
        literals_module.compress_literal_payload(raw, level=3, directory=tmp_path)
    assert list(tmp_path.iterdir()) == []
