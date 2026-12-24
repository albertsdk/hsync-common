# ADR 0068 — Server release check: discovery only, automatic check opt-in

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

An `hsync-server` operator learns about a new release only from their package
manager, a container registry or the release page. The web admin console
(ADR-0067) is where the operator already looks at the server's health, so it is
the natural place to say "a newer release exists".

The same constraints as the desktop check (ADR-0048) apply: the server ships
through several channels (GHCR image, `.deb`, `.rpm`, native binaries,
`install.sh`, PyPI), each with its own upgrade path; release artifacts carry no
signature the server could verify; and the project avoids unsolicited outbound
requests, while a lookup necessarily shows the server's address to the release
host. Unlike the desktop app, the server is a long-running process: a check at
startup alone could go stale for months.

## Decision

`hsync-server` performs a **release check only**, never a self-update.

- The lookup is the one the desktop already uses, moved to
  `hsync-common/hsync_common/releases.py`: a `HEAD` on the project's pinned
  `releases/latest` redirect, reading the tag from the final URL. No GitHub
  API, no token, no identifier; GitHub never resolves `latest` to a prerelease.
- `GET /api/v1/admin/update` returns the last answer without any request;
  `POST /api/v1/admin/update/check` asks GitHub now. Both are admin-only. The
  console's dashboard shows the answer, a **Check now** button and the release
  page link, and raises an alert when a newer release exists.
- The automatic check is **opt-in** (`HSYNC_UPDATE_CHECK`, default off, editable
  from the console and applied live). When on, the server checks at startup and
  then 24 hours after the last answer; a manual check counts as that answer, so
  the server never asks more than once a day on its own.
- The answer is kept in memory only. A failed check keeps the release found
  before and is reported as failed; it never raises an alert of its own.
- Concurrent checks share one request.

Rejected alternatives: a self-updater (no signed artifacts, and each channel
already upgrades itself), the GitHub API (rate limits, nothing it adds), an
always-on check (no consent), and persisting the answer (a restart is meant to
check again, and nothing else needs it).

## Consequences

- With the setting off the server makes no outbound request unless an admin
  presses the button; with it on, one request a day to `github.com`.
- `hsync-desktop` and `hsync-server` share version parsing, SemVer precedence
  and the lookup: a fix to either lands in both.
- The upgrade itself stays with the operator's channel; the docs
  (`hsync-server/docs/web-console.md`) say so.
- Tests: `hsync-common/tests/test_releases.py` (parsing, precedence, lookup),
  `hsync-server/tests/test_update_check.py` (API, schedule, sharing),
  `hsync-server/webui/src/pages/UpdateSection.test.tsx` (console).
