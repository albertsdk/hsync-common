"""Tests for hsync_common.protocol.events."""

import json

import pytest

from hsync_common.protocol.events import (
    EVENTS_SCHEMA_VERSION,
    UiEventName,
    WarningReason,
    WarningSource,
    applied_total,
    build_event,
    parse_event_line,
    serialize_event,
)


class TestBuildEvent:
    def test_sets_envelope_fields(self):
        ev = build_event(UiEventName.sync_complete)
        assert ev["schema_version"] == EVENTS_SCHEMA_VERSION
        assert ev["event"] == "sync_complete"
        assert isinstance(ev["ts"], str) and ev["ts"].endswith("Z")

    def test_accepts_plain_string_event(self):
        ev = build_event("status", status="connected")
        assert ev["event"] == "status"
        assert ev["status"] == "connected"  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_explicit_ts_is_preserved(self):
        ev = build_event(UiEventName.peers, ts="2026-06-19T10:00:00Z", connected=3, total=5)
        assert ev["ts"] == "2026-06-19T10:00:00Z"
        assert ev["connected"] == 3  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["total"] == 5  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_drops_none_payload_values(self):
        ev = build_event(UiEventName.transfer, op="download", file="a.txt", size=None)
        assert "size" not in ev
        assert ev["op"] == "download"  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["file"] == "a.txt"  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_keeps_falsey_non_none_values(self):
        ev = build_event(UiEventName.role, is_master=False)
        assert ev["is_master"] is False  # type: ignore[reportTypedDictNotRequiredAccess]
        ev2 = build_event(UiEventName.progress, transferred=0, total=10)
        assert ev2["transferred"] == 0  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_rendezvous_event_carries_the_active_plan(self):
        ev = build_event(UiEventName.rendezvous, plan="rendezvous", rendezvous="rdv.example.net")
        assert ev["event"] == "rendezvous"
        assert ev["plan"] == "rendezvous"  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["rendezvous"] == "rdv.example.net"  # type: ignore[reportTypedDictNotRequiredAccess]
        # The mDNS plan omits the rendezvous field (None payload values are dropped).
        mdns = build_event(UiEventName.rendezvous, plan="mdns")
        assert "rendezvous" not in mdns

    def test_folder_size_event_carries_aggregate_bytes(self):
        ev = build_event(UiEventName.folder_size, local_bytes=1024, total_bytes=4096)
        assert ev["event"] == "folder_size"
        assert ev["local_bytes"] == 1024  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["total_bytes"] == 4096  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["schema_version"] == EVENTS_SCHEMA_VERSION

    def test_transfer_accepts_optional_source_cid(self):
        ev = build_event(
            UiEventName.transfer,
            op="download",
            file="a.bin",
            source_cid="TestClientA1234567890",
        )
        assert ev["source_cid"] == "TestClientA1234567890"  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_warning_carries_the_measured_resource(self):
        """``needed``/``limit`` stay numbers, so a consumer localizes them."""
        ev = build_event(
            UiEventName.warning,
            message="The shared folder needs more watches",
            source=WarningSource.watcher,
            reason=WarningReason.inotify_watches_exceeded,
            needed=12000,
            limit=8192,
        )
        assert ev["needed"] == 12000  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["limit"] == 8192  # type: ignore[reportTypedDictNotRequiredAccess]
        # An unmeasured warning simply omits them instead of sending null.
        bare = build_event(
            UiEventName.warning,
            message="m",
            source=WarningSource.watcher,
            reason=WarningReason.polling_fallback,
            needed=None,
        )
        assert "needed" not in bare
        assert "limit" not in bare

    def test_warning_carries_the_cause_and_the_payload_it_needs(self):
        """``reason`` names the cause; the structured facts travel beside it."""
        ev = build_event(
            UiEventName.warning,
            message="File watcher degraded to polling for '/share'",
            source=WarningSource.upload,
            reason=WarningReason.upload_changing,
            path="/share/doc.txt",
            count=3,
            transient=True,
        )
        assert ev["reason"] == "upload_changing"  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["path"] == "/share/doc.txt"  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["count"] == 3  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["transient"] is True  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_warning_carries_the_port_a_mapping_could_not_open(self):
        ev = build_event(
            UiEventName.warning,
            message="UPnP refused the mapping",
            source=WarningSource.upnp,
            reason=WarningReason.upnp_refused,
            port=51820,
        )
        assert ev["port"] == 51820  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_warning_requires_its_cause(self):
        """Without a reason a front-end could only echo the English sentence."""
        with pytest.raises(ValueError, match="reason"):
            build_event(UiEventName.warning, message="m", source=WarningSource.watcher)

    def test_warning_rejects_an_unknown_source(self):
        with pytest.raises(ValueError, match="unknown source"):
            build_event(
                UiEventName.warning,
                message="m",
                source="watcherr",
                reason=WarningReason.polling_fallback,
            )

    def test_warning_rejects_an_unknown_reason(self):
        with pytest.raises(ValueError, match="unknown reason"):
            build_event(
                UiEventName.warning,
                message="m",
                source=WarningSource.watcher,
                reason="inotify_watches",
            )

    def test_deferred_transfer_carries_its_streak_and_window(self):
        ev = build_event(
            UiEventName.transfer_deferred,
            op="download",
            file="docs/report.pdf",
            attempts=3,
            retry_in=4.0,
        )
        assert ev["event"] == "transfer_deferred"
        assert ev["attempts"] == 3  # type: ignore[reportTypedDictNotRequiredAccess]
        assert ev["retry_in"] == 4.0  # type: ignore[reportTypedDictNotRequiredAccess]

    def test_deferred_transfer_requires_its_numbers(self):
        """The wait and the streak are the client's facts, never the reader's guess."""
        with pytest.raises(ValueError, match="attempts"):
            build_event(UiEventName.transfer_deferred, op="download", file="a.bin", retry_in=1.0)


