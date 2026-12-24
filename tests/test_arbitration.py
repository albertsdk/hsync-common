# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Unit tests for the shared causal upload arbitration."""

from __future__ import annotations

from pathlib import Path

import pytest

from hsync_common.clock import offset_store
from hsync_common.models.arbitration import (
    ArbitrationOutcome,
    apply_self_record,
    arbitrate_upload_for_store,
    conflicted_copy_name,
    decide_arbitration,
    is_conflicted_copy,
    plan_self_record,
)
from hsync_common.models.version import FileVersion
from hsync_common.path_validation import MAX_PATH_COMPONENT_BYTES

CID_A = "TestClientA1234567890"
CID_B = "TestClientB1234567890"


@pytest.fixture(autouse=True)
def _clean_clock():
    """Every test starts and ends with no measured offset."""
    offset_store.clear()
    yield
    offset_store.clear()


def _stored(
    base_hash: str,
    vclock: dict[str, int],
    *,
    origin_cid: str | None = CID_B,
    corrected_mtime: int = 0,
) -> FileVersion:
    return FileVersion(
        base_hash=base_hash,
        version_id="v1",
        origin_cid=origin_cid,
        ts=1,
        vclock=vclock,
        corrected_mtime=corrected_mtime,
    )


def _decide(stored: FileVersion | None, *, incoming_hash: str, vclock: dict[str, int], **kwargs):
    return decide_arbitration(
        stored=stored,
        incoming_hash=incoming_hash,
        incoming_vclock_raw=vclock,
        incoming_version_id="v-in",
        incoming_origin_cid=kwargs.pop("origin_cid", CID_A),
        incoming_corrected_mtime=kwargs.pop("corrected_mtime", 0),
    )


class TestDecideArbitration:
    def test_no_stored_version_is_accepted(self):
        result = _decide(None, incoming_hash="h-in", vclock={CID_A: 1})
        assert result.outcome is ArbitrationOutcome.accepted
        assert result.record_vclock == {CID_A: 1}

    def test_identical_content_is_a_noop_accept(self):
        result = _decide(_stored("h", {CID_B: 1}), incoming_hash="h", vclock={CID_A: 1})
        assert result.outcome is ArbitrationOutcome.accepted
        assert result.record_vclock == {CID_A: 1, CID_B: 1}

    def test_dominated_incoming_is_superseded(self):
        result = _decide(
            _stored("h-stored", {CID_A: 1, CID_B: 2}),
            incoming_hash="h-in",
            vclock={CID_A: 1},
        )
        assert result.outcome is ArbitrationOutcome.superseded
        assert result.record_vclock == {CID_A: 1, CID_B: 2}

    def test_concurrent_newer_incoming_wins(self):
        result = _decide(
            _stored("h-stored", {CID_B: 1}, corrected_mtime=100),
            incoming_hash="h-in",
            vclock={CID_A: 1},
            corrected_mtime=200,
        )
        assert result.outcome is ArbitrationOutcome.accepted_conflict_won
        assert result.record_corrected_mtime == 200
        assert result.loser_cid == CID_B

    def test_concurrent_newer_stored_wins(self):
        result = _decide(
            _stored("h-stored", {CID_B: 1}, corrected_mtime=200),
            incoming_hash="h-in",
            vclock={CID_A: 1},
            corrected_mtime=100,
        )
        assert result.outcome is ArbitrationOutcome.conflict_lost
        assert result.record_corrected_mtime == 200
        assert result.loser_cid == CID_A

    def test_the_receiver_clock_does_not_gate_the_comparison(self):
        """The winner depends on the replicated claims, never the receiver's clock.

        Trust is enforced by the producer (it advertises 0 when it cannot vouch
        for its clock), so the comparator must not re-evaluate it: a server that
        never measured a reference still orders two known claims (ADR-0054).
        """
        offset_store.clear()  # an untrusted receiver
        result = _decide(
            _stored("b" * 64, {CID_B: 1}, corrected_mtime=100),
            incoming_hash="a" * 64,
            vclock={CID_A: 1},
            corrected_mtime=200,
        )
        assert result.outcome is ArbitrationOutcome.accepted_conflict_won
        assert result.record_corrected_mtime == 200

    def test_a_difference_at_the_bound_is_not_an_order(self):
        """Within the fixed guard the deterministic content tie-break decides."""
        result = _decide(
            _stored("b" * 64, {CID_B: 1}, corrected_mtime=100),
            incoming_hash="a" * 64,
            vclock={CID_A: 1},
            corrected_mtime=101,  # delta == CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS
        )
        assert result.outcome is ArbitrationOutcome.conflict_lost

    def test_a_difference_above_the_bound_orders_by_time(self):
        result = _decide(
            _stored("b" * 64, {CID_B: 1}, corrected_mtime=100),
            incoming_hash="a" * 64,
            vclock={CID_A: 1},
            corrected_mtime=102,  # delta > bound
        )
        assert result.outcome is ArbitrationOutcome.accepted_conflict_won

    def test_malformed_vclock_degrades_to_empty_clock(self):
        result = _decide(None, incoming_hash="h-in", vclock={"not-a-cid": 1})
        assert result.record_vclock == {}


