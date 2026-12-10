# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
The ``GET /api/v1/time`` reply: the wire form of a node's own clock anchor.

Every node that may act as a time reference answers the same endpoint with the
same body — the sync server (client-server mode) and the elected master (p2p) —
so a consumer measures the round trip identically and reads trust from one
field instead of inferring it per mode::

    {
      "timestamp": 1767225600.125,
      "reference": "server" | "local" | "ntp" | "rendezvous" | null,
      "uncertainty_s": 0.012 | null,
      "age_s": 41.7 | null
    }

* ``timestamp`` — the answering node's clock basis, Unix epoch seconds: its wall
  clock adjusted by the anchor it reports (identity for ``server``/``local``). It
  is always present: the consumer derives the offset from its own round trip
  (:func:`hsync_common.clock.compute_clock_offset`), never from this value alone.
* ``reference`` — what anchors the answering node's clock, one of
  :class:`WireReference` or ``null`` ("I cannot vouch for my clock", so a consumer
  must not adopt it as a reference). ``local`` names a serving node whose own
  clock is the group basis: a consumer measures the round trip and adopts it only
  when the measured offset is within the chronological tie-break resolution. The
  wire vocabulary is its own type and does **not** include ``master``: that one
  names a *consumer* that adopted a peer's clock, never a value a node reports
  about itself.
* ``uncertainty_s`` / ``age_s`` — the answering node's own root distance and the
  age of that measurement. They are present exactly for the *measured* anchors
  (``ntp``, ``rendezvous``) and ``null`` for ``server``, ``local`` and for
  ``null``.

A consumer records the resulting offset with the *store* vocabulary
(:class:`hsync_common.clock.ClockSource`: ``MASTER`` when a slave adopts its group
reference, ``SERVER`` for the sync authority) — the two enums share their string
values, so the mapping is a value lookup — and adds the reported
``uncertainty_s`` to its own half round trip, so the root distance it keeps spans
the whole chain.

Consumers: ``hsync-server`` (serving, ``api/health.py``), ``hsync-client``
(p2p master serving in ``p2p_server.py``, probe in ``timesync.py``),
``hsync-android`` mirrors (``data/api/HsyncApi.kt``, ``p2p/P2PServer.kt``) and
the shared fixtures.
"""

import math
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import cast

__all__ = [
    "TimeSyncReply",
    "WireReference",
    "parse_time_sync_reply",
    "time_sync_reply_schema",
]


class WireReference(StrEnum):
    """What a ``/api/v1/time`` reply may name as the anchor of its own clock.

    Deliberately smaller than the store's vocabulary
    (:class:`hsync_common.clock.ClockSource`): ``master`` describes a *consumer*
    that adopted a peer's clock, so it is not a value a node can report about
    itself. ``local`` is the serving node's own clock when no external anchor is
    in force; it carries no measurement, because the consumer measures the round
    trip and checks the alignment itself. Making it its own type keeps that
    state unrepresentable instead of rejecting it at runtime. Every value matches
    ``ClockSource`` one-to-one, so a consumer maps a reply to the anchor it
    records without translation.

    Consumers: ``hsync-server`` (reports ``SERVER``), ``hsync-client``
    (``timesync``), the shared fixtures and the ``hsync-android`` mirror
    (``util/TimeSync.kt::TimeSync.Source`` / ``wireReference``).
    """

    SERVER = "server"
    LOCAL = "local"
    NTP = "ntp"
    RENDEZVOUS = "rendezvous"


# Anchors that carry a measurement of the answering node's own clock.
_MEASURED_SOURCES: frozenset[WireReference] = frozenset(
    {WireReference.NTP, WireReference.RENDEZVOUS}
)

_NUMERIC_TYPES = (int, float, str)


def _wire_seconds(raw: object, name: str) -> float | None:
    """Coerce a non-negative seconds field; ``None`` when absent.

    Raises ``ValueError`` for a present but unusable value: a malformed body
    must be rejected whole, never degraded to "field absent".
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, _NUMERIC_TYPES):
        raise ValueError(f"{name} is not numeric")
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} is not numeric") from exc
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} is not a finite non-negative number")
    return value