class TestSerializeEvent:
    def test_round_trips_through_json(self):
        ev = build_event(UiEventName.transfer, op="upload", file="docs/a.txt")
        line = serialize_event(ev)
        assert "\n" not in line
        assert json.loads(line) == ev

    def test_is_compact(self):
        line = serialize_event(build_event(UiEventName.sync_complete, ts="t"))
        assert ", " not in line and ": " not in line

    def test_preserves_unicode(self):
        ev = build_event(UiEventName.transfer, op="download", file="café/ä.txt")
        assert "café/ä.txt" in serialize_event(ev)


class TestParseEventLine:
    def test_parses_built_event(self):
        ev = build_event(UiEventName.status, status="connected")
        assert parse_event_line(serialize_event(ev)) == ev

    def test_parses_an_activity_event(self):
        ev = build_event(UiEventName.activity, activity="syncing")
        assert parse_event_line(serialize_event(ev)) == ev

    def test_tolerates_surrounding_whitespace(self):
        ev = build_event(UiEventName.sync_complete, ts="t")
        assert parse_event_line("  " + serialize_event(ev) + "  \n") == ev

    def test_blank_line_is_none(self):
        assert parse_event_line("") is None
        assert parse_event_line("   \n") is None

    def test_non_json_log_line_is_none(self):
        assert parse_event_line("2026-06-19T10:00:00Z - [123] INFO: hello") is None

    def test_non_object_json_is_none(self):
        assert parse_event_line("[1, 2, 3]") is None
        assert parse_event_line('"a string"') is None

    def test_missing_event_field_is_none(self):
        assert parse_event_line(json.dumps({"schema_version": EVENTS_SCHEMA_VERSION})) is None

    def test_wrong_schema_version_is_none(self):
        payload = {"schema_version": EVENTS_SCHEMA_VERSION + 1, "event": "status"}
        assert parse_event_line(json.dumps(payload)) is None

    def test_missing_schema_version_is_none(self):
        assert parse_event_line(json.dumps({"event": "status"})) is None


