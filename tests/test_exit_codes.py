# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Contract tests for the shared one-shot exit codes."""

from __future__ import annotations

from hsync_common.exit_codes import ExitCode, exit_code_for_result


class TestExitCodeValues:
    def test_the_numeric_contract_is_stable(self):
        assert [int(code) for code in ExitCode] == [0, 1, 2, 3, 4, 5, 6]

    def test_fatal_is_one(self):
        assert int(ExitCode.FATAL) == 1


class TestExitCodeForResult:
    def test_a_clean_cycle_is_ok(self):
        assert (
            exit_code_for_result(failed_transfers=0, guard_tripped=False, conflicts=0)
            == ExitCode.OK
        )

    def test_an_unavailable_folder_outranks_everything(self):
        assert (
            exit_code_for_result(
                failed_transfers=3,
                guard_tripped=True,
                conflicts=2,
                folder_unavailable=True,
            )
            == ExitCode.FOLDER_UNAVAILABLE
        )

    def test_transfer_errors_outrank_the_guard_and_conflicts(self):
        assert (
            exit_code_for_result(failed_transfers=1, guard_tripped=True, conflicts=1)
            == ExitCode.TRANSFER_ERRORS
        )

    def test_the_guard_outranks_conflicts(self):
        assert (
            exit_code_for_result(failed_transfers=0, guard_tripped=True, conflicts=1)
            == ExitCode.DELETION_GUARD
        )

    def test_conflicts_are_reported_after_the_guard(self):
        assert (
            exit_code_for_result(failed_transfers=0, guard_tripped=False, conflicts=1)
            == ExitCode.CONFLICTS
        )