class TestPlanSelfRecord:
    def test_drifted_disk_is_recorded_under_the_local_cid(self):
        advance = plan_self_record(_stored("h-stored", {CID_B: 1}), "h-disk", CID_A)
        assert advance is not None
        assert advance.base_hash == "h-disk"
        assert advance.vclock == {CID_B: 1, CID_A: 1}

    def test_no_advance_needed_when_disk_matches_the_base(self):
        assert plan_self_record(_stored("h", {CID_B: 1}), "h", CID_A) is None

    def test_no_advance_without_a_stored_version_or_disk_hash(self):
        assert plan_self_record(None, "h", CID_A) is None
        assert plan_self_record(_stored("h", {CID_B: 1}), None, CID_A) is None

    def test_no_advance_without_a_cid(self):
        assert plan_self_record(_stored("h-stored", {CID_B: 1}), "h-disk", None) is None


class TestApplySelfRecord:
    """The self-record step both hubs run (``apply_self_record``, ADR-0022)."""

    class _Store:
        """Minimal version store: records every write and save it receives."""

        def __init__(self, stored: FileVersion | None) -> None:
            self.stored = stored
            self.writes: list[dict[str, object]] = []
            self.saves = 0

        def get(self, relpath: str) -> FileVersion | None:
            return self.stored

        def record(
            self,
            relpath: str,
            base_hash: str,
            version_id: str | None = None,
            origin_cid: str | None = None,
            timestamp: int | float | None = None,
            vclock: dict[str, int] | None = None,
            corrected_mtime: int = 0,
        ) -> None:
            self.writes.append({"relpath": relpath, "base_hash": base_hash, "vclock": vclock})
            self.stored = _stored(base_hash, dict(vclock or {}), origin_cid=origin_cid)

        def save(self) -> None:
            self.saves += 1

    def test_a_drifted_base_is_advanced_and_returned(self):
        store = self._Store(_stored("h-stored", {CID_B: 1}))

        stored = apply_self_record(store, "docs/a.txt", "h-disk", CID_A)

        assert store.writes == [
            {"relpath": "docs/a.txt", "base_hash": "h-disk", "vclock": {CID_B: 1, CID_A: 1}}
        ]
        assert stored is not None
        assert stored["base_hash"] == "h-disk"

    def test_a_matching_base_is_left_untouched(self):
        original = _stored("h", {CID_B: 1})
        store = self._Store(original)

        assert apply_self_record(store, "docs/a.txt", "h", CID_A) is original
        assert store.writes == []

    def test_no_stored_version_stays_none(self):
        store = self._Store(None)

        assert apply_self_record(store, "docs/a.txt", "h-disk", CID_A) is None
        assert store.writes == []

    def test_without_persist_the_caller_owns_the_flush(self):
        store = self._Store(_stored("h-stored", {CID_B: 1}))

        apply_self_record(store, "docs/a.txt", "h-disk", CID_A)

        assert store.saves == 0

    def test_persist_flushes_immediately(self):
        store = self._Store(_stored("h-stored", {CID_B: 1}))

        apply_self_record(store, "docs/a.txt", "h-disk", CID_A, persist=True)

        assert store.saves == 1

    def test_the_advance_survives_a_reload_of_a_real_store(self, tmp_path):
        from hsync_common.models.version_store import SyncStateStore

        db_path = tmp_path / "state db"
        first = SyncStateStore(db_path=db_path, folder_id="folder-1")
        first.record("docs/a.txt", base_hash="h-stored", vclock={CID_B: 1})

        apply_self_record(first, "docs/a.txt", "h-disk", CID_A, persist=True)

        reloaded = SyncStateStore(db_path=db_path, folder_id="folder-1")
        reloaded.load()
        assert reloaded.get("docs/a.txt")["base_hash"] == "h-disk"


