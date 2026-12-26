# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Structured UI-event contract emitted by the client over ``--events-json-fd``.

This is the single source of truth for the JSON-Lines status channel every
front-end consumes instead of parsing log wording.
Each line on the events fd is one JSON object validated against this schema:
a ``schema_version``, an ISO-8601 ``ts``, an ``event`` discriminator and a flat
set of optional payload fields (only the ones relevant to the event are set).

The mapping is 1:1 with the signals the Desktop ``engine`` exposes, so the GUI
consumes structured events instead of matching log wording. The text log stays
purely diagnostic.

Each per-file status burst is bracketed by one of two marker pairs:
``comparison_start`` / ``comparison_end`` around a comparison (``producer`` is
``preview`` for the comparison a front-end requested or ``serving`` for the
classification pass of the device that serves the share), and
``sync_plan_start`` / ``sync_plan_end`` around the transfer queue of an applied
cycle. A consumer therefore never has to infer the end of a burst, and neither a
serving pass nor an applied queue can confirm a pending sync (only a preview
comparison does). Every row emitted inside a comparison carries its
``comparison_id`` (and applied-queue rows carry ``plan_id``), so a consumer
attributes or discards a row by identity instead of by the current mode. A
serving pass also carries one ``device_status`` row per live device, so a
consumer reports a per-device verdict (worst case plus attribution) instead of a
union that hides which device lags.

One fact per event: the link state (``status``) and the data-movement phase
(``activity``) are independent axes, published by independent transitions. A
link stays ``connected`` while a cycle moves bytes and returns to being idle, so
a consumer never derives one axis from the other and no publisher can overwrite
the other's state.

A preview additionally reports the two facts only the client knows:
``preview_skipped`` (deletions the policy drops before they reach the stream) and
``preview_warning`` (a plan the mass-deletion guard will pause). A front-end
never infers either: a plan with no ``to_delete`` row can mean "nothing to delete"
or "deletions kept", and the two need different wording.

An empty directory is synchronised as its internal ``.hsynckeep`` sentinel, which
never reaches this stream (it is not user content): ``dir_status`` carries the
directory's own verdict under its bucket-relative path instead, so a front-end
renders the folder row's own verdict.

Every ``file_status`` verdict carries ``synced_at``: the moment this device last
agreed on the path's shared version (epoch seconds, from the client's causal
state store), or ``0`` when it holds no such agreement yet. The engine owns that
fact; a front-end renders it and never dates a row with its own clock, so "last
synced" survives a restart and cannot claim a sync the store does not remember.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, NotRequired, TypedDict

from hsync_common.time_utils import utc_now_iso

__all__ = [
    "EVENTS_SCHEMA_VERSION",
    "UiEventDict",
    "UiEventName",
    "WarningReason",
    "WarningSource",
    "applied_total",
    "build_event",
    "parse_event_line",
    "serialize_event",
]

# The only accepted event schema version. A mismatching value is rejected
# outright instead of being interpreted.
EVENTS_SCHEMA_VERSION = 4


