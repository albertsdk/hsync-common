# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Shared helpers for the L1 micro-benchmarks (stdlib only).

The measurement core lives in ``bench/measurement.py``; this module re-exports it
and adds the payload builders.

This module **never imports** ``hsync_common``: the benchmark harness must stay
usable even if the library internals are rewritten, and these helpers are not
part of the shipped package (consumers: the ``bench/bench_*.py`` scripts only).

Determinism: fixtures are derived from a seeded :class:`random.Random`, so a
given seed reproduces the same payloads on the same interpreter. Timings are
comparative (this machine, warm OS page cache), never production SLAs.
"""

from __future__ import annotations

import random
from pathlib import Path

from measurement import (
    BenchResult,
    add_json_out,
    maybe_write_json,
    measure,
    measure_async,
    percentile,
    print_table,
    scaled_warmup,
)

__all__ = [
    "PAYLOAD_KINDS",
    "BenchResult",
    "add_json_out",
    "make_payload",
    "maybe_write_json",
    "measure",
    "measure_async",
    "percentile",
    "print_table",
    "pseudorandom_bytes",
    "scaled_warmup",
    "size_label",
    "text_payload",
    "write_bytes",
]

# Payload shapes shared by the compression/delta benchmarks.
PAYLOAD_KINDS = ("text", "binary", "incompressible")

# One repetitive ASCII line: high, stable zstd compression ratio.
_TEXT_LINE = b"hsync common benchmark payload line %08d - compressible source text\n"

# Translating to the low nibble keeps 4 bits of entropy per byte: zstd finds
# structure without finding redundancy, i.e. a semi-compressible "binary" file.
_LOW_NIBBLE_TABLE = bytes(value & 0x0F for value in range(256))


def text_payload(size: int) -> bytes:
    """Return ``size`` bytes of deterministic, highly compressible text."""
    repeats = size // len(_TEXT_LINE) + 1
    return b"".join(_TEXT_LINE % index for index in range(repeats))[:size]


def pseudorandom_bytes(size: int, seed: int = 0) -> bytes:
    """Return ``size`` effectively incompressible bytes (seeded, reproducible)."""
    return random.Random(seed).randbytes(size)


def make_payload(size: int, kind: str = "text", seed: int = 0) -> bytes:
    """Build a deterministic payload of exactly ``size`` bytes.

    Args:
        size: Payload size in bytes.
        kind: One of :data:`PAYLOAD_KINDS`.
        seed: Seed for the semi/incompressible shapes (ignored by ``text``).

    Raises:
        ValueError: If ``kind`` is not a known payload shape.
    """
    if kind == "text":
        return text_payload(size)
    if kind == "binary":
        return pseudorandom_bytes(size, seed).translate(_LOW_NIBBLE_TABLE)
    if kind == "incompressible":
        return pseudorandom_bytes(size, seed)
    raise ValueError(f"unknown payload kind {kind!r}; expected one of {PAYLOAD_KINDS}")


def write_bytes(directory: str | Path, name: str, data: bytes) -> str:
    """Write ``data`` to ``directory/name`` and return the path as a string."""
    path = Path(directory) / name
    path.write_bytes(data)
    return str(path)


def size_label(size: int) -> str:
    """Compact binary-unit label for scenario names (``1MB``, ``512KB``).

    Derived from the size actually used, so a scenario name never drifts from
    the parameters it describes.
    """
    if size and size % (1024 * 1024) == 0:
        return f"{size // (1024 * 1024)}MB"
    return f"{size // 1024}KB"
