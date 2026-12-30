"""Tests for hsync_common.models.version (causal vector-clock model, ADR-0022)."""

import pytest

from hsync_common.models.version import (
    FileVersion,
    SyncDecision,
    SyncStateStore,
    VClockOrder,
    VersionInfo,
    compare_vclocks,
    confirmed_hash,
    merge_vclocks,
    new_version_id,
    parse_version_info,
    resolve_three_way,
    superseding_vclock,
    tick_vclock,
    version_info_from_entry,
    version_info_from_mapping,
)

# Well-formed 21-char cids used across scenarios (is_valid_cid-compliant).
CID_A = "TestClientA1234567890"
CID_B = "TestClientB1234567890"
CID_C = "TestClientC1234567890"
CID_S = "TestClientX1234567890"  # server/seed node


class TestNewVersionId:
    def test_is_hex_string(self):
        vid = new_version_id()
        assert isinstance(vid, str)
        int(vid, 16)  # raises if not hex

    def test_is_unique(self):
        assert new_version_id() != new_version_id()


class TestCompareVclocks:
    def test_equal(self):
        assert compare_vclocks({CID_A: 3}, {CID_A: 3}) is VClockOrder.equal

    def test_dominates(self):
        assert compare_vclocks({CID_A: 3, CID_B: 2}, {CID_A: 3}) is VClockOrder.dominates

    def test_dominated(self):
        assert compare_vclocks({CID_A: 3}, {CID_A: 3, CID_B: 2}) is VClockOrder.dominated

    def test_concurrent(self):
        assert compare_vclocks({CID_A: 2}, {CID_B: 2}) is VClockOrder.concurrent

    def test_none_treated_as_empty(self):
        assert compare_vclocks(None, None) is VClockOrder.equal
        assert compare_vclocks({CID_A: 1}, None) is VClockOrder.dominates
        assert compare_vclocks(None, {CID_A: 1}) is VClockOrder.dominated

    def test_empty_dict_equals_none(self):
        assert compare_vclocks({}, None) is VClockOrder.equal


class TestTickVclock:
    def test_increments_own_counter(self):
        assert tick_vclock({CID_A: 3}, CID_A) == {CID_A: 4}

    def test_seeds_absent_author(self):
        assert tick_vclock(None, CID_A) == {CID_A: 1}

    def test_preserves_foreign_keys(self):
        result = tick_vclock({CID_A: 3, CID_B: 2}, CID_A)
        assert result == {CID_A: 4, CID_B: 2}

    def test_does_not_mutate_input(self):
        original = {CID_A: 3}
        tick_vclock(original, CID_A)
        assert original == {CID_A: 3}

    def test_monotonic_across_two_edits(self):
        c1 = tick_vclock({CID_A: 3}, CID_A)
        c2 = tick_vclock(c1, CID_A)
        assert compare_vclocks(c2, c1) is VClockOrder.dominates


class TestMergeVclocks:
    def test_componentwise_max(self):
        assert merge_vclocks({CID_A: 3, CID_B: 1}, {CID_A: 1, CID_C: 5}) == {
            CID_A: 3,
            CID_B: 1,
            CID_C: 5,
        }

    def test_none_operands(self):
        assert merge_vclocks(None, {CID_A: 1}) == {CID_A: 1}
        assert merge_vclocks(None, None) == {}


class TestSupersedingVclock:
    def test_a_clock_covered_by_the_marker_is_ticked_past_it(self):
        marker = {CID_A: 3, CID_B: 1}
        clock = superseding_vclock({CID_A: 2}, marker, CID_C)
        assert clock == {CID_A: 3, CID_B: 1, CID_C: 1}
        assert compare_vclocks(clock, marker) is VClockOrder.dominates

    def test_a_clock_equal_to_the_marker_is_ticked(self):
        assert superseding_vclock({CID_A: 2}, {CID_A: 2}, CID_A) == {CID_A: 3}

    def test_a_clock_that_already_dominates_is_kept(self):
        assert superseding_vclock({CID_A: 2, CID_B: 1}, {CID_A: 2}, CID_C) == {CID_A: 2, CID_B: 1}

    def test_without_a_cid_the_merge_is_not_ticked(self):
        assert superseding_vclock({CID_A: 1}, {CID_A: 2}, "") == {CID_A: 2}


