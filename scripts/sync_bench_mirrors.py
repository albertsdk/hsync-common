#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Mirror the shared benchmark and pentest tooling into the sibling repositories.

The benchmark harness and the black-box pentests never import an ``hsync_*``
package, so what they share cannot live in ``hsync_common``. The canonical copies
are in ``hsync-common/bench`` and ``hsync-common/pentest``; this script copies them
verbatim into every sibling checkout that uses them. A sibling checkout that is
absent is skipped.

With ``--check`` it writes nothing and exits non-zero on any drift.

Usage:
    .venv/bin/python scripts/sync_bench_mirrors.py            # copy
    .venv/bin/python scripts/sync_bench_mirrors.py --check    # verify only
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
# Directory -> (files, repositories that hold a mirror).
_MIRRORS = {
    "bench": (
        ("compare.py", "measurement.py"),
        ("hsync-client", "hsync-server", "hsync-rendezvous"),
    ),
    "pentest": (("reporting.py",), ("hsync-client", "hsync-server")),
}


def mirror_pairs(workspace: Path = _REPO_ROOT.parent) -> list[tuple[Path, Path]]:
    """Return every ``(canonical, mirror)`` path of the checkouts in *workspace*."""
    return [
        (_REPO_ROOT / directory / name, workspace / repo / directory / name)
        for directory, (names, repos) in _MIRRORS.items()
        for repo in repos
        if (workspace / repo).is_dir()
        for name in names
    ]


def check_drift(pairs: list[tuple[Path, Path]]) -> list[str]:
    """Return one line per missing or diverging mirror; empty when in sync."""
    problems: list[str] = []
    for source, mirror in pairs:
        if not mirror.is_file():
            problems.append(f"missing {mirror}")
        elif mirror.read_bytes() != source.read_bytes():
            problems.append(f"drift   {mirror}")
    return problems


def main(argv: list[str] | None = None) -> int:
    """Copy the mirrors, or verify them with ``--check``."""
    parser = argparse.ArgumentParser(description="Mirror the shared benchmark and pentest tooling.")
    parser.add_argument(
        "--check", action="store_true", help="verify the committed mirrors without writing"
    )
    args = parser.parse_args(argv)
    pairs = mirror_pairs()
    if args.check:
        problems = check_drift(pairs)
        for problem in problems:
            print(problem)
        if problems:
            print("Regenerate with: .venv/bin/python scripts/sync_bench_mirrors.py")
        return 1 if problems else 0
    for source, mirror in pairs:
        mirror.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, mirror)
        print(f"Copied {mirror}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
