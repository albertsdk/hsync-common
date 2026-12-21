#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Relative-link checker for the HSYNC markdown docs.

Scans every ``*.md`` file under the given root(s) and verifies that each
relative link (``[text](path)``) and inline image points to a file or directory
that actually exists, and that a ``#section`` fragment (also a same-page
``#section`` link) names a heading of the target page. Links to another HSYNC
repository on GitHub (``https://github.com/albertsdk/hsync-*/blob/main/...``)
are checked the same way against the sibling checkout when it is present.
Other external links (``http(s)://``, ``mailto:``) and absolute paths are
skipped. Links that resolve *outside* the
scanned root (cross-project references between sibling repos) are also skipped:
they are unresolvable when a single repo is checked out in isolation and are
validated instead by the monorepo-root scan that includes every project. Exits
non-zero on the first set of broken links so it can gate CI / ``make
docs-link-check``.

Usage::

    check_doc_links.py [ROOT ...]

With no arguments it scans the repository root (the ``hsync-common`` checkout).
The root ``Makefile`` passes the workspace root (``.``) to scan every project.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# scripts/dev/check_doc_links.py -> parents[2] == repo root (hsync-common).
REPO_ROOT = Path(__file__).resolve().parents[2]

# Directories that never contain authored docs we want to validate.
EXCLUDE_DIRS = {
    ".git",
    ".kilo",
    ".venv",
    "node_modules",
    "build",
    ".gradle",
    ".pytest_cache",
    "__pycache__",
    "dist",
    ".idea",
}

# [text](target) and ![alt](target); capture the target only.
_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_SKIP_PREFIXES = ("http://", "https://", "mailto:", "tel:", "#", "//")

# Links to a file of an HSYNC repository on GitHub: repository, path, fragment.
_GITHUB_URL_RE = re.compile(
    r"^https://github\.com/albertsdk/(hsync-[a-z0-9-]+)/(?:blob|tree)/main/([^#?]*)(?:#(.*))?$"
)
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HTML_ANCHOR_RE = re.compile(r"""<a\s+(?:name|id)=["']([^"']+)["']""")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_ANCHORS_CACHE: dict[Path, frozenset[str]] = {}

# Projects whose documentation is referenced across the monorepo. Relative
# links pointing into these projects are broken when a single repo is checked
# out in isolation (CI / GitHub browsing). In user-facing docs (``docs/``)
# they must use absolute GitHub URLs; in the agent wiki (``llm-wiki/``) they
# are allowed to stay relative because the monorepo is always checked out
# together when agents run.
_HSYNC_PROJECTS = {
    "hsync-common",
    "hsync-client",
    "hsync-server",
    "hsync-desktop",
    "hsync-android",
    "hsync-rendezvous",
}

# Projects whose wiki symbol anchors are enforced (all migrated to
# ``file.py::symbol``). The warning path below remains for any project not listed.
_ENFORCED_PROJECTS = {
    "hsync-common",
    "hsync-server",
    "hsync-rendezvous",
    "hsync-client",
    "hsync-desktop",
    "hsync-android",
}

# Wiki symbol anchors: ``path/to/file.py::symbol`` and the legacy
# ``path/to/file.py:123`` line form we are retiring.
_ANCHOR_SPAN_RE = re.compile(r"`([^`\n]+)`")
_ANCHOR_PATTERN = re.compile(r"^([A-Za-z0-9_./-]+\.(?:py|kt|rs))::([A-Za-z_][A-Za-z0-9_.]*)$")
_LEGACY_LINE_PATTERN = re.compile(r"^([A-Za-z0-9_./-]+\.(?:py|kt|rs)):\d+$")

# Directories pruned when resolving an anchor by path suffix (last resort for
# projects whose sources live under a non-package root, e.g. Android's
# ``app/src/main/java/<package>/``).
_ANCHOR_SKIP_DIRS = {
    ".git",
    ".gradle",
    ".kilo",
    "build",
    "dist",
    "node_modules",
    "__pycache__",
    ".venv",
}
_ANCHOR_TEST_MARKERS = ("/test/", "/androidtest/")
_SUFFIX_INDEX_CACHE: dict[Path, dict[str, list[Path]]] = {}


def _is_cross_project_link(target: str) -> bool:
    """Return True when *target* is a relative path into another HSYNC project.

    A target like ``../../hsync-common/docs/foo.md`` or
    ``../../../hsync-server/docs/bar.md`` is recognised as a cross-project
    reference that will not resolve on GitHub when browsing a single repo.
    """
    first = target.lstrip("./").split("/", 1)[0]
    return first in _HSYNC_PROJECTS


def _is_user_docs(md_file: Path, root: Path) -> bool:
    """Return True when *md_file* lives under a user-facing ``docs/`` tree.

    Cross-project relative links are forbidden here (they break on GitHub when
    a single repo is checked out) and must be absolute GitHub URLs instead.
    The agent wiki (``llm-wiki/``) is exempt: it is only consumed inside the
    monorepo, where relative cross-project paths always resolve.
    """
    return "docs" in md_file.relative_to(root).parts


def iter_markdown_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*.md"):
        if any(part in EXCLUDE_DIRS for part in path.relative_to(root).parts):
            continue
        files.append(path)
    return sorted(files)


def extract_targets(text: str) -> list[str]:
    targets: list[str] = []
    for raw in _LINK_RE.findall(text):
        target = raw.strip()
        # Drop optional link titles: [x](path "title").
        if " " in target:
            target = target.split(" ", 1)[0]
        targets.append(target)
    return targets


def is_checkable(target: str) -> bool:
    if not target:
        return False
    if target.startswith(_SKIP_PREFIXES):
        return False
    # Absolute filesystem paths are environment-specific: do not validate.
    return not target.startswith("/")


def resolve(md_file: Path, target: str) -> Path:
    # Strip anchor / query fragments before resolving the filesystem path.
    path_part = target.split("#", 1)[0].split("?", 1)[0]
    return (md_file.parent / path_part).resolve()


def _heading_slug(heading: str) -> str:
    """Return GitHub's anchor slug for a markdown *heading* text."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)  # [text](url) -> text
    text = text.replace("`", "").strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def markdown_anchors(md_file: Path) -> frozenset[str]:
    """Return the ``#fragment`` targets *md_file* defines (headings, ``<a id>``).

    Repeated headings get GitHub's ``-1``, ``-2`` suffixes; headings inside
    fenced code blocks are ignored.
    """
    cached = _ANCHORS_CACHE.get(md_file)
    if cached is not None:
        return cached
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    in_fence = False
    for line in md_file.read_text(encoding="utf-8").splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        anchors.update(_HTML_ANCHOR_RE.findall(line))
        heading = _HEADING_RE.match(line)
        if heading:
            slug = _heading_slug(heading.group(2))
            count = seen.get(slug, 0)
            anchors.add(slug if count == 0 else f"{slug}-{count}")
            seen[slug] = count + 1
    result = frozenset(anchors)
    _ANCHORS_CACHE[md_file] = result
    return result


def _fragment_ok(target_file: Path, fragment: str) -> bool:
    """Return True when *fragment* is empty, not a markdown page, or a heading of it."""
    if not fragment or target_file.suffix != ".md" or not target_file.is_file():
        return True
    return fragment in markdown_anchors(target_file)


def _github_repo_dir(md_file: Path, repo: str) -> Path | None:
    """Return the local checkout of *repo* seen from *md_file*, if any.

    *md_file* may belong to *repo* itself or to a sibling repository; a repo that
    is not checked out next to it returns ``None`` (the link is not validated).
    """
    for parent in md_file.parents:
        if parent.name == repo:
            return parent
        if (parent / repo).is_dir():
            return parent / repo
    return None


def find_broken_github_links(root: Path) -> tuple[list[tuple[Path, str]], int]:
    """Return ``(broken, checked)`` for links to HSYNC repositories on GitHub.

    A link is broken when the file it names, or its ``#fragment`` heading, does
    not exist in the local checkout of that repository.
    """
    broken: list[tuple[Path, str]] = []
    checked = 0
    for md_file in iter_markdown_files(root):
        for target in extract_targets(md_file.read_text(encoding="utf-8")):
            match = _GITHUB_URL_RE.match(target)
            if not match:
                continue
            repo, path, fragment = match.group(1), match.group(2), match.group(3) or ""
            repo_dir = _github_repo_dir(md_file, repo)
            if repo_dir is None:
                continue
            checked += 1
            target_path = repo_dir / path
            if not target_path.exists() or not _fragment_ok(target_path, fragment):
                broken.append((md_file, target))
    return broken, checked


def _relative_link_ok(md_file: Path, target: str) -> bool:
    """Return True when a relative *target* exists and its fragment resolves."""
    resolved = resolve(md_file, target)
    if not resolved.exists():
        return False
    return _fragment_ok(resolved, target.partition("#")[2])


def find_broken_links(root: Path) -> tuple[list[tuple[Path, str]], int]:
    """Return ``(broken, checked)`` for every markdown file under ``root``."""
    broken: list[tuple[Path, str]] = []
    checked = 0

    for md_file in iter_markdown_files(root):
        try:
            text = md_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:  # pragma: no cover - I/O guard
            print(f"WARN: cannot read {md_file}: {exc}", file=sys.stderr)
            continue

        for target in extract_targets(text):
            if target.startswith("#") and len(target) > 1:
                checked += 1
                if not _fragment_ok(md_file, target[1:]):
                    broken.append((md_file, target))
                continue
            if not is_checkable(target):
                continue
            # Cross-project relative links: forbidden in user-facing docs
            # (they break on GitHub when a single repo is checked out and
            # must be absolute GitHub URLs), allowed in the agent wiki
            # (``llm-wiki/``), which is only consumed inside the monorepo.
            if _is_cross_project_link(target):
                if _is_user_docs(md_file, root):
                    broken.append((md_file, target))
                continue
            resolved = resolve(md_file, target)
            if not resolved.is_relative_to(root):
                continue
            checked += 1
            if not _relative_link_ok(md_file, target):
                broken.append((md_file, target))

    return broken, checked


def _is_wiki_file(md_file: Path, root: Path) -> bool:
    """Return True when *md_file* lives under an ``llm-wiki/`` tree."""
    try:
        return "llm-wiki" in md_file.relative_to(root).parts
    except ValueError:
        return False


def _project_base(md_file: Path) -> Path | None:
    """Return the project directory that owns *md_file* (the ``llm-wiki/`` parent).

    When the checker scans the monorepo root, a wiki file lives at
    ``<root>/<project>/llm-wiki/...`` and its anchors are written relative to
    ``<root>/<project>``; when it scans a single repo, the base is the root
    itself. Walking up to the ``llm-wiki`` ancestor handles both cases.
    """
    for parent in md_file.parents:
        if parent.name == "llm-wiki":
            return parent.parent
    return None


def _project_name(md_file: Path, root: Path) -> str:
    """Return the hyphenated project dir name that owns *md_file*."""
    project = _project_base(md_file)
    return project.name if project is not None else root.name


def _is_enforced_file(md_file: Path, root: Path) -> bool:
    """Return True when *md_file*'s project has symbol-anchor enforcement.

    Enforced for migrated wikis (``_ENFORCED_PROJECTS``); the remaining projects
    are migrated later, so their legacy line anchors are non-fatal warnings.
    """
    return _project_name(md_file, root) in _ENFORCED_PROJECTS


def _anchor_project(rel: str) -> str | None:
    """Return the hyphenated project named by *rel*'s first component, if any.

    ``hsync_server/api/x.py`` -> ``hsync-server``; package-relative paths like
    ``api/x.py`` return ``None``.
    """
    normalized = rel.split("/", 1)[0].replace("_", "-")
    return normalized if normalized in _HSYNC_PROJECTS else None


def _suffix_index(project: Path) -> dict[str, list[Path]]:
    """Index *project* files by basename for suffix-based anchor resolution."""
    cached = _SUFFIX_INDEX_CACHE.get(project)
    if cached is not None:
        return cached
    index: dict[str, list[Path]] = {}
    for dirpath, dirnames, filenames in os.walk(project):
        dirnames[:] = [d for d in dirnames if d not in _ANCHOR_SKIP_DIRS]
        for name in filenames:
            index.setdefault(name, []).append(Path(dirpath) / name)
    _SUFFIX_INDEX_CACHE[project] = index
    return index


def _resolve_anchor_file(project: Path, rel: str) -> Path | None:
    """Resolve a wiki anchor file path to an existing file under *project*.

    Anchor paths are written relative to the project root
    (``hsync_server/api/x.py``), the package directory (``api/x.py``,
    ``constants.py``), or a source tree outside the package (Android's
    ``p2p/Election.kt`` under ``app/src/main/java/...``). The first two are
    exact; the last is a unique suffix match preferring non-test sources.
    """
    package_dir = project.name.replace("-", "_")
    candidates = [project / rel]
    if not rel.startswith(package_dir + "/"):
        candidates.append(project / package_dir / rel)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    matches = [
        path
        for path in _suffix_index(project).get(rel.rsplit("/", 1)[-1], [])
        if path.relative_to(project).as_posix().endswith(rel)
    ]
    if not matches:
        return None
    production = [
        path
        for path in matches
        if not any(
            marker in f"/{path.relative_to(project).as_posix().lower()}/"
            for marker in _ANCHOR_TEST_MARKERS
        )
    ]
    pool = production or matches
    return min(pool, key=lambda p: len(p.relative_to(project).as_posix()))


def _symbol_present(path: Path, symbol: str) -> bool:
    """Return True when *symbol* is defined in *path*.

    Only the final dotted component is matched (``File.get`` -> ``get``), and a
    definition-shaped occurrence is required so a mention in a comment or
    docstring does not count as the definition:

    * ``def``/``class`` declarations (``async`` included),
    * module- or class-level assignments, annotated or not (``X = 1``,
      ``X: int = 1``),
    * bare annotated declarations (``X: bool``): how the mixin classes declare
      the attributes they expect the composed window to own,
    * instance/class attribute assignments (``self.X = 1``, ``cls.X = 1``).
    """
    if path.suffix != ".py":
        return True
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    token = symbol.rsplit(".", maxsplit=1)[-1]
    if not token:
        return False
    escaped = re.escape(token)
    def_re = re.compile(rf"(?:^|\n)\s*(?:(?:async\s+)?def\s+{escaped}\b|class\s+{escaped}\b)")
    assign_re = re.compile(rf"(?:^|\n)\s*{escaped}\s*(?::[^=\n]+)?=")
    annotation_re = re.compile(rf"(?:^|\n)\s*{escaped}\s*:[^=\n]*(?:\n|$)")
    attribute_re = re.compile(rf"(?:^|\n)\s*(?:self|cls)\.{escaped}\s*(?::[^=\n]+)?=")
    return bool(
        def_re.search(text)
        or assign_re.search(text)
        or annotation_re.search(text)
        or attribute_re.search(text)
    )


def _anchor_target(project: Path, rel: str) -> tuple[Path, str] | None:
    """Return ``(project_dir, path)`` an anchor's *rel* path resolves against.

    A cross-project anchor resolves in the sibling repository, and is skipped
    (``None``) when that repository is not checked out next to *project*. A
    repository-first path (``hsync-common/hsync_common/x.py``) loses its prefix.
    """
    anchor_project = _anchor_project(rel)
    if anchor_project is None:
        return project, rel
    target_project = project
    if anchor_project != project.name:
        target_project = project.parent / anchor_project
        if not target_project.is_dir():
            return None
    if rel.startswith(anchor_project + "/"):
        rel = rel.split("/", 1)[1]
    return target_project, rel


def find_broken_anchors(
    root: Path,
) -> tuple[list[tuple[Path, str]], list[tuple[Path, str]], int]:
    """Return ``(errors, warnings, checked)`` for wiki symbol anchors under *root*.

    ``errors`` are anchors whose file is missing or whose symbol is not defined
    (or a legacy line anchor in hsync-common) — fatal. ``warnings`` are legacy
    line anchors in the not-yet-migrated sibling wikis — non-fatal.
    """
    errors: list[tuple[Path, str]] = []
    warnings: list[tuple[Path, str]] = []
    checked = 0

    for md_file in iter_markdown_files(root):
        if not _is_wiki_file(md_file, root):
            continue
        enforced = _is_enforced_file(md_file, root)
        project = _project_base(md_file)
        if project is None:
            continue
        try:
            text = md_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):  # pragma: no cover - I/O guard
            continue

        for raw in _ANCHOR_SPAN_RE.findall(text):
            span = raw.strip()
            if _LEGACY_LINE_PATTERN.match(span):
                if enforced:
                    errors.append((md_file, span))
                else:
                    warnings.append((md_file, span))
                continue

            # Symbol anchors are only enforced for migrated projects.
            if not enforced:
                continue

            match = _ANCHOR_PATTERN.match(span)
            if not match:
                continue
            rel, symbol = match.group(1), match.group(2)
            target = _anchor_target(project, rel)
            if target is None:
                continue
            anchor_file = _resolve_anchor_file(*target)
            if anchor_file is None:
                errors.append((md_file, span))
                continue
            checked += 1
            if not _symbol_present(anchor_file, symbol):
                errors.append((md_file, span))

    return errors, warnings, checked


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    roots = [Path(a).resolve() for a in args] if args else [REPO_ROOT]

    broken: list[tuple[Path, str]] = []
    checked = 0
    anchor_errors: list[tuple[Path, str]] = []
    anchor_warnings: list[tuple[Path, str]] = []
    anchor_checked = 0
    for root in roots:
        root_broken, root_checked = find_broken_links(root)
        broken.extend(root_broken)
        checked += root_checked
        github_broken, github_checked = find_broken_github_links(root)
        broken.extend(github_broken)
        checked += github_checked
        errs, warns, achecked = find_broken_anchors(root)
        anchor_errors.extend(errs)
        anchor_warnings.extend(warns)
        anchor_checked += achecked

    if anchor_warnings:
        print(f"Wiki anchor warnings (legacy line anchors, migrate later): {len(anchor_warnings)}")
        for md_file, anchor in anchor_warnings:
            print(f"  {md_file} -> {anchor}")
        print()

    if broken or anchor_errors:
        if broken:
            print(f"Broken links: {len(broken)} (checked {checked})\n")
            for md_file, target in broken:
                print(f"  {md_file} -> {target}")
            print()
        if anchor_errors:
            print(f"Broken wiki anchors: {len(anchor_errors)} (checked {anchor_checked})\n")
            for md_file, anchor in anchor_errors:
                print(f"  {md_file} -> {anchor}")
        return 1

    print(f"docs-link-check OK: {checked} links valid, {anchor_checked} wiki anchors valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