class UiEventName(StrEnum):
    """Discriminator for a structured UI event (1:1 with Desktop signals)."""

    status = "status"  # link state: disconnected|connecting|connected|waiting|error
    # Data-movement phase: syncing|idle. Published around every sync cycle in
    # every mode (remote, p2p lan, p2p rendezvous) and orthogonal to ``status``.
    activity = "activity"
    ready = "ready"  # startup validation passed; the engine is entering its run loop
    # A temporary-sharing creator has finished starting its serving stack: the
    # listener, watcher and discovery are ready, so the advertised invite
    # coordinates (CID + serving certificate fingerprint) are live. Distinct from
    # ``ready``, which only says startup validation passed.
    temporary_host_ready = "temporary_host_ready"
    peers = "peers"  # client presence changed (connected / total clients in the share)
    role = "role"  # this client became master / client
    bucket = "bucket"  # bucket name detected
    group = "group"  # p2p group name detected
    rendezvous = "rendezvous"  # active rendezvous plan(s) ("mdns" | "mdns+rendezvous") at startup
    session = "session"  # session CID established
    server = "server"  # server / master URL detected
    transfer = "transfer"  # a file was downloaded / uploaded / deleted
    rename = "rename"  # a file or directory was renamed
    dir_created = "dir_created"  # a directory was created
    # An empty directory is synchronised as its internal ``.hsynckeep`` sentinel,
    # which never becomes a file row: this reports the directory itself, under
    # its bucket-relative path (state: synced|to_upload|to_download|to_delete),
    # so a front-end renders the folder row's own verdict.
    dir_status = "dir_status"
    progress = "progress"  # in-flight transfer progress (op: download|upload)
    # a full sync cycle finished; carries the per-action counters
    # (downloaded/uploaded/deleted/renamed/skipped/failed/conflicts)
    sync_complete = "sync_complete"
    folder_size = "folder_size"  # local bytes + sync-set total (aggregate, per cycle)
    error = "error"  # generic error
    # A non-fatal condition the user must eventually see (a degraded watcher, an
    # unreachable rendezvous). Distinct from ``error``: the run continues, so the
    # front-end surfaces it as a warning and must not treat it as a failure.
    # ``message`` is the publisher's English diagnostic sentence; ``source`` and
    # ``reason`` (see WarningSource / WarningReason) are what a front-end
    # localizes, so they are required.
    warning = "warning"
    # The condition a previous ``warning`` reported no longer holds (same
    # ``source``): the front-end retracts it, so it never reports a problem that
    # is gone. A warning is a state, and this is its other edge.
    warning_cleared = "warning_cleared"
    auth_error = "auth_error"  # authentication error (invalid/missing API key)
    path_not_found = "path_not_found"  # shared path does not exist
    master_conflict = "master_conflict"  # master conflict / takeover
    no_master = "no_master"  # no master elected (all peers never-master)
    no_peers = "no_peers"  # a p2p one-shot aborted: no peer discovered
    # One comparison burst, tagged with an engine-local ``comparison_id`` and a
    # ``producer`` (preview|serving). Replaces the old producer-less preview and
    # status-pass pairs so a consumer can attribute or discard a whole burst.
    comparison_start = "comparison_start"  # comparison burst started
    comparison_end = "comparison_end"  # comparison burst ended (see outcome)
    # Authoritative p2p roster. Server mode keeps the scalar ``peers`` event.
    group_presence = "group_presence"
    # The transfer queue of an applied cycle, announced once the plan is final and
    # before the first transfer. Emitted by hsync-client for hsync-desktop, so a
    # cycle with no preview (periodic resync, reconnect catch-up, one-shot) still
    # lists its rows at plan time; it is not a preview and never confirms a sync.
    sync_plan_start = "sync_plan_start"  # applied-cycle transfer queue started
    sync_plan_end = "sync_plan_end"  # applied-cycle transfer queue ended
    # One row per live device inside a serving pass: what that device still
    # lacks (pending_there), what it holds and the share does not (pending_here)
    # and how many identities it published (held). The serving device renders a
    # per-device verdict from these instead of a single union aggregate.
    device_status = "device_status"
    # The preview plan the front-end cannot derive by itself: deletions the
    # configured policy drops before they reach the event stream (reason=
    # "deletion_policy", count, size) and a plan the mass-deletion guard will
    # pause (reason="mass_delete_guard", deletes, local).
    preview_skipped = "preview_skipped"
    preview_warning = "preview_warning"
    file_status = "file_status"  # per-file status (synced/to_*) in any bracketed burst
    rename_status = "rename_status"  # preview rename status
    # ── LAN security ─────────────────────────────────────────────────
    fingerprint_changed = "fingerprint_changed"  # pinned master cert changed (TOFU)
    auth_required = "auth_required"  # a shared LAN key is required but missing
    pairing_needed = "pairing_needed"  # an explicit trust confirmation is required
    duplicate_identity = "duplicate_identity"  # two live hosts present the same device ID
    # ── Transfer resilience ─────────────────────────────────────────
    transfer_failed = "transfer_failed"  # a file transfer gave up after retries
    # An attempt that ended because the source no longer holds the version its
    # listing described. The path is retried once the writer settles, so the
    # row ends here without becoming a failure. A serving device reports it with
    # op=upload when the file changed under a serve: the device being served
    # fetches the new version by itself.
    transfer_deferred = "transfer_deferred"
    # ── Mass-deletion guard ─────────────────────────────────────────
    sync_paused = "sync_paused"  # a safety guard paused part of a sync cycle
    # ── Conflict resolution ─────────────────────────────────────────
    conflict_resolved = (
        "conflict_resolved"  # both sides diverged; master won, local saved as conflicted copy
    )
    # ── Inbound path security ───────────────────────────────────────
    security_rejected = "security_rejected"  # unsafe remote path rejected