class TestParseVersionInfo:
    def test_well_formed(self):
        info = parse_version_info(
            {"vclock": {CID_A: 3}, "version_id": "vid", "origin_cid": CID_A, "ts": 7}
        )
        assert info is not None
        assert info["vclock"] == {CID_A: 3}
        assert info["version_id"] == "vid"
        assert info["origin_cid"] == CID_A
        assert info["ts"] == 7

    def test_non_dict_returns_none(self):
        assert parse_version_info("nope") is None
        assert parse_version_info(None) is None

    def test_vclock_not_dict_returns_none(self):
        assert parse_version_info({"vclock": [1, 2]}) is None

    def test_invalid_cid_key_returns_none(self):
        assert parse_version_info({"vclock": {"bad-key!": 1}}) is None

    def test_bool_value_rejected(self):
        # bool is a subclass of int; it must not silently parse as 1.
        assert parse_version_info({"vclock": {CID_A: True}}) is None

    def test_negative_value_rejected(self):
        assert parse_version_info({"vclock": {CID_A: -1}}) is None

    def test_invalid_origin_cid_returns_none(self):
        assert parse_version_info({"vclock": {}, "origin_cid": "not-a-cid"}) is None

    def test_missing_version_id_defaults_to_empty(self):
        info = parse_version_info({"vclock": {}, "ts": 0})
        assert info is not None
        assert info["version_id"] == ""

    def test_oversize_vclock_rejected(self):
        huge = {f"TestClientX1234567890{i:02d}": 1 for i in range(300)}
        # All keys are valid 21-char cids but there are too many entries.
        assert parse_version_info({"vclock": huge, "ts": 0}) is None

    def test_malformed_ts_returns_none(self):
        assert parse_version_info({"vclock": {}, "ts": "abc"}) is None

    def test_corrected_mtime_parsed(self):
        info = parse_version_info(
            {"vclock": {}, "version_id": "v", "origin_cid": CID_A, "ts": 7, "corrected_mtime": 1234}
        )
        assert info is not None and info["corrected_mtime"] == 1234

    def test_corrected_mtime_defaults_to_zero(self):
        # Older payloads without the field parse fine with unknown ≃ 0 (the
        # hash fallback applies natively when either side has it unset).
        info = parse_version_info({"vclock": {}, "version_id": "v", "ts": 7})
        assert info is not None and info["corrected_mtime"] == 0

    def test_malformed_corrected_mtime_tolerated(self):
        # A malformed chronological field degrades to the hash fallback, never
        # to a protocol error.
        for bad in ("abc", None, [1]):
            info = parse_version_info({"vclock": {}, "ts": 7, "corrected_mtime": bad})
            assert info is not None and info["corrected_mtime"] == 0

    def test_bool_corrected_mtime_rejected_as_unknown(self):
        info = parse_version_info({"vclock": {}, "ts": 7, "corrected_mtime": True})
        assert info is not None and info["corrected_mtime"] == 0


class TestVersionInfoBuilders:
    def test_entry_builder_drops_the_internal_base_hash(self):
        entry = FileVersion(
            base_hash="a" * 64,
            version_id="0123456789abcdef0123456789abcdef",
            origin_cid=CID_A,
            ts=123,
            vclock={CID_A: 2},
            corrected_mtime=456,
        )
        assert version_info_from_entry(entry) == {
            "vclock": {CID_A: 2},
            "version_id": "0123456789abcdef0123456789abcdef",
            "origin_cid": CID_A,
            "ts": 123,
            "corrected_mtime": 456,
        }

    def test_mapping_builder_normalizes_optional_fields(self):
        assert version_info_from_mapping({"vclock": {CID_A: 1}}) == {
            "vclock": {CID_A: 1},
            "version_id": "",
            "origin_cid": None,
            "ts": 0,
            "corrected_mtime": 0,
        }

    def test_invalid_mapping_is_absent(self):
        assert version_info_from_entry(None) is None
        assert version_info_from_mapping({"vclock": "not-a-clock"}) is None


