# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Download-delta planning shared by the server and the P2P master.

Both serving sides answer ``POST .../delta/signatures`` with the same decision:
match the served file against the peer's base signatures into a bounded literal
file, then refuse the delta when the literal payload overflowed the cap or too
many blocks changed. Transport concerns (metrics, logging, payload compression,
token issuance, the HTTP response) stay with the caller.

Consumers: ``hsync-server`` (``api/files/delta/signatures.py``) and
``hsync-client`` (``p2p/delta.py::handle_delta_signatures_post``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from hsync_common.delta.decision import changed_block_ratio, is_delta_worthwhile
from hsync_common.delta.literals import match_file_to_bounded_literal
from hsync_common.models.delta import BlockSignature, DeltaOp

__all__ = [
    "DeltaDownloadPlan",
    "DeltaDownloadRefusal",
    "DeltaRefusalDict",
    "DeltaRefusalReason",
    "plan_delta_download",
]

# ``delta_budget_exhausted``: the hub's per-account literal-payload budget is
# full (``DeltaTokenStore`` per-issuer caps); the peer falls back exactly as for
# an unworthwhile delta. Consumers read ``reason`` as a free-form string.
DeltaRefusalReason = Literal[
    "literal_payload_too_large", "too_many_changed_blocks", "delta_budget_exhausted"
]


class DeltaRefusalDict(TypedDict):
    """Response of a refused download-delta; the peer falls back to a full download."""

    delta: Literal[False]
    reason: DeltaRefusalReason
    changed_percentage: NotRequired[float]  # only for ``too_many_changed_blocks``


@dataclass(frozen=True, slots=True)
class DeltaDownloadPlan:
    """A worthwhile delta: *ops* reference the raw literal file the caller passed."""

    ops: list[DeltaOp]
    literal_size: int
    ratio: float


@dataclass(frozen=True, slots=True)
class DeltaDownloadRefusal:
    """A refused delta; the literal file has already been removed."""

    reason: DeltaRefusalReason
    ratio: float | None = None  # unknown when the literal cap stopped the match

    def payload(self) -> DeltaRefusalDict:
        """The wire body of this refusal."""
        body = DeltaRefusalDict(delta=False, reason=self.reason)
        if self.ratio is not None:
            body["changed_percentage"] = round(self.ratio, 4)
        return body


def plan_delta_download(
    new_path: str | Path,
    signatures: list[BlockSignature],
    block_size: int,
    literal_path: str | Path,
) -> DeltaDownloadPlan | DeltaDownloadRefusal:
    """Match *new_path* against *signatures* and decide whether the delta is worth it.

    On a plan the raw literal payload is left at *literal_path*; on a refusal
    it is deleted.
    """
    ops, literal_size, capped = match_file_to_bounded_literal(
        new_path, signatures, block_size, literal_path
    )
    if capped:
        Path(literal_path).unlink(missing_ok=True)
        return DeltaDownloadRefusal("literal_payload_too_large")
    # The base size as the peer sees it: the span its signatures cover.
    base_size = max((s.offset + s.length for s in signatures), default=0)
    ratio = changed_block_ratio(ops, base_size, block_size)
    # Only the change-ratio branch can refuse here: the bounded sink already
    # enforced the literal cap while the match ran.
    if not is_delta_worthwhile(ops, base_size, literal_size, block_size):
        Path(literal_path).unlink(missing_ok=True)
        return DeltaDownloadRefusal("too_many_changed_blocks", ratio)
    return DeltaDownloadPlan(ops, literal_size, ratio)
