# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""The benchmark and pentest tooling mirrored into the sibling repositories must not drift."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_bench_mirrors.py"
_spec = importlib.util.spec_from_file_location("sync_bench_mirrors", _SCRIPT)
assert _spec is not None and _spec.loader is not None
mirrors = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mirrors)


def test_the_mirrors_in_this_workspace_match():
    """Absent sibling checkouts are skipped, so this holds in a lone clone too."""
    assert mirrors.check_drift(mirrors.mirror_pairs()) == []


def test_a_missing_or_diverging_mirror_is_reported(tmp_path):
    bench = tmp_path / "hsync-client" / "bench"
    bench.mkdir(parents=True)
    pairs = mirrors.mirror_pairs(tmp_path)
    assert {mirror.parent for _, mirror in pairs} == {bench, bench.parent / "pentest"}

    (bench / "compare.py").write_text("diverged")
    problems = mirrors.check_drift(pairs)

    assert [line.split()[0] for line in problems] == ["drift", "missing", "missing"]
