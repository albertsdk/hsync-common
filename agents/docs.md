# hsync-common — documentation rules

> Detail for the short rules in [`AGENTS.md`](../AGENTS.md).

## 📚 Documentation Maintenance (Dual-Docs System)

The project maintains two distinct documentation environments. You must understand the difference and maintain both appropriately:
1. **`llm-wiki/` (Internal/Agent Knowledge Base)**: An agent-readable, structured map of the application's architecture, logic, and internal code references.
2. **`docs/` (End-User Technical Documentation)**: Human-readable documentation, user guides, and public API references meant for the final user.

### 1. Wiki-First Navigation
* **Start from the map**: before exploring or changing code, read `llm-wiki/README.md` and the page(s) for the area you touch, then follow their `path::symbol` references into the code. Documentation-only and repository-inspection tasks may skip this.
* **The code is the source of truth**: the wiki tells you where to look, which invariants hold and why; it does not replace reading the code. When the two disagree, fix the wiki.

### 2. What to Keep in Sync
* **`docs/` (user docs)**: a change to user-visible behaviour, commands, options, configuration, defaults or procedures updates `docs/` in the same task; removed features lose their docs.
* **`llm-wiki/` (agent map)**: update it in the same task only when a change alters what the wiki records — module layout or entry points, an invariant or ordering rule, a cross-repo contract, or a decision and its rationale. Behaviour-preserving refactors, new helpers, new tests and changed values need no wiki edit, except fixing references that no longer resolve.
* **Reference check**: `python scripts/dev/check_doc_links.py` (also `make docs-link-check` from the workspace root, and in CI) fails when a wiki `path::symbol` or relative link stops resolving; run it after moving or renaming code.

### 3. Directory Structures
Both doc sets are versioned with their project and committed in the same change
as the code they describe: `llm-wiki/` and `AGENTS.md` included, so a project's
`.gitignore` must not exclude them.

Both follow a recommended **baseline** layout; adapt the exact file set
to the project's nature (library, service, CLI, GUI/mobile app) and keep each
index `README.md` honest about what actually exists.
* **LLM-Wiki (`llm-wiki/`) - Agent Optimized** (baseline):
  * `llm-wiki/README.md` — index / table of contents linking every other doc.
  * `llm-wiki/architecture.md` — high-level system overview and component interactions.
  * `llm-wiki/modules/<module>.md` — internal responsibilities, key classes/functions.
  * `llm-wiki/data-models.md` — the project's core data structures/schemas and their relationships (whatever the language uses: classes, dataclasses, structs, records, DTOs, enums…).
  * `llm-wiki/decisions.md` — log of relevant architectural/design decisions.
  * Add, rename, split or omit files as the project requires (e.g. extra `modules/*` pages); a doc is justified only when it maps to real code.
* **User Docs (`docs/`) - Human Optimized** (only the subset that applies):
  * `docs/README.md` — welcome page, installation, and quickstart for the user.
  * `docs/usage.md` — how to use the software (CLI commands, UI features, or library API).
  * Add domain-appropriate guides when relevant (e.g. `docs/api.md` for a service exposing endpoints; configuration/security/setup guides) and omit what does not apply (an internal library or an app with no public API needs no `api.md`).

### 4. Content & Style Rules
* **For `llm-wiki/` (Map, Not Mirror)**: Write for an LLM consumer, in bullets and tables. Record only what the code does not say quickly: where things live, how components interact, invariants and ordering rules, cross-repo contracts, and the *why*. Do not restate control flow, defaults, flags, env vars or enum members: point to the owning symbol with `path/to/file.py::symbol` (methods `Class.method`; cross-repo paths start with the sibling repo, e.g. `hsync-common/hsync_common/x.py::name`). **Never use line numbers.** Link to `docs/internal/` instead of repeating its diagrams or narratives.
* **For `docs/` (Clear & Explanatory)**: Write for a human developer/user. Provide context, practical examples, and clear step-by-step guides. Do NOT expose internal routing or private function names here; focus on the public interface.
* **Keep the Indexes Honest**: When you add, rename, or delete a doc file in either directory, update the respective `README.md` in the same change.

