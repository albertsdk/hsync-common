# hsync-common — Agent Guidance

Rules for AI coding agents working in this repository: the shared library and
the wire-protocol single source of truth (Python). This file holds what most
tasks need. Read the linked files when the task calls for them:

| Read | When |
| --- | --- |
| [`agents/quality-gate.md`](agents/quality-gate.md) | Before writing or reviewing code: full quality gate, coding standards, test rules |
| [`agents/docs.md`](agents/docs.md) | Before writing `docs/` or `llm-wiki/` pages: structure, style, drift prevention |

## Git and commits

* This repository is its own git repository; commit here, never from a parent
  directory. If `git rev-parse --git-dir` fails, stop and report it: never
  `git init`.
* Before every commit, read `git status --short` and `git diff --cached`. Stage
  explicit paths; other work in progress may be present.
* Never stage `*.env` files (they hold credentials) or build outputs.
* Commit messages: English, Conventional Commits `type(scope): description`
  (feat, fix, docs, style, refactor, test, chore, perf, ci, build); concise.
* After changing a `uses:` in a GitHub workflow, run `gh actions-lock` and commit
  `.github/workflows/actions.lock` together with the workflow.

## Language and comments

* English only for code comments, docstrings, error messages, CLI help, commit
  messages, `llm-wiki/`, and `docs/`.
* Comment only what the code cannot say (rationale, invariants, protocol
  constraints, gotchas); delete comments that restate the code.

## Documentation

* **Before exploring or changing code**, read `llm-wiki/README.md` and the pages
  it points to; follow their `path/to/file::symbol` references. The wiki is a
  map: the code is the source of truth.
* A user-visible change (behaviour, commands, options, configuration, defaults,
  procedures) updates `docs/` in the same task; removed features lose their docs.
* Update `llm-wiki/` only when the change alters what it records: module layout,
  entry points, invariants, cross-repo contracts or decisions. Reference code as
  `path/to/file::symbol` (never line numbers) instead of copying values;
  `python scripts/dev/check_doc_links.py` must pass.

## ⚠️ Domain-Critical Rules

* **P2P Rendezvous & Master Election**
  Before modifying any logic related to these mechanisms, you **MUST** read and follow the specifications outlined in `hsync-common/docs/p2p-protocol.md`.

* **Packaging WD My Cloud OS5 (cross-repository)**
  The WD OS5 package lives in its own repository, `hsync-wd-os5`
  (`packaging/Apkg`). Any change to CLI flags, environment variables
  (`HSYNC_*`), or user-facing behaviors/defaults **REQUIRES** a synchronous
  update of that repository: `packaging/Apkg/start.sh`, `install.sh`,
  `web/index.html`, `web/app.js`, `web/config_get.php`, `web/config_set.php`,
  the action endpoints, the i18n dictionaries and its `docs/configuration.md`.
  Keep flags, key whitelists and i18n strings aligned across every language in
  `SUPPORTED` (`web/app.js`). Do not reintroduce packaging code into
  `hsync-client`.

## 🚀 Evolution & Breaking Changes

* **Zero Backward Compatibility**
  There are no existing production environments. **Backward compatibility is NOT required when the requested design intentionally changes a contract.** Prioritize the ideal architecture and optimal design over supporting legacy states, but do not introduce unrelated breaking changes. Update all affected consumers, models, tests, schemas, fixtures, protocol versions, persisted assumptions, and documentation atomically.

* **Clean Breaking Changes**
  Treat every major intervention as a completely new version of the application. Implement rigid contracts, mandatory protocol versions, and strict data fields. **CATEGORICALLY REMOVE** shims, legacy channels, migration phases, and fallback logic.

## Quality gate

1. Before coding: state the observable behavior, affected contracts and
   consumers, failure and boundary cases, and existing code or tests to reuse.
2. Implement the smallest complete change: no speculative features, broad
   catches, silent fallbacks, weakened tests, or unrelated refactors. Reuse or
   extract shared logic instead of copying it.
3. Verify separately: re-read the request, read the full `git diff`, trace error
   and edge paths, check models, callers, schemas, and docs agree, then run the
   checks, targeted first.
4. Every bug fix gets a regression test that fails before the fix; new behavior
   gets success and failure tests.
5. At most two review-and-fix cycles unless asked. Read what each command
   printed; never report a check as passed if it did not run.
6. Report what changed, commands and results, checks not run and why, and
   remaining risks.

Commands (inside the project, through its local virtualenv; `ruff` is not on
`PATH`, so a bare `ruff` fails with `command not found`):

```bash
.venv/bin/python -m pytest -q tests/TEST_FILE.py   # targeted first
.venv/bin/python -m pytest -q                      # then the full suite
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m mypy hsync_common
```

## Changelog

A user-facing change or bug fix may warrant one short line under
`## [Unreleased]` in `CHANGELOG.md` (Keep a Changelog). **Ask the user before
editing `CHANGELOG.md`.**
