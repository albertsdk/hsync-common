#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Regenerate the protocol contract and mirror it into the sibling repositories.

One command that (1) rebuilds every JSON Schema and golden fixture from the
Python source of truth (delegating to ``export_protocol_schemas``), (2) copies
the whole fixture set verbatim into the Android test resources
(``hsync_common.protocol.ANDROID_FIXTURES_DIR``) and (3) copies the ``rdv/1``
fixtures and schema into the sibling ``hsync-rendezvous`` repository
(``RENDEZVOUS_FIXTURES_DIR`` and ``RENDEZVOUS_SCHEMA_MIRROR_PATH``), where the
language-neutral black-box suite and the C node consume them. Stale mirrored
files are pruned so every tree stays byte-identical to the source. A sibling
checkout that is absent is skipped.

With ``--check`` it writes nothing and instead verifies that the committed
schemas, fixtures and mirrors match the source of truth, exiting non-zero on
any drift (suitable for CI / pre-commit gating).

Usage:
    poetry run python scripts/sync_protocol_mirrors.py            # regenerate + copy
    poetry run python scripts/sync_protocol_mirrors.py --check    # verify only
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

# Make the sibling exporter importable when run as a plain file from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from export_protocol_schemas import canonical_schemas, export_fixtures, export_schemas

from hsync_common.protocol import (
    ANDROID_FIXTURES_DIR,
    FIXTURES_DIR,
    RDV_SCHEMA_PATH,
    RENDEZVOUS_FIXTURES_DIR,
    RENDEZVOUS_SCHEMA_MIRROR_PATH,
    dump_contract,
)
from hsync_common.protocol.fixtures import build_fixtures
from hsync_common.protocol.rdv_fixtures import build_rdv_fixtures

# .../hsync-android/app — stable marker that the Android checkout is present.
_ANDROID_APP_DIR = ANDROID_FIXTURES_DIR.parents[4]
# .../hsync-rendezvous — stable marker that the rendezvous checkout is present.
_RENDEZVOUS_DIR = RENDEZVOUS_FIXTURES_DIR.parent

_REGEN_HINT = "Regenerate with: poetry run python scripts/sync_protocol_mirrors.py"


def _mirror_fixtures(dest_dir: Path, names: set[str]) -> tuple[list[Path], list[Path]]:
    """Copy ``FIXTURES_DIR/<name>.json`` for ``names`` into ``dest_dir``.

    Prunes every other ``*.json`` in ``dest_dir``. Returns ``(copied, removed)``.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in sorted(names):
        dest = dest_dir / f"{name}.json"
        shutil.copyfile(FIXTURES_DIR / f"{name}.json", dest)
        copied.append(dest)
    removed: list[Path] = []
    for stale in sorted(dest_dir.glob("*.json")):
        if stale.stem not in names:
            stale.unlink()
            removed.append(stale)
    return copied, removed


def _diff_file(path: Path, expected: str) -> list[str]:
    """Report whether ``path`` is missing or diverges from ``expected`` bytes."""
    if not path.is_file():
        return [f"missing {path}"]
    if path.read_text(encoding="utf-8") != expected:
        return [f"drift   {path}"]
    return []


def _diff_fixture_dir(directory: Path, fixtures: dict[str, object], label: str) -> list[str]:
    """Report byte drift plus orphan/missing ``*.json`` in ``directory``."""
    problems: list[str] = []
    for name, fixture in fixtures.items():
        problems += _diff_file(directory / f"{name}.json", dump_contract(fixture))
    actual = {p.stem for p in directory.glob("*.json")}
    if orphan := actual - set(fixtures):
        problems.append(f"orphan  {label} in {directory}: {sorted(orphan)}")
    return problems


def check_drift() -> list[str]:
    """Return human-readable drift problems; empty when everything is in sync.

    Verifies, without writing anything, that the committed schemas, the golden
    fixtures and the Android and rendezvous mirrors match what would be
    regenerated from the Python source of truth.
    """
    problems: list[str] = []
    schemas = canonical_schemas()
    for path, schema in schemas:
        problems += _diff_file(path, dump_contract(schema))

    fixtures = build_fixtures()
    problems += _diff_fixture_dir(FIXTURES_DIR, fixtures, "fixtures")
    if _ANDROID_APP_DIR.is_dir():
        problems += _diff_fixture_dir(ANDROID_FIXTURES_DIR, fixtures, "Android fixtures")
    if _RENDEZVOUS_DIR.is_dir():
        rdv = {name: fixtures[name] for name in build_rdv_fixtures()}
        problems += _diff_fixture_dir(RENDEZVOUS_FIXTURES_DIR, rdv, "rendezvous fixtures")
        rdv_schema = dict(schemas)[RDV_SCHEMA_PATH]
        problems += _diff_file(RENDEZVOUS_SCHEMA_MIRROR_PATH, dump_contract(rdv_schema))
    return problems


def _run_check() -> int:
    """Verify the committed contract is in sync; exit non-zero on drift."""
    problems = check_drift()
    if problems:
        print("Protocol contract drift detected:")
        for problem in problems:
            print(f"  {problem}")
        print(f"\n{_REGEN_HINT}")
        return 1
    print("Protocol contract in sync (schemas + fixtures + Android/rendezvous mirrors).")
    return 0


def _report(copied: list[Path], removed: list[Path], dest: Path) -> None:
    """Print what a mirror step changed."""
    for path in removed:
        print(f"Removed stale {path}")
    print(f"Synced {len(copied)} fixtures into {dest}")


def _run_sync() -> int:
    """Regenerate the contract and mirror it into the sibling checkouts."""
    for path in (*export_schemas(), *export_fixtures()):
        print(f"Wrote {path}")

    if _ANDROID_APP_DIR.is_dir():
        copied, removed = _mirror_fixtures(ANDROID_FIXTURES_DIR, set(build_fixtures()))
        _report(copied, removed, ANDROID_FIXTURES_DIR)
    else:
        print(f"Android checkout not found at {_ANDROID_APP_DIR}; skipped.")

    if _RENDEZVOUS_DIR.is_dir():
        copied, removed = _mirror_fixtures(RENDEZVOUS_FIXTURES_DIR, set(build_rdv_fixtures()))
        _report(copied, removed, RENDEZVOUS_FIXTURES_DIR)
        RENDEZVOUS_SCHEMA_MIRROR_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(RDV_SCHEMA_PATH, RENDEZVOUS_SCHEMA_MIRROR_PATH)
        print(f"Copied {RENDEZVOUS_SCHEMA_MIRROR_PATH}")
    else:
        print(f"Rendezvous checkout not found at {_RENDEZVOUS_DIR}; skipped.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Regenerate + sync, or verify drift with ``--check``."""
    parser = argparse.ArgumentParser(description="Sync the protocol contract into its mirrors.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the committed schemas/fixtures/mirrors without writing",
    )
    args = parser.parse_args(argv)
    return _run_check() if args.check else _run_sync()


if __name__ == "__main__":
    raise SystemExit(main())