class TestConflictedCopyName:
    def test_uses_the_canonical_shape(self):
        name = conflicted_copy_name("/b/photo.jpg", CID_A, "20250101")
        assert name == f"/b/photo_conflicted_copy_20250101_{CID_A}.jpg"

    def test_sanitizes_and_bounds_the_cid(self):
        name = conflicted_copy_name("/b/f.txt", "a/../b " + "x" * 40, "ts")
        assert name == "/b/f_conflicted_copy_ts_a..b" + "x" * 28 + ".txt"

    def test_timestamp_defaults_to_now(self, monkeypatch):
        monkeypatch.setattr(
            "hsync_common.models.arbitration.conflict_timestamp", lambda: "20250101T000000Z"
        )
        name = conflicted_copy_name("/b/f.txt", CID_A)
        assert name == f"/b/f_conflicted_copy_20250101T000000Z_{CID_A}.txt"

    def test_unknown_cid_falls_back(self):
        assert conflicted_copy_name("/b/f.txt", None, "ts") == "/b/f_conflicted_copy_ts_unknown.txt"

    def test_a_full_length_name_stays_within_the_component_limit(self):
        ts = "20250120T080000Z"
        name = Path(conflicted_copy_name("/b/" + "x" * 251 + ".txt", CID_A, ts)).name
        assert len(name.encode()) <= MAX_PATH_COMPONENT_BYTES
        assert is_conflicted_copy(name)
        assert name.endswith(".txt")

    def test_an_overlong_suffix_is_dropped_rather_than_overflowing(self):
        ts = "20250120T080000Z"
        name = Path(conflicted_copy_name("/b/a." + "y" * 250, CID_A, ts)).name
        assert len(name.encode()) <= MAX_PATH_COMPONENT_BYTES
        assert is_conflicted_copy(name)


class TestIsConflictedCopy:
    def test_matches_the_canonical_shape(self):
        ts = "20250120T080000Z"
        name = conflicted_copy_name("/b/photo.jpg", CID_A, ts)
        assert is_conflicted_copy(name)
        # Only the basename is inspected, so a nested path still matches.
        assert is_conflicted_copy(f"/deep/dir/{Path(name).name}")

    def test_ordinary_files_do_not_match(self):
        assert not is_conflicted_copy("/b/photo.jpg")
        assert not is_conflicted_copy("/b/photo_conflicted_copy.jpg")
        assert not is_conflicted_copy("/b/report_conflicted_copy_backup.txt")

    def test_requires_the_canonical_timestamp(self):
        assert not is_conflicted_copy("/b/f_conflicted_copy_2025_abcd.txt")
        assert not is_conflicted_copy("/b/f_conflicted_copy_20250120T080000_abcd.txt")

    def test_path_object_accepted(self):
        assert is_conflicted_copy(Path("/b/f_conflicted_copy_20250120T080000Z_abcd.txt"))


class TestArbitrateUploadForStore:
    """The store-bound entry point both upload hubs call."""

    def test_none_relpath_skips_the_self_record(self):
        from hsync_common.models.version_store import SyncStateStore

        store = SyncStateStore()
        store.record("docs/a.txt", base_hash="h-stored", vclock={CID_B: 1})

        result = arbitrate_upload_for_store(
            store,
            None,
            cid=CID_A,
            disk_hash="h-disk",
            incoming_hash="h-in",
            incoming_vclock_raw={CID_A: 1},
            incoming_version_id="v-in",
            incoming_origin_cid=CID_A,
        )

        assert result.outcome is ArbitrationOutcome.accepted
        assert store.base_hash("docs/a.txt") == "h-stored"

    def test_self_record_advances_the_store_before_the_decision(self):
        from hsync_common.models.version_store import SyncStateStore

        store = SyncStateStore()
        store.record("docs/a.txt", base_hash="h-stored", vclock={CID_B: 1})

        arbitrate_upload_for_store(
            store,
            "docs/a.txt",
            cid=CID_A,
            disk_hash="h-disk",
            incoming_hash="h-in",
            incoming_vclock_raw={CID_A: 1},
            incoming_version_id="v-in",
            incoming_origin_cid=CID_A,
        )

        entry = store.get("docs/a.txt")
        assert entry is not None
        assert entry["base_hash"] == "h-disk"
        assert entry["vclock"] == {CID_B: 1, CID_A: 1}

    def test_persist_writes_the_advance_immediately(self, tmp_path):
        from hsync_common.models.version_store import SyncStateStore

        db_path = tmp_path / "state db"
        store = SyncStateStore(db_path=db_path, folder_id="folder-1")
        store.record("docs/a.txt", base_hash="h-stored", vclock={CID_B: 1})

        arbitrate_upload_for_store(
            store,
            "docs/a.txt",
            cid=CID_A,
            disk_hash="h-disk",
            incoming_hash="h-in",
            incoming_vclock_raw={CID_A: 1},
            incoming_version_id="v-in",
            incoming_origin_cid=CID_A,
            persist=True,
        )

        reloaded = SyncStateStore(db_path=db_path, folder_id="folder-1")
        reloaded.load()
        assert reloaded.base_hash("docs/a.txt") == "h-disk"
