# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""The ``hsync`` CLI JSON reports are one contract shared with a front-end.

The client produces these payloads (``asdict`` / ``to_payload``) and the desktop
parses them; a field rename must fail here rather than silently drift between
the two processes.
"""

from dataclasses import asdict

import pytest

from hsync_common.protocol.cli_report import (
    EmptyReport,
    ResetReport,
    RestoreAllReport,
    RestoreReport,
    TrashAddReport,
    TrashListRow,
)


class TestResetReport:
    def test_round_trips_through_the_payload(self):
        report = ResetReport(
            folder="/data/share",
            folder_id="01J0",
            db_path="/var/lib/hsync/state.db",
            found=True,
            versions_deleted=12,
            tombstones_deleted=3,
            quarantined="/var/lib/hsync/state.db.broken",
        )

        parsed = ResetReport.from_payload(asdict(report))

        assert parsed == report

    def test_the_payload_keys_are_the_cli_contract(self):
        payload = asdict(ResetReport(folder="/data/share"))

        assert set(payload) == {
            "folder",
            "folder_id",
            "db_path",
            "found",
            "versions_deleted",
            "tombstones_deleted",
            "quarantined",
        }

    @pytest.mark.parametrize("payload", [None, [], "x", {}, {"unrelated": 1}])
    def test_a_malformed_payload_is_none(self, payload):
        assert ResetReport.from_payload(payload) is None


class TestTrashListRow:
    def test_round_trips_through_the_wire(self):
        record = {
            "relpath": "docs/report.pdf",
            "size": 2048,
            "deleted_at": 1_700_000_000,
            "origin": "user",
            "cid": "Abc123",
            "bucket": "share",
            "sha256": "a" * 64,
            "mtime_ns": 0,
            "mode": 0o644,
        }

        row = TrashListRow.from_record(entry_id="entry-1", record=record, payload_present=False)
        payload = row.to_payload()

        assert set(payload) == {
            "entry_id",
            "path",
            "size",
            "deleted_at",
            "origin",
            "cid",
            "bucket",
            "payload_present",
        }
        assert TrashListRow.from_payload(payload) == row

    def test_a_row_without_a_path_is_rejected(self):
        assert TrashListRow.from_payload({"entry_id": "x", "path": "  "}) is None
        assert TrashListRow.from_payload(["not", "a", "dict"]) is None

    def test_missing_optional_fields_keep_the_defaults(self):
        row = TrashListRow.from_payload({"path": "a.txt"})

        assert row is not None
        assert (row.origin, row.size, row.payload_present) == ("sync", 0, True)


class TestTrashAddReport:
    def test_round_trips_through_the_wire(self):
        report = TrashAddReport(added=("a.txt", "b/"), failed=(("c.txt", "denied"),))

        payload = report.to_payload()

        assert payload == {
            "added": ["a.txt", "b/"],
            "failed": [{"path": "c.txt", "message": "denied"}],
        }
        assert TrashAddReport.from_payload(payload) == report

    def test_a_refusal_without_a_message_is_kept(self):
        report = TrashAddReport.from_payload({"added": [], "failed": [{"path": "x"}]})

        assert report is not None
        assert report.failed == (("x", ""),)

    @pytest.mark.parametrize("payload", [None, {}, {"added": []}, {"added": [], "failed": {}}])
    def test_a_malformed_payload_is_none(self, payload):
        assert TrashAddReport.from_payload(payload) is None


class TestTrashReports:
    def test_restore_round_trips_and_exposes_its_verdict(self):
        report = RestoreReport(
            folder="/data",
            relpath="a.txt",
            status="restored",
            entry_id="e1",
            size=3,
            destination="/data/a.txt",
            replaced=True,
        )

        assert RestoreReport.from_payload(asdict(report)) == report
        assert report.restored is True

    def test_restore_all_round_trips_and_counts_the_batch(self):
        report = RestoreAllReport(
            folder="/data",
            restored=2,
            skipped=1,
            failed=1,
            bytes=1024,
            problems={"b.txt": "destination-exists"},
        )

        parsed = RestoreAllReport.from_payload(asdict(report))

        assert parsed == report
        assert parsed is not None and parsed.attempted == 4

    def test_restore_all_without_a_status_is_none(self):
        assert RestoreAllReport.from_payload({"folder": "/data"}) is None

    def test_empty_round_trips(self):
        report = EmptyReport(removed=4, freed=8192, dry_run=True)

        assert EmptyReport.from_payload(asdict(report)) == report
        assert EmptyReport.from_payload(None) is None
