# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Unit tests for the delta-transfer core (rolling checksum, matching, apply)."""

from __future__ import annotations

import gc
import io
import json
import os
import random
import tempfile
import tracemalloc
import zlib
from hashlib import sha256

import pytest

from hsync_common.constants import (
    DELTA_BLOCK_SIZE_LARGE,
    DELTA_BLOCK_SIZE_MEDIUM,
    DELTA_BLOCK_SIZE_SMALL,
    DELTA_BLOCK_SIZE_XLARGE,
)
from hsync_common.delta import (
    MISMATCH_HASH,
    MISMATCH_SIZE,
    DeltaError,
    ReconstructionMismatch,
    adler32_roll,
    apply_delta,
    build_signature_index,
    changed_block_ratio,
    compute_signatures,
    find_matches,
    find_matches_file,
    find_matches_file_to_sink,
    is_delta_worthwhile,
    match_file_to_bounded_literal,
    optimal_block_size,
    reconstruct_and_verify,
    signatures_for_data,
)
from hsync_common.models.delta import (
    OP_TYPE_COPY,
    OP_TYPE_DATA,
    BlockSignature,
    DeltaOp,
    InvalidDeltaMetadata,
    delta_download_payload,
    delta_signatures_payload,
    parse_delta_apply_instructions,
    parse_delta_apply_request,
    parse_op_payload,
    sanitize_delta_op,
    sanitize_signature_list,
)

BLOCK = 64  # small block size keeps the fixtures fast and readable


def _write(path, data: bytes) -> str:
    path.write_bytes(data)
    return str(path)


def _base_bytes(seed: int = 42, size: int = BLOCK * 10) -> bytes:
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(size))


# ---------------------------------------------------------------------------
# Rolling Adler32
# ---------------------------------------------------------------------------


class TestAdler32Roll:
    def test_matches_zlib_on_every_shift(self):
        """Rolling checksum must equal fresh zlib.adler32 at every position."""
        data = _base_bytes(size=BLOCK * 5)
        first = zlib.adler32(data[:BLOCK])
        a, b = first & 0xFFFF, (first >> 16) & 0xFFFF
        for pos in range(1, len(data) - BLOCK + 1):
            weak, a, b = adler32_roll(a, b, BLOCK, data[pos - 1], data[pos + BLOCK - 1])
            assert weak == zlib.adler32(data[pos : pos + BLOCK]), f"drift at pos {pos}"

    def test_single_byte_window(self):
        data = bytes(range(256))
        first = zlib.adler32(data[:1])
        a, b = first & 0xFFFF, (first >> 16) & 0xFFFF
        for pos in range(1, len(data)):
            weak, a, b = adler32_roll(a, b, 1, data[pos - 1], data[pos])
            assert weak == zlib.adler32(data[pos : pos + 1])

    def test_mod_wraparound(self):
        """Windows full of 0xFF force the modular arithmetic to wrap."""
        data = b"\xff" * (BLOCK * 3)
        first = zlib.adler32(data[:BLOCK])
        a, b = first & 0xFFFF, (first >> 16) & 0xFFFF
        for pos in range(1, len(data) - BLOCK + 1):
            weak, a, b = adler32_roll(a, b, BLOCK, data[pos - 1], data[pos + BLOCK - 1])
            assert weak == zlib.adler32(data[pos : pos + BLOCK])


# ---------------------------------------------------------------------------
# compute_signatures
# ---------------------------------------------------------------------------


