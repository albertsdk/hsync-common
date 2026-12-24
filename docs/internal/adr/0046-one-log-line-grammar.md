# ADR 0046 — One log-line grammar for the client, server and Desktop

- **Status:** Accepted
- **Date:** 2026-10-29

## Context

The client, the server and the Desktop write human-readable log lines, and they
meet in one place: the Desktop's **Log** panel, which renders the `hsync-client`
engine's stdout (launched with `--color=always`) next to the GUI's own status
messages. The client and the server render through loguru
(`hsync_common.logger.build_record_formatter`: timestamp, `[pid]`, correlation
field, level, message); the Desktop has no loguru stack.

A GUI that assembled its lines by hand, or parsed the client's with regexes of its
own, would drift: a different bracket layout that the parser skips, a local wall
clock carrying a UTC suffix, or bare markers with no timestamp and no level in
the same stream.

## Decision

We will keep **one grammar** for these producers, whatever their sink:

```
<timestamp> - [<pid>] [<correlation field> …] LEVEL: message
```

- It is defined once, in `hsync_common.logger`: `LOG_LINE_RE` (parser),
  `format_log_line` (renderer for producers without loguru) and `LOG_LEVELS`
  (the level vocabulary, derived from `LEVEL_STYLES`), next to
  `build_record_formatter` which renders the same shape for the loguru sinks.
- The correlation fields identify the producer, not the layout: `[<client_id>]`
  for the client, `[<request_id>]` for the server, `[desktop]` for the GUI
  (which has no client session, so the Desktop renders its own pid first).
- Timestamps are **UTC** (`Z`) for all of them; a local clock must attach
  its zone instead of being labelled `Z`.
- Desktop phase markers and engine diagnostics are log records too: they are
  emitted through the same renderer (`_append_desktop_log`) as `INFO`/`ERROR`
  lines, never as prefix-less strings.

The rendezvous node is outside the scope: its stderr diagnostics have their own
format (`hsync_rendezvous/core/diagnostics.py`) and never reach that panel.

Rejected alternatives: keeping `[desktop]` as the only identity field (the
parser would still need two grammars, and the client's pid slot would stay
unusable for GUI lines); faking a client CID for the GUI (a fabricated
correlation id is worse than none); stripping `[pid] [cid]` from the client
lines to "meet in the middle" (loses session correlation the desktop relies on).

## Consequences

- The panel is uniform: one parser (`LOG_LINE_RE`) colors the level, harvests
  the client's last errors and reads both producers, so the consumers in
  `hsync-desktop` no longer encode the shape locally.
- Desktop timestamps sort correctly against client lines.
- `format_timestamp` routes through one `_render_timestamp`, so an aware
  instant is always converted to UTC before rendering.
- New Desktop-originated lines go through
  `main_window/ui.py::UiBuildMixin._append_desktop_log`; new levels are added to
  `LEVEL_STYLES` only (the vocabulary follows); the grammar is documented in
  `docs/log-labels.md` and covered by a cross-renderer test in
  `hsync-common/tests/test_logger.py`.
