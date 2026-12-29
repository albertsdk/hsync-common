# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Path and filename validation utilities shared across HSYNC projects.

This module provides cross-platform validation for filenames and paths,
ensuring compatibility with Windows, Linux, and macOS file systems.

Based on Microsoft documentation:
https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file
"""

import errno
import os
import re
import unicodedata
from pathlib import Path

from hsync_common.constants import (
    HSYNCFOLDER_FILENAME,
    HSYNCIGNORE_FILENAME,
    HSYNCSTATE_FILENAME,
    HSYNCTOMBSTONES_FILENAME,
    PARTIAL_DOWNLOAD_SUFFIX,
)

# =============================================================================
# Forbidden Characters
# =============================================================================

# Forbidden characters in filenames (cross-platform)
# Windows: < > : " / \ | ? * and characters 0-31
# Linux/macOS: / and NUL (\x00)
# For cross-platform compatibility, we use the union of all restrictions.
FORBIDDEN_FILENAME_CHARS: frozenset[str] = frozenset(
    {
        "<",
        ">",
        ":",
        '"',
        "/",
        "\\",
        "|",
        "?",
        "*",
        "\x00",  # NUL - forbidden on all systems
    }
)

# Control characters (ASCII 1-31) - forbidden on Windows
# These are checked separately for efficiency
CONTROL_CHARS: frozenset[str] = frozenset(chr(i) for i in range(1, 32))

# Forbidden characters in path parts (allows / for path separator).
# Derived from FORBIDDEN_FILENAME_CHARS minus the forward slash.
FORBIDDEN_PATH_CHARS: frozenset[str] = FORBIDDEN_FILENAME_CHARS - {"/"}

# Single merged set for the wire-relpath scan: one C-level ``isdisjoint`` pass
# instead of two (forbidden + control), precomputed so the union is never rebuilt.
_FORBIDDEN_OR_CONTROL: frozenset[str] = FORBIDDEN_PATH_CHARS | CONTROL_CHARS

# =============================================================================
# Reserved Filenames
# =============================================================================

# Reserved filenames (Windows compatibility)
# These names are reserved in every directory and cannot be used as filenames.
# Also reserved when followed by an extension (e.g., NUL.txt, COM1.log)
#
# Note: Windows also recognizes superscript digits ¹²³ (ISO 8859-1) as valid
# parts of COM# and LPT# device names (e.g., COM¹ is reserved).
RESERVED_FILENAMES: frozenset[str] = frozenset(
    {
        # Standard device names
        "CON",
        "PRN",
        "AUX",
        "NUL",
        # Serial ports COM1-COM9 and superscript variants
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "COM\u00b9",
        "COM\u00b2",
        "COM\u00b3",  # COM¹, COM², COM³
        # Parallel ports LPT1-LPT9 and superscript variants
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
        "LPT\u00b9",
        "LPT\u00b2",
        "LPT\u00b3",  # LPT¹, LPT², LPT³
    }
)

# Characters that are problematic at the end of filenames (Windows)
# Windows shell ignores trailing spaces and periods
PROBLEMATIC_TRAILING_CHARS: frozenset[str] = frozenset({" ", "."})

# A whole ".." path component (between / separators or at either end).
_DOTDOT_COMPONENT_RE = re.compile(r"(?:^|/)\.\.(?:/|$)")


# =============================================================================
# Validation Functions
# =============================================================================


def basename(path: str) -> str:
    """Return the last path component without allocating a :class:`Path`.

    Trailing slashes are stripped first so ``"foo/"`` yields ``"foo"``,
    matching :attr:`pathlib.Path.name`. Empty / slash-only input yields ``""``.
    On Windows the native separator (backslash) also splits, matching ``Path.name``
    there; on POSIX a backslash stays a legal filename character.

    Consumers: ``hsync-common`` (``File``, ``is_partial_file``,
    ``IgnoreMatcher.matches``) — hot path, once per scanned entry.
    """
    windows = os.sep != "/"
    stripped = path.rstrip("/\\") if windows else path.rstrip("/")
    if not stripped:
        return ""
    sep = stripped.rfind("/")
    if windows:
        sep = max(sep, stripped.rfind("\\"))
    return stripped if sep < 0 else stripped[sep + 1 :]


def has_forbidden_chars(name: str, chars: frozenset[str]) -> bool:
    """Check if name contains any forbidden characters.

    ``set.isdisjoint`` walks *name* once with O(1) hash lookups instead of
    rescanning the whole name for every forbidden char (O(n·m) → O(n)).
    """
    return not chars.isdisjoint(name)


def has_control_chars(name: str) -> bool:
    """Check if name contains any control characters (ASCII 1-31)."""
    return not CONTROL_CHARS.isdisjoint(name)


def is_reserved_name(name: str) -> bool:
    """
    Check if name is a Windows reserved filename.

    Handles names with or without extensions (e.g., NUL.txt is also reserved).
    """
    # Get base name without extension for checking reserved names.
    # split(".", 1) stops at the first separator: same base name as
    # split(".")[0] (or the name itself when there is no dot) without
    # building the full component list.
    base_name = name.split(".", 1)[0].upper()
    return base_name in RESERVED_FILENAMES


def has_problematic_trailing(name: str) -> bool:
    """Check if name ends with problematic characters (space or period)."""
    return bool(name) and name[-1] in PROBLEMATIC_TRAILING_CHARS


# Maximum byte length of a single path component (filename). Most filesystems
# (ext4, XFS, NTFS, APFS) enforce a 255-byte limit per component.
MAX_PATH_COMPONENT_BYTES = 255


def is_valid_filename(filename: str) -> bool:
    """
    Validate a filename for cross-platform compatibility.

    Checks for:
    - Empty filename
    - Forbidden characters (cross-platform)
    - Control characters (ASCII 1-31)
    - Reserved names on Windows (including with extensions, e.g., NUL.txt)
    - Problematic trailing characters (space, period)
    - Path traversal attempts (../ or ..\\)
    - Absolute paths
    - Names longer than 255 bytes (filesystem component limit)

    Args:
        filename: The filename to validate (without path).

    Returns:
        True if the filename is valid, False otherwise.
    """
    if not filename:
        return False

    if has_forbidden_chars(filename, FORBIDDEN_FILENAME_CHARS):
        return False

    if has_control_chars(filename):
        return False

    if is_reserved_name(filename):
        return False

    if has_problematic_trailing(filename):
        return False

    # Filesystem component cap. The policy is refuse-or-keep: an overlong name
    # is never truncated, because a renamed copy would stop agreeing with the
    # sender's (ENAMETOOLONG would otherwise surface as a 500 on write).
    name_bytes = len(filename) if filename.isascii() else len(filename.encode("utf-8"))
    if name_bytes > MAX_PATH_COMPONENT_BYTES:
        return False

    # Separators/drive-letters/emptiness are already rejected by the guards
    # above (FORBIDDEN_FILENAME_CHARS covers ``/``, ``\\`` and ``:``), so the
    # only remaining traversal risk is a ``..`` component.
    return not has_dotdot_component(filename)


def has_dotdot_component(path: str) -> bool:
    """
    Check if a path contains ".." as a whole path component.

    This detects parent directory traversal (e.g. ``../secret``,
    ``foo/../../bar``, mixed ``foo/..\\bar``) while still allowing filenames
    that merely embed two dots in the name (e.g. ``lib..1.dylib``,
    ``a..b.txt``, ``v1.2.3.tar.gz``).

    Args:
        path: The path to inspect.

    Returns:
        True if any component (split on / or \\) is exactly "..".
    """
    # Normalize separators, then look for an exact ".." component with a
    # single C-regex pass (no intermediate split list allocation). The replace
    # is skipped on POSIX-style paths with no backslash (the dominant case).
    if "\\" in path:
        path = path.replace("\\", "/")
    return bool(_DOTDOT_COMPONENT_RE.search(path))


def is_safe_path_component(path: str) -> bool:
    """
    Check if a path component is safe (no path traversal or absolute paths).

    This function prevents path traversal attacks by ensuring the path:
    - Does not contain ".." as a path component (parent directory references)
    - Is not an absolute path (doesn't start with / or drive letter)
    - Doesn't contain Windows drive letter references (C:, D:, etc.)

    Filenames that merely embed two dots (e.g. ``lib..1.dylib``) are allowed.

    Args:
        path: The path component to validate.

    Returns:
        True if the path is safe, False otherwise.
    """
    if not path:
        return False

    # Check for absolute paths
    if path.startswith(("/", "\\")):
        return False

    # Check for Windows drive letters (C:, D:, etc.)
    if len(path) >= 2 and path[1] == ":":
        return False

    # Reject parent directory traversal (".." as a component, not substring)
    return not has_dotdot_component(path)


# =============================================================================
# Bucket Name Validation
# =============================================================================

# Canonical bucket-name pattern shared by client, server and desktop.
# Bucket names must be alphanumeric, may contain hyphens and underscores in
# the middle, but cannot start or end with a hyphen or underscore.
BUCKET_NAME_PATTERN = r"^[a-zA-Z0-9]([a-zA-Z0-9_-]*[a-zA-Z0-9])?$"

# Maximum bucket name length.  The bucket name becomes a directory entry on the
# server and a local folder name on the client; filesystems typically limit
# individual path components to 255 bytes (Linux ext4, macOS APFS, Windows NTFS).
# A generous 63-character limit keeps the name human-readable and leaves ample
# room for the prefixed path components that the server / client construct around
# it (``<buckets_path>/<bucket>/…``), well within the 255-byte component cap
# even when the name is pure ASCII but the path prefix uses multi-byte UTF-8.
MAX_BUCKET_NAME_LENGTH = 63

_BUCKET_NAME_RE = re.compile(BUCKET_NAME_PATTERN)


def is_within_dir(path: str, base_dir: str, *, allow_root: bool = True) -> bool:
    """Return whether *path*, after symlink resolution, is *base_dir* or inside it.

    The filesystem-confinement rule for callers that already hold a joined
    absolute path (the server's WebSocket event handlers). ``allow_root=False``
    also rejects the base directory itself, for destructive operations.

    Consumers: ``hsync-server`` (``api/events_handlers/validation``).
    """
    if not path:
        return False
    base = Path(base_dir).resolve()
    target = Path(path).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return False
    return allow_root or target != base


def is_valid_bucket_name(value: str) -> bool:
    """Validate a bucket name against the canonical HSYNC pattern.

    Bucket names must contain only alphanumeric characters, hyphens and
    underscores, and cannot start or end with a hyphen or underscore.
    The length must not exceed ``MAX_BUCKET_NAME_LENGTH`` (63 characters).

    Args:
        value: The bucket name to validate.

    Returns:
        True if the bucket name is valid, False otherwise.
    """
    if not value or not isinstance(value, str):
        return False
    if len(value) > MAX_BUCKET_NAME_LENGTH:
        return False
    return bool(_BUCKET_NAME_RE.match(value))


# Canonical P2P group-name pattern shared by the client CLI and the desktop GUI:
# the value namespaces the peer group, so both entry points must accept exactly
# the same strings instead of the GUI enforcing a narrower rule than `--group`.
GROUP_NAME_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$"
MAX_GROUP_NAME_LENGTH = 63

_GROUP_NAME_RE = re.compile(GROUP_NAME_PATTERN)


def is_valid_group_name(value: object) -> bool:
    """Validate a P2P group name against the canonical pattern.

    A group name starts with an alphanumeric character and may continue with
    alphanumerics, ``.``, ``_`` and ``-``; it is capped at
    :data:`MAX_GROUP_NAME_LENGTH` characters. NUL bytes and separators are
    rejected by the pattern itself.

    Consumers: ``hsync-client`` (``--group`` flag and ``HSYNC_P2P_GROUP``),
    ``hsync-desktop`` (settings dialog and setup wizard validation).

    Args:
        value: The group name to validate.

    Returns:
        True when the name is valid, False otherwise.
    """
    if not value or not isinstance(value, str):
        return False
    if len(value) > MAX_GROUP_NAME_LENGTH:
        return False
    return bool(_GROUP_NAME_RE.match(value))


INVALID_GROUP_NAME_MESSAGE = (
    "use letters, digits, '.', '_' and '-', starting with a letter or digit"
)


def normalize_group_name(value: object) -> str | None:
    """Return the stripped group name, ``None`` when blank, or raise ``ValueError``.

    The single normalisation behind ``--group`` and ``HSYNC_P2P_GROUP``: the
    raised message is :data:`INVALID_GROUP_NAME_MESSAGE`, which each entry point
    prefixes with the name of the value it reports.

    Consumers: ``hsync-client`` (``--group`` flag, ``HSYNC_P2P_GROUP``), tests.
    """
    if value is None:
        return None
    name = str(value).strip()
    if not name:
        return None
    if not is_valid_group_name(name):
        raise ValueError(INVALID_GROUP_NAME_MESSAGE)
    return name


# =============================================================================
# Safe Path Resolution
# =============================================================================

_WINDOWS = os.sep != "/"


def _strip_extended_prefix(value: str) -> str:
    r"""Map a Win32 extended-length path to its drive/UNC form (pure).

    ``\\?\C:\dir`` becomes ``C:\dir`` and ``\\?\UNC\server\share``
    becomes ``\\server\share``. Comparisons need one form; the original
    (prefixed) path is still the one returned, because the prefix is required to
    reach components beyond ``MAX_PATH``. Only ``_comparable_path`` applies it, and
    only on Windows: on POSIX a leading backslash is a legal filename character.
    """
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[len("\\\\?\\UNC\\") :]
    if value.startswith("\\\\?\\"):
        return value[len("\\\\?\\") :]
    return value


def _comparable_path(value: str | Path) -> Path:
    """A path whose drive/UNC prefix matches another path for comparison."""
    text = str(value)
    return Path(_strip_extended_prefix(text) if _WINDOWS else text)


def safe_resolve_path(path: str, *, allow_absolute: bool = True) -> str | None:
    """Resolve a filesystem path, rejecting traversal and unsafe inputs.

    The path is stripped of NUL bytes, checked for ``..`` traversal
    components and resolved with :meth:`pathlib.Path.resolve`. When
    ``allow_absolute`` is False, resolved absolute paths are rejected.

    Args:
        path: The path to validate and resolve.
        allow_absolute: If False, only relative paths are accepted.

    Returns:
        The resolved path as a string if safe, or ``None`` otherwise.
    """
    if not path:
        return None

    # Strip NUL bytes which are never valid in paths.
    path = path.replace("\x00", "")

    # Reject parent-directory traversal as a whole component.
    if has_dotdot_component(path):
        return None

    try:
        resolved = Path(path).resolve()
    except (OSError, ValueError):
        return None

    if not allow_absolute and resolved.is_absolute():
        return None

    return str(resolved)


# =============================================================================
# Wire-facing Remote Path Validation
# =============================================================================
#
# The helpers below are the single point of truth for validating paths that
# arrive from a remote peer (server, LAN master or LAN slave) inside events,
# listings or transfer requests. They MUST be applied before any local
# filesystem operation is derived from a remote-supplied path.

# Filenames owned by the sync engine itself. They live inside the synced
# bucket but must NEVER be accepted from the wire: a remote peer that could
# (re)write them would alter the victim's sync behaviour (ignore rules,
# folder identity, leftover legacy side-cars) using the sync channel itself.
# ``.hsyncstate`` / ``.hsynctombstones`` are no longer written (ADR-0025) but
# stay rejected so an old peer cannot plant them.
INTERNAL_FILENAMES: frozenset[str] = frozenset(
    {
        HSYNCIGNORE_FILENAME,
        HSYNCFOLDER_FILENAME,
        HSYNCSTATE_FILENAME,
        HSYNCTOMBSTONES_FILENAME,
    }
)

# Lowercase view of :data:`INTERNAL_FILENAMES` for the case-insensitive
# matching done by :func:`is_internal_name` (case-insensitive filesystems).
_INTERNAL_FILENAMES_LOWER: frozenset[str] = frozenset(n.lower() for n in INTERNAL_FILENAMES)

# Lowercase partial-download suffix, precomputed so the hot is_internal_name()
# check does not rebuild it per scanned entry.
_PARTIAL_SUFFIX_LOWER: str = PARTIAL_DOWNLOAD_SUFFIX.lower()


def is_internal_name(name: str) -> bool:
    """Return True if *name* is an internal sync-engine artifact.

    Matches the basename against :data:`INTERNAL_FILENAMES` and the partial
    download suffix (``.hsync-part``). The per-peer sentinel ``.hsynckeep`` is NOT
    internal: it legitimately appears in delete events handled by clients.

    The comparison is case-insensitive: on case-insensitive filesystems
    (Windows, default macOS) ``.HSYNCIGNORE`` and ``.hsyncignore`` are the
    same file, so a case-variant must be rejected too — otherwise a remote
    peer could overwrite the victim's engine artifacts through the wire.

    Args:
        name: A filename or path; only the basename is considered.

    Returns:
        True when the basename is an engine-owned artifact.
    """
    if "/" in name or "\\" in name:
        base = name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    else:
        # Fast path: an already-basename value (the common caller shape) skips
        # the separator folding / trailing-strip / split entirely.
        base = name.lower()
    return base in _INTERNAL_FILENAMES_LOWER or base.endswith(_PARTIAL_SUFFIX_LOWER)


# Path-carrying keys of a sync event payload (both may be present at once —
# e.g. a payload crafted with a valid ``filepath`` and a malicious ``path``).
# Single source of truth for every inbound event gate (server relay, client
# dispatch), so the key set can never drift between peers.
WIRE_PATH_KEYS = ("filepath", "path")


def wire_relpaths(payload: dict) -> list[str]:
    """Return every bucket-relative path carried by an event payload.

    Both ``filepath`` and ``path`` may be present at once: validating only the
    first would let a payload smuggle a malicious second key past the gate, so
    every present key must be validated by the caller.
    """
    paths = []
    for key in WIRE_PATH_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value:
            paths.append(value)
    return paths


# Maximum total byte length of a bucket-relative path. 4096 is the Linux
# PATH_MAX; keeping the wire path well below it leaves room for the bucket
# root prefix on the receiving peer and avoids ENAMETOOLONG at every cycle.
MAX_REMOTE_RELPATH_BYTES = 4096


def validate_remote_relpath(rel: str) -> str | None:
    """Validate a bucket-relative path received from a remote peer.

    Rejects (returns ``None`` for):
    - empty/non-string input, ``.`` and ``..`` components, absolute paths
      and Windows drive letters;
    - backslashes and any cross-platform forbidden/control characters
      (protects Windows peers from Linux-legal but hostile names);
    - Windows reserved names and problematic trailing characters in any
      path component;
    - path components longer than 255 bytes or total path longer than
      4096 bytes (avoids ENAMETOOLONG and hostile multi-MB paths);
    - internal sync-engine artifacts (see :data:`INTERNAL_FILENAMES`).

    Args:
        rel: The bucket-relative path to validate.

    Returns:
        The normalized relative path (leading/trailing slashes stripped)
        when safe, ``None`` otherwise.
    """
    if not rel or not isinstance(rel, str):
        return None

    # Normalize Unicode to NFC so homoglyph attacks (e.g. U+2024 ‥ as "..",
    # fullwidth U+FF0F as "/") cannot bypass the component-level checks
    # below. Normalize BEFORE every subsequent guard so the normalized form
    # is what the filesystem eventually sees.
    if not unicodedata.is_normalized("NFC", rel):
        rel = unicodedata.normalize("NFC", rel)

    # Absolute paths and drive letters are never acceptable on the wire.
    if not is_safe_path_component(rel):
        return None

    # Backslash and other cross-platform forbidden/control characters: one
    # merged C-level scan instead of two (forbidden then control).
    if not _FORBIDDEN_OR_CONTROL.isdisjoint(rel):
        return None

    rel = rel.strip("/")
    if not rel:
        return None

    # Total path length bound (byte-aware for cross-platform safety).
    # ``isascii()`` lets the common ASCII path use len() directly instead of
    # allocating the UTF-8 bytes just to measure them.
    total_bytes = len(rel) if rel.isascii() else len(rel.encode("utf-8"))
    if total_bytes > MAX_REMOTE_RELPATH_BYTES:
        return None
    # A component can never exceed 255 bytes when the whole path already fits
    # in 255 bytes, so the per-component byte check below is skipped for the
    # common short-path case.
    check_component_bytes = total_bytes > MAX_PATH_COMPONENT_BYTES

    for part in rel.split("/"):
        if not part or part in (".", ".."):
            return None
        if is_reserved_name(part) or has_problematic_trailing(part):
            return None
        # Per-component byte bound (filesystem limit).
        if check_component_bytes and len(part.encode("utf-8")) > MAX_PATH_COMPONENT_BYTES:
            return None

    if is_internal_name(rel):
        return None

    return rel


def resolve_within(base_dir: str, rel: str, *, resolve_final: bool = True) -> str | None:
    """Resolve a remote-supplied relative path inside *base_dir*.

    Combines lexical validation (:func:`validate_remote_relpath`) with
    filesystem confinement: the resolved path must remain within
    ``base_dir`` even after symlink resolution of existing components.

    When *resolve_final* is False the **final component is not
    dereferenced**: a symlink at the endpoint is returned as the link path.
    This is required by every operation that must treat a symlink
    structurally (delete the link itself, replace an existing link) instead
    of acting on its target — while intermediate directory symlinks remain
    resolved and confined, so an escaping hop is still rejected.

    Args:
        base_dir: The directory the path must stay within (e.g. the local
            bucket root).
        rel: The remote-supplied bucket-relative path.
        resolve_final: When True (default) the returned path is fully
            resolved — the safe choice for file/directory content paths.

    Returns:
        The confined absolute path, or ``None`` when the path is unsafe.
    """
    clean = validate_remote_relpath(rel)
    if clean is None:
        return None

    try:
        base = Path(base_dir).resolve()
        if resolve_final:
            target = (base / clean).resolve()
        else:
            target = (base / Path(clean).parent).resolve() / Path(clean).name
        # ``resolve()`` may return the Win32 extended-length form while another
        # path is the drive form; compare one form (the returned path keeps the
        # original spelling so long paths stay reachable).
        _comparable_path(target).relative_to(_comparable_path(base))
    except (OSError, ValueError):
        return None

    return str(target)


def _is_link_entry(path: str) -> bool:
    """True when *path* is a symlink or a Windows junction (an entry, not its target).

    Used by :func:`open_within` on platforms where ``os.open`` cannot refuse a
    link (no ``O_NOFOLLOW``): a junction is a reparse point that
    :func:`os.path.islink` does not report, so it is checked separately.
    """
    try:
        if os.path.islink(path):
            return True
        is_junction = getattr(os.path, "isjunction", None)
        return bool(is_junction and is_junction(path))
    except OSError:
        return False


def open_within(
    base_dir: str,
    rel: str,
    flags: int,
    mode: int = 0o666,
    *,
    resolve_final: bool = True,
) -> int:
    """
    Open a file beneath *base_dir* without a TOCTOU symlink window.

    Validates *rel* with :func:`validate_remote_relpath`, then walks each
    path component using ``os.open(dir_fd=...)`` (openat-style) with
    ``O_NOFOLLOW | O_DIRECTORY`` on every intermediate directory component.
    This guarantees that no symlink can be swapped in between validation and
    open: every component is a real directory at the moment it is opened.

    The final component is opened with the caller's *flags*. When
    *resolve_final* is False a link at the endpoint is refused with
    :class:`PermissionError`: atomically through ``O_NOFOLLOW`` (``ELOOP``) on
    platforms that support ``dir_fd`` opens, and through an ``lstat`` check
    (symlink or junction) on the fallback, where ``os.open`` cannot express
    "do not follow" and the check-then-open window remains. The caller can then
    operate on the link itself with ``os.lstat`` / ``os.unlinkat``.

    Consumers: any code that must open a remote-supplied path inside a bucket
    (client transfer, server upload/download/delete/rename) instead of
    :func:`resolve_within` followed by a plain ``open()``, which is subject to
    a TOCTOU symlink-swap window.

    Args:
        base_dir: The directory the path must stay within (e.g. bucket root).
        rel: The bucket-relative path to open.
        flags: ``os.O_*`` flags for the final open (e.g. ``O_RDONLY``).
        mode: Permission bits for newly created files.
        resolve_final: When True (default) the final component is opened
            normally (symlinks followed). When False a link endpoint is
            refused.

    Returns:
        An open file descriptor. The caller owns it and must close it.

    Raises:
        PermissionError: When the path is invalid, escapes *base_dir*, a
            symlink component is encountered where a real directory is
            required, or the final component is a link and *resolve_final* is
            False.
        OSError: For other open failures (e.g. file not found).
    """
    clean = validate_remote_relpath(rel)
    if clean is None:
        raise PermissionError("unsafe file path")

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory = getattr(os, "O_DIRECTORY", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)

    try:
        base = Path(base_dir).resolve(strict=True)
    except (OSError, ValueError):
        raise PermissionError("unsafe base directory") from None

    parts = Path(clean).parts
    if not parts:
        raise PermissionError("unsafe file path")

    if nofollow and directory and os.open in os.supports_dir_fd:
        dir_fd = os.open(str(base), os.O_RDONLY | cloexec | directory)
        try:
            # Walk every intermediate component as a real directory (no symlinks).
            for component in parts[:-1]:
                try:
                    next_fd = os.open(
                        component,
                        os.O_RDONLY | cloexec | directory | nofollow,
                        dir_fd=dir_fd,
                    )
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EACCES):
                        raise PermissionError(
                            "symlink or non-directory intermediate component"
                        ) from exc
                    raise
                os.close(dir_fd)
                dir_fd = next_fd

            # Final component.
            final_flags = flags
            if not resolve_final:
                final_flags |= nofollow
            try:
                fd = os.open(parts[-1], final_flags | cloexec, mode, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP and not resolve_final:
                    raise PermissionError("final component is a symlink") from exc
                raise
            return fd
        finally:
            os.close(dir_fd)
    else:
        # Fallback for platforms without openat/O_NOFOLLOW (Windows): the path is
        # confined lexically, so with ``resolve_final=False`` the endpoint is
        # checked for a link before the open. ``os.open`` cannot express "do not
        # follow" there (no O_NOFOLLOW, no FILE_FLAG_OPEN_REPARSE_POINT through
        # os.open), so this is a check-then-open with the small window that
        # implies.
        confined = resolve_within(str(base), clean, resolve_final=resolve_final)
        if confined is None:
            raise PermissionError("unsafe file path")
        if not resolve_final and _is_link_entry(confined):
            raise PermissionError("final component is a symlink")
        return os.open(confined, flags, mode)


def has_late_binding_parent_ref(target: str) -> bool:
    """True when a symlink *target* applies ``..`` after a name or the root.

    The kernel resolves ``a/b/..`` by following ``a/b`` first, so the meaning
    of such a target depends on whether ``a/b`` is a directory or a link at
    *dereference* time, not at creation time. A link accepted while ``a/b`` was
    a directory escapes the bucket once a peer replaces ``a/b`` with an
    in-bucket link such as ``a/b -> ..``. Leading ``..`` components climb from
    the link's own (real) parent and stay stable; every later component only
    descends. Absolute targets therefore may not contain ``..`` at all.

    Consumers: :func:`_resolve_target_in_bucket` (and so every
    ``is_safe_symlink_target`` / ``wire_symlink_target`` caller in
    ``hsync-client`` and ``hsync-server``).
    """
    seen_name = False
    for part in Path(target).parts:
        if part == "..":
            if seen_name:
                return True
        elif part != ".":
            seen_name = True
    return False


def _resolve_target_in_bucket(symlink_path: str, target: str, bucket_dir: str) -> Path | None:
    """Resolve a symlink *target* and return it when it stays inside *bucket_dir*.

    Absolute targets are resolved as-is; relative targets are resolved from the
    link's parent directory. ``None`` signals an unresolvable input (an embedded
    NUL byte, an over-long component), a target whose meaning can change after
    creation (:func:`has_late_binding_parent_ref`) or a target that escapes the
    bucket. ``Path.resolve(strict=False)`` is lexical on a missing target, so the
    NUL check is explicit rather than relying on a syscall error. Single source
    of truth for the confinement check shared by :func:`wire_symlink_target` and
    :func:`is_safe_symlink_target`.
    """
    if not target or "\x00" in target or has_late_binding_parent_ref(target):
        return None
    try:
        bucket_path = Path(bucket_dir).resolve()
        if Path(target).is_absolute():
            resolved = Path(target).resolve()
        else:
            resolved = (Path(symlink_path).parent / target).resolve()
        # ``os.readlink``/``resolve()`` may return a ``\\?\`` extended path
        # while the bucket is the drive form: compare without the prefix, or an
        # in-bucket link is falsely rejected as escaping.
        _comparable_path(resolved).relative_to(_comparable_path(bucket_path))
    except (OSError, ValueError):
        return None
    return resolved


def wire_symlink_target(symlink_path: str, target: str, bucket_dir: str) -> str | None:
    """Normalize a symlink target for wire replication (rsync munge semantics).

    The (path, target) pair is replicated structurally, but an ABSOLUTE target
    is not portable: it refers to the sender's filesystem layout and would
    dangle (or be rejected) on every other peer. An absolute target that
    resolves inside *bucket_dir* is therefore converted to a path RELATIVE to
    the link's own directory, preserving the reference it denotes while making
    it valid on any peer regardless of where the bucket is mounted. A relative
    target is returned verbatim. Returns ``None`` when the absolute target
    resolves outside the bucket, or when the target applies ``..`` after a name
    (:func:`has_late_binding_parent_ref`); the caller must skip the link.

    Args:
        symlink_path: Full path where the symlink lives.
        target: The symlink target (relative or absolute).
        bucket_dir: The bucket directory.

    The returned target always uses POSIX separators: a Windows ``\\`` in the
    replicated target would be a literal filename character on every other peer.

    Returns:
        The wire-safe target string, or ``None`` when escaping the bucket,
        late-binding or carrying an embedded NUL byte.
    """
    if not target or "\x00" in target:
        return None
    if not Path(target).is_absolute():
        if has_late_binding_parent_ref(target):
            return None
        return target.replace(os.sep, "/")
    resolved = _resolve_target_in_bucket(symlink_path, target, bucket_dir)
    if resolved is None:
        return None
    try:
        link_parent = Path(symlink_path).resolve().parent
        rel = os.path.relpath(_comparable_path(resolved), _comparable_path(link_parent))
        return rel.replace(os.sep, "/")
    except (OSError, ValueError):
        return None


def is_safe_symlink_target(symlink_path: str, target: str | None, bucket_dir: str) -> bool:
    """Validate that a symlink target stays within the bucket directory.

    Absolute targets must resolve inside *bucket_dir*; relative targets are
    resolved from the symlink's parent directory. A target that applies ``..``
    after a name is refused (:func:`has_late_binding_parent_ref`): its
    confinement could not be guaranteed after creation.

    Args:
        symlink_path: Full path where the symlink will be created.
        target: The target path the symlink will point to (a link with no
            known target is never safe).
        bucket_dir: The bucket directory that must contain the target.

    Returns:
        True if the resolved target is within the bucket, False otherwise.
    """
    if target is None:
        return False
    return _resolve_target_in_bucket(symlink_path, target, bucket_dir) is not None


def links_stay_confined(src_root: Path, dst_root: Path, bucket_dir: str) -> bool:
    """True unless moving *src_root* to *dst_root* would carry a confined link outside.

    A move rebases relative link targets: ``d/e/g -> ../../x`` refers to the
    bucket's own ``x``, but to ``x`` in the parent of the bucket (another
    tenant's bucket) once ``d/e`` is moved to ``e``. Each link is checked at its
    current location and at its *destination*; only a link confined now and
    escaping after the move refuses it. A link that already points outside (a
    local, never-synced ``venv -> /usr/lib``) is refused wherever it is used, so
    it must not block an otherwise legitimate rename. ``os.walk`` does not
    descend into links, so each one is inspected at the depth where it is stored.

    Consumers: ``hsync-server`` (WS ``renamed`` handler, REST rename endpoint)
    and ``hsync-client`` (P2P master rename endpoint, inbound ``renamed`` event).
    """
    if src_root.is_symlink():
        return _move_keeps_link_confined(src_root, dst_root, bucket_dir)
    if not src_root.is_dir():
        return True
    for dirpath, dirnames, filenames in os.walk(src_root):
        for name in (*dirnames, *filenames):
            entry = Path(dirpath) / name
            if not entry.is_symlink():
                continue
            moved_entry = dst_root / entry.relative_to(src_root)
            if not _move_keeps_link_confined(entry, moved_entry, bucket_dir):
                return False
    return True


def _move_keeps_link_confined(link: Path, moved_link: Path, bucket_dir: str) -> bool:
    """False only when *link* is confined now and would escape at *moved_link*."""
    target = os.readlink(link)
    if not is_safe_symlink_target(str(link), target, bucket_dir):
        return True
    return is_safe_symlink_target(str(moved_link), target, bucket_dir)
