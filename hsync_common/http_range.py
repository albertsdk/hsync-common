# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Single-range HTTP parsing for the serving endpoints.

Both the sync server and the p2p master answer a resumed download with one byte
range, so the grammar and the "unsatisfiable" verdict live here once: a
divergence would make a resume succeed against one implementation and fail
against the other.
"""

from __future__ import annotations

__all__ = ["parse_range_header"]


def parse_range_header(value: str | None, size: int) -> tuple[int, int] | None:
    """Parse a single ``bytes=`` range against a body of *size* bytes.

    Consumers: ``hsync-client`` (``hsync_client/p2p_server.py``, the master's
    download route) and ``hsync-server``
    (``hsync_server/api/files/download.py``).

    Args:
        value: The ``Range`` header value (``bytes=1000-``, ``bytes=0-99`` or
            ``bytes=-500``), or ``None``/empty when the request is not ranged.
        size: Current length of the stored body.

    Returns:
        ``(start, end)`` with ``end`` exclusive, or ``None`` when the header is
        absent, malformed, or names a range outside ``[0, size)``. The caller
        answers the last case with ``416`` and ``Content-Range: */size``;
        multi-range requests are outside the contract and parse as invalid.
    """
    if not value or not value.startswith("bytes="):
        return None
    try:
        spec = value[6:]
        if "-" not in spec:
            return None
        start_str, end_str = spec.split("-", 1)
        if start_str == "":
            # Suffix range: ``-500`` means the last 500 bytes.
            suffix_length = int(end_str)
            start = max(0, size - suffix_length)
            end = size
        elif end_str == "":
            start = int(start_str)
            end = size
        else:
            start = int(start_str)
            end = int(end_str) + 1  # HTTP ranges are inclusive
        if start < 0 or start >= size:
            return None
        end = min(end, size)
        if start >= end:
            return None
        return (start, end)
    except (ValueError, IndexError):
        return None
