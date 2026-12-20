# hsync-common — quality gate and coding standards

> Detail for the short rules in [`AGENTS.md`](../AGENTS.md).

## ✅ Implementation Quality Gate

Every code change must pass a bounded implementation and verification cycle before the task may be considered complete.

### 1. Acceptance Criteria Before Implementation

Before modifying code, identify observable behavior and affected consumer/protocol contracts; failure cases, boundaries, security implications, and state transitions; existing implementation and tests; reusable models/utilities; and impacts on client, server, desktop, and Android mirrors. Do not invent unsupported requirements. Apply proportionally to trivial documentation-only or formatting-only changes.

### 2. First Implementation Pass

Implement the smallest complete change satisfying the acceptance criteria. Do not add speculative functionality, hide failures, weaken tests, or change unrelated code.

### 3. Mandatory Verification Pass

After implementation and before finalizing:

1. Re-read the request and acceptance criteria without assuming correctness.
2. Inspect the complete diff, including tests, schemas, golden fixtures, ADRs, changelog, and documentation.
3. Trace normal, invalid-input, empty/missing, limits, serialization, concurrency, cancellation, partial-failure, path-validation, secret-exposure, and injection paths where applicable.
4. Verify consistency across models, type hints, serialization, protocol versions, JSON schemas, fixtures, callers, all consumers, and documentation.
5. Run targeted `.venv/bin/python -m pytest` tests first. When practical, run full `.venv/bin/python -m pytest`, `.venv/bin/python -m ruff check .`, and `.venv/bin/python -m mypy hsync_common` checks configured by the project.
6. Correct every issue found and rerun affected checks.

Documentation reference integrity (Documentation Maintenance §7) is part of step 4: every `path::symbol`, backticked path, link/anchor and quoted derived value in `llm-wiki/` must resolve or be corrected in the same task.

Diff inspection and executed checks are required; stating that the implementation was reviewed is insufficient.

### 4. Regression and Contract Tests

Every bug fix needs a regression test that fails before and passes after the fix. New behavior must cover success and relevant failure/boundary paths. Every protocol change must update generated schemas and committed fixtures, test drift, and update affected Python consumers and Android parity tests atomically. A test may be omitted only when genuinely impractical, with reason and alternative verification reported.

**Black-box tests (`test_bb_*`)** must verify the public contract, never the implementation. Every new `test_bb_*` test must be able to answer **YES** to all of these questions:

* Does the test use only public REST endpoints, documented CLI commands, or protocol WebSocket frames?
* If the internal implementation were completely rewritten while keeping the same contract, would the test still pass?
* Does the test verify a behavior that the end user or a remote client can actually observe?

### 4-bis. Test Environment Isolation

* **Clean start**: every test or fixture must verify that the starting
  environment is clean (no leftover temp files, no stray environment
  variables, no orphaned processes, no global state polluted by a previous
  test).
* **Clean exit**: every test must restore the initial state when it finishes,
  even on error or interruption (use ``try/finally``, ``autouse`` fixtures,
  ``TemporaryFolder``, ``@Before``/``@After``).
* **No cross-test contamination**: a test's outcome must never depend on
  execution order or on whether a previous test failed.

### 5. Bounded Correction Cycle

Fix issues found and repeat relevant verification for at most two review-and-correction cycles unless the user requests more. Do not finalize with known failures. Report environmental or pre-existing blockers precisely, and never claim an unexecuted check passed.

### 6. Definition of Done

Completion requires satisfied acceptance criteria, complete diff review, passing relevant checks, adequate tests, synchronized protocol artifacts/consumers/documentation, and no known correctness or security defect. The final response must state changes, commands and outcomes, omitted checks and reasons, and remaining risks.

For protocol/API contracts, authentication, secrets, destructive sync, persistence, or concurrency changes, request an independent review when available; this does not replace tests or self-verification.

## 🐍 Python Standards & Code Reuse (`*.py`)

### 1. Strict DRY & Duplication Prevention
* **Pre-implementation Check**: Before writing any new function, component, or logic, you **MUST** search the relevant module and shared utility/model locations for an existing implementation. Expand to a repository-wide search only when the wiki and local search are insufficient.
* **No Copy-Paste-Modify**: Copying, pasting, and slightly modifying existing code snippets for a new use case is **STRICTLY PROHIBITED**.
* **Refactoring over Duplication**: If *similar* (but not identical) logic already exists, **DO NOT** create a duplicate. Instead, refactor the existing code to make it more generic, parameterized, and reusable. Briefly explain your refactoring logic when doing so.
* **Rule of Three**: If you identify or need the same logic/code block for a second time, treat it as a warning. If requested for a third time, you **MUST** extract it into a standalone utility function, helper, or common base class.
* **No Inline Helpers**: Writing nested or inline helper functions inside main functions is **PROHIBITED** if the logic is generic and extractable. Always promote exportation and centralized reuse.
* **Semantic Reuse over Superficial Similarity**: Extract shared logic only when behavior, invariants, and reasons to change are the same. Prefer small local duplication over an incorrect or unstable abstraction.

