# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Clock-offset measurement utilities shared by every HSYNC project.

HSYNC keeps the wall clock out of *causal* decisions (vector clocks, ADR-0022),
but the tie-break for a true concurrent divergence is chronological: the
``corrected_mtime`` of each version decides which content keeps the original
path and which one is preserved as a ``_conflicted_copy_`` (ADR-0023). For that
timestamp to be comparable across machines the local clock must be corrected by
the offset measured against a trusted reference:

* **Client-server mode** — the server/master is the time authority:
  :func:`measure_clock_offset` performs an NTP-like HTTP round-trip against the
  ``/api/v1/time`` endpoint (``compute_clock_offset`` is the shared math).

* **p2p / no-server startup** — :func:`measure_clock_offset_ntp_multi`
  probes a configurable list of public SNTP servers (UDP, RFC 4330) in order
  until one answers; the estimate is the median of several round-trips.

* **p2p behind a filter** — a network that blocks UDP/123 leaves the SNTP probe
  empty; the rendezvous ``ack`` (a TLS-pinned control-plane node the client
  already trusts, ADR-0034) echoes ``server_time`` on the same path that crosses
  the NAT, and the client derives a second-resolution offset from it. That
  establishes trust for a degraded host and never refines a better source
  (ADR-0055).

* **Offline / air-gapped** — every probe fails: the caller records offset 0 and
  logs a degraded-temporal-mode warning; synchronisation must proceed.

The measured offset (remote clock − local clock) is process-local and consumed
through the :class:`ClockOffsetStore` singleton: ``correct_mtime(mtime)``
returns ``mtime + offset`` (int). A recorded offset is **trusted** only when a
reference actually answered; a probe that found none records ``0`` and marks
the clock untrusted, because an unsynchronised host must not act as a time
authority (the election ranks it after a synchronised peer, and the
corrected-mtime tie-break falls back to content identity). Trust always carries
its provenance (:class:`ClockSource`): the store adopts a measurement only when
that anchor outranks the one in force, and revokes only the anchor the failing
source itself established. That single rule keeps a group on **one clock basis**
— every node follows the highest anchor it can reach (the sync server, then the
elected master, then an explicit SNTP source, then the rendezvous echo) — instead
of comparing timestamps measured against unrelated references. Measurements are
never persisted and never write the system clock. Wire-supplied
offsets/timestamps are *clamped* by :func:`clamp_wire_corrected_mtime` so a
far-future peer value cannot win every tie-break (conflict engineering).