class TestResolveThreeWay:
    """The causal decision matrix (§3.2 of ADR-0022)."""

    def test_identical_content_is_in_sync(self):
        assert resolve_three_way("h", {CID_A: 1}, "h", {CID_A: 1}, "h") is SyncDecision.in_sync
        assert resolve_three_way("h", None, "h", None, None) is SyncDecision.in_sync

    # ── base-hash fast paths (content identity, clock-independent) ──────────
    def test_local_at_base_downloads(self):
        assert resolve_three_way("base", {CID_A: 1}, "remote", {CID_A: 2}, "base") is (
            SyncDecision.download
        )

    def test_remote_at_base_uploads(self):
        assert resolve_three_way("local", {CID_A: 2}, "base", {CID_A: 1}, "base") is (
            SyncDecision.upload
        )

    # ── vector-clock dominance ──────────────────────────────────────────────
    def test_remote_dominates_downloads(self):
        assert resolve_three_way("h1", {CID_A: 1}, "h2", {CID_A: 2}, "h0") is (
            SyncDecision.download
        )

    def test_local_dominates_uploads(self):
        assert resolve_three_way("h2", {CID_A: 2}, "h1", {CID_A: 1}, "h0") is (SyncDecision.upload)

    # ── true divergence (concurrent) → deterministic tie-break ──────────────
    def test_concurrent_local_wins_tie_break_uploads(self):
        # Both changed since base, clocks concurrent; higher hash wins.
        assert resolve_three_way("zzz", {CID_A: 2}, "aaa", {CID_B: 2}, "base") is (
            SyncDecision.conflict_upload
        )

    def test_concurrent_remote_wins_tie_break_downloads(self):
        assert resolve_three_way("aaa", {CID_A: 2}, "zzz", {CID_B: 2}, "base") is (
            SyncDecision.conflict_download
        )

    def test_concurrent_equal_hashes_impossible_in_sync(self):
        # Equal hashes would have hit rule 1 (in_sync) before reaching tie-break.
        assert resolve_three_way("h", {CID_A: 1}, "h", {CID_B: 1}, "base") is (SyncDecision.in_sync)

    # ── corrected-mtime tie-break on true divergence (ADR-0023) ─────────────
    def test_corrected_mtime_local_newer_wins(self):
        # The raw wall clock is never read by the matrix: the decision comes
        # exclusively from the corrected values supplied by the callers, even
        # when the hash order would point the other way ("aaa" vs "zzz").
        assert (
            resolve_three_way(
                "aaa",
                {CID_A: 2},
                "zzz",
                {CID_B: 2},
                "base",
                local_corrected_mtime=200,
                remote_corrected_mtime=100,
            )
            is SyncDecision.conflict_upload
        )

    def test_corrected_mtime_remote_newer_wins(self):
        assert (
            resolve_three_way(
                "zzz",
                {CID_A: 2},
                "aaa",
                {CID_B: 2},
                "base",
                local_corrected_mtime=100,
                remote_corrected_mtime=200,
            )
            is SyncDecision.conflict_download
        )

    def test_difference_inside_the_uncertainty_is_not_an_order(self):
        """Two timestamps the probes cannot tell apart do not decide (ADR-0055)."""
        assert (
            resolve_three_way(
                "zzz",
                {CID_A: 2},
                "aaa",
                {CID_B: 2},
                "base",
                local_corrected_mtime=201,
                remote_corrected_mtime=200,
                mtime_uncertainty=2,
            )
            is SyncDecision.conflict_upload
        )

    def test_difference_beyond_the_uncertainty_decides(self):
        assert (
            resolve_three_way(
                "zzz",
                {CID_A: 2},
                "aaa",
                {CID_B: 2},
                "base",
                local_corrected_mtime=230,
                remote_corrected_mtime=200,
                mtime_uncertainty=2,
            )
            is SyncDecision.conflict_upload
        )
        assert (
            resolve_three_way(
                "aaa",
                {CID_A: 2},
                "zzz",
                {CID_B: 2},
                "base",
                local_corrected_mtime=170,
                remote_corrected_mtime=200,
                mtime_uncertainty=2,
            )
            is SyncDecision.conflict_download
        )

    def test_equal_corrected_mtimes_fall_back_to_hash(self):
        assert (
            resolve_three_way(
                "zzz",
                {CID_A: 2},
                "aaa",
                {CID_B: 2},
                "base",
                local_corrected_mtime=150,
                remote_corrected_mtime=150,
            )
            is SyncDecision.conflict_upload
        )
        assert (
            resolve_three_way(
                "aaa",
                {CID_A: 2},
                "zzz",
                {CID_B: 2},
                "base",
                local_corrected_mtime=150,
                remote_corrected_mtime=150,
            )
            is SyncDecision.conflict_download
        )

    def test_missing_corrected_mtime_falls_back_to_hash(self):
        # A side without the field (0 = unknown) triggers the deterministic
        # hash fallback so every peer still converges.
        assert (
            resolve_three_way(
                "zzz",
                {CID_A: 2},
                "aaa",
                {CID_B: 2},
                "base",
                local_corrected_mtime=100,
                remote_corrected_mtime=0,
            )
            is SyncDecision.conflict_upload
        )
        assert (
            resolve_three_way(
                "aaa",
                {CID_A: 2},
                "zzz",
                {CID_B: 2},
                "base",
                local_corrected_mtime=0,
                remote_corrected_mtime=100,
            )
            is SyncDecision.conflict_download
        )

    def test_corrected_mtime_never_overrides_causality(self):
        # Dominance wins regardless of which corrected mtime is newer: the
        # chronological tie-break only applies to true divergence.
        assert (
            resolve_three_way(
                "h1",
                {CID_A: 1},
                "h2",
                {CID_A: 2},
                "h0",
                local_corrected_mtime=999,
                remote_corrected_mtime=1,
            )
            is SyncDecision.download
        )
        assert (
            resolve_three_way(
                "h2",
                {CID_A: 2},
                "h1",
                {CID_A: 1},
                "h0",
                local_corrected_mtime=1,
                remote_corrected_mtime=999,
            )
            is SyncDecision.upload
        )

    # ── unknown base, no clocks (replaces the old unknown_base legacy tie) ──
    def test_no_base_no_clocks_different_content_is_concurrent_tie_break(self):
        # First-ever contact with differing content: concurrent ⇒ tie-break,
        # never a legacy mtime fallback.
        assert resolve_three_way("zzz", None, "aaa", None, None) is (SyncDecision.conflict_upload)
        assert resolve_three_way("aaa", None, "zzz", None, None) is (SyncDecision.conflict_download)

    def test_no_base_remote_has_clock_remote_dominates(self):
        # Remote has causal history, local has none (empty clock) ⇒ dominated.
        assert resolve_three_way("h1", None, "h2", {CID_B: 1}, None) is (SyncDecision.download)

    def test_no_base_local_has_clock_local_dominates(self):
        assert resolve_three_way("h2", {CID_A: 1}, "h1", None, None) is SyncDecision.upload

    # ── equal-clock anomaly (defensive: treated as concurrent) ──────────────
    def test_equal_clocks_different_hashes_concurrent(self):
        assert resolve_three_way("zzz", {CID_A: 1}, "aaa", {CID_A: 1}, "base") is (
            SyncDecision.conflict_upload
        )

    # ── relay scenario (core motivation: no false conflict via relay) ───────
    def test_relayed_version_dominates_no_false_conflict(self):
        # C holds the base {S:3}; A's edit {S:3,A:1} relays to C via B.
        # C compares its {S:3} against the relayed {S:3,A:1} ⇒ dominated ⇒
        # download, NOT a conflict.
        assert (
            resolve_three_way(
                "h0",
                {CID_S: 3},
                "h1",
                {CID_S: 3, CID_A: 1},
                "h0",
            )
            is SyncDecision.download
        )

    # ── absent-file (deletion) cases flow through hash logic ────────────────
    def test_both_absent_is_in_sync(self):
        assert resolve_three_way(None, None, None, None, "base") is SyncDecision.in_sync

    def test_local_deleted_remote_unchanged_uploads(self):
        assert resolve_three_way(None, None, "base", {CID_A: 1}, "base") is (SyncDecision.upload)

    def test_remote_deleted_local_unchanged_downloads(self):
        assert resolve_three_way("base", {CID_A: 1}, None, None, "base") is (SyncDecision.download)