class TestWarningVocabulary:
    """The two enums a front-end localizes from; values are unique and stable."""

    def test_values_are_unique(self):
        for enum in (WarningSource, WarningReason):
            values = [member.value for member in enum]
            assert len(values) == len(set(values))

    def test_every_reason_names_a_distinct_cause(self):
        """Two causes must never share a value: the wording would be wrong for one."""
        assert WarningReason.case_conflict.value == "case-conflict"
        # The watcher's over-limit and near-limit texts stay two reasons.
        assert WarningReason.inotify_watches_exceeded is not WarningReason.inotify_watches_near
        # The three transient causes are distinct, so each can say its own thing.
        transient = {
            WarningReason.scan_unreadable,
            WarningReason.events_dropped,
            WarningReason.upload_changing,
        }
        assert len(transient) == 3

    def test_the_reasons_published_by_the_client_are_all_declared(self):
        """Pins the vocabulary: a new or renamed cause must update this list."""
        expected = {
            "polling_fallback",
            "inotify_watches_exceeded",
            "inotify_watches_near",
            "inotify_instances",
            "fd_exhaustion",
            "clock_unanchored",
            "clock_mismatch",
            "clock_skew",
            "rendezvous_unreachable",
            "rendezvous_untrusted",
            "rendezvous_token_required",
            "upnp_no_gateway",
            "upnp_refused",
            "relay_unavailable",
            "direct_unavailable",
            "network_offline",
            "folder_missing",
            "folder_marker_missing",
            "invalid_names",
            "case-conflict",
            "disk_reserve",
            "safety_net_stalled",
            "tofu_first_use",
            "scan_unreadable",
            "events_dropped",
            "upload_changing",
        }
        assert expected == {member.value for member in WarningReason}


class TestEventNameCoverage:
    def test_all_names_are_unique_values(self):
        values = [m.value for m in UiEventName]
        assert len(values) == len(set(values))

    def test_expected_names_present(self):
        """The full documented event set matches the enum exactly.

        ``conflict_resolved`` and ``security_rejected`` are part of the public
        channel; the equality check pins *every* drift (addition, removal or
        rename), not just the accidental omission of one member.
        """
        names = {m.value for m in UiEventName}
        expected = {
            "status",
            "activity",
            "ready",
            "temporary_host_ready",
            "peers",
            "role",
            "bucket",
            "group",
            "rendezvous",
            "session",
            "server",
            "transfer",
            "rename",
            "dir_created",
            "dir_status",
            "progress",
            "sync_complete",
            "error",
            "warning",
            "warning_cleared",
            "auth_error",
            "path_not_found",
            "master_conflict",
            "no_master",
            "no_peers",
            "group_presence",
            "comparison_start",
            "comparison_end",
            "sync_plan_start",
            "sync_plan_end",
            "device_status",
            "preview_skipped",
            "preview_warning",
            "file_status",
            "rename_status",
            "fingerprint_changed",
            "auth_required",
            "pairing_needed",
            "duplicate_identity",
            "transfer_failed",
            "transfer_deferred",
            "sync_paused",
            "conflict_resolved",
            "security_rejected",
            "folder_size",
        }
        assert expected == names


class TestTemporaryHostReady:
    def test_carries_the_serving_identity(self):
        ev = build_event(
            UiEventName.temporary_host_ready,
            cid="TestClientA1234567890",
            fingerprint="a" * 64,
        )
        assert ev["event"] == "temporary_host_ready"
        assert ev["cid"] == "TestClientA1234567890"
        assert ev["fingerprint"] == "a" * 64

    def test_requires_both_coordinates(self):
        with pytest.raises(ValueError):
            build_event(UiEventName.temporary_host_ready, cid="TestClientA1234567890")
        with pytest.raises(ValueError):
            build_event(UiEventName.temporary_host_ready, fingerprint="a" * 64)


class TestAppliedTotal:
    def test_sums_the_four_applied_counters(self):
        counters = {"downloaded": 1, "uploaded": 2, "deleted": 3, "renamed": 4}
        assert applied_total(counters) == 10

    def test_ignores_non_applied_counters(self):
        assert applied_total({"skipped": 9, "failed": 9, "conflicts": 9}) == 0

    def test_missing_none_and_non_int_count_as_zero(self):
        counters = {"downloaded": None, "uploaded": "3", "deleted": 2.5, "renamed": True}
        assert applied_total(counters) == 0

    def test_negative_values_are_clamped(self):
        assert applied_total({"downloaded": -5, "uploaded": 2}) == 2

    def test_empty_mapping(self):
        assert applied_total({}) == 0
