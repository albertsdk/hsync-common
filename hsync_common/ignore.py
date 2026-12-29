# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
gitignore-style ignore filtering for HSYNC.

This module provides :class:`IgnoreMatcher`, a thin wrapper around
`pathspec` that combines three layers of rules:

1. **Default ignore patterns** — built-in gitignore-style patterns for
   operating-system cache files (``.DS_Store``, ``Thumbs.db`` …) and
   editor/office temporary files.  These are *always* active and cannot
   be disabled, following the industry standard (Syncthing, rsync,
   Nextcloud, OneDrive).  Dotfiles in general (``.env``, ``.config`` …)
   are **not** excluded: they are synchronised normally.
2. **Bucket-local ``.hsyncignore``** — gitignore-syntax file at the
   bucket root.  Always honoured when present.
3. **Extra patterns** — additional gitignore patterns supplied by the
   client (e.g. from a global user config).

The sentinel file :data:`HSYNCKEEP_FILENAME` is always kept regardless
of any pattern so empty-directory synchronisation keeps working.
"""

from __future__ import annotations

import os
import re
import threading
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from os.path import relpath
from pathlib import Path

from pathspec import PathSpec
from pathspec.patterns.gitignore.spec import GitIgnoreSpecPattern
from pathspec.util import normalize_file

from hsync_common.constants import (
    DEFAULT_IGNORE_PATTERNS,
    HSYNCIGNORE_FILENAME,
    HSYNCKEEP_FILENAME,
)
from hsync_common.models.file import is_partial_file
from hsync_common.path_validation import basename, is_internal_name

# Maximum number of total ignore patterns (defaults + .hsyncignore + extras).
# Beyond this cap the remaining patterns are silently dropped to prevent
# ReDoS from a crafted file with thousands of complex regex-compiled globs.
_MAX_IGNORE_PATTERNS = 1000

# Characters a gitignore parser reads as syntax. A literal pattern escapes each
# of them so a real file name containing one keeps its meaning.
_GITIGNORE_SPECIAL = "*?[\\"


def literal_pattern(rel_path: str, *, is_dir: bool = False) -> str:
    """Build an anchored gitignore rule matching exactly *rel_path*.

    ``rel_path`` is bucket-relative and POSIX (the form every event, scan key and
    ``FileTransfer.filepath`` already uses). The result is anchored at the bucket
    root (a leading ``/``), so an identically named file deeper in the tree is
    untouched — and that leading slash is also what stops a name beginning with
    ``!`` or ``#`` from being read as a negation or a comment. Glob characters in
    the name are escaped, and a folder's rule keeps the trailing ``/`` that makes
    it match the directory (gitignore directory pattern) rather than a file of
    the same name.

    Raises:
        ValueError: the path cannot be written on one line (a name containing a
            newline, or a backslash, which the matcher normalises as a
            separator and so can never match by pattern) or is empty. Refusing
            beats writing a rule that would match something else.

    Consumers: hsync-desktop (the row action that excludes an entry), through
    :func:`negated_pattern` for the reverse direction.
    """
    rel = rel_path.strip("/")
    if not rel:
        raise ValueError("empty path")
    if "\n" in rel or "\r" in rel:
        raise ValueError("a file name containing a line break cannot be written as one rule")
    if "\\" in rel:
        raise ValueError("a file name containing a backslash cannot be written as one rule")
    escaped = "".join(("\\" + ch) if ch in _GITIGNORE_SPECIAL else ch for ch in rel)
    # gitignore trims trailing spaces, so one has to be escaped to survive.
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return f"/{escaped}" + ("/" if is_dir else "")


def negated_pattern(pattern: str) -> str:
    """The gitignore negation of *pattern* (a leading ``!``).

    The caller appends it **after** the rule it cancels: gitignore resolves to
    the last matching pattern, which is also why the negation outranks a
    built-in default but cannot outrank a later extra pattern (the client's
    ``--ignore-pattern`` layer sits after the ignore file).

    Consumers: hsync-desktop (the row action that includes an entry again).
    """
    return "!" + pattern


# Built-in defaults split by shape: literal basenames (``.DS_Store``,
# ``Thumbs.db``, …) become an O(1) frozenset lookup when no user pattern can
# negate them, while the glob patterns keep their gitignore regex semantics.
# Deriving the split from the SSOT tuple means a new default cannot drift.
_DEFAULT_LITERAL_NAMES = frozenset(
    p for p in DEFAULT_IGNORE_PATTERNS if p and not any(c in p for c in "*?[\\/")
)
_DEFAULT_GLOB_PATTERNS = tuple(
    p for p in DEFAULT_IGNORE_PATTERNS if p not in _DEFAULT_LITERAL_NAMES
)

# Where an exclusion rule came from. A consumer shows the kind next to the
# pattern, so the values are stable and language-neutral.
_EXCLUSION_DEFAULT = "default"
_EXCLUSION_HSYNCIGNORE = "hsyncignore"
_EXCLUSION_EXTRA = "extra"
_EXCLUSION_INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class ExclusionReason:
    """Why a path is left out of the sync, and which rule decided it.

    ``kind`` is ``"internal"`` for an engine-owned name (``.hsyncfolder``, a
    ``.hsync-part`` transfer artifact, …), ``"default"`` for a built-in pattern,
    ``"hsyncignore"`` for a rule read from the ignore file (``line`` is its
    1-based line number) or ``"extra"`` for a programmatic pattern. ``pattern``
    is the matching rule text, empty for the name-based kind.

    Consumers: hsync-desktop (exclusion report and row tooltip, through
    :meth:`IgnoreMatcher.explain`). The sync engines only need
    :meth:`IgnoreMatcher.matches`.
    """

    kind: str
    pattern: str = ""
    line: int = 0


@dataclass(frozen=True, slots=True)
class _CompiledSpec:
    """One ``reload`` output, published as a single immutable value.

    Keeping the spec and the provenance it indexes together means a concurrent
    reader can never pair a new spec with an old rule table (or the reverse).
    """

    spec: PathSpec
    patterns: tuple[str, ...]
    sources: tuple[tuple[str, int], ...]
    literal_names: frozenset[str]
    # ``spec``'s verdict as one regex, when that is provably the same verdict
    # (see :func:`_combined_include_regex`); ``None`` keeps ``spec`` in charge.
    fast: re.Pattern[str] | None = None


# The shape gitignore compiles a basename glob (``*.tmp``, ``._*``) into: any
# leading directories, the name, then end of path or a directory separator.
_COMPONENT_PREFIX = "^(?:.+/)?"
_COMPONENT_SUFFIX = "(?:(?P<ps_d>/)|$)"
# An unescaped named group: dropped from the alternatives, since every rule
# names its directory marker the same and the boolean verdict never reads it.
_NAMED_GROUP = re.compile(r"(?<!\\)\(\?P<\w+>")


def _combined_include_regex(rules: Iterable[GitIgnoreSpecPattern]) -> re.Pattern[str] | None:
    """One regex that matches exactly when some rule of *rules* matches.

    ``PathSpec`` tries every rule and keeps the last match. When no rule is a
    negation (``!pattern``) the last match is an exclusion whenever any rule
    matches, so the verdict is a plain union, which ``re`` evaluates in one
    pass. Basename rules share their prefix and suffix, which are factored out
    so the directory prefix is scanned once instead of once per rule.

    Returns ``None`` whenever the union would not be the same verdict (a
    negation, mixed regex flags, no rule at all, or a rule that cannot be
    combined), and the caller keeps the per-rule spec.
    """
    sources: list[str] = []
    flags: set[int] = set()
    for rule in rules:
        if rule.include is None:
            continue
        if rule.include is False or rule.regex is None:
            return None
        sources.append(rule.regex.pattern)
        flags.add(rule.regex.flags)
    if not sources or len(flags) != 1:
        return None
    components: list[str] = []
    others: list[str] = []
    for source in sources:
        if source.startswith(_COMPONENT_PREFIX) and source.endswith(_COMPONENT_SUFFIX):
            components.append(source[len(_COMPONENT_PREFIX) : -len(_COMPONENT_SUFFIX)])
        else:
            others.append(source)
    alternatives = [f"(?:{_NAMED_GROUP.sub('(?:', source)})" for source in others]
    if components:
        names = "|".join(_NAMED_GROUP.sub("(?:", name) for name in components)
        alternatives.insert(0, f"{_COMPONENT_PREFIX}(?:{names})(?:/|$)")
    try:
        return re.compile("|".join(alternatives), flags.pop())
    except re.error:
        return None


class IgnoreMatcher:
    """gitignore-style matcher with built-in default patterns.

    The matcher is built around a *bucket root*; all paths passed to
    :meth:`matches` are normalised relative to that root before being
    tested against the loaded ``.hsyncignore`` rules.

    Attributes:
        bucket_root: Absolute path of the directory being synchronised.
        extra_patterns: Additional gitignore patterns supplied at
            construction time (e.g. from ``--ignore-pattern``).
    """

    def __init__(
        self,
        bucket_root: str,
        extra_patterns: Iterable[str] | None = None,
        *,
        ignore_text: str | None = None,
    ) -> None:
        # The root as given, and the same root with its symlinks resolved. A
        # share is often reached through a link (on macOS ``/var`` points at
        # ``/private/var``, and a home or a mount can be an alias too): paths
        # built from the given form and paths built from the resolved one both
        # have to end up bucket-relative, or every rule silently stops matching.
        given_root = os.path.abspath(bucket_root) if bucket_root else ""
        self.bucket_root = str(Path(bucket_root).resolve()) if bucket_root else ""
        self._extra_patterns = list(extra_patterns or [])
        # In-memory ignore-file content replacing the one on disk when set, so a
        # consumer can preview rules that are not saved yet (hsync-desktop keeps
        # its editor open on them).
        self._ignore_text = ignore_text
        # The compiled rules; reload() replaces it wholesale (see _CompiledSpec).
        self._compiled = _CompiledSpec(
            PathSpec.from_lines(GitIgnoreSpecPattern, []), (), (), frozenset()
        )
        self._lock = threading.RLock()
        # Cached prefix slices for the hot path: the bucket root never changes
        # between reloads (only the spec does), so _to_relative reuses them
        # instead of rebuilding ``root + "/"`` per scanned entry. Both root forms
        # are kept (see ``__init__``) and both are stored POSIX-style, because a
        # caller may hand over native separators (``os.scandir`` on Windows
        # yields ``C:\dir\name``) while the engine keys use ``/``.
        self._prefixes = tuple(
            dict.fromkeys(
                (root.replace("\\", "/") + "/")
                if root and not root.endswith(("/", "\\"))
                else root.replace("\\", "/")
                for root in (self.bucket_root, given_root)
                if root
            )
        )
        self.reload()

    # ------------------------------------------------------------------
    # Loading / reloading
    # ------------------------------------------------------------------

    def reload(self) -> None:
        """Re-read ``.hsyncignore`` from disk and rebuild the spec.

        Called automatically by :meth:`__init__` and intended to be
        invoked by client code (or a file watcher) whenever the ignore
        file changes on disk.

        The newly built spec is swapped in with a single attribute
        assignment so concurrent :meth:`matches` readers (which load the
        reference without holding the lock) always see either the old or
        the new immutable spec, never a half-built one.
        """
        # (pattern text, kind, 1-based line) for every rule, in match order.
        entries: list[tuple[str, str, int]] = [
            (pattern, _EXCLUSION_DEFAULT, 0) for pattern in DEFAULT_IGNORE_PATTERNS
        ]
        has_custom = bool(self._extra_patterns)

        # Layer 2 — bucket-local .hsyncignore (or the in-memory text, see
        # ``__init__``). Line numbers are 1-based for ``explain``.
        if self._ignore_text is not None:
            has_custom = True
            entries.extend(
                (line, _EXCLUSION_HSYNCIGNORE, number)
                for number, line in enumerate(self._ignore_text.splitlines(), 1)
            )
        elif self.bucket_root:
            ignore_path = Path(self.bucket_root) / HSYNCIGNORE_FILENAME
            if ignore_path.is_file():
                has_custom = True
                try:
                    text = ignore_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                entries.extend(
                    (line, _EXCLUSION_HSYNCIGNORE, number)
                    for number, line in enumerate(text.splitlines(), 1)
                )

        # Layer 3 — extra programmatic patterns
        entries.extend((pattern, _EXCLUSION_EXTRA, 0) for pattern in self._extra_patterns)

        # Enforce a maximum number of patterns to prevent ReDoS from a
        # crafted .hsyncignore with thousands of complex glob expressions.
        # Each pattern is compiled to a regex internally; 1000 is well
        # beyond any reasonable hand-crafted file.
        if len(entries) > _MAX_IGNORE_PATTERNS:
            warnings.warn(
                f"Ignore patterns exceed {_MAX_IGNORE_PATTERNS}; "
                f"truncating to first {_MAX_IGNORE_PATTERNS}",
                stacklevel=2,
            )
            entries = entries[:_MAX_IGNORE_PATTERNS]

        # With no user patterns, the literal defaults are served by a set lookup
        # and only the glob defaults stay in the spec: ~9 regexes per scanned
        # entry disappear. A custom .hsyncignore may negate any default
        # (``!.DS_Store``), so the split is only safe when none exists.
        if has_custom:
            spec_entries = entries
            literal_names: frozenset[str] = frozenset()
        else:
            spec_entries = [(pattern, _EXCLUSION_DEFAULT, 0) for pattern in _DEFAULT_GLOB_PATTERNS]
            literal_names = _DEFAULT_LITERAL_NAMES

        # Compile one rule per line instead of ``PathSpec.from_lines``: it drops
        # empty lines the same way (``if line``), but keeping the pair
        # (compiled pattern, provenance) together is what lets ``explain`` map
        # ``CheckResult.index`` back to the rule that matched.
        compiled_rules: list[GitIgnoreSpecPattern] = []
        texts: list[str] = []
        sources: list[tuple[str, int]] = []
        for text, kind, line in spec_entries:
            if not text:
                continue
            compiled_rules.append(GitIgnoreSpecPattern(text))
            texts.append(text)
            sources.append((kind, line))
        with self._lock:
            new_spec = PathSpec(compiled_rules)
        # Swap executed outside the lock: assignment is atomic under the GIL and
        # a _CompiledSpec is immutable once published, so concurrent readers see
        # either the old rules or the new ones — never a half-built mix.
        self._compiled = _CompiledSpec(
            new_spec,
            tuple(texts),
            tuple(sources),
            literal_names,
            _combined_include_regex(compiled_rules),
        )

    def set_extra_patterns(self, patterns: Iterable[str]) -> None:
        """Replace the programmatic patterns and rebuild the spec.

        Consumers: hsync-desktop, whose Settings dialog can change the extra
        patterns while the file panel holds a matcher.
        """
        self._extra_patterns = list(patterns)
        self.reload()

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------

    def _to_relative(self, path: str) -> str:
        """Normalise *path* to a POSIX bucket-root-relative form.

        When *path* is rooted under :attr:`bucket_root` — resolved, or with the
        symlinks left as the caller gave them — the prefix is stripped with a
        plain string operation; ``os.path.relpath`` is kept as the fallback for
        ``..``-style or cross-drive paths.
        """
        if not path:
            return ""
        root = self.bucket_root
        # Separators: the caller may use the native ones (``os.scandir`` yields
        # ``C:\dir\name`` on Windows) while the cached prefixes and the rules are
        # POSIX. Normalise once, and only when there is something to normalise,
        # so the scan does not allocate on the common POSIX path.
        posix_path = path.replace("\\", "/") if "\\" in path else path
        # Str-level absolute-path test: cheaper than constructing a Path
        # object per scanned entry (called once per file during every scan).
        if (posix_path.startswith("/") or (len(posix_path) > 2 and posix_path[1] == ":")) and root:
            # Fast path: absolute path directly under the bucket root -
            # avoids the ~1.3us os.path.relpath() call on the hot path.
            # The ``root + "/"`` prefixes are cached at construction time: the
            # resolved root first, then the root as the caller gave it.
            rel = ""
            for prefix in self._prefixes:
                if posix_path.startswith(prefix):
                    rel = posix_path[len(prefix) :]
                    break
            else:
                try:
                    rel = relpath(path, root)
                except ValueError:
                    # Different drives on Windows, etc.
                    rel = path
        else:
            rel = path
        if "\\" in rel:
            rel = rel.replace("\\", "/")
        # Strip only leading "./" segments: a blanket lstrip("./") would also
        # eat leading dots, making dotfiles (.env, .hsyncignore) unmatchable.
        while rel.startswith("./"):
            rel = rel[2:]
        return rel

    def matches(self, path: str, is_dir: bool = False) -> bool:
        """Return ``True`` when *path* should be **excluded** from sync.

        Args:
            path: File or directory path (absolute or bucket-relative).
            is_dir: When ``True`` the trailing slash is appended so
                gitignore directory-only patterns (``foo/``) match.
        """
        name = basename(path)

        # Sentinel file is always preserved
        if name == HSYNCKEEP_FILENAME:
            return False

        # Engine-owned artifacts (.hsyncignore, .hsyncfolder, leftover
        # .hsyncstate / .hsynctombstones)
        # and in-progress transfer artifacts (.hsync-part) are never synced,
        # regardless of .hsyncignore rules.
        if is_internal_name(name):
            return True
        if not is_dir and is_partial_file(name):
            return True

        # Lock-free read of the published rules: reload() swaps the whole
        # _CompiledSpec atomically, so this is a consistent snapshot.
        compiled = self._compiled
        if name in compiled.literal_names:
            return True

        rel = self._to_relative(path)
        if not rel:
            return False

        # gitignore directory patterns need a trailing slash to fire
        candidate = rel + ("/" if is_dir and not rel.endswith("/") else "")
        fast = compiled.fast
        if fast is not None:
            # The normalisation ``PathSpec.match_file`` applies before its rules.
            return fast.search(normalize_file(candidate)) is not None
        return compiled.spec.match_file(candidate)

    def explain(self, path: str, is_dir: bool = False) -> ExclusionReason | None:
        """Return why *path* is excluded, or ``None`` when it is synchronised.

        The verdict is the one :meth:`matches` reaches — same layers, same
        precedence — with the matching rule named. Use it for diagnostics, not
        on a scan hot path: ``matches`` avoids the extra allocations.

        Consumers: hsync-desktop (exclusion report, row tooltip).
        """
        name = basename(path)

        # Sentinel file is always preserved
        if name == HSYNCKEEP_FILENAME:
            return None

        if is_internal_name(name):
            return ExclusionReason(_EXCLUSION_INTERNAL, name)

        # One consistent snapshot: the spec and the rule table it indexes are
        # published together, so the reported index always names a real rule.
        compiled = self._compiled
        if name in compiled.literal_names:
            return ExclusionReason(_EXCLUSION_DEFAULT, name)

        rel = self._to_relative(path)
        if not rel:
            return None

        candidate = rel + ("/" if is_dir and not rel.endswith("/") else "")
        result = compiled.spec.check_file(candidate)
        # ``include`` is True when the path matched a non-negated (exclude)
        # rule; None means no rule matched at all.
        if not result.include or result.index is None:
            return None
        kind, line = compiled.sources[result.index]
        return ExclusionReason(kind, compiled.patterns[result.index], line)


# ----------------------------------------------------------------------
# Module-level singleton (set by the client at startup)
# ----------------------------------------------------------------------

_active_matcher: IgnoreMatcher | None = None
_active_lock = threading.RLock()


def set_active_matcher(matcher: IgnoreMatcher | None) -> None:
    """Install *matcher* as the process-wide active matcher.

    Passing ``None`` clears the active matcher, which causes
    :func:`should_skip` to fall back to the built-in default patterns
    only.  This keeps existing code paths that have no notion of an
    ignore file working unchanged.
    """
    global _active_matcher
    with _active_lock:
        _active_matcher = matcher


def get_active_matcher() -> IgnoreMatcher | None:
    """Return the currently active :class:`IgnoreMatcher`, if any.

    Consumers: tests (client watcher pruning, common ignore suite).
    """
    with _active_lock:
        return _active_matcher


# Fallback matcher used when no matcher is installed (e.g. on the server).
# bucket_root="" → reload() skips .hsyncignore I/O and uses only the built-in
# default patterns, exactly matching the legacy behaviour of should_skip.
_fallback_matcher = IgnoreMatcher("")


def should_skip(path: str, is_dir: bool = False) -> bool:
    """Convenience entry point used by sync engines.

    Delegates to the active :class:`IgnoreMatcher` when one is
    installed, otherwise falls back to the built-in default patterns
    so legacy behaviour is preserved.
    """
    # Lock-free read: set_active_matcher() swaps the reference under the GIL
    # (atomic assignment), so readers always see a consistent matcher without
    # paying an RLock acquire per scanned entry.
    matcher = _active_matcher
    return (matcher or _fallback_matcher).matches(path, is_dir=is_dir)