class TestSyncStateStoreMutation:
    def test_record_and_get(self):
        store = SyncStateStore()
        store.record(
            "a/b.txt",
            base_hash="hh",
            version_id="vid",
            origin_cid=CID_A,
            timestamp=42,
            vclock={CID_A: 3},
        )
        entry = store.get("a/b.txt")
        assert entry is not None
        assert entry["base_hash"] == "hh"
        assert entry["version_id"] == "vid"
        assert entry["origin_cid"] == CID_A
        assert entry["ts"] == 42
        assert entry["vclock"] == {CID_A: 3}

    def test_record_defaults_version_id_ts_and_empty_vclock(self):
        store = SyncStateStore()
        store.record("x.txt", base_hash="hh")
        entry = store.get("x.txt")
        assert entry is not None
        assert entry["version_id"]  # auto-minted, non-empty
        assert entry["origin_cid"] is None
        assert entry["ts"] > 0
        assert entry["vclock"] == {}

    def test_base_hash_helper(self):
        store = SyncStateStore()
        store.record("x.txt", base_hash="hh")
        assert store.base_hash("x.txt") == "hh"
        assert store.base_hash("missing.txt") is None

    def test_record_overwrites(self):
        store = SyncStateStore()
        store.record("x.txt", base_hash="old", vclock={CID_A: 1})
        store.record("x.txt", base_hash="new", vclock={CID_A: 2})
        assert store.base_hash("x.txt") == "new"
        assert store.get("x.txt")["vclock"] == {CID_A: 2}
        assert len(store) == 1

    def test_clear(self):
        store = SyncStateStore()
        store.record("x.txt", base_hash="hh")
        assert store.clear("x.txt") is True
        assert store.clear("x.txt") is False
        assert store.get("x.txt") is None

    def test_retain_drops_stale(self):
        store = SyncStateStore()
        store.record("keep.txt", base_hash="h1")
        store.record("drop.txt", base_hash="h2")
        dropped = store.retain(["keep.txt"])
        assert dropped == 1
        assert store.base_hash("keep.txt") == "h1"
        assert store.get("drop.txt") is None

    def test_move_carries_every_field_unchanged(self):
        store = SyncStateStore()
        store.record(
            "old.txt",
            base_hash="hh",
            version_id="vid",
            origin_cid=CID_A,
            timestamp=42,
            vclock={CID_A: 3},
            corrected_mtime=99,
        )

        assert store.move("old.txt", "new.txt") is True

        assert store.get("old.txt") is None
        entry = store.get("new.txt")
        assert entry == {
            "base_hash": "hh",
            "version_id": "vid",
            "origin_cid": CID_A,
            "ts": 42,
            "vclock": {CID_A: 3},
            "corrected_mtime": 99,
        }

    def test_move_missing_source_is_a_noop(self):
        store = SyncStateStore()
        assert store.move("missing.txt", "new.txt") is False
        assert len(store) == 0

    def test_move_many_clears_sources_before_writing_destinations(self):
        store = SyncStateStore()
        store.record("a", base_hash="ha")
        store.record("b", base_hash="hb")

        assert store.move_many([("a", "b"), ("b", "c")]) == 2

        assert store.get("a") is None
        assert store.base_hash("b") == "ha"
        assert store.base_hash("c") == "hb"

    def test_move_persists_through_save_and_load(self, tmp_path):
        db_path = tmp_path / "state db"
        first = SyncStateStore(db_path=db_path, folder_id="folder-1")
        first.record("old.txt", base_hash="hh", vclock={CID_A: 5})

        assert first.move("old.txt", "new.txt") is True
        first.save()

        reloaded = SyncStateStore(db_path=db_path, folder_id="folder-1")
        reloaded.load()
        assert reloaded.get("old.txt") is None
        assert reloaded.base_hash("new.txt") == "hh"


