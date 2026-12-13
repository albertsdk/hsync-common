# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Process exit codes for one-shot sync runs.

One-shot runs are HSYNC's primary interface for automation: cron jobs,
CI/CD pipelines, and shell scripts derive their verdict from the process
exit status, never by scraping log output. The codes below are part of
the public contract shared by ``hsync-client`` (the process that exits) and
``hsync-desktop`` (the GUI that classifies a fatal exit). The client docs
under ``hsync-client/docs/scheduling.md`` document the operator-facing table.
"""

from enum import IntEnum

__all__ = ["ExitCode", "exit_code_for_result"]


class ExitCode(IntEnum):
    """Exit codes returned by ``hsync`` in one-shot runs.

    The numeric values are stable API for scripts. The priority order in
    which a completed cycle may surface more than one condition is fixed
    in :func:`exit_code_for_result`.

    Consumers: ``hsync-client`` (exit path) and ``hsync-desktop``
    (``HsyncEngine._on_finished`` classifies the fatal code).
    """

    #: Sync completed without anomalies (or a successful dry-run preview).
    OK = 0
    #: Fatal error: invalid configuration, unreachable server, authentication
    #: failure, directory lock held by another process, or an unexpected
    #: exception. No sync verdict could be produced.
    FATAL = 1
    #: The cycle completed but some transfers failed. Re-runnable: the next
    #: run retries only the missing files.
    TRANSFER_ERRORS = 2
    #: The mass-deletion guard tripped: either some unconfirmed deletions were
    #: skipped (incoming) or the cycle was stopped before anything changed because
    #: too many of this folder's files had vanished (outgoing, including an
    #: emptied folder). Operator review required before they can proceed.
    DELETION_GUARD = 3
    #: Causal conflicts were resolved by preserving ``*_conflicted_copy_*``
    #: files. Requires operator attention.
    CONFLICTS = 4
    #: P2P one-shot: no peer/master was found within the rendezvous timeout;
    #: nothing was synchronized.
    P2P_NO_PEER = 5
    #: The sync folder is unavailable: its root is missing, or a folder that
    #: still tracks state lost its ``.hsyncfolder`` marker (an unmounted drive,
    #: or a folder replaced on purpose). Nothing was synchronized until it is
    #: back (reconnect the drive, or reset the sync state).
    FOLDER_UNAVAILABLE = 6


def exit_code_for_result(
    *,
    failed_transfers: int,
    guard_tripped: bool,
    conflicts: int,
    folder_unavailable: bool = False,
) -> int:
    """Derive the process exit code for a completed sync cycle.

    Priority deliberately follows severity for a script operator: an unavailable
    folder (6) outranks everything — no verdict was produced at all. Then
    transfer errors (2) outrank the deletion guard (3), which outranks conflicts
    (4). A clean cycle with none of the above yields OK (0).

    Consumers: ``hsync-client`` (``main_logic`` / ``p2p_handler``).
    """
    if folder_unavailable:
        return int(ExitCode.FOLDER_UNAVAILABLE)
    if failed_transfers > 0:
        return int(ExitCode.TRANSFER_ERRORS)
    if guard_tripped:
        return int(ExitCode.DELETION_GUARD)
    if conflicts > 0:
        return int(ExitCode.CONFLICTS)
    return int(ExitCode.OK)