class TestComputeSignatures:
    def test_full_blocks_plus_partial_tail(self, tmp_path):
        data = _base_bytes(size=BLOCK * 4 + 17)  # 4 full blocks + 17-byte tail
        path = _write(tmp_path / "base.bin", data)
        sigs = compute_signatures(path, BLOCK)
        assert len(sigs) == 5
        for i, sig in enumerate(sigs[:-1]):
            assert sig.index == i
            assert sig.offset == i * BLOCK
            assert sig.length == BLOCK
            assert sig.weak == zlib.adler32(data[i * BLOCK : (i + 1) * BLOCK])
            assert sig.strong == sha256(data[i * BLOCK : (i + 1) * BLOCK]).hexdigest()
        tail = sigs[-1]
        assert tail.length == 17
        assert tail.offset == BLOCK * 4
        assert tail.strong == sha256(data[BLOCK * 4 :]).hexdigest()

    def test_exact_multiple_has_no_partial_tail(self, tmp_path):
        path = _write(tmp_path / "base.bin", _base_bytes(size=BLOCK * 3))
        sigs = compute_signatures(path, BLOCK)
        assert len(sigs) == 3
        assert all(s.length == BLOCK for s in sigs)

    def test_empty_file_yields_no_signatures(self, tmp_path):
        path = _write(tmp_path / "empty.bin", b"")
        assert compute_signatures(path, BLOCK) == []

    def test_invalid_block_size_rejected(self, tmp_path):
        path = _write(tmp_path / "base.bin", b"abc")
        with pytest.raises(DeltaError):
            compute_signatures(path, 0)

    def test_tail_excluded_from_match_index(self, tmp_path):
        data = _base_bytes(size=BLOCK + 10)
        path = _write(tmp_path / "base.bin", data)
        sigs = compute_signatures(path, BLOCK)
        table = build_signature_index(sigs, BLOCK)
        assert len(sigs) == 2  # 1 full + 1 tail
        assert sum(len(v) for v in table.values()) == 1  # only the full block


# ---------------------------------------------------------------------------
# find_matches
# ---------------------------------------------------------------------------


def _sigs_for(tmp_path, data: bytes, block_size: int = BLOCK) -> list[BlockSignature]:
    return compute_signatures(_write(tmp_path / "base.bin", data), block_size)


