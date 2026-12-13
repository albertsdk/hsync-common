# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Lenient numeric coercions for values that arrive without a declared type.

Wire payloads, persisted rows and raw config/env settings reach the code as
``object``: the same logical field can arrive as ``int``, ``float`` or a numeric
``str``, and a damaged value must degrade to the caller's default instead of
raising. ``bool`` is rejected on purpose — ``True`` is an ``int`` in Python, but
a payload carrying ``true`` where a count or a timestamp belongs is malformed,
not ``1``.

Consumers: ``hsync-common`` models (``version.py``, ``tombstone.py``,
``version_store.py``, ``trash.py``) and ``clock.py`` (decode of a peer-supplied
``corrected_mtime``).
"""

from __future__ import annotations

__all__ = ["coerce_float", "coerce_int"]

# The scalar kinds a JSON payload or a config/env string can legitimately carry.
_NUMERIC_TYPES = (int, float, str)


def coerce_int(raw: object) -> int | None:
    """Return *raw* as an ``int``, or ``None`` when it is not a number.

    Truncates like :class:`int` (``3.9`` → ``3``) and returns ``None`` for
    ``bool``, ``None``, non-numeric strings, ``NaN``/``Infinity`` and every
    other object, so the caller never runs the conversion itself.
    """
    if isinstance(raw, bool) or not isinstance(raw, _NUMERIC_TYPES):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        return None


def coerce_float(raw: object) -> float | None:
    """Return *raw* as a ``float``, or ``None`` when it is not a number.

    ``inf``/``nan`` spellings parse successfully (exactly like :func:`float`),
    so a caller that needs a bounded value checks :func:`math.isfinite` itself.
    """
    if isinstance(raw, bool) or not isinstance(raw, _NUMERIC_TYPES):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