_FOLDER = "11111111-1111-4111-8111-111111111111"


def _version_store(tmp_path, folder_id=_FOLDER):
    return SyncStateStore(
        db_path=str(tmp_path / "state DB"),
        folder_id=folder_id,
        canonical_path=str(tmp_path / "bucket"),
    )


class TestUnconfirmedEdits:
    """A local edit keeps the last content both sides agreed on as its ancestor."""

    @staticmethod
    def _edit(store: SyncStateStore, content: str, counter: int = 2) -> None:
        store.record_local_edit("a.txt", content, vclock={CID_A: counter}, origin_cid=CID_A)

    def test_an_edit_keeps_the_confirmed_hash_through_a_reload(self, tmp_path):
        store = _version_store(tmp_path)
        store.record("a.txt", base_hash="agreed", vclock={CID_A: 1})
        self._edit(store, "first")
        self._edit(store, "second", 3)
        store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert reloaded.base_hash("a.txt") == "second"
        assert confirmed_hash(reloaded.get("a.txt")) == "agreed"

    def test_a_file_that_was_never_synced_has_no_confirmed_hash(self):
        store = SyncStateStore()
        self._edit(store, "first")

        assert confirmed_hash(store.get("a.txt")) is None
        assert confirmed_hash(None) is None

    def test_an_edit_back_to_the_confirmed_content_is_confirmed(self):
        store = SyncStateStore()
        store.record("a.txt", base_hash="agreed", vclock={CID_A: 1})
        self._edit(store, "other")
        self._edit(store, "agreed", 3)

        assert confirmed_hash(store.get("a.txt")) == "agreed"
        assert "synced_hash" not in (store.get("a.txt") or {})

    @pytest.mark.parametrize("how", ["record", "confirm"])
    def test_a_sync_confirms_the_edit_on_disk_too(self, tmp_path, how):
        store = _version_store(tmp_path)
        store.record("a.txt", base_hash="agreed", vclock={CID_A: 1})
        self._edit(store, "edit")
        store.save()
        if how == "record":
            store.record("a.txt", base_hash="edit", vclock={CID_A: 2})
        else:
            assert store.confirm("a.txt", "edit") is True
        store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert confirmed_hash(reloaded.get("a.txt")) == "edit"

    def test_confirming_other_content_changes_nothing(self):
        store = SyncStateStore()
        self._edit(store, "edit")

        assert store.confirm("a.txt", "something else") is False
        assert store.confirm("missing.txt", "edit") is False
        assert confirmed_hash(store.get("a.txt")) is None

    def test_a_rename_carries_the_unconfirmed_edit(self, tmp_path):
        store = _version_store(tmp_path)
        store.record("a.txt", base_hash="agreed", vclock={CID_A: 1})
        self._edit(store, "edit")
        store.save()
        store.move("a.txt", "b.txt")
        store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert confirmed_hash(reloaded.get("b.txt")) == "agreed"
        # The old path starts afresh: no ancestor is left behind.
        reloaded.record("a.txt", base_hash="new", vclock={CID_A: 3})
        assert confirmed_hash(reloaded.get("a.txt")) == "new"


