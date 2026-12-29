"""
Directory model for HSYNC.

This module defines the Dir class representing a directory with its
path and permissions, used for directory synchronization events.
"""

from os import stat as os_stat
from typing import TYPE_CHECKING, cast

from hsync_common.path_validation import validate_remote_relpath
from hsync_common.permissions import canonical_permissions

from ._util import _resolve_prefixed_path
from .file import File

if TYPE_CHECKING:
    from .version import VersionInfo


def is_hidden_dir(directory: str) -> bool:
    """Return True when *directory* must be excluded from synchronisation.

    See :func:`hsync_common.ignore.should_skip` for the filtering rules
    (active IgnoreMatcher, then built-in default patterns).
    """
    from hsync_common.ignore import should_skip

    return should_skip(directory, is_dir=True)


_ENTRY_KEYS = frozenset({"filepath", "sha256sum", "version"})


def _deleted_entry(item: File) -> dict:
    """Return the wire form of one removed entry."""
    entry: dict[str, object] = {"filepath": item.filepath, "sha256sum": item.sha256sum or None}
    if item.version:
        entry["version"] = item.version
    return entry


def _parse_deleted_files(data: dict) -> list[File]:
    """Parse the ``files`` list of a directory deletion, refusing any bad entry."""
    files = data["files"]
    if not isinstance(files, list):
        raise ValueError("'files' must be a list")
    directory = str(data.get("path") or "").strip("/")
    parsed = []
    for entry in files:
        if not isinstance(entry, dict) or not set(entry) <= _ENTRY_KEYS:
            raise ValueError("Malformed entry in 'files'")
        filepath = entry.get("filepath")
        sha256sum = entry.get("sha256sum")
        version = entry.get("version")
        if (
            not isinstance(filepath, str)
            or validate_remote_relpath(filepath) is None
            or "sha256sum" not in entry
            or not (sha256sum is None or isinstance(sha256sum, str))
            or not (version is None or isinstance(version, dict))
        ):
            raise ValueError("Malformed entry in 'files'")
        if not filepath.startswith(f"{directory}/"):
            raise ValueError(f"'files' entry outside the directory: {filepath!r}")
        parsed.append(
            File(
                filepath=filepath, sha256sum=sha256sum, version=cast("VersionInfo | None", version)
            )
        )
    return parsed


class Dir:
    """
    Represents a directory with path and permissions.

    This class is used to track directory metadata for synchronization
    events, including creation, modification, and deletion of directories.

    Attributes:
        path: Absolute or relative path to the directory.
        permissions: Octal permission string (e.g., '755').
        recursive: When a ``deleted`` event carries this flag, the directory
            deletion applies recursively: every descendant is removed along
            with the directory itself, within the limits of *files*.
        files: The files and links a ``deleted`` event removes: what the sender
            knew under the directory, each with a bucket-relative ``filepath``,
            its ``sha256sum`` (None for a link) and its ``version``. Mandatory
            on that event and possibly empty; None on every other event. The
            receiver keeps whatever is not covered
            (:func:`hsync_common.deletions.deletion_covers`).
    """

    def __init__(
        self,
        path: str | None = None,
        permissions: str | None = None,
        recursive: bool | None = None,
        files: list[File] | None = None,
    ):
        """
        Initialize a Dir instance.

        Args:
            path: Path to the directory.
            permissions: Octal permission string.
            recursive: Whether the directory event is recursive (deletion only).
            files: Entries the deletion removes (deletion only).
        """
        self.path = path
        self.permissions = permissions
        self.recursive = recursive
        self.files = files

    def __repr__(self) -> str:
        """Return string representation of the Dir instance."""
        return f"{self.__class__.__name__}(path={self.path}, permissions={self.permissions})"

    def to_dict(self) -> dict:
        """Convert the Dir instance to a dictionary.

        ``recursive`` is emitted only when set, ``files`` whenever it is a list.
        """
        data: dict[str, object] = {
            "path": self.path,
            "permissions": self.permissions,
        }
        if self.recursive:
            data["recursive"] = True
        if self.files is not None:
            data["files"] = [_deleted_entry(item) for item in self.files]
        return data

    @classmethod
    def from_dict(cls, data: dict, localpath: str, strip_localpath: bool = False) -> "Dir":
        """
        Create a Dir instance from a dictionary.

        Args:
            data: Dictionary containing 'path', optionally 'permissions' and
                'recursive'.
            localpath: Base path for resolving relative paths.
            strip_localpath: If True, remove localpath prefix from path.

        Returns:
            New Dir instance.

        Raises:
            ValueError: ``files`` is present and malformed, or names a path
                outside the directory.
        """
        path = _resolve_prefixed_path(data.get("path", ""), localpath, strip=strip_localpath)
        return cls(
            path=path,
            permissions=data.get("permissions"),
            recursive=True if data.get("recursive") else None,
            files=_parse_deleted_files(data) if "files" in data else None,
        )

    @classmethod
    def get(cls, path: str, buckets_dir: str | None = None) -> "Dir | None":
        """
        Get a Dir instance for an existing directory.

        A directory can disappear concurrently with a sync scan; any
        :class:`OSError` raised by the stat/read degrades to ``None`` instead
        of aborting the whole sync cycle.

        Args:
            path: Path to the directory.
            buckets_dir: Optional base directory to prepend.

        Returns:
            Dir instance if directory exists, None otherwise.
        """
        path = _resolve_prefixed_path(path, buckets_dir, strip=False)
        try:
            # Single stat: the mode is read from the same stat object used for
            # the existence check — one syscall instead of exists() + get_permissions
            # (which would stat a second time). A missing path raises ENOENT here,
            # exactly like Path.exists() would have returned False.
            st = os_stat(path)
        except OSError:
            return None
        return cls(
            path=path,
            permissions=canonical_permissions(st),
        )