class ConnectionErrorCode(StrEnum):
    """Stable transport-failure reason attached to an ``error`` event.

    Sent with ``reason="connection"``; the client classifies the failure where the
    exception is still available so a front-end can show a localized, non-technical
    reason instead of the raw exception. Additive on the UI event stream: a reader
    that does not know the field ignores it.
    """

    dns = "dns"
    refused = "refused"
    timeout = "timeout"
    tls = "tls"
    unreachable = "unreachable"
    proxy = "proxy"
    unknown = "unknown"


class WarningSource(StrEnum):
    """Subsystem that reported a ``warning`` (stable id, never a sentence).

    A front-end keys its dedup, its notification category and its retraction on
    it, and it is what makes ``(source, reason)`` unique: a rendezvous identity
    refusal and a peer one share the ``tofu_first_use`` reason but not the
    wording, because only the source says which endpoint must be verified.

    Consumers: hsync-client (publisher), hsync-desktop (localized banner).
    """

    watcher = "watcher"
    clock = "clock"
    rendezvous = "rendezvous"
    upnp = "upnp"
    relay = "relay"
    p2p_quic = "p2p_quic"
    network = "network"
    path = "path"
    names = "names"
    case_conflict = "case-conflict"
    storage = "storage"
    sync = "sync"
    scan = "scan"
    events = "events"
    upload = "upload"
    server = "server"
    peer = "peer"


class WarningReason(StrEnum):
    """Why a ``warning`` was raised: the case class a front-end localizes.

    ``message`` stays the client's English diagnostic sentence; this value is
    what lets a consumer say the same fact in the user's language, so every
    distinct cause has its own member (a cause with two different texts, or one
    reason reused for two causes, would make that impossible).

    Consumers: hsync-client (publisher), hsync-desktop (localized banner).
    """

    # ── File watcher ─────────────────────────────────────────────────────
    polling_fallback = "polling_fallback"  # degraded, cause not classified
    inotify_watches_exceeded = "inotify_watches_exceeded"  # over the limit now
    inotify_watches_near = "inotify_watches_near"  # close to the limit
    inotify_instances = "inotify_instances"  # instances exhausted (Errno 24)
    fd_exhaustion = "fd_exhaustion"  # open-file limit reached
    # ── Clock ────────────────────────────────────────────────────────────
    clock_unanchored = "clock_unanchored"  # no source vouched for the time
    clock_mismatch = "clock_mismatch"  # the peer-aligned basis is out of tolerance
    clock_skew = "clock_skew"  # the system clock moved during the run
    # ── Rendezvous ───────────────────────────────────────────────────────
    rendezvous_unreachable = "rendezvous_unreachable"  # consecutive failures
    rendezvous_untrusted = "rendezvous_untrusted"  # identity changed, refused
    rendezvous_token_required = "rendezvous_token_required"  # bucket gated
    # ── NAT traversal ────────────────────────────────────────────────────
    upnp_no_gateway = "upnp_no_gateway"  # no IGD to map a port on
    upnp_refused = "upnp_refused"  # the router refused the mapping
    relay_unavailable = "relay_unavailable"  # no direct path and no relay
    direct_unavailable = "direct_unavailable"  # relayed, but the session works
    # ── Network ──────────────────────────────────────────────────────────
    network_offline = "network_offline"  # no route to any network
    # ── Shared folder ────────────────────────────────────────────────────
    folder_missing = "folder_missing"  # the folder root is not accessible
    folder_marker_missing = "folder_marker_missing"  # no .hsyncfolder marker
    # ── Names ────────────────────────────────────────────────────────────
    invalid_names = "invalid_names"  # names outside the shared policy
    case_conflict = "case-conflict"  # names differing only by letter case
    # ── Resources ────────────────────────────────────────────────────────
    disk_reserve = "disk_reserve"  # free space below the configured reserve
    # ── Sync engine ──────────────────────────────────────────────────────
    safety_net_stalled = "safety_net_stalled"  # periodic resync not recovering
    # ── Trust ────────────────────────────────────────────────────────────
    tofu_first_use = "tofu_first_use"  # identity accepted on first use
    # ── Transient ────────────────────────────────────────────────────────
    scan_unreadable = "scan_unreadable"  # files unreadable during a scan
    events_dropped = "events_dropped"  # real-time changes queued too fast
    upload_changing = "upload_changing"  # a file kept changing while sent