### 5. User-Docs Authoring Framework (`docs/` only)

When creating or modifying end-user documentation, apply these standard
documentation-engineering rules:

* **Diátaxis roles — one dominant role per file**: every `docs/` file has a
  single dominant role:
  * *Tutorial / Chooser* — a short landing page that picks the path and links
    to what to do next; it never embeds full procedures.
  * *How-To* — a task procedure with concrete, copy-paste commands for **one
    environment only** (no mixed Docker/native or server/p2p blocks in the same
    code fence).
  * *Reference* — command/option/API/table listings; the single source of truth
    for syntax and defaults.
  * *Explanation* — concepts, flows, and why-things-work; it may link to a
    How-To but must NOT embed or restate its procedures.
  Do not write "hybrid" pages (e.g. a reference that contains a full tutorial,
  or a concept guide that duplicates a quick start).
* **Single-source-of-truth (SSOT)**: every command, option, or procedure is
  documented exactly once. Quick-start procedures live only in the dedicated
  getting-started pages; concept/usage pages link to them instead of repeating
  them. Index/splitter pages (`foo.md` linking to `foo-server.md` /
  `foo-p2p.md`, `faq.md`, `examples.md`, `sync-flow.md`, `sync-modes.md`) are
  links only — no content that can drift from the page they point to.
* **Task-based / outcomes-first**: organise content by user goal ("Install",
  "First sync", "Backup", "Schedule", "Migrate"), and structure the docs
  `README.md` as a linear journey (Install → choose mode → configure → operate →
  understand → reference). Never organise by internal module names.
* **One environment per page**: when a procedure differs by installation or
  run mode, split it into separate self-contained pages; a single code fence
  must contain commands for only one environment.
* **Link integrity, atomically**: when adding, renaming, moving, or removing
  sections, update every affected intra-doc anchor, every inter-repo link
  (client↔server), and the docs index in the same change.

### 6. Removal Discipline
* **Delete With the Code**: When a feature or logic is **removed**, delete or update its documentation in BOTH `llm-wiki/` and `docs/` in the same change. Consistent with the project's *Zero Backward Compatibility* stance, do **NOT** keep documentation describing removed functionality.

### 7. Drift Prevention (Reference Integrity)

The wiki must describe the code as it is **now**. Accumulated inaccuracies come from restating facts that the code already owns, so:

* **Reference, never restate, derivable facts.** Point to `path/to/file::symbol` instead of copying values the symbol owns: versions, defaults, thresholds, counts, route paths, CLI flags, enum members, table/column names, and config keys. Write "the version SSOT (`…::VERSION`)" rather than the literal value. A quoted value is acceptable only when it is the point of the sentence (e.g. a limit a reader must know); it must name its owning constant and be updated with it.
* **No history on current-state pages.** `architecture.md`, `data-models.md` and `modules/*` describe the present. Measurements and "was X, now Y" belong in a dated benchmark page or an ADR; delete prose that no longer explains current behavior.
* **Historical mentions must be explicit.** A sentence about removed code is allowed only with an explicit historical marker (e.g. "the old `x.py` shim was removed"); otherwise delete it with the code.
* **Unambiguous cross-repo references.** Use a repository-relative link or a fully qualified `repo/path::symbol`; a bare sibling path (e.g. `hsync_client/p2p.py`) becomes ambiguous as soon as either repository renames the module.
* **One responsibility per page.** Split a page when it describes areas that change independently, so a code change touches the smallest possible doc surface.
* **Verify reference integrity before completion.** Every `path::symbol` must resolve (file exists, declaration exists) and every relative link must exist — `python scripts/dev/check_doc_links.py` checks both; backticked paths, anchors and every quoted derived value must match its owning symbol. Correct or delete stale references in the same task: an unresolved reference is a task defect, not a follow-up.
