# ADR 0058 — Exclusion reporting: the matcher names the rule, the GUI shows it

- **Status:** Accepted
- **Date:** 2026-01-12

## Context

The ignore rules are `hsync_common.ignore.IgnoreMatcher`'s three layers
(ADR-0013). A consumer that lists the shared folder — the desktop file panel —
lists exactly what the engine synchronises, so an entry an ignore rule skips is
simply **absent**. Nothing tells the user whether a pattern works, matches too
much, or matches nothing at all, and a `.hsyncignore` that silently drops a
folder reads exactly like a folder that syncs.

The field answers this in two different ways. `git check-ignore -v` prints
`<source>:<linenum>:<pattern>`, i.e. *which* rule and *where* it lives. Dropbox
marks an ignored entry with a per-entry badge in the file manager. Syncthing
leaves the question to the pattern file and shows no per-entry state at all.
FreeFileSync lets you exclude a row from its context menu but reports no
reason. The lesson is the separation: a *view* toggle decides what is listed, a
*rule set* decides what is transferred, and a *diagnostic* names the rule.

## Decision

1. **The reason lives in the matcher, not in the GUI.**
   `IgnoreMatcher.explain(path, is_dir)` returns
   `ExclusionReason(kind, pattern, line)`: the layer that decided (`default`,
   `hsyncignore`, `extra`, `internal`) plus the pattern text and, for a
   `.hsyncignore` rule, its 1-based line. It reaches the verdict the same way
   `matches` does and maps pathspec's `CheckResult.index` through a provenance
   table published **atomically with** the compiled spec (`_CompiledSpec`), so
   a concurrent `reload` can never pair a spec with another rule table.
   `matches` stays the scan hot path; `explain` is explicitly diagnostics.
2. **The walk is the engine's walk.** The desktop groups the result by rule
   (`hsync_desktop/file_panel/exclusions.py::scan_exclusions`) with the same
   matcher the client is launched with, and never walks *into* an excluded
   directory: the subtree is excluded with it, so a huge ignored tree costs one
   entry.
3. **Two view options, never a filter.** `ui/show_hidden_files` (dot names) and
   `ui/show_excluded_items` (ignored entries) are per-install `ui/*` keys. Rows
   an option reveals are display-only: excluded rows come from a map of their
   own (`FileTransferTable._excluded`), are never selectable
   (`TransferStatus.EXCLUDED` → no `ItemIsSelectable`), never enter
   `_transfers`, and never move a folder's size, count or status.
4. **The report and the preview are the same walk**: the header menu opens it
   for the current folder, and the `.hsyncignore` editor opens it over the
   editor's *unsaved* text (`IgnoreMatcher(..., ignore_text=…)`).
5. **The row action writes one rule, and only when nothing is running.** The
   row menu can exclude the selection (`/rel/path`, `/rel/path/` for a folder) or
   include an excluded row again (`!` + that rule), built by
   `hsync_common.ignore.literal_pattern` / `::negated_pattern` — anchored, escaped,
   and refused for a name a single line cannot express. The write goes to
   `.hsyncignore` through one atomic batch
   (`hsync_desktop/settings/ignore_rules.py::update_rules`, which toggles instead
   of appending and preserves the file's mode), so the client's watcher sees a
   complete file and reloads once. Every write path uses that one serializer
   (`::write_rules`, with `::read_rules` as its reader): the rules editor too,
   which additionally refuses to save over a file it could not read (read-only
   editor, Save disabled) instead of overwriting rules it never showed. The entry
   is **disabled while a sync runs** — in the row menu, in the Settings button
   that opens the editor, and in the report's *Edit ignore rules…*: the plan
   already computed would describe rules that no longer exist, and the tree the
   user is clicking is being rebuilt underneath. The same rule keeps the row entry
   off for a busy row, for an `extra` exclusion (that layer outranks the ignore
   file, so the negation would lose) and for an engine-owned name (never synced).

## Rejected alternatives

- **Re-deriving the reason in the GUI** (parse `.hsyncignore` again): two
  interpretations of the same rules drift, and the panel would then claim a
  file is synced that the engine drops — the defect that motivated the
  shared-extra-patterns fix in the same change.
- **A dot-name heuristic** for "hidden": wrong in both directions — dotfiles are
  synchronised by default, while `.DS_Store` and `*.tmp` are excluded by
  built-in patterns.
- **Editing arbitrary rules from the report**: the report lists *why* entries
  are out, so offering a free-form editor there would duplicate the editor and
  invite bulk edits nobody reviewed. It links to the existing editor instead;
  the row action is the narrow opposite — one anchored rule per selected entry,
  shown in a confirmation before it is written.
- **Writing the rule without asking**: a one-click edit of a file the user owns,
  whose effect is "this file will never be transferred again", deserves the
  confirmation that Copy and Trash already get.

## Consequences

- `hsync-common` gains a diagnostic API consumed only by `hsync-desktop`; the
  wire protocol, fixtures and the Android mirror are untouched.
- The report describes the *ignore rules*, not the `--subdir` filter: a
  subdirectory restriction is a different concern (a scoped run), and mixing
  the two would report a whole share as excluded.
- The desktop's excluded-row walk is a metadata pass on the UI thread, entered
  only when the option is on or when a reload happens with it on.