Consumers: ``hsync-client`` (startup probing, mtime correction on
self-record/advertising), ``hsync-server`` (clamping of incoming upload
metadata), ``hsync-android`` (``TimeSync.kt`` mirror) and the shared fixtures.
"""

import math
import socket
import struct
import time
from enum import StrEnum
from statistics import median
from typing import Protocol

from .constants import (
    CORRECTED_MTIME_MAX_FUTURE_SKEW,
    NTP_DEFAULT_HOSTS,
    NTP_PORT,
    NTP_PROBES_PER_HOST,
    NTP_TIMEOUT_SECONDS,
)
from .endpoint import parse_host_port

# Seconds between NTP epoch (1900-01-01) and Unix epoch (1970-01-01).
_NTP_EPOCH_DELTA = 2_208_988_800

__all__ = [
    "CLOCK_OFFSET_MAX_AGE_SECONDS",
    "CLOCK_SOURCE_PRECEDENCE",
    "CLOCK_STEP_THRESHOLD_SECONDS",
    "ClockOffsetStore",
    "ClockSource",
    "HttpGet",
    "TimeResponse",
    "clamp_incoming_corrected_mtime",
    "clamp_incoming_raw_mtime",
    "clamp_wire_corrected_mtime",
    "compute_clock_offset",
    "correct_mtime",
    "measure_clock_offset",
    "measure_clock_offset_ntp",
    "measure_clock_offset_ntp_multi",
    "now_corrected",
    "offset_store",
    "parse_incoming_corrected_mtime",
    "parse_ntp_hosts",
    "parse_ntp_targets",
]


# ─────────────────────────────────────────────────────────────────────────────
# Offset math (shared by the HTTP and SNTP probes)
# ─────────────────────────────────────────────────────────────────────────────


def compute_clock_offset(t1: float, t2: float, t3: float) -> tuple[float, float]:
    """
    Compute the NTP-like clock offset and round-trip time.

    Args:
        t1: Local time immediately before the request.
        t2: Remote time reported by the peer (``/api/v1/time`` or SNTP).
        t3: Local time immediately after the response.

    Returns:
        Tuple ``(offset, rtt)`` in seconds. ``offset`` is positive when the
        remote clock is ahead of the local one.
    """
    rtt = t3 - t1
    offset = t2 - (t1 + rtt / 2)
    return offset, rtt


# ─────────────────────────────────────────────────────────────────────────────
# HTTP probe (server/master time authority, client-server mode)
# ─────────────────────────────────────────────────────────────────────────────


class TimeResponse(Protocol):
    """Minimal HTTP response shape required by :func:`measure_clock_offset`."""

    status_code: int

    def json(self) -> dict: ...


class HttpGet(Protocol):
    """Callable performing an HTTP GET (e.g. ``requests.get``)."""

    def __call__(self, url: str, **kwargs) -> TimeResponse: ...


def measure_clock_offset(
    time_url: str,
    *,
    http_get: HttpGet,
    headers: dict | None = None,
    verify: bool = True,
    timeout: float = 30,
) -> tuple[float, float] | None:
    """
    Measure the clock offset against a ``/api/v1/time`` endpoint.

    Performs a single round-trip GET using the injected ``http_get`` callable
    (so this module stays free of any HTTP dependency) and returns the
    estimated offset. Network errors are *not* caught here: the caller decides
    how to handle them (typically a debug log and offset 0).

    Args:
        time_url: Full URL of the time endpoint.
        http_get: Callable performing the GET (e.g. ``requests.get``).
        headers: Optional request headers.
        verify: TLS certificate verification flag passed to ``http_get``.
        timeout: Request timeout in seconds.

    Returns:
        Tuple ``(offset, rtt)`` in seconds, or ``None`` if the endpoint did
        not return HTTP 200 or the ``timestamp`` field was missing, not a
        finite number and not numeric-string coercible (a malformed payload
        must degrade the measurement, never crash the caller).
    """
    t1 = time.time()
    response = http_get(time_url, headers=headers or {}, verify=verify, timeout=timeout)
    t3 = time.time()

    if response.status_code != 200:
        return None

    raw_t2 = response.json().get("timestamp")
    if raw_t2 is None or isinstance(raw_t2, bool):
        # Missing key or JSON null/bool: no usable remote timestamp.
        return None
    try:
        t2 = float(raw_t2)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(t2):
        # json.loads accepts Infinity/NaN: a non-finite timestamp would
        # produce a meaningless offset.
        return None

    return compute_clock_offset(t1, t2, t3)


# ─────────────────────────────────────────────────────────────────────────────
# SNTP probe (UDP, RFC 4330 — p2p / no-server startup)
# ─────────────────────────────────────────────────────────────────────────────


def _split_ntp_entries(value: str | None) -> tuple[str, ...]:
    """Split a ``HSYNC_NTP_HOSTS`` CSV value into trimmed, non-blank entries."""
    if value is None:
        return ()
    return tuple(h.strip() for h in value.split(",") if h.strip())


def parse_ntp_hosts(value: str | None) -> tuple[str, ...]:
    """Parse the ``HSYNC_NTP_HOSTS`` CSV value into a non-empty raw-entry tuple.

    Entries are returned **verbatim** (``host``, ``host:port``, ``[IPv6]``,
    ``[IPv6]:port`` — no validation here): the canonical, validated form is
    :func:`parse_ntp_targets`. Empty/blank entries are skipped; ``None`` or an
    all-blank value returns the defaults from
    :data:`hsync_common.constants.NTP_DEFAULT_HOSTS`.
    Consumers: ``hsync-client`` (config layer), ``hsync-android`` mirror.
    """
    return _split_ntp_entries(value) or NTP_DEFAULT_HOSTS


def parse_ntp_targets(
    value: str | None, *, fallback_to_defaults: bool = True
) -> tuple[tuple[str, int], ...]:
    """Parse ``HSYNC_NTP_HOSTS`` into ``(host, port)`` targets.

    Each CSV entry is a ``HOST[:PORT]`` endpoint parsed by the shared
    :func:`hsync_common.endpoint.parse_host_port` SSOT: ``host`` (default SNTP
    port), ``host:port``, ``[IPv6]`` or ``[IPv6]:port``. Malformed entries
    (invalid port, invalid host, URL-like input) are dropped with their host;
    ``None``/blank falls back to the default hosts on the standard port.

    ``fallback_to_defaults=False`` removes that never-empty contract: an opt-in
    client passes it so a malformed explicit source yields **no** target instead
    of silently contacting the public default hosts.

    Consumers: ``hsync-client`` (``timesync`` probe), ``hsync-android``
    (``TimeSync.ntpTargets`` mirror) and the shared fixtures.
    """
    entries = parse_ntp_hosts(value) if fallback_to_defaults else _split_ntp_entries(value)
    targets: list[tuple[str, int]] = []
    for entry in entries:
        try:
            endpoint = parse_host_port(entry)
        except ValueError:
            continue
        targets.append((endpoint.host, endpoint.port or NTP_PORT))
    if not targets:
        if not fallback_to_defaults:
            return ()
        # Every entry carried a malformed endpoint: fall back to the defaults on
        # the standard port — the same never-empty contract as parse_ntp_hosts.
        return tuple((h, NTP_PORT) for h in NTP_DEFAULT_HOSTS)
    return tuple(targets)


def _unix_to_ntp64(unix_epoch: float) -> tuple[int, int]:
    """Convert Unix epoch seconds to the 64-bit NTP timestamp (whole, fraction)."""
    seconds = unix_epoch + _NTP_EPOCH_DELTA
    whole = int(seconds)
    fraction = int((seconds - whole) * (1 << 32))
    return whole & 0xFFFFFFFF, fraction & 0xFFFFFFFF


def _ntp64_to_unix(whole: int, fraction: int) -> float:
    """Convert a 64-bit NTP timestamp (whole, fraction) to Unix epoch seconds."""
    return (whole + fraction / (1 << 32)) - _NTP_EPOCH_DELTA


def _build_sntp_client_packet() -> bytes:
    """Build a 48-byte SNTP client request (version 4, client mode)."""
    whole, fraction = _unix_to_ntp64(time.time())
    # LI=0, VN=4, Mode=3 (client) = 0b00_100_011 = 0x23; transmit timestamp at
    # bytes 40-47 lets us match the response and compute the round-trip.
    return b"\x23" + b"\x00" * 39 + struct.pack("!II", whole, fraction)


def _parse_sntp_response(packet: bytes, t1: float, t4: float) -> tuple[float, float] | None:
    """Parse an SNTP server reply; return ``(offset, rtt)`` or ``None``.

    Rejects truncation, non-server replies (mode != 4) and stratum 0
    (Kiss-o'-Death): any unusable reply degrades the measurement to ``None``.
    """
    if len(packet) < 48:
        return None
    mode = packet[0] & 0x07
    stratum = packet[1]
    if mode != 4 or stratum == 0:
        return None
    t3_whole, t3_fraction = struct.unpack("!II", packet[40:48])
    t3 = _ntp64_to_unix(t3_whole, t3_fraction)
    if not math.isfinite(t3):
        return None
    return compute_clock_offset(t1, t3, t4)


def _sntp_probe_once(host: str, *, port: int, timeout: float) -> tuple[float, float] | None:
    """Perform one SNTP round-trip to *host*; returns ``(offset, rtt)`` or ``None``.

    The socket is *connected* before the exchange: the kernel then surfaces an
    ICMP port/host-unreachable as an immediate ``ECONNREFUSED`` instead of
    blocking ``recv`` for the whole timeout, so a dead endpoint fails fast
    (one refused probe costs ~0s, not *timeout* seconds), and datagrams from
    any other source are filtered out (no stray-packet spoofing of the clock).
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.connect((host, port))
            packet = _build_sntp_client_packet()
            t1 = time.time()
            sock.send(packet)
            reply = sock.recv(48)
            t4 = time.time()
    except OSError:
        # timeouts, refused/unreachable hosts, DNS failures: caller moves on.
        return None
    return _parse_sntp_response(reply, t1, t4)


def measure_clock_offset_ntp(
    host: str,
    *,
    port: int = NTP_PORT,
    timeout: float = NTP_TIMEOUT_SECONDS,
    probes: int = NTP_PROBES_PER_HOST,
) -> tuple[float, float] | None:
    """Measure the clock offset against a single SNTP server.

    Runs ``probes`` round-trips and returns the **median** offset so a single
    jittery reply cannot bias the estimate. The first successful probe is
    enough only when ``probes`` is 1; otherwise every reply must parse.

    Returns:
        Tuple ``(offset, rtt)`` in seconds (``offset`` positive when the
        remote clock is ahead of the local one), or ``None`` when the server
        is unreachable or every reply was unusable.
    """
    results: list[tuple[float, float]] = []
    for _ in range(max(1, probes)):
        probe = _sntp_probe_once(host, port=port, timeout=timeout)
        if probe is None:
            continue
        results.append(probe)
    if not results:
        return None
    return float(median(r[0] for r in results)), float(median(r[1] for r in results))


def measure_clock_offset_ntp_multi(
    hosts: tuple[str, ...] | tuple[tuple[str, int], ...] = NTP_DEFAULT_HOSTS,
    *,
    port: int = NTP_PORT,
    timeout: float = NTP_TIMEOUT_SECONDS,
    probes: int = NTP_PROBES_PER_HOST,
) -> tuple[float, float, str] | None:
    """Probe *hosts* in order until one answers; return ``(offset, rtt, host)``.

    Each entry may be a bare host (probed on *port*) or a ``(host, port)``
    pair (per-host port override). Returns ``None`` when every host fails
    (offline/air-gapped): the caller records offset 0 and logs degraded
    temporal-mode operation.
    """
    for entry in hosts:
        if isinstance(entry, tuple):
            host, host_port = entry
        else:
            host, host_port = entry, port
        result = measure_clock_offset_ntp(host, port=host_port, timeout=timeout, probes=probes)
        if result is not None:
            return result[0], result[1], host
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Process-local offset store & mtime correction
# ─────────────────────────────────────────────────────────────────────────────

# A measurement is a *reference* only while it is both recent and stable. These
# are the two bounds that make that claim checkable; ``hsync-android`` mirrors
# them in ``util/TimeSync.kt``.
# Live age beyond this invalidates trust: an offset measured an hour ago says
# nothing about a clock that a time daemon may have stepped since.
CLOCK_OFFSET_MAX_AGE_SECONDS = 3600.0
# Wall-clock movement that the monotonic clock did not see is a step (a manual
# change, a suspension/resume, a late NTP correction), not drift.
CLOCK_STEP_THRESHOLD_SECONDS = 2.0


class ClockSource(StrEnum):
    """What anchored a measurement, ranked weakest to strongest.

    A host records the anchor behind the offset it is using, so every later
    decision (adopt a better measurement, revoke a failed one) is made from
    provenance instead of from arrival order. Every member is a ``reference``
    value of the ``/api/v1/time`` reply except ``MASTER``: that one is the
    consumer-side label for "an elected peer anchors me" and never travels on
    the wire, because a master reports the source behind *its own* clock.
    ``LOCAL`` is the serving node's own clock when no external anchor is in
    force; it is a basis, not a measurement, so its absence of a reference does
    not expire.
    ``hsync-android`` mirrors this enum in ``util/TimeSync.kt::TimeSync.Source``.

    Consumers: ``hsync-client`` (``timesync``), ``hsync-android``
    (``TimeSync.kt`` mirror) and the shared fixtures. A serving node advertises
    the *wire* form instead (``hsync_common.models.time.WireReference``, the same
    anchors without ``MASTER``).
    """

    LOCAL = "local"
    RENDEZVOUS = "rendezvous"
    NTP = "ntp"
    MASTER = "master"
    SERVER = "server"

    @property
    def rank(self) -> int:
        """Precedence of this anchor (higher wins); see ``CLOCK_SOURCE_PRECEDENCE``."""
        return _CLOCK_SOURCE_RANKS[self]


# Ranked weakest to strongest: the trust chain a node descends. The serving
# node's local clock is the group basis when no external anchor exists; the
# sync server is authoritative by definition, an elected master is the group
# reference, explicit SNTP is a deployment anchor, and the rendezvous echo is
# coarse — it only ever establishes trust where none exists.
CLOCK_SOURCE_PRECEDENCE: tuple[ClockSource, ...] = (
    ClockSource.LOCAL,
    ClockSource.RENDEZVOUS,
    ClockSource.NTP,
    ClockSource.MASTER,
    ClockSource.SERVER,
)
_CLOCK_SOURCE_RANKS: dict[ClockSource, int] = {
    source: rank for rank, source in enumerate(CLOCK_SOURCE_PRECEDENCE)
}


class ClockOffsetStore:
    """Process-local holder of the measured clock offset (remote − local).

    Measured at startup (or handshake) and consumed through
    :meth:`correct_mtime` every time a local version is self-recorded or
    advertised. :meth:`begin_epoch` / :meth:`end_epoch` freeze the basis for
    one sync cycle so a late background measurement cannot mix clocks
    mid-cycle. The offset is never persisted: a stale value is harmless
    because it is re-measured on every process start.

    Three writers, one rule each:

    * :meth:`record_measured` — a trusted measurement arrives; it is adopted
      unless the anchor in force outranks it (equal rank refreshes).
    * :meth:`record_local_basis` — the serving node declares its own clock the
      group basis when no external anchor exists.
    * :meth:`record_untrusted` — no reference answered: the value keeps the
      local clock as-is and nothing may treat this host as a reference.
    * :meth:`revoke` — a source that had vouched no longer does: only the trust
      *it* established is dropped, so a better anchor survives a failing peer.

    Consumers: ``hsync-client`` (all three transport modes), ``hsync-server``
    (clamping reference), ``hsync-android`` (``TimeSync.kt`` mirror).
    """

    def __init__(self) -> None:
        self._offset: float | None = None
        self._trusted = False
        self._uncertainty = 0.0
        self._measured_monotonic: float | None = None
        # Provenance of the anchor in force; always ``None`` while untrusted.
        self._source: ClockSource | None = None
        # Wall/monotonic sample of the previous observation (step detection).
        self._last_wall: float | None = None
        self._last_monotonic: float | None = None
        self._epoch_active = False
        self._epoch_offset: float | None = None
        self._epoch_trusted = False
        self._epoch_uncertainty = 0.0
        self._epoch_source: ClockSource | None = None

    def _set(
        self,
        offset: float,
        *,
        trusted: bool,
        uncertainty: float,
        source: ClockSource | None,
    ) -> None:
        """Install a measurement (the only writer of the live state)."""
        self._offset = float(offset)
        self._trusted = bool(trusted)
        self._uncertainty = max(float(uncertainty), 0.0)
        self._measured_monotonic = time.monotonic()
        self._source = source if trusted else None
        self._last_wall = None
        self._last_monotonic = None

    def record_measured(
        self,
        offset: float,
        *,
        source: ClockSource,
        rtt: float | None = None,
        reference_uncertainty: float = 0.0,
    ) -> bool:
        """Record a trusted measurement unless a stronger anchor is in force.

        ``source`` is the anchor the measurement came from. The recorded
        uncertainty is the *root distance* of the chain — half of this hop's
        round-trip plus whatever ``reference_uncertainty`` the reference
        reported about its own measurement — so a chain of hops never looks
        tighter than its weakest link. Returns whether the measurement was
        adopted; ``False`` means the anchor in force outranks it and is kept.

        Consumers: ``hsync-client.timesync`` (every probe), ``hsync-android``
        (``TimeSync.kt`` mirror).
        """
        current = self.source() if self.is_trusted() else None
        if current is not None and source.rank < current.rank:
            return False
        hop = max(float(rtt), 0.0) / 2.0 if rtt else 0.0
        self._set(
            offset,
            trusted=True,
            uncertainty=hop + max(float(reference_uncertainty), 0.0),
            source=source,
        )
        return True

    def record_local_basis(self) -> None:
        """Install this node's own clock as the group's local basis.

        A serving node with no external anchor answers ``/api/v1/time`` with
        ``reference: local`` and lets each consumer measure it. The offset is
        zero because the basis *is* the local wall clock. There is no measurement
        to expire, so a role transition re-establishes the basis immediately.

        Consumers: ``hsync-client.timesync.maybe_refresh_clock_offset``,
        ``hsync-android`` (``TimeSync.recordLocalBasis`` mirror).
        """
        self._set(0.0, trusted=True, uncertainty=0.0, source=ClockSource.LOCAL)

    def record_untrusted(self, offset: float = 0.0) -> None:
        """Record that no reference answered: ``0`` keeps the local clock as-is.

        The host does not claim to know the true time, so nothing may treat it
        as a time authority, and every corrected mtime it would publish becomes
        ``0`` ("unknown").
        """
        self._set(offset, trusted=False, uncertainty=0.0, source=None)

    def revoke(self, source: ClockSource) -> bool:
        """Drop the anchor *source* established — and only that one.

        A peer that stops vouching for its clock invalidates the trust it
        granted, never a better anchor this host measured elsewhere. Returns
        whether a trust was dropped.

        Consumers: ``hsync-client.timesync`` (a master that no longer vouches, a
        failed probe).
        """
        if not self.is_trusted() or self.source() is not source:
            return False
        self._set(0.0, trusted=False, uncertainty=0.0, source=None)
        return True

    def begin_epoch(self) -> None:
        """Freeze the offset used by ``correct_mtime`` until :meth:`end_epoch`.

        A later write still updates the live measurement (so the next epoch
        sees it), but this epoch keeps a single basis. Consumer:
        ``hsync-client`` ``sync()`` — a background LAN NTP probe must not
        change ``corrected_mtime`` mid-cycle.
        """
        self._epoch_offset = self._offset
        self._epoch_trusted = self._trusted
        self._epoch_uncertainty = self._uncertainty
        self._epoch_source = self._source
        self._epoch_active = True

    def end_epoch(self) -> None:
        """Release the frozen epoch so ``correct_mtime`` follows the live offset."""
        self._epoch_active = False
        self._epoch_offset = None
        self._epoch_trusted = False
        self._epoch_uncertainty = 0.0
        self._epoch_source = None

    def get(self) -> float | None:
        """Return the stored offset (``None`` before any measurement)."""
        return self._offset

    def source(self) -> ClockSource | None:
        """Provenance of the anchor in force (``None`` when untrusted).

        Freezes with the epoch like :meth:`is_trusted`. Consumers:
        ``hsync-client.timesync`` (adoption and revocation decisions, the served
        ``/api/v1/time`` reply) and the ``hsync-android`` mirror.
        """
        return self._epoch_source if self._epoch_active else self._source

    def is_trusted(self) -> bool:
        """Whether a reference measured the offset currently in force.

        Trust is a *claim with a shelf life*: a measured offset holds only
        while it is younger than ``CLOCK_OFFSET_MAX_AGE_SECONDS``. The local
        basis is the exception: it is not a measurement against a remote
        reference, so it does not expire and only a detected clock step
        revokes it.

        Consumers: ``hsync-client`` (advertisement and the corrected-mtime
        tie-break), ``hsync-android`` (``TimeSync.kt`` mirror).
        ``None``/``trusted=False``/expired means degraded temporal mode.
        """
        trusted = self._epoch_trusted if self._epoch_active else self._trusted
        if not trusted:
            return False
        source = self._epoch_source if self._epoch_active else self._source
        if source is ClockSource.LOCAL:
            return True
        return self.age() <= CLOCK_OFFSET_MAX_AGE_SECONDS

    def age(self) -> float:
        """Seconds since the offset in force was measured (``inf`` if never)."""
        measured = self._measured_monotonic
        if measured is None:
            return float("inf")
        return max(time.monotonic() - measured, 0.0)

    def uncertainty(self) -> float:
        """Root distance of the offset in force, in seconds.

        The chronological tie-break may only rank two versions whose
        timestamps differ by more than the combined uncertainty; inside it,
        the deterministic content tie-break decides (ADR-0055). Zero while
        untrusted: an unmeasured clock claims no precision.
        """
        if self._epoch_active:
            return self._epoch_uncertainty if self._epoch_trusted else 0.0
        return self._uncertainty if self._trusted else 0.0

    def observe(self) -> bool:
        """Sample the wall/monotonic pair and report a clock step.

        A wall clock that moves while the monotonic clock does not (or moves
        by a different amount) has been stepped, which invalidates any measured
        offset: the store revokes trust and returns True exactly on the call
        that detected it. ``now_corrected`` calls this on every sample it
        takes, so a step is never silently kept; the caller that sees True
        (the p2p maintenance tick, which then re-probes) logs it.
        """
        wall = time.time()
        monotonic = time.monotonic()
        previous = (self._last_wall, self._last_monotonic)
        self._last_wall, self._last_monotonic = wall, monotonic
        if previous[0] is None or previous[1] is None:
            return False
        wall_delta = wall - previous[0]
        monotonic_delta = monotonic - previous[1]
        if abs(wall_delta - monotonic_delta) <= CLOCK_STEP_THRESHOLD_SECONDS:
            return False
        self._trusted = False
        self._uncertainty = 0.0
        self._measured_monotonic = None
        self._source = None
        return True

    def clear(self) -> None:
        """Forget the stored offset and its trust (tests and mode switches)."""
        self._offset = None
        self._trusted = False
        self._uncertainty = 0.0
        self._measured_monotonic = None
        self._source = None
        self._last_wall = None
        self._last_monotonic = None
        self.end_epoch()

    def correct_mtime(self, mtime: int | float) -> int:
        """Return ``mtime + offset`` as int (raw ``mtime`` when unresolved)."""
        value = int(mtime)  # bool would collapse to 0/1; callers pass mtimes
        offset = self._epoch_offset if self._epoch_active else self._offset
        if offset is not None:
            return value + int(offset)
        return value

    def uncorrect_mtime(self, corrected_mtime: int | float) -> int:
        """Return ``corrected_mtime - offset`` as int (inverse of correct_mtime).

        A wire-supplied value is an ADR-0023 *corrected* time; writing it into
        the local filesystem requires the local raw clock, otherwise the next
        :func:`correct_mtime` re-adds the offset and the file stays divergent.
        """
        value = int(corrected_mtime)
        offset = self._epoch_offset if self._epoch_active else self._offset
        if offset is not None:
            return value - int(offset)
        return value


# Module-level singleton: one measurement per process, shared by every module
# that corrects timestamps (mirrored as a singleton in Android's TimeSync.kt).
offset_store = ClockOffsetStore()


def correct_mtime(mtime: int | float) -> int:
    """Correct *mtime* by the process offset (identity when unresolved).

    Consumers: ``hsync-client`` (``sync_state`` self-record, upload/listings
    version metadata), ``hsync-android`` mirror.
    """
    return offset_store.correct_mtime(mtime)


def uncorrect_mtime(corrected_mtime: int | float) -> int:
    """Convert a wire-supplied corrected mtime back to the local raw clock.

    Inverse of :func:`correct_mtime`. Consumers: ``hsync-client`` (adopting a
    peer's corrected mtime onto the local filesystem), ``hsync-client`` LAN
    master PATCH handler, ``hsync-android`` mirror.
    """
    return offset_store.uncorrect_mtime(corrected_mtime)


def now_corrected() -> float:
    """Current local time corrected by the process offset (clamping reference).

    The receiver-side guard of ADR-0023 measures a peer-supplied
    ``corrected_mtime`` against this reference: a value farther than
    ``CORRECTED_MTIME_MAX_FUTURE_SKEW`` in the future is clamped instead of
    being allowed to win every tie-break.

    Consumers: ``hsync-server`` (upload/delta-apply arbitration metadata),
    ``hsync-client`` (LAN master upload arbitration, remote decode),
    ``hsync-android`` (``TimeSync.kt`` mirror).
    """
    offset_store.observe()
    return offset_store.correct_mtime(time.time())


# ─────────────────────────────────────────────────────────────────────────────
# Wire-side clamping (conflict engineering)
# ─────────────────────────────────────────────────────────────────────────────


def clamp_wire_corrected_mtime(value: float, now_corrected: float) -> float:
    """Clamp a peer-supplied ``corrected_mtime`` to a sane upper bound.

    A far-future value announced by a malicious or wildly mis-set peer would
    win every mtime tie-break; values beyond ``now_corrected +
    CORRECTED_MTIME_MAX_FUTURE_SKEW`` are clamped to exactly that bound (never
    rejected, so the field still participates in comparisons).

    Consumers: ``hsync-server`` (upload arbitration metadata), ``hsync-client``
    (remote decode), ``hsync-android`` (``TimeSync.kt`` mirror).
    """
    return min(value, now_corrected + CORRECTED_MTIME_MAX_FUTURE_SKEW)


def clamp_incoming_corrected_mtime(value: float) -> float:
    """Clamp an incoming corrected mtime against this process's reference.

    Thin convenience wrapper over :func:`clamp_wire_corrected_mtime` that
    pins the reference to the local corrected clock
    (:func:`now_corrected`): the ADR-0023 receiver-side guard shared by every
    consuming hub (server upload/delta-apply, LAN master upload, client
    remote decode). A value of ``0`` (unknown) passes through unchanged.

    Consumers: ``hsync-server``, ``hsync-client``, ``hsync-android`` mirror.
    """
    if value <= 0:
        return 0.0
    return clamp_wire_corrected_mtime(value, now_corrected())


def parse_incoming_corrected_mtime(value: object) -> int:
    """Decode, validate and clamp a peer-supplied corrected mtime (ADR-0023).

    A missing, boolean, non-numeric or non-positive value means "unknown" (0),
    which the causal matrix treats as the deterministic hash fallback. Every
    remaining value goes through the receiver-side future clamp, so all wire
    consumers apply the same guard. Consumers: ``hsync-server`` (upload and
    delta apply) and ``hsync-client`` (remote listing, upload, rename).
    """
    if value is None or isinstance(value, bool):
        return 0
    try:
        parsed = float(value)  # int/float/numeric string
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(parsed) or parsed <= 0:
        return 0
    return int(clamp_incoming_corrected_mtime(parsed))


def clamp_incoming_raw_mtime(value: float, now: float | None = None) -> float:
    """Clamp a peer-supplied *raw* filesystem mtime to a sane upper bound.

    Sibling of :func:`clamp_incoming_corrected_mtime` for the uncorrected mtime
    a peer advertises alongside the content (the ``os.utime`` apply sites): a
    far-future value must not win every mtime tie-break (ADR-0023). ``now``
    defaults to the local wall clock; unlike the corrected-mtime helper there is
    no ``0`` pass-through — callers decide whether an unknown mtime applies.

    Consumers: ``hsync-client`` LAN apply paths (rename, upload finalize,
    delta apply).
    """
    reference = time.time() if now is None else now
    return min(value, reference + CORRECTED_MTIME_MAX_FUTURE_SKEW)
