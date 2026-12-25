# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Best-effort vacuum of a set of state DBs (ADR-0025).

Each project decides which DBs it owns and when to reclaim them; the pass over
those files lives here. A failure is logged and skips to the next file: DB
maintenance must never break a sync or a serving process.

Consumers: ``hsync-client`` (``state/maintenance.py``) and ``hsync-server``
(``state_maintenance.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from time import monotonic

from loguru import logger as log

from hsync_common.models.sqlstore import incremental_vacuum_state_db, vacuum_state_db

__all__ = ["incremental_vacuum_state_dbs", "vacuum_state_dbs"]


def vacuum_state_dbs(paths: Iterable[Path], *, when: str) -> None:
    """Fully compact every DB of *paths*; *when* names the process boundary in the log."""
    _reclaim(paths, vacuum_state_db, f"VACUUM ({when})")


def incremental_vacuum_state_dbs(paths: Iterable[Path]) -> None:
    """Reclaim one bounded batch of free pages from every DB of *paths*."""
    _reclaim(paths, incremental_vacuum_state_db, "incremental vacuum")


def _reclaim(paths: Iterable[Path], vacuum: Callable[[Path], int], operation: str) -> None:
    for path in paths:
        start = monotonic()
        try:
            freed = vacuum(path)
        except Exception as exc:
            log.debug(f"State DB {operation} failed for {path}: {exc}")
            continue
        if freed:
            log.info(f"State DB {operation} reclaimed {freed} pages in {monotonic() - start:.3f}s")