class TestReplaceVclock:
    def test_only_the_clock_changes(self, tmp_path):
        store = _version_store(tmp_path)
        store.record("a.txt", "h1", origin_cid=CID_A, vclock={CID_A: 1}, corrected_mtime=7)
        assert store.replace_vclock("a.txt", {CID_A: 2}) is True
        entry = store.get("a.txt")
        assert entry["vclock"] == {CID_A: 2}
        assert (entry["base_hash"], entry["origin_cid"], entry["corrected_mtime"]) == (
            "h1",
            CID_A,
            7,
        )
        assert confirmed_hash(entry) == "h1"

    def test_an_unconfirmed_edit_stays_unconfirmed(self, tmp_path):
        store = _version_store(tmp_path)
        store.record("a.txt", "h1", vclock={CID_A: 1})
        store.record_local_edit("a.txt", "h2", vclock={CID_A: 2}, origin_cid=CID_A)
        assert store.replace_vclock("a.txt", {CID_A: 3}) is True
        assert confirmed_hash(store.get("a.txt")) == "h1"

    def test_a_missing_entry_or_the_same_clock_is_a_noop(self, tmp_path):
        store = _version_store(tmp_path)
        assert store.replace_vclock("a.txt", {CID_A: 1}) is False
        store.record("a.txt", "h1", vclock={CID_A: 1})
        assert store.replace_vclock("a.txt", {CID_A: 1}) is False