@dataclass(frozen=True)
class TimeSyncReply:
    """A validated ``/api/v1/time`` body (see the module docstring).

    Constructed by the serving side, where an inconsistent instance is a
    programming error and therefore raises; untrusted input goes through
    :func:`parse_time_sync_reply`, which returns ``None`` instead.
    """

    timestamp: float
    reference: WireReference | None = None
    uncertainty_s: float | None = None
    age_s: float | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.timestamp)):
            raise ValueError("timestamp must be a finite Unix epoch value")
        if self.reference is not None and not isinstance(self.reference, WireReference):
            # A store anchor (``ClockSource.MASTER``/``SERVER``) is a different
            # type: a node reports what anchors *its own* clock, never a
            # reference it adopted from a peer.
            raise TypeError(f"{self.reference!r} is not a wire reference")
        measured = self.reference in _MEASURED_SOURCES
        for name in ("uncertainty_s", "age_s"):
            value: float | None = getattr(self, name)
            if measured != (value is not None):
                raise ValueError(
                    f"{name} is required for a measured reference and forbidden otherwise"
                )
            if value is not None and (not math.isfinite(float(value)) or float(value) < 0.0):
                raise ValueError(f"{name} must be a finite non-negative number")

    def to_wire(self) -> dict[str, object]:
        """Return the JSON body served on ``/api/v1/time``."""
        return {
            "timestamp": self.timestamp,
            "reference": self.reference.value if self.reference is not None else None,
            "uncertainty_s": self.uncertainty_s,
            "age_s": self.age_s,
        }


def parse_time_sync_reply(payload: object) -> TimeSyncReply | None:
    """Validate a ``/api/v1/time`` body received over the wire.

    A malformed reply is discarded rather than interpreted, so a peer cannot
    smuggle a half-valid anchor into the mesh: the timestamp must be a finite
    number, ``reference`` one of :class:`WireReference` (or absent — ``master``
    is not a member, so a chained reference is rejected here), and the two
    measured fields present exactly for a measured anchor. Returns ``None`` when
    the payload is unusable.

    Consumers: ``hsync-client.timesync``, hsync-android mirrors, tests.
    """
    if not isinstance(payload, dict):
        return None
    data = cast("dict[str, object]", payload)

    raw_reference = data.get("reference")
    reference: WireReference | None
    if raw_reference is None:
        reference = None
    elif isinstance(raw_reference, str):
        try:
            reference = WireReference(raw_reference)
        except ValueError:
            return None
    else:
        return None

    try:
        timestamp = _wire_seconds(data.get("timestamp"), "timestamp")
        if timestamp is None:
            return None
        return TimeSyncReply(
            timestamp=timestamp,
            reference=reference,
            uncertainty_s=_wire_seconds(data.get("uncertainty_s"), "uncertainty_s"),
            age_s=_wire_seconds(data.get("age_s"), "age_s"),
        )
    except ValueError:
        return None


def time_sync_reply_schema() -> dict[str, object]:
    """JSON Schema (OpenAPI 3.1) of the ``/api/v1/time`` body.

    Derived from the model itself — the field names and the required keys come
    from :class:`TimeSyncReply`, the accepted ``reference`` values from
    :class:`WireReference` — so the published contract cannot drift from the
    parser. The serving projects attach it to their route instead of restating
    the body: ``hsync-server`` publishes it in the committed OpenAPI snapshot
    (``api/health.py::get_time``); a project without an OpenAPI surface (the
    aiohttp p2p master) documents the same body in
    ``hsync-common/docs/p2p-protocol.md``.

    Consumers: ``hsync-server``, the shared fixtures/tests.
    """
    return {
        "title": "TimeSyncReply",
        "description": (
            "The answering node's clock anchor: its clock basis, what anchors that "
            "clock, and the root distance and age of that measurement. "
            "`reference: local` means the serving node's own clock is the group basis; "
            "`reference: null` means the node has no basis and cannot be a reference."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": [field.name for field in fields(TimeSyncReply)],
        "properties": {
            "timestamp": {
                "type": "number",
                "description": (
                    "The answering node's clock basis, Unix epoch seconds: its wall "
                    "clock adjusted by the anchor it reports (identity for "
                    "'server'/'local')."
                ),
            },
            "reference": {
                "description": (
                    "What anchors the answering node's clock. 'master' is never a wire "
                    "value: a master reports the source behind its own clock."
                ),
                "oneOf": [
                    {
                        "type": "string",
                        "enum": [reference.value for reference in WireReference],
                    },
                    {"type": "null"},
                ],
            },
            "uncertainty_s": {
                "description": (
                    "Root distance of that measurement, in seconds: present exactly for "
                    "a measured reference ('ntp', 'rendezvous')."
                ),
                "anyOf": [{"type": "number", "minimum": 0.0}, {"type": "null"}],
            },
            "age_s": {
                "description": (
                    "Age of that measurement, in seconds: present exactly for a "
                    "measured reference ('ntp', 'rendezvous')."
                ),
                "anyOf": [{"type": "number", "minimum": 0.0}, {"type": "null"}],
            },
        },
    }
