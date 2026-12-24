# ADR 0059 — Periodic full check: engine default on, `0` off, watchdog at two intervals

- **Status:** Accepted
- **Date:** 2026-01-12

## Context

A file watcher is an optimisation, not a guarantee. `inotify` drops events when
its queue overflows, a suspended machine misses everything that happened while it
slept, and a network mount can present a change set nobody is watching at all.
The periodic full check is the only recovery, so what matters is where it starts
and how a user turns it off.

Three consumers ask the question — the CLI, the desktop GUI and the NAS web UI —
and each can state the interval on its own, so the value must have one owner and
one meaning. "Off" needs a spelling that a front-end can express: a flag it can
pass, not the absence of one, because absence means "the documented default".

The watchdog that reports a cycle which outlives the interval has the opposite
failure mode: on a large share or a slow link a healthy cycle simply runs longer
than one interval, and a warning that is always on carries no information.

## Decision

1. **Enabled by default in the engine, one value.** `hsync_common/defaults.py::RESYNC_DEFAULT`
   is the single source of truth. The client (`hsync_client/config/constants.py`) and
   the desktop (`hsync_desktop/config.py::DEFAULT_RESYNC_INTERVAL`) alias it
   instead of repeating the literal, and a parity test guards the alias. Defaults
   in this family come from the engine, never from a GUI's idea of a safe start.
   The WD My Cloud package is the deliberate exception: it ships the check off
   (`HSYNC_INTERVAL=0`) and passes `--interval 0`.
2. **`0` means "off" everywhere.** `-i 0` and `HSYNC_RESYNC=0` are the same
   statement: `hsync_client/cli/options.py::_require_resync` accepts `0` or
   `RESYNC_MIN..RESYNC_MAX` and nothing in between, and the desktop emits
   `-i 0` (never an omitted flag) from
   `hsync_desktop/settings/cli_args.py::_append_timing_args`. Every front-end
   therefore states the interval explicitly, and the stored value is the
   effective value.
3. **The loop owns the off switch.** `hsync_client/sync/cycle.py::periodic_resync`
   returns immediately on a non-positive interval, because its p2p caller starts
   it unconditionally. A fallback interval inside the loop would re-enable a
   feature the user disabled; a guard at one call site cannot be relied on.
4. **The watchdog fires at two intervals.** One overlap between a long cycle and
   a tick stays DEBUG; two mean a whole period passed with no check at all, which
   is when the safety net really is not running and `safety_net_stalled` is
   raised (`_SAFETY_NET_STALL_FACTOR`).
5. **Never two cycles at once.** `periodic_resync` skips its tick while
   `is_sync_cycle_active()`; the flag is a `threading.Event`, not a lock, so the
   watcher keeps broadcasting while a cycle runs.

## Consequences

- The engine default and the GUI field agree on one interval, the WD My Cloud
  package ships the check off on purpose, and a front-end that stores a value
  also honours it.
- `-i 0` is the documented way to disable the check, which any packaging layer
  can pass; the interval flag and the environment variable are interchangeable.
- A genuinely stuck cycle takes twice as long to warn about, and the warning
  then means what it says; a merely slow cycle raises no banner at all.
- Anything that wants a shorter or longer check must say so explicitly: there is
  no ambient fallback left to inherit by accident.
- The parity test (`hsync-desktop/tests/test_defaults_parity.py`) fails if the
  desktop introduces a literal, and
  `hsync-client/tests/test_sync_local.py` pins the disabled and 2×-interval
  behaviour of the loop.