class TestSyncStateStorePersistence:
    def test_save_and_load(self, tmp_path):
        store = _version_store(tmp_path)
        store.record(
            "a/b.txt",
            base_hash="hh",
            version_id="vid",
            origin_cid=CID_A,
            timestamp=7,
            vclock={CID_A: 3, CID_B: 1},
        )
        store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        entry = reloaded.get("a/b.txt")
        assert entry is not None
        assert entry["base_hash"] == "hh"
        assert entry["version_id"] == "vid"
        assert entry["origin_cid"] == CID_A
        assert entry["ts"] == 7
        assert entry["vclock"] == {CID_A: 3, CID_B: 1}

    def test_load_missing_db_is_empty(self, tmp_path):
        store = _version_store(tmp_path)
        store.load()
        assert len(store) == 0

    def test_save_without_backend_is_noop(self):
        store = SyncStateStore()
        store.record("x.txt", base_hash="hh")
        assert store.save() is None
        entry = store.get("x.txt")
        assert entry is not None
        assert entry["base_hash"] == "hh"

    def test_load_drops_entries_without_vclock(self, tmp_path):
        from hsync_common.models.sqlstore import get_state_db
        from hsync_common.models.tombstone import tombstone_key

        store = _version_store(tmp_path)
        store.load()
        db = get_state_db(str(tmp_path / "state DB"))
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, ?, 'h', 'v', NULL, 7, '', 0)
            """,
            (_FOLDER, tombstone_key("novclock")),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, ?, 'h', 'v', NULL, 7, '{}', 0)
            """,
            (_FOLDER, tombstone_key("ok")),
        )
        store.load()
        entries = store.iter_entries()
        assert len(entries) == 1
        _, entry = entries[0]
        assert entry["base_hash"] == "h"
        assert entry["vclock"] == {}

    def test_load_skips_entries_without_base_hash(self, tmp_path):
        from hsync_common.models.sqlstore import get_state_db

        store = _version_store(tmp_path)
        store.load()
        db = get_state_db(str(tmp_path / "state DB"))
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'k1', '', 'v', NULL, 7, '{}', 0)
            """,
            (_FOLDER,),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'k2', 'h', 'v', NULL, 7, ?, 0)
            """,
            (_FOLDER, f'{{"{CID_A}": 1}}'),
        )
        store.load()
        assert len(store) == 1

    def test_load_skips_entries_with_malformed_ts(self, tmp_path):
        from hsync_common.models.sqlstore import get_state_db

        store = _version_store(tmp_path)
        store.load()
        db = get_state_db(str(tmp_path / "state DB"))
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'ok', 'h', 'v', NULL, 7, '{}', 0)
            """,
            (_FOLDER,),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'bad-ts', 'h', 'v', NULL, 'abc', '{}', 0)
            """,
            (_FOLDER,),
        )
        store.load()
        assert len(store) == 1

    def test_load_drops_malformed_vclock_entries(self, tmp_path):
        from hsync_common.models.sqlstore import get_state_db

        store = _version_store(tmp_path)
        store.load()
        db = get_state_db(str(tmp_path / "state DB"))
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'ok', 'h', 'v', NULL, 7, ?, 0)
            """,
            (_FOLDER, f'{{"{CID_A}": 1}}'),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'bad-value', 'h', 'v', NULL, 7, '{"x": "not-int"}', 0)
            """,
            (_FOLDER,),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'neg-counter', 'h', 'v', NULL, 7, ?, 0)
            """,
            (_FOLDER, f'{{"{CID_A}": -1}}'),
        )
        db.conn.execute(
            """
            INSERT INTO versions
              (folder_id, key, base_hash, version_id, origin_cid, ts, vclock, corrected_mtime)
            VALUES (?, 'non-dict', 'h', 'v', NULL, 7, '[1, 2]', 0)
            """,
            (_FOLDER,),
        )
        store.load()
        assert len(store) == 1
        _, ok = store.iter_entries()[0]
        assert ok["vclock"] == {CID_A: 1}

    def test_retain_persists_deletions(self, tmp_path):
        store = _version_store(tmp_path)
        keep = [f"keep-{i}.txt" for i in range(1200)]
        drop = [f"drop-{i}.txt" for i in range(50)]
        for name in keep + drop:
            store.record(name, base_hash="h")
        store.save()
        dropped = store.retain(keep)
        store.save()
        assert dropped == 50
        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert len(reloaded) == 1200
        assert reloaded.base_hash("keep-0.txt") == "h"
        assert reloaded.get("drop-0.txt") is None

    def test_incremental_save_leaves_untouched_rows(self, tmp_path):
        """A later save only re-persists the touched keys.

        Regression for the server upload 500s: the previous full-map persist
        deleted through a temporary table whose ``DROP`` ran while the delete
        cursor was still open, raising ``sqlite3.OperationalError: database
        table is locked``. The incremental save deletes/upserts only the
        marked keys, so untouched rows survive without a temp table.
        """
        store = _version_store(tmp_path)
        store.record("keep.txt", base_hash="hk")
        store.record("other.txt", base_hash="ho")
        store.save()

        store.record("new.txt", base_hash="hn")
        store.clear("other.txt")
        store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert reloaded.base_hash("keep.txt") == "hk"
        assert reloaded.base_hash("new.txt") == "hn"
        assert reloaded.base_hash("other.txt") is None

    def test_incremental_save_inside_caller_transaction(self, tmp_path):
        """Saving while a transaction is already open stays consistent."""
        from hsync_common.models.sqlstore import get_state_db

        store = _version_store(tmp_path)
        store.record("a.txt", base_hash="h")
        store.save()

        db = get_state_db(str(tmp_path / "state DB"))
        with db.transaction():
            store.record("b.txt", base_hash="h")
            store.save()
            store.clear("a.txt")
            store.save()

        reloaded = _version_store(tmp_path)
        reloaded.load()
        assert reloaded.base_hash("a.txt") is None
        assert reloaded.base_hash("b.txt") == "h"


class TestFileVersionTypedDict:
    def test_construct(self):
        v: FileVersion = {
            "base_hash": "h",
            "version_id": "v",
            "origin_cid": None,
            "ts": 1,
            "vclock": {},
            "corrected_mtime": 0,
        }
        assert v["base_hash"] == "h"
        assert v["corrected_mtime"] == 0

    def test_version_info_construct(self):
        vi: VersionInfo = {
            "vclock": {CID_A: 1},
            "version_id": "v",
            "origin_cid": CID_A,
            "ts": 1,
            "corrected_mtime": 0,
        }
        assert vi["vclock"] == {CID_A: 1}