class UiEventDict(TypedDict):
    """Type-safe shape of a single serialized UI event line."""

    schema_version: int
    ts: str
    event: str
    # ── optional payload (only the fields relevant to ``event`` are present) ──
    status: NotRequired[str]  # status event: the link state (see UiEventName.status)
    activity: NotRequired[str]  # activity event: syncing|idle (see UiEventName.activity)
    connected: NotRequired[int]  # peers event: clients currently connected (self included)
    is_master: NotRequired[bool]
    # ``sync_complete`` on an upload-only p2p cycle: devices that will receive the
    # files (the master always does) and devices that ignore them because they
    # are upload-only themselves. Absent when the direction is not upload-only.
    send_accepted: NotRequired[int]
    send_ignored: NotRequired[int]
    bucket: NotRequired[str]
    group: NotRequired[str]
    cid: NotRequired[str]
    url: NotRequired[str]
    op: NotRequired[str]  # transfer/progress direction: download|upload|...
    file: NotRequired[str]
    size: NotRequired[int]
    # transfer_deferred: how many deferrals the path is in a row, and the window
    # (seconds) it is parked for. Both are the client's own facts, so a
    # front-end states the wait instead of inferring it.
    attempts: NotRequired[int]
    retry_in: NotRequired[float]
    src: NotRequired[str]
    dst: NotRequired[str]
    # dir_created (absolute local directory), dir_status (bucket-relative
    # directory), path_not_found (shared path).
    path: NotRequired[str]
    transferred: NotRequired[int]
    total: NotRequired[int]  # peers event (clients in the share) / progress event (bytes)
    message: NotRequired[str]
    conflict_type: NotRequired[str]
    peer_cid: NotRequired[str]
    peer_name: NotRequired[str]  # last known name of ``peer_cid``
    peer_address: NotRequired[str]
    # file_status / dir_status verdict: synced|to_upload|to_download|to_delete.
    # ``to_delete`` is a removal on this device (this device's trash covers it);
    # ``to_delete_remote`` is the copy this run deletes on the other side (a
    # proven local deletion, never restorable from this device).
    # A one-way device adds its direction-excluded verdicts, which are diagnostic
    # only (never planned, never counted as pending):
    #   to_download_blocked — peer-only item an upload-only device will not pull;
    #   to_upload_blocked   — local-only item a download-only device will not send.
    state: NotRequired[str]
    elapsed: NotRequired[int]
    fingerprint: NotRequired[str]
    # fingerprint_changed / pairing_needed: "master" | "rendezvous" | "server"
    scope: NotRequired[str]
    conflict_copy: NotRequired[str]  # path of the preserved local copy (conflict_resolved)
    winner: NotRequired[str]  # which side won: "remote" (master) or "local"
    source_cid: NotRequired[str]  # verified peer source for a successful full-file transfer
    # A transfer attempt identity; progress and its terminal event carry the same
    # value so retries or parallel same-path attempts never overwrite each other.
    transfer_id: NotRequired[str]
    # comparison_start / comparison_end and every row emitted inside the burst.
    comparison_id: NotRequired[str]
    producer: NotRequired[str]  # comparison producer: preview|serving
    group_generation: NotRequired[int]  # P2P roster generation at comparison start
    authority_instance: NotRequired[str]  # P2P serving stint at comparison start
    outcome: NotRequired[str]  # comparison_end: complete|awaiting_inventory|...
    published: NotRequired[int]  # comparison_start/end: committed remote inventories
    missing_cids: NotRequired[list[str]]  # comparison_start/end: expected publishers missing
    # group_presence: the serialized GroupPresence payload and the observer's
    # own CID (local identity, never part of the authoritative wire snapshot).
    presence: NotRequired[dict]
    self_cid: NotRequired[str]
    # Applied-cycle transfer queue identity; rows emitted inside the queue carry it.
    plan_id: NotRequired[str]
    # device_status: False for a send-only device, which never fetches anything.
    receives: NotRequired[bool]
    # device_status inventory axis.
    inventory_state: NotRequired[str]
    connection: NotRequired[str]
    # warning / warning_cleared: the subsystem that reported the condition (a
    # ``WarningSource`` member). The front-end keys its dedup, its notification
    # category and its retraction on it, so it is an identifier, never a
    # user-facing sentence.
    source: NotRequired[str]
    # warning: how much of a bounded resource the condition needs versus the
    # maximum in force (inotify watches, open descriptors). Numbers, not text, so
    # a front-end can localize "needs N, limit M" and name the right remedy.
    needed: NotRequired[int]
    limit: NotRequired[int]
    # warning: the cause, as a ``WarningReason`` member — a case class, never
    # text. ``message`` stays the publisher's English diagnostic sentence, which
    # a consumer logs; the reason is what it localizes.
    # sync_paused: human-readable guard reason.
    reason: NotRequired[str]
    # warning: the condition heals itself (dropped real-time events, a file that
    # kept changing, unreadable files recovered by the next scan). A front-end
    # shows it as an auto-hiding notice instead of a persistent problem and
    # raises no OS notification, because the user cannot act on it.
    transient: NotRequired[bool]
    # warning: the port a NAT mapping could not open (upnp).
    port: NotRequired[int]
    # error (reason="connection"): stable transport-failure code, see
    # ConnectionErrorCode. Additive; absent from older clients.
    code: NotRequired[str]
    # device_status: the device's backlog against the share it is compared with.
    pending_here: NotRequired[int]  # identities the device holds, missing here
    pending_there: NotRequired[int]  # local identities the device does not hold
    held: NotRequired[int]  # identities the device published
    # file_status: how many live devices hold this identity out of ``devices``.
    holders: NotRequired[int]
    # file_status: when this device last agreed on the path's shared version
    # (epoch seconds, from the state store; ``0`` = no agreement recorded yet).
    # Required on that event: a front-end dates the row with it, never with its
    # own clock.
    synced_at: NotRequired[int]
    # file_status: live devices the file concerns, i.e. every compared device but
    # the send-only ones that do not hold it.
    devices: NotRequired[int]
    # comparison_end (serving, awaiting_inventory): connected devices that must be
    # compared and how many had published their inventory when the pass closed.
    expected: NotRequired[int]
    # preview_skipped: actions the plan dropped before emitting them.
    count: NotRequired[int]
    deletes: NotRequired[int]  # sync_paused: deletions blocked this cycle
    # sync_paused / preview_warning: the guard's population. With ``side="local"``
    # the local files of this device; with ``side="remote"`` the files this folder
    # tracks (merge bases) whose deletion would be sent to the other devices.
    local: NotRequired[int]
    # sync_paused / preview_warning: which deletions the mass-deletion guard
    # held, so a front-end says where they would otherwise have happened.
    #   local  — deletions on this device (the incoming phase);
    #   remote — deletions this device would send to the other devices
    #            (offline-detected removals, or an emptied local folder).
    side: NotRequired[str]
    local_bytes: NotRequired[int]  # folder_size: files present on this device
    total_bytes: NotRequired[int]  # folder_size: remote listing + local-only files
    plan: NotRequired[str]  # rendezvous event: "mdns" | "mdns+rendezvous"
    rendezvous: NotRequired[str]  # rendezvous event: rendezvous host (empty without one)
    # sync_complete: what the cycle applied, reported by the engine itself (a
    # rename or delete moves no bytes, so the byte-transfer events cannot
    # describe the outcome).
    downloaded: NotRequired[int]
    uploaded: NotRequired[int]
    deleted: NotRequired[int]
    renamed: NotRequired[int]
    skipped: NotRequired[int]
    failed: NotRequired[int]
    conflicts: NotRequired[int]