class TestFindMatches:
    def test_identical_file_is_all_copy(self, tmp_path):
        base = _base_bytes(size=BLOCK * 6)
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(base, sigs, BLOCK)
        assert literals == b""
        assert all(op.type == OP_TYPE_COPY for op in ops)
        assert [(op.offset, op.length) for op in ops] == [(i * BLOCK, BLOCK) for i in range(6)]

    def test_completely_different_file_is_all_data(self, tmp_path):
        base = _base_bytes(seed=1, size=BLOCK * 4)
        new = _base_bytes(seed=999, size=BLOCK * 4)
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(new, sigs, BLOCK)
        assert all(op.type == OP_TYPE_DATA for op in ops)
        assert literals == new
        # consecutive literal bytes coalesce into a single data op
        assert len(ops) == 1
        assert ops[0].length == len(new)
        assert ops[0].data_offset == 0

    def test_localized_change_produces_mix(self, tmp_path):
        base = bytearray(_base_bytes(size=BLOCK * 8))
        new = bytearray(base)
        new[2 * BLOCK : 2 * BLOCK + 10] = b"X" * 10  # 10 bytes inside block 2
        sigs = _sigs_for(tmp_path, bytes(base))
        ops, literals = find_matches(bytes(new), sigs, BLOCK)
        types = {op.type for op in ops}
        assert types == {OP_TYPE_COPY, OP_TYPE_DATA}
        copied = sum(op.length for op in ops if op.type == OP_TYPE_COPY)
        assert copied >= 6 * BLOCK  # untouched blocks reused
        assert literals  # the changed bytes travel literally

    def test_insertion_at_head_shifts_and_recovers(self, tmp_path):
        base = _base_bytes(size=BLOCK * 5)
        new = b"INSERTED!" + base  # 9 extra bytes shift everything
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(new, sigs, BLOCK)
        reconstructed = bytearray()
        for op in ops:
            if op.type == OP_TYPE_COPY:
                reconstructed += base[op.offset : op.offset + op.length]
            else:
                reconstructed += literals[op.data_offset : op.data_offset + op.length]
        assert bytes(reconstructed) == new
        copy_bytes = sum(op.length for op in ops if op.type == OP_TYPE_COPY)
        assert copy_bytes >= 4 * BLOCK  # rolling window resyncs after insertion

    def test_append_at_tail(self, tmp_path):
        base = _base_bytes(size=BLOCK * 3)
        new = base + b"tail-bytes"
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(new, sigs, BLOCK)
        assert ops[-1].type == OP_TYPE_DATA
        assert literals == b"tail-bytes"

    def test_partial_tail_in_new_file_is_literal(self, tmp_path):
        """A new file whose tail is < block_size emits those bytes as data."""
        base = _base_bytes(size=BLOCK * 4)
        new = base[: BLOCK * 2] + base[BLOCK * 2 : BLOCK * 2 + BLOCK // 2]
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(new, sigs, BLOCK)
        assert ops[-1].type == OP_TYPE_DATA
        assert ops[-1].length == BLOCK // 2

    def test_new_file_shorter_than_block_is_single_data_op(self, tmp_path):
        base = _base_bytes(size=BLOCK * 3)
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(b"tiny", sigs, BLOCK)
        assert ops == [DeltaOp.data(0, 4)]
        assert literals == b"tiny"

    def test_literal_offsets_reference_literal_buffer(self, tmp_path):
        base = _base_bytes(size=BLOCK * 4)
        new = b"AA" + base[:BLOCK] + b"BB" + base[BLOCK : 2 * BLOCK]
        sigs = _sigs_for(tmp_path, base)
        ops, literals = find_matches(new, sigs, BLOCK)
        data_ops = [op for op in ops if op.type == OP_TYPE_DATA]
        assert literals == b"AABB"
        # A non-empty slice would pass even with wrong offsets: pin the exact
        # (data_offset, length) pairs and the byte content they must select.
        assert [(op.data_offset, op.length) for op in data_ops] == [(0, 2), (2, 2)]
        assert (
            b"".join(literals[op.data_offset : op.data_offset + op.length] for op in data_ops)
            == b"AABB"
        )


# ---------------------------------------------------------------------------
# apply_delta round-trips
# ---------------------------------------------------------------------------


class TestApplyDelta:
    def _roundtrip(self, tmp_path, base: bytes, new: bytes, block_size: int = BLOCK):
        base_path = _write(tmp_path / "base.bin", base)
        out_path = str(tmp_path / "out.bin")
        sigs = compute_signatures(base_path, block_size)
        ops, literals = find_matches(new, sigs, block_size)
        written = apply_delta(base_path, ops, literals, out_path)
        assert written == len(new)
        with open(out_path, "rb") as f:
            assert f.read() == new
        with open(out_path, "rb") as f:
            assert sha256(f.read()).hexdigest() == sha256(new).hexdigest()

    def test_roundtrip_identical(self, tmp_path):
        data = _base_bytes(size=BLOCK * 7)
        self._roundtrip(tmp_path, data, data)

    def test_roundtrip_scattered_edits(self, tmp_path):
        base = bytearray(_base_bytes(size=BLOCK * 10))
        new = bytearray(base)
        new[5] ^= 0xFF
        new[3 * BLOCK + 20 : 3 * BLOCK + 40] = b"Z" * 20
        del new[8 * BLOCK : 8 * BLOCK + 30]  # deletion
        self._roundtrip(tmp_path, bytes(base), bytes(new))

    def test_roundtrip_with_growth_and_shrink(self, tmp_path):
        base = _base_bytes(size=BLOCK * 6)
        self._roundtrip(tmp_path, base, base + b"extra" * 100)
        self._roundtrip(tmp_path, base, base[: BLOCK * 2 + 7])

    def test_apply_from_literal_stream(self, tmp_path):
        """literal_data may be a seekable stream, not only bytes."""
        base = _base_bytes(size=BLOCK * 4)
        new = b"hdr" + base
        base_path = _write(tmp_path / "base.bin", base)
        sigs = compute_signatures(base_path, BLOCK)
        ops, literals = find_matches(new, sigs, BLOCK)
        lit_path = _write(tmp_path / "lit.bin", literals)
        out_path = str(tmp_path / "out.bin")
        with open(lit_path, "rb") as stream:
            apply_delta(base_path, ops, stream, out_path)
        with open(out_path, "rb") as f:
            assert f.read() == new

    def test_copy_past_base_end_raises(self, tmp_path):
        base_path = _write(tmp_path / "base.bin", b"short")
        with pytest.raises(DeltaError):
            apply_delta(base_path, [DeltaOp.copy(4, 10)], b"", str(tmp_path / "out.bin"))

    def test_data_past_literal_end_raises(self, tmp_path):
        base_path = _write(tmp_path / "base.bin", b"short")
        with pytest.raises(DeltaError):
            apply_delta(base_path, [DeltaOp.data(3, 10)], b"abc", str(tmp_path / "out.bin"))

    def test_same_path_raises(self, tmp_path):
        """Regression: base == output would truncate the base before reading."""
        base = _base_bytes(size=BLOCK * 3)
        path = _write(tmp_path / "file.bin", base)
        sigs = compute_signatures(path, BLOCK)
        new = base + b"appended"
        ops, literals = find_matches(new, sigs, BLOCK)
        with pytest.raises(DeltaError, match="same path"):
            apply_delta(path, ops, literals, path)

    def test_symlink_same_path_raises(self, tmp_path):
        """A symlink to the base file is still the same realpath."""
        base = _base_bytes(size=BLOCK * 3)
        real = tmp_path / "real.bin"
        link = tmp_path / "link.bin"
        _write(real, base)
        link.symlink_to(real)
        sigs = compute_signatures(str(real), BLOCK)
        new = base + b"appended"
        ops, literals = find_matches(new, sigs, BLOCK)
        with pytest.raises(DeltaError, match="same path"):
            apply_delta(str(real), ops, literals, str(link))

    def test_sink_variant_produces_the_same_ops_and_bytes(self, tmp_path):
        base = _base_bytes(size=BLOCK * 8)
        new = bytearray(base)
        new[3 * BLOCK : 4 * BLOCK] = b"Z" * BLOCK
        path = _write(tmp_path / "new.bin", bytes(new))
        sigs = _sigs_for(tmp_path, base)
        ref_ops, ref_literals = find_matches(bytes(new), sigs, BLOCK)

        sink = io.BytesIO()
        ops = find_matches_file_to_sink(path, sigs, BLOCK, sink)

        assert ops == ref_ops
        assert sink.getvalue() == ref_literals

    def test_file_sink_variant_matches_the_file_result(self, tmp_path):
        base = _base_bytes(size=BLOCK * 6)
        new = b"HEADER" + base[BLOCK:]
        path = _write(tmp_path / "new.bin", new)
        sigs = _sigs_for(tmp_path, base)
        ref_ops, ref_literals = find_matches_file(path, sigs, BLOCK)

        sink = io.BytesIO()
        ops = find_matches_file_to_sink(path, sigs, BLOCK, sink)

        assert ops == ref_ops
        assert sink.getvalue() == ref_literals

    def test_sink_variant_keeps_the_payload_out_of_python_memory(self, tmp_path):
        """The sink path writes literals to disk; the buffered path holds 2x."""
        gc.collect()
        block = 4096
        size = 1024 * 1024
        changed = 256 * 1024
        base = (bytes(range(256)) * (size // 256))[:size]
        new = bytearray(base)
        new[size // 2 : size // 2 + changed] = b"\xff" * changed
        new = bytes(new)
        path = _write(tmp_path / "new.bin", new)
        sigs = signatures_for_data(base, block)

        tracemalloc.start()
        ref_ops, ref_literals = find_matches(new, sigs, block)
        _, buffered_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        with tempfile.TemporaryFile() as sink:
            gc.collect()
            tracemalloc.start()
            ops = find_matches_file_to_sink(path, sigs, block, sink)
            _, sink_peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            sink.seek(0)
            assert ops == ref_ops
            assert sink.read() == ref_literals

        assert sink_peak < buffered_peak * 0.6


# ---------------------------------------------------------------------------
# find_matches_file (mmap-backed)
# ---------------------------------------------------------------------------


class TestFindMatchesFile:
    def test_matches_in_memory_result(self, tmp_path):
        base = _base_bytes(size=BLOCK * 6)
        new = b"XX" + base[: 3 * BLOCK] + b"YY" + base[3 * BLOCK :]
        sigs = _sigs_for(tmp_path, base)
        new_path = _write(tmp_path / "new.bin", new)
        ops_file, lit_file = find_matches_file(new_path, sigs, BLOCK)
        ops_mem, lit_mem = find_matches(new, sigs, BLOCK)
        assert ops_file == ops_mem
        assert lit_file == lit_mem

    def test_empty_file(self, tmp_path):
        base = _base_bytes(size=BLOCK * 2)
        sigs = _sigs_for(tmp_path, base)
        new_path = _write(tmp_path / "new.bin", b"")
        ops, literals = find_matches_file(new_path, sigs, BLOCK)
        assert ops == []
        assert literals == b""


# ---------------------------------------------------------------------------
# decision helpers
# ---------------------------------------------------------------------------


class TestDecision:
    @pytest.mark.parametrize(
        ("size", "expected"),
        [
            (100, DELTA_BLOCK_SIZE_SMALL),
            (1024 * 1024 - 1, DELTA_BLOCK_SIZE_SMALL),
            (1024 * 1024, DELTA_BLOCK_SIZE_MEDIUM),
            (10 * 1024 * 1024 - 1, DELTA_BLOCK_SIZE_MEDIUM),
            (10 * 1024 * 1024, DELTA_BLOCK_SIZE_LARGE),
            (100 * 1024 * 1024 - 1, DELTA_BLOCK_SIZE_LARGE),
            (100 * 1024 * 1024, DELTA_BLOCK_SIZE_XLARGE),
            (10 * 1024 * 1024 * 1024, DELTA_BLOCK_SIZE_XLARGE),
        ],
    )
    def test_optimal_block_size_thresholds(self, size, expected):
        assert optimal_block_size(size) == expected

    def test_changed_ratio_all_copy_is_zero(self):
        ops = [DeltaOp.copy(0, BLOCK), DeltaOp.copy(BLOCK, BLOCK)]
        assert changed_block_ratio(ops, 2 * BLOCK, BLOCK) == 0.0

    def test_changed_ratio_all_data_is_one(self):
        ops = [DeltaOp.data(0, BLOCK * 2)]
        assert changed_block_ratio(ops, 2 * BLOCK, BLOCK) == 1.0

    def test_changed_ratio_partial_reuse(self):
        ops = [DeltaOp.copy(0, BLOCK), DeltaOp.data(0, BLOCK * 3)]
        assert changed_block_ratio(ops, 4 * BLOCK, BLOCK) == pytest.approx(0.75)

    def test_changed_ratio_degenerate_inputs(self):
        assert changed_block_ratio([], 0, BLOCK) == 1.0
        assert changed_block_ratio([], 100, 0) == 1.0

    def test_changed_ratio_partial_block_reuse(self):
        """A partially copied block contributes only its bytes, not the whole block."""
        ops = [DeltaOp.copy(0, BLOCK // 2)]  # copy only half of the first block
        ratio = changed_block_ratio(ops, 4 * BLOCK, BLOCK)
        assert ratio == pytest.approx(1.0 - (BLOCK // 2) / (4 * BLOCK))

    def test_worthwhile_within_thresholds(self):
        ops = [DeltaOp.copy(i * BLOCK, BLOCK) for i in range(7)] + [DeltaOp.data(0, BLOCK)]
        assert is_delta_worthwhile(ops, 8 * BLOCK, BLOCK, BLOCK)

    def test_not_worthwhile_over_change_ratio(self):
        ops = [DeltaOp.copy(0, BLOCK), DeltaOp.data(0, 7 * BLOCK)]
        assert not is_delta_worthwhile(ops, 8 * BLOCK, 7 * BLOCK, BLOCK)

    def test_not_worthwhile_over_literal_cap(self):
        ops = [DeltaOp.copy(0, BLOCK)] * 8
        assert not is_delta_worthwhile(
            ops, 8 * BLOCK, 2 * 1024 * 1024 * 1024, BLOCK, max_literal_size=1024
        )


# ---------------------------------------------------------------------------
# wire-model sanitizers
# ---------------------------------------------------------------------------


class TestSanitizers:
    def test_signature_roundtrip(self):
        sig = BlockSignature(
            index=1, offset=64, length=64, weak=123, strong=sha256(b"x").hexdigest()
        )
        clean = sanitize_signature_list([sig.to_dict()])
        assert clean == [sig.to_dict()]

    def test_signature_rejects_bad_shapes(self):
        assert sanitize_signature_list("nope") is None
        assert sanitize_signature_list([{"index": -1}]) is None
        assert (
            sanitize_signature_list(
                [{"index": 0, "offset": 0, "length": 1, "weak": 2**32, "strong": "a" * 64}]
            )
            is None
        )  # weak out of 32-bit range
        assert (
            sanitize_signature_list(
                [{"index": 0, "offset": 0, "length": 1, "weak": 5, "strong": "not-hex"}]
            )
            is None
        )

    def test_op_roundtrip(self):
        assert sanitize_delta_op(DeltaOp.copy(10, 5).to_dict()) == {
            "type": "copy",
            "offset": 10,
            "length": 5,
            "data_offset": 0,
        }
        assert sanitize_delta_op(DeltaOp.data(2, 3).to_dict()) == {
            "type": "data",
            "offset": 0,
            "length": 3,
            "data_offset": 2,
        }

    def test_op_rejects_bad_shapes(self):
        assert (
            sanitize_delta_op({"type": "wat", "offset": 0, "length": 1, "data_offset": 0}) is None
        )
        assert (
            sanitize_delta_op({"type": "copy", "offset": 0, "length": 0, "data_offset": 0}) is None
        )
        assert (
            sanitize_delta_op({"type": "copy", "offset": -1, "length": 1, "data_offset": 0}) is None
        )
        assert (
            sanitize_delta_op({"type": "copy", "offset": True, "length": 1, "data_offset": 0})
            is None
        )

    def test_parse_op_payload_builds_models(self):
        ops = parse_op_payload([DeltaOp.copy(10, 5).to_dict(), DeltaOp.data(2, 3).to_dict()])
        assert ops == [DeltaOp.copy(10, 5), DeltaOp.data(2, 3)]

    def test_parse_op_payload_rejects_invalid_payloads(self):
        # Both delta receivers rely on this returning None rather than raising.
        assert parse_op_payload("nope") is None
        assert parse_op_payload([{"type": "copy"}]) is None
        assert (
            parse_op_payload([{"type": "wat", "offset": 0, "length": 1, "data_offset": 0}]) is None
        )


_APPLY_META = {
    "base_sha256": "a" * 64,
    "new_sha256": "b" * 64,
    "new_size": 8,
    "payload_size": 3,
    "ops": [DeltaOp.copy(0, 5).to_dict(), DeltaOp.data(0, 3).to_dict()],
}


class TestDeltaApplyInstructions:
    """Both delta-apply receivers (server REST, client P2P master) share this rule."""

    def test_valid_metadata_yields_the_instructions(self):
        parsed = parse_delta_apply_instructions(_APPLY_META)
        assert (parsed.base_sha256, parsed.new_sha256) == ("a" * 64, "b" * 64)
        assert (parsed.new_size, parsed.payload_size) == (8, 3)
        assert parsed.ops == [DeltaOp.copy(0, 5), DeltaOp.data(0, 3)]

    @pytest.mark.parametrize(
        ("key", "value", "field"),
        [
            ("base_sha256", "zz", "sha256"),
            ("new_sha256", None, "sha256"),
            ("new_size", -1, "new_size"),
            # Regression: the P2P master accepted a JSON boolean as a size.
            ("new_size", True, "new_size"),
            ("payload_size", "3", "payload_size"),
            ("payload_size", False, "payload_size"),
            ("ops", [{"type": "copy"}], "ops"),
        ],
    )
    def test_an_invalid_group_is_named(self, key, value, field):
        with pytest.raises(InvalidDeltaMetadata) as excinfo:
            parse_delta_apply_instructions({**_APPLY_META, key: value})
        assert excinfo.value.field == field

    def test_groups_are_checked_in_wire_order(self):
        broken = {**_APPLY_META, "new_size": -1, "payload_size": -1, "ops": None}
        with pytest.raises(InvalidDeltaMetadata) as excinfo:
            parse_delta_apply_instructions(broken)
        assert excinfo.value.field == "new_size"


class TestDeltaApplyRequest:
    """The whole ``metadata`` part, decoded once for both receivers."""

    def test_every_field_is_decoded(self):
        parsed = parse_delta_apply_request(
            json.dumps(
                {
                    **_APPLY_META,
                    "cid": "c" * 21,
                    "permissions": "644",
                    "compressed": True,
                    "mtime": 1_600_000_000.5,
                    "version_id": "v1",
                    # The clock travels as a JSON string inside the JSON part.
                    "vclock": json.dumps({"c" * 21: 3}),
                    "corrected_mtime": 1_600_000_000,
                }
            )
        )
        assert parsed.instructions == parse_delta_apply_instructions(_APPLY_META)
        assert (parsed.cid, parsed.permissions, parsed.compressed) == ("c" * 21, "644", True)
        assert (parsed.mtime, parsed.version_id) == ("1600000000.5", "v1")
        assert parsed.vclock == {"c" * 21: 3}
        assert parsed.corrected_mtime == 1_600_000_000

    def test_absent_optional_fields_are_empty(self):
        parsed = parse_delta_apply_request(json.dumps(_APPLY_META))
        assert (parsed.cid, parsed.permissions, parsed.mtime, parsed.version_id) == ("",) * 4
        assert (parsed.compressed, parsed.vclock, parsed.corrected_mtime) == (False, None, 0)

    def test_only_a_json_true_marks_a_compressed_payload(self):
        parsed = parse_delta_apply_request(json.dumps({**_APPLY_META, "compressed": "yes"}))
        assert parsed.compressed is False

    def test_a_numeric_cid_is_never_an_identity(self):
        parsed = parse_delta_apply_request(json.dumps({**_APPLY_META, "cid": int("1" * 21)}))
        assert parsed.cid == ""

    @pytest.mark.parametrize(
        ("raw", "field"),
        [("", "json"), ("{", "json"), ("[]", "shape"), ("null", "shape"), ("{}", "sha256")],
    )
    def test_an_invalid_part_is_named(self, raw, field):
        with pytest.raises(InvalidDeltaMetadata) as excinfo:
            parse_delta_apply_request(raw)
        assert excinfo.value.field == field


# ---------------------------------------------------------------------------
# end-to-end property: random mutations always rebuild byte-identically
# ---------------------------------------------------------------------------


class TestProperty:
    @pytest.mark.parametrize("seed", range(5))
    def test_random_mutations_roundtrip(self, tmp_path, seed):
        rng = random.Random(seed)
        base = bytearray(_base_bytes(seed=seed, size=BLOCK * 12))
        new = bytearray(base)
        for _ in range(6):  # apply random splice mutations
            start = rng.randrange(0, len(new))
            length = rng.randrange(1, BLOCK)
            new[start : start + length] = bytes(rng.randrange(256) for _ in range(length))
        base_path = _write(tmp_path / "base.bin", bytes(base))
        sigs = compute_signatures(base_path, BLOCK)
        ops, literals = find_matches(bytes(new), sigs, BLOCK)
        out_path = str(tmp_path / "out.bin")
        apply_delta(base_path, ops, literals, out_path)
        with open(out_path, "rb") as f:
            assert f.read() == bytes(new)
        # ops coverage is exact: total op length == new file size, contiguous
        assert sum(op.length for op in ops) == len(new)
        # sanity: ops reference valid ranges
        for op in ops:
            if op.type == OP_TYPE_COPY:
                assert op.offset + op.length <= len(base)
            else:
                assert op.data_offset + op.length <= len(literals)

    def test_large_file_memory_bounded(self, tmp_path):
        """A multi-MB file goes through the mmap path and rebuilds correctly."""
        size = 2 * 1024 * 1024 + 123  # 2 MB + partial tail
        base = os.urandom(size)
        new = bytearray(base)
        new[1024 * 1024 : 1024 * 1024 + 512] = b"M" * 512  # localized 512-byte edit
        base_path = _write(tmp_path / "base.bin", base)
        new_path = _write(tmp_path / "new.bin", bytes(new))
        block = optimal_block_size(size)
        sigs = compute_signatures(base_path, block)
        ops, literals = find_matches_file(new_path, sigs, block)
        out_path = str(tmp_path / "out.bin")
        apply_delta(base_path, ops, literals, out_path)
        with open(out_path, "rb") as f:
            assert f.read() == bytes(new)
        assert len(literals) < size // 2  # delta actually saved bandwidth


class TestDeltaResponseBuilders:
    def test_signatures_payload_serializes_models(self):
        sigs = [
            BlockSignature(index=0, offset=0, length=4, weak=1, strong="a" * 64),
            BlockSignature(index=1, offset=4, length=4, weak=2, strong="b" * 64),
        ]
        payload = delta_signatures_payload(
            block_size=4, file_size=8, sha256="c" * 64, signatures=sigs
        )
        assert payload == {
            "block_size": 4,
            "file_size": 8,
            "sha256": "c" * 64,
            "signatures": [
                {"index": 0, "offset": 0, "length": 4, "weak": 1, "strong": "a" * 64},
                {"index": 1, "offset": 4, "length": 4, "weak": 2, "strong": "b" * 64},
            ],
        }

    def test_signatures_payload_accepts_wire_dicts(self):
        wire = [{"index": 0, "offset": 0, "length": 2, "weak": 7, "strong": "d" * 64}]
        payload = delta_signatures_payload(
            block_size=2, file_size=2, sha256="e" * 64, signatures=wire
        )
        assert payload["signatures"] == wire
        assert payload["signatures"] is not wire  # a copy, not the caller's list

    def test_download_payload_serializes_ops(self):
        ops = [
            DeltaOp(type=OP_TYPE_COPY, offset=0, length=4),
            DeltaOp(type=OP_TYPE_DATA, length=2, data_offset=0),
        ]
        payload = delta_download_payload(
            block_size=4,
            new_sha256="f" * 64,
            new_size=6,
            ops=ops,
            data_url="/b/bucket/files/delta/data/tok",
            data_size=2,
            compressed=True,
        )
        assert payload == {
            "delta": True,
            "block_size": 4,
            "new_sha256": "f" * 64,
            "instructions": {
                "new_size": 6,
                "ops": [
                    {"type": OP_TYPE_COPY, "offset": 0, "length": 4, "data_offset": 0},
                    {"type": OP_TYPE_DATA, "offset": 0, "length": 2, "data_offset": 0},
                ],
            },
            "data_url": "/b/bucket/files/delta/data/tok",
            "data_size": 2,
            "compressed": True,
        }

    def test_download_instructions_stay_reduced(self):
        """Hash and block size are top-level: the nested block carries size + ops only."""
        payload = delta_download_payload(
            block_size=4,
            new_sha256="a" * 64,
            new_size=0,
            ops=[],
            data_url="u",
            data_size=0,
            compressed=False,
        )
        assert set(payload["instructions"]) == {"new_size", "ops"}


class TestReconstructAndVerify:
    """The receiver-side invariant shared by server, LAN master and client."""

    def _base(self, tmp_path):
        base = tmp_path / "base.bin"
        base.write_bytes(b"0123456789")
        return base

    def test_accepts_a_faithful_rebuild(self, tmp_path):
        base = self._base(tmp_path)
        ops = [DeltaOp(type="copy", offset=0, length=10, data_offset=0)]
        target = tmp_path / "out.bin"

        rebuilt = reconstruct_and_verify(
            str(base),
            ops,
            b"",
            str(target),
            expected_sha256=sha256(b"0123456789").hexdigest(),
            expected_size=10,
        )

        assert rebuilt == sha256(b"0123456789").hexdigest()
        assert target.read_bytes() == b"0123456789"

    def test_hash_mismatch_reports_the_reason_and_leaves_cleanup_to_the_caller(self, tmp_path):
        base = self._base(tmp_path)
        ops = [DeltaOp(type="copy", offset=0, length=10, data_offset=0)]
        target = tmp_path / "out.bin"

        with pytest.raises(ReconstructionMismatch) as excinfo:
            reconstruct_and_verify(
                str(base),
                ops,
                b"",
                str(target),
                expected_sha256="a" * 64,
                expected_size=10,
            )

        assert excinfo.value.details["reason"] == MISMATCH_HASH
        assert excinfo.value.details["expected_sha256"] == "a" * 64
        assert target.exists()  # the caller owns the partial

    def test_size_mismatch_is_detected(self, tmp_path, monkeypatch):
        base = self._base(tmp_path)
        ops = [DeltaOp(type="copy", offset=0, length=10, data_offset=0)]
        target = tmp_path / "out.bin"
        expected = sha256(b"0123456789").hexdigest()
        monkeypatch.setattr("hsync_common.delta.reconstruct.compute_sha256", lambda _p: expected)

        with pytest.raises(ReconstructionMismatch) as excinfo:
            reconstruct_and_verify(
                str(base), ops, b"", str(target), expected_sha256=expected, expected_size=99
            )

        assert excinfo.value.details["reason"] == MISMATCH_SIZE
        assert excinfo.value.details["expected_size"] == 99
        reason, details = excinfo.value.reason_and_details()
        assert reason == MISMATCH_SIZE
        assert "reason" not in details
        assert details["expected_size"] == 99
        assert excinfo.value.details["reason"] == MISMATCH_SIZE  # the exception is untouched

    def test_is_a_delta_error(self, tmp_path):
        base = self._base(tmp_path)
        ops = [DeltaOp(type="copy", offset=0, length=10, data_offset=0)]

        with pytest.raises(DeltaError):
            reconstruct_and_verify(
                str(base),
                ops,
                b"",
                str(tmp_path / "out.bin"),
                expected_sha256="b" * 64,
                expected_size=10,
            )


def test_match_file_to_bounded_literal_streams_and_reports_the_cap(tmp_path):
    base = b"base" * 100
    sigs = signatures_for_data(base, 16)
    new_path = tmp_path / "new.bin"
    new_path.write_bytes(base + b"tail")
    literal = tmp_path / "literal.bin"

    ops, total, capped = match_file_to_bounded_literal(new_path, sigs, 16, literal, limit=3)

    assert ops
    assert total >= 4
    assert capped is True
    assert literal.stat().st_size == 3