### 2. Typing & Data Models
* **Centralized Models**: Strictly use type hints. For data structures, **ALWAYS** reuse existing models located in the `schemas/` or `models/` directories (Pydantic or Dataclasses).
* **No Manual Parsing**: **DO NOT** perform manual parsing or complex dictionary navigation (e.g., `dict.get()`) if a Pydantic class already exists to validate and instantiate that specific payload type.

### 3. Modularity & Maintainability
* **File Responsibility Control**: Split a file when it contains multiple independently changing responsibilities, not merely because of line count. Do not perform unrelated structural refactoring as part of a narrowly scoped fix.

### 4. Public API Consumer Traceability (`hsync-common`)
* **Declared Consumers**: Every new public function, class, or constant added to `hsync-common` **MUST** state in its docstring or an adjacent comment which consumer(s) are expected to use it (e.g., `hsync-client`, `hsync-server`, `hsync-desktop` mirrors, shared fixtures/tests), so that a future dead-code analysis can trace each symbol back to its intended use.

## ✂️ Comment Policy

* **Verify usefulness before writing**: whenever you add or edit a code comment,
  first check that it conveys information a reader **cannot deduce from the code
  itself** — rationale, invariants, protocol/format constraints, external
  references, non-obvious gotchas. Delete comments that merely restate what the
  code plainly does, paraphrase the next line, or duplicate a name.
* **Simplify without losing meaning**: prefer the shortest wording that preserves
  the non-derivable information; never drop a real constraint just to shorten the
  comment. A comment is justified only when its removal would lose meaning.
* **Keep the code compact**: comments must not add narration, redundant history
  or speculation; keep them focused and the surrounding code lean.

## 💬 Language Policy

* **English-only**: commit messages (subject and body), the internal agent wiki
  (`llm-wiki/`), and the user documentation (`docs/`) MUST be written in
  English, regardless of the language used in the task.
* Commit messages follow Conventional Commits: `type(scope): description`
  (feat, fix, docs, style, refactor, test, chore, perf, ci, build). Keep the
  message concise: precise, but no elaboration.

---

## 🛠️ ruff / pre-commit workflow

All Python projects use ruff plus a `.pre-commit-config.yaml` hook set
(`hsync-wd-os5` included).

### Exit codes — what they actually mean
* `ruff check --fix .` exits **0** when every violation was auto-fixed, and
  **1** when violations REMAIN. A non-zero exit code is therefore a **real
  finding you must read and resolve** — never mask it.
* `ruff format .` exits **0** even when it rewrites files.
* The **pre-commit hooks** are what fail on a modified file: a hook that rewrites
  a staged file aborts the commit. That is the condition to work around, not
  ruff's own exit code.
* `ruff` is NOT on `PATH`; it only exists inside each project's `.venv`. A bare
  `ruff …` yields `command not found` (exit 127). Always invoke it as
  `.venv/bin/python -m ruff`.

### Commit sequence — run these as separate commands and read each result
```
cd hsync-common && .venv/bin/python -m ruff check --fix .
cd hsync-common && .venv/bin/python -m ruff format .
cd hsync-common && git status --short && git diff --cached
cd hsync-common && git add <paths> && git commit -m "type(scope): message"
```
* If step 1 exits non-zero, fix the reported violations before continuing.
* If the commit is aborted because a hook rewrote files, re-stage and retry once:
  `cd hsync-common && git add <paths> && git commit -m "type(scope): message"`.

### Never do this
* **Never** append `|| true` to a `ruff check` command: it discards real lint
  findings and hides a missing binary.
* **Never** chain the sequence with `;` on one line
  (`cd X && a ; b ; git add -A ; git commit`). Only the first segment is guarded,
  so a failed `cd` leaves `ruff format .` running across the whole monorepo and
  `git add -A` / `git commit` executing in the wrong repository — and `git commit`
  would run even after a failed `git add`.
* **Never** run `ruff format .` or `ruff check .` from the workspace root.

ruff is configured via `pyproject.toml` in each project. Do NOT edit ruff config
unless explicitly asked.