_APPLIED_COUNTERS = ("downloaded", "uploaded", "deleted", "renamed")


def applied_total(counters: Mapping[str, object]) -> int:
    """Actions a cycle applied, from a ``sync_complete`` payload.

    Sums ``downloaded``, ``uploaded``, ``deleted`` and ``renamed`` (a rename or
    delete moves no bytes, so transfer events alone understate the outcome).
    A missing, ``None`` or non-integer counter counts as 0 and a negative one is
    clamped to 0, so a malformed payload never raises.
    """
    return sum(
        max(value, 0)
        for key in _APPLIED_COUNTERS
        if isinstance(value := counters.get(key), int) and not isinstance(value, bool)
    )


# Payload keys an event cannot be emitted without. ``build_event`` drops ``None``
# values, so without this a producer that forgot one would publish a partial
# event and every consumer would have to guess what the silence means.
_REQUIRED_PAYLOAD: dict[UiEventName, tuple[str, ...]] = {
    UiEventName.file_status: ("state", "file", "synced_at"),
    UiEventName.comparison_start: ("comparison_id", "producer"),
    UiEventName.comparison_end: ("comparison_id", "producer", "outcome"),
    UiEventName.group_presence: ("presence",),
    # The invite must name the exact serving identity: without both coordinates a
    # front-end could publish an invite that does not match the live certificate.
    UiEventName.temporary_host_ready: ("cid", "fingerprint"),
    # The guard's side decides the wording a front-end shows: a local pause and a
    # remote pause say different things, so the publisher must state it.
    UiEventName.sync_paused: ("reason", "deletes", "local", "side"),
    UiEventName.preview_warning: ("reason", "deletes", "local", "side"),
    # A warning without its cause cannot be localized: the front-end would have
    # to read the English sentence, which is exactly what the reason replaces.
    UiEventName.warning: ("source", "reason"),
    # A deferral names the file it will retry and the wait it was parked for, so
    # a front-end neither guesses the row's outcome nor derives the window.
    UiEventName.transfer_deferred: ("op", "file", "attempts", "retry_in"),
}

# The accepted warning vocabulary as plain values, so a payload that carries the
# strings (not the enum members) is validated just the same.
_WARNING_SOURCE_VALUES = frozenset(member.value for member in WarningSource)
_WARNING_REASON_VALUES = frozenset(member.value for member in WarningReason)


def _check_warning_vocabulary(event: dict[str, Any]) -> None:
    """Reject a ``warning`` whose source or reason is outside the vocabulary.

    The two enums are the contract a front-end localizes from, so an unknown
    value would reach it as a condition it cannot name. It is rejected at the
    publisher instead of degrading to the English sentence downstream.
    """
    source = event.get("source")
    reason = event.get("reason")
    if source not in _WARNING_SOURCE_VALUES:
        raise ValueError(f"warning event has an unknown source: {source!r}")
    if reason not in _WARNING_REASON_VALUES:
        raise ValueError(f"warning event has an unknown reason: {reason!r}")


def build_event(
    event: UiEventName | str,
    *,
    ts: str | None = None,
    **payload: Any,
) -> UiEventDict:
    """Assemble a versioned event dict, dropping ``None`` payload values.

    Args:
        event: The event discriminator (enum member or its string value).
        ts: ISO-8601 timestamp; the current UTC time is used when omitted.
        **payload: Event-specific fields (see :class:`UiEventDict`).

    Raises:
        ValueError: an event missing a field it cannot be emitted without (see
            :data:`_REQUIRED_PAYLOAD`).
    """
    out: dict[str, Any] = {
        "schema_version": EVENTS_SCHEMA_VERSION,
        "ts": ts or utc_now_iso(),
        "event": str(event),
    }
    out.update({k: v for k, v in payload.items() if v is not None})
    try:
        name: UiEventName | None = UiEventName(event)
    except ValueError:
        name = None
    missing = [key for key in _REQUIRED_PAYLOAD.get(name, ()) if key not in out] if name else []
    if missing:
        raise ValueError(f"{event} event requires {', '.join(missing)}")
    if name is UiEventName.warning:
        _check_warning_vocabulary(out)
    return out  # type: ignore[return-value]


def serialize_event(event: UiEventDict) -> str:
    """Serialize an event to a compact single-line JSON string (no newline)."""
    return json.dumps(event, separators=(",", ":"), ensure_ascii=False)


def parse_event_line(line: str) -> UiEventDict | None:
    """Parse and validate one event line.

    Returns ``None`` for blank lines, malformed JSON, non-object payloads, a
    missing ``event`` field, or an unsupported ``schema_version`` — the caller
    treats any of these as "not an event" and ignores the line.
    """
    text = line.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema_version") != EVENTS_SCHEMA_VERSION:
        return None
    if not data.get("event"):
        return None
    return data  # type: ignore[return-value]
