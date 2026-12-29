"""Tests for hsync_common.path_validation."""

import os
from pathlib import Path

import pytest

from hsync_common.path_validation import (
    FORBIDDEN_FILENAME_CHARS,
    FORBIDDEN_PATH_CHARS,
    INTERNAL_FILENAMES,
    MAX_GROUP_NAME_LENGTH,
    MAX_PATH_COMPONENT_BYTES,
    MAX_REMOTE_RELPATH_BYTES,
    has_control_chars,
    has_dotdot_component,
    has_forbidden_chars,
    has_late_binding_parent_ref,
    has_problematic_trailing,
    is_internal_name,
    is_reserved_name,
    is_safe_path_component,
    is_safe_symlink_target,
    is_valid_bucket_name,
    is_valid_filename,
    is_valid_group_name,
    links_stay_confined,
    normalize_group_name,
    open_within,
    resolve_within,
    safe_resolve_path,
    validate_remote_relpath,
    wire_relpaths,
    wire_symlink_target,
)


class TestForbiddenChars:
    def test_has_forbidden_chars_detects_slash(self):
        assert has_forbidden_chars("foo/bar", FORBIDDEN_FILENAME_CHARS) is True

    def test_has_forbidden_chars_clean_name(self):
        assert has_forbidden_chars("hello_world.txt", FORBIDDEN_FILENAME_CHARS) is False

    def test_has_forbidden_chars_nul(self):
        assert has_forbidden_chars("foo\x00bar", FORBIDDEN_FILENAME_CHARS) is True

    def test_path_chars_allows_slash(self):
        assert has_forbidden_chars("some/path", FORBIDDEN_PATH_CHARS) is False

    def test_path_chars_forbids_backslash(self):
        assert has_forbidden_chars("some\\path", FORBIDDEN_PATH_CHARS) is True


class TestControlChars:
    def test_detects_control_char(self):
        assert has_control_chars("foo\x01bar") is True

    def test_clean_name_no_control_chars(self):
        assert has_control_chars("normal_file.txt") is False

    def test_tab_is_control(self):
        assert has_control_chars("foo\tbar") is True

    def test_nul_not_in_range_1_31(self):
        # NUL is \x00, range is 1-31, so not caught here
        assert has_control_chars("foo\x00bar") is False


class TestReservedNames:
    def test_nul_is_reserved(self):
        assert is_reserved_name("NUL") is True

    def test_com1_is_reserved(self):
        assert is_reserved_name("COM1") is True

    def test_lpt9_is_reserved(self):
        assert is_reserved_name("LPT9") is True

    def test_reserved_case_insensitive(self):
        assert is_reserved_name("con") is True
        assert is_reserved_name("Con") is True

    def test_reserved_with_extension(self):
        assert is_reserved_name("NUL.txt") is True

    def test_normal_name_not_reserved(self):
        assert is_reserved_name("document.txt") is False


class TestProblematicTrailing:
    def test_trailing_space(self):
        assert has_problematic_trailing("file ") is True

    def test_trailing_dot(self):
        assert has_problematic_trailing("file.") is True

    def test_clean_name(self):
        assert has_problematic_trailing("file.txt") is False

    def test_empty_name(self):
        assert has_problematic_trailing("") is False


class TestHasDotdotComponent:
    def test_plain_name(self):
        assert has_dotdot_component("hello.txt") is False

    def test_embedded_double_dots(self):
        assert has_dotdot_component("lib..1.dylib") is False
        assert has_dotdot_component("a..b.txt") is False

    def test_triple_dots(self):
        assert has_dotdot_component("...") is False

    def test_dotdot_component(self):
        assert has_dotdot_component("..") is True
        assert has_dotdot_component("../secret") is True
        assert has_dotdot_component("foo/../bar") is True

    def test_dotdot_backslash(self):
        assert has_dotdot_component("foo\\..\\bar") is True


class TestIsSafePathComponent:
    def test_simple_name(self):
        assert is_safe_path_component("hello.txt") is True

    def test_traversal_dotdot(self):
        assert is_safe_path_component("../secret") is False

    def test_absolute_path(self):
        assert is_safe_path_component("/etc/passwd") is False

    def test_windows_drive(self):
        assert is_safe_path_component("C:/Windows") is False

    def test_empty(self):
        assert is_safe_path_component("") is False

    def test_subdir(self):
        assert is_safe_path_component("subdir/file.txt") is True

    def test_double_dots_in_filename(self):
        # ".." embedded in a name (not a component) must be allowed
        assert is_safe_path_component("lib..1.dylib") is True
        assert is_safe_path_component("a..b.txt") is True
        assert is_safe_path_component("v1.2.3.tar.gz") is True

    def test_triple_dots_filename(self):
        assert is_safe_path_component("...") is True

    def test_traversal_component_in_subdir(self):
        assert is_safe_path_component("foo/../bar") is False
        assert is_safe_path_component("foo/../../bar") is False

    def test_traversal_mixed_separators(self):
        # Backslash-normalized traversal must still be blocked
        assert is_safe_path_component("foo/..\\bar") is False
        assert is_safe_path_component("..\\secret") is False


class TestIsValidFilename:
    def test_valid_simple(self):
        assert is_valid_filename("hello.txt") is True

    def test_empty_invalid(self):
        assert is_valid_filename("") is False

    def test_slash_invalid(self):
        assert is_valid_filename("foo/bar.txt") is False

    def test_control_char_invalid(self):
        assert is_valid_filename("foo\x01bar") is False

    def test_reserved_name_invalid(self):
        assert is_valid_filename("NUL") is False
        assert is_valid_filename("NUL.txt") is False

    def test_trailing_space_invalid(self):
        assert is_valid_filename("file ") is False

    def test_trailing_dot_invalid(self):
        assert is_valid_filename("file.") is False

    def test_traversal_invalid(self):
        assert is_valid_filename("../escape") is False

    def test_unicode_valid(self):
        assert is_valid_filename("résumé.pdf") is True

    def test_component_limit_boundary(self):
        # 255 bytes is the per-component cap of ext4/XFS/NTFS/APFS
        assert is_valid_filename("a" * 255) is True
        assert is_valid_filename("a" * 256) is False

    def test_component_limit_counts_bytes_not_characters(self):
        # A multi-byte name reaches the byte cap before 255 characters
        assert is_valid_filename("é" * 127) is True  # 254 bytes
        assert is_valid_filename("é" * 128) is False  # 256 bytes


class TestIsValidBucketName:
    def test_valid_names(self):
        assert is_valid_bucket_name("bucket")
        assert is_valid_bucket_name("My-Bucket_1")
        assert is_valid_bucket_name("a")
        assert is_valid_bucket_name("A1")

    def test_invalid_names(self):
        assert not is_valid_bucket_name("")
        assert not is_valid_bucket_name("-bucket")
        assert not is_valid_bucket_name("bucket-")
        assert not is_valid_bucket_name("_bucket")
        assert not is_valid_bucket_name("bad/name")
        assert not is_valid_bucket_name("dot.name")


class TestGroupName:
    """The p2p group-name rule shared by the client CLI and the desktop GUI."""

    def test_valid_names(self):
        assert is_valid_group_name("home")
        assert is_valid_group_name("Family-2026")
        assert is_valid_group_name("team_1.eu")
        assert is_valid_group_name("a")

    def test_invalid_names(self):
        assert not is_valid_group_name("")
        assert not is_valid_group_name(None)
        assert not is_valid_group_name("-home")
        assert not is_valid_group_name(".home")
        assert not is_valid_group_name("home/1")
        assert not is_valid_group_name("home group")
        assert not is_valid_group_name("home\x00")

    def test_normalize_strips_a_valid_name(self):
        assert normalize_group_name("  home  ") == "home"

    @pytest.mark.parametrize("blank", [None, "", "   "])
    def test_normalize_maps_blank_to_none(self, blank):
        assert normalize_group_name(blank) is None

    def test_normalize_refuses_an_invalid_name(self):
        with pytest.raises(ValueError, match="starting with a letter or digit"):
            normalize_group_name("-home")
        assert not is_valid_group_name("x" * (MAX_GROUP_NAME_LENGTH + 1))


class TestSafeResolvePath:
    def test_empty_returns_none(self):
        assert safe_resolve_path("") is None

    def test_dotdot_rejected(self):
        assert safe_resolve_path("../etc/passwd") is None
        assert safe_resolve_path("foo/../../bar") is None

    def test_nul_stripped_and_resolved(self, tmp_path):
        target = tmp_path / "file.txt"
        result = safe_resolve_path(f"{target}\x00")
        assert result == str(target.resolve())

    def test_absolute_rejected_when_disallowed(self, tmp_path):
        assert safe_resolve_path(str(tmp_path), allow_absolute=False) is None

    def test_relative_path_resolved_when_absolute_allowed(self):
        result = safe_resolve_path("subdir/file.txt")
        assert result is not None and result.endswith(os.path.join("subdir", "file.txt"))


class TestIsInternalName:
    def test_internal_filenames_detected(self):
        for name in INTERNAL_FILENAMES:
            assert is_internal_name(name) is True
            assert is_internal_name(f"sub/dir/{name}") is True

    def test_expected_contents(self):
        assert (
            frozenset({".hsyncignore", ".hsyncfolder", ".hsyncstate", ".hsynctombstones"})
            == INTERNAL_FILENAMES
        )

    def test_partial_suffix_is_internal(self):
        assert is_internal_name("file.txt.hsync-part") is True
        assert is_internal_name("dir/.hsyncstate.hsync-part") is True

    def test_hsynckeep_not_internal(self):
        # .hsynckeep legitimately appears in delete events between peers.
        assert is_internal_name(".hsynckeep") is False

    def test_regular_files_not_internal(self):
        assert is_internal_name("document.txt") is False
        assert is_internal_name(".env") is False

    def test_backslash_separators_normalised(self):
        assert is_internal_name("dir\\.hsyncignore") is True

    def test_case_variants_rejected(self):
        # On case-insensitive filesystems (Windows, default macOS) these are
        # the SAME files as their lowercase counterparts: a remote peer must
        # not overwrite the victim's engine artifacts via a case variant.
        assert is_internal_name(".HSYNCIGNORE") is True
        assert is_internal_name(".HsyncState") is True
        assert is_internal_name("sub/dir/.HSYNCTOMBSTONES") is True
        assert is_internal_name(".HSYNCFOLDER") is True
        assert is_internal_name("file.txt.HSYNC-PART") is True

    def test_validate_remote_relpath_rejects_case_variants(self):
        assert validate_remote_relpath(".HSYNCIGNORE") is None
        assert validate_remote_relpath("dir/.HsyncState") is None
        assert validate_remote_relpath("report.pdf.HSYNC-PART") is None


class TestValidateRemoteRelpath:
    def test_valid_relative_paths(self):
        assert validate_remote_relpath("a/b/c.txt") == "a/b/c.txt"
        assert validate_remote_relpath("file.txt") == "file.txt"
        assert validate_remote_relpath("dir/") == "dir"

    def test_empty_and_non_string_rejected(self):
        assert validate_remote_relpath("") is None
        assert validate_remote_relpath(None) is None  # type: ignore[reportArgumentType]
        assert validate_remote_relpath(123) is None  # type: ignore[reportArgumentType]
        assert validate_remote_relpath("/") is None

    def test_traversal_rejected(self):
        assert validate_remote_relpath("../evil.txt") is None
        assert validate_remote_relpath("a/../../evil.txt") is None
        assert validate_remote_relpath("..") is None
        assert validate_remote_relpath("a/./b") is None

    def test_absolute_and_drive_letter_rejected(self):
        assert validate_remote_relpath("/etc/passwd") is None
        assert validate_remote_relpath("C:/windows/win.ini") is None
        assert validate_remote_relpath("C:\\windows\\win.ini") is None

    def test_backslash_rejected(self):
        # Windows separator differential: a Linux-legal name must not reach
        # a Windows peer where it would resolve outside the bucket.
        assert validate_remote_relpath("..\\..\\evil.txt") is None
        assert validate_remote_relpath("dir\\file.txt") is None

    def test_forbidden_and_control_chars_rejected(self):
        assert validate_remote_relpath("a<b>.txt") is None
        assert validate_remote_relpath("a|b.txt") is None
        assert validate_remote_relpath("a\x00b.txt") is None
        assert validate_remote_relpath("a\x1fb.txt") is None

    def test_reserved_names_rejected(self):
        assert validate_remote_relpath("NUL") is None
        assert validate_remote_relpath("dir/COM1.txt") is None

    def test_problematic_trailing_rejected(self):
        assert validate_remote_relpath("file.txt ") is None
        assert validate_remote_relpath("dir./file.txt") is None

    def test_internal_names_rejected(self):
        assert validate_remote_relpath(".hsyncignore") is None
        assert validate_remote_relpath("sub/.hsyncstate") is None
        assert validate_remote_relpath(".hsyncfolder") is None
        assert validate_remote_relpath("sub/.hsyncfolder") is None
        assert validate_remote_relpath("file.txt.hsync-part") is None


class TestValidateRemoteRelpathByteLimits:
    """Exact byte-length boundaries: 255 bytes per component, 4096 per path.

    Both limits are documented on :func:`validate_remote_relpath`; an
    off-by-one here either drops legal names or lets ENAMETOOLONG through to
    the receiving peer. The boundary values are asserted exactly (at-limit
    accepted, one byte more rejected), including multibyte UTF-8 input.
    """

    @staticmethod
    def _relpath_of_exact_bytes(total: int, part: int = 200) -> str:
        """Build a ``/``-joined relative path of exactly *total* UTF-8 bytes."""
        assert total >= 1
        segments: list[str] = []
        remaining = total
        while True:
            take = min(part, remaining)
            segments.append("a" * take)
            if take == remaining:
                break
            remaining -= take + 1  # the separator byte
        rel = "/".join(segments)
        assert len(rel.encode("utf-8")) == total
        return rel

    def test_component_at_limit_accepted(self):
        name = "a" * MAX_PATH_COMPONENT_BYTES
        assert validate_remote_relpath(name) == name

    def test_component_over_limit_rejected(self):
        assert validate_remote_relpath("a" * (MAX_PATH_COMPONENT_BYTES + 1)) is None

    def test_multibyte_component_boundary(self):
        # 'é' is two UTF-8 bytes: 127 of them plus one ASCII byte is exactly
        # 255 bytes (accepted); 128 of them are 256 bytes (rejected).
        at_limit = "é" * 127 + "a"
        assert len(at_limit.encode("utf-8")) == MAX_PATH_COMPONENT_BYTES
        assert validate_remote_relpath(at_limit) == at_limit
        over_limit = "é" * 128
        assert len(over_limit.encode("utf-8")) == MAX_PATH_COMPONENT_BYTES + 1
        assert validate_remote_relpath(over_limit) is None

    def test_total_path_at_limit_accepted(self):
        rel = self._relpath_of_exact_bytes(MAX_REMOTE_RELPATH_BYTES)
        assert validate_remote_relpath(rel) == rel

    def test_total_path_over_limit_rejected(self):
        rel = self._relpath_of_exact_bytes(MAX_REMOTE_RELPATH_BYTES + 1)
        assert validate_remote_relpath(rel) is None

    def test_long_component_inside_long_path_rejected(self):
        # Total length is legal, but a single component crosses 255 bytes.
        rel = "dir/" + "a" * (MAX_PATH_COMPONENT_BYTES + 1)
        assert len(rel.encode("utf-8")) < MAX_REMOTE_RELPATH_BYTES
        assert validate_remote_relpath(rel) is None

    def test_many_legal_components_still_accepted(self):
        # 20 components of 200 bytes (4019 bytes total): long but within both
        # limits, so it must survive validation.
        rel = "/".join(["a" * 200] * 20)
        assert len(rel.encode("utf-8")) == 4019
        assert validate_remote_relpath(rel) == rel


class TestResolveWithin:
    def test_confines_to_base(self, tmp_path):
        result = resolve_within(str(tmp_path), "a/b.txt")
        assert result == str((tmp_path / "a" / "b.txt").resolve())

    def test_traversal_rejected(self, tmp_path):
        assert resolve_within(str(tmp_path), "../outside.txt") is None

    def test_symlink_escape_rejected(self, tmp_path):
        outside = tmp_path.parent / "outside"
        outside.mkdir(exist_ok=True)
        link = tmp_path / "link"
        link.symlink_to(outside, target_is_directory=True)
        assert resolve_within(str(tmp_path), "link/secret.txt") is None

    def test_internal_name_rejected(self, tmp_path):
        assert resolve_within(str(tmp_path), ".hsyncignore") is None


class TestResolveWithinNoFinalResolve:
    """``resolve_final=False``: the endpoint component is never dereferenced.

    Structural operations on symlinks (delete the link, replace an existing
    link) must receive the LINK path, not its target — including a dangling
    link whose target does not exist. Intermediate directory symlinks are
    still resolved and confined.
    """

    def test_final_symlink_returned_as_link(self, tmp_path):
        (tmp_path / "real.txt").write_text("x")
        (tmp_path / "link.txt").symlink_to("real.txt")
        result = resolve_within(str(tmp_path), "link.txt", resolve_final=False)
        assert result == str(tmp_path / "link.txt")

    def test_dangling_final_symlink_returned_as_link(self, tmp_path):
        # A dangling link must still resolve lexically: deleting it is a
        # legitimate operation that must not be treated as "unsafe".
        (tmp_path / "link.txt").symlink_to("missing-target.txt")
        result = resolve_within(str(tmp_path), "link.txt", resolve_final=False)
        assert result == str(tmp_path / "link.txt")

    def test_intermediate_escaping_symlink_still_rejected(self, tmp_path):
        outside = tmp_path.parent / "outside2"
        outside.mkdir(exist_ok=True)
        (tmp_path / "hop").symlink_to(outside, target_is_directory=True)
        assert resolve_within(str(tmp_path), "hop/secret.txt", resolve_final=False) is None

    def test_final_symlink_to_outside_target_rejected_with_default(self, tmp_path):
        outside = tmp_path.parent / "outside3.txt"
        outside.write_text("secret")
        (tmp_path / "evil").symlink_to(outside)
        # Default (resolve_final=True) resolves the escaping target -> None.
        assert resolve_within(str(tmp_path), "evil") is None


class TestOpenWithIn:
    """``open_within``: TOCTOU-safe opening of remote-supplied paths.

    Walks every intermediate component with O_NOFOLLOW so no symlink can be
    swapped in between validation and open. Falls back to resolve_within +
    open() on platforms without O_NOFOLLOW/dir_fd support.
    """

    def test_opens_existing_file(self, tmp_path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "file.txt").write_text("hello")
        fd = open_within(str(tmp_path), "sub/file.txt", os.O_RDONLY)
        try:
            assert os.read(fd, 1024) == b"hello"
        finally:
            os.close(fd)

    def test_rejects_traversal(self, tmp_path):
        (tmp_path / "file.txt").write_text("x")
        try:
            open_within(str(tmp_path), "../outside.txt", os.O_RDONLY)
            raise AssertionError("should have raised PermissionError")
        except PermissionError:
            pass

    def test_rejects_escaping_intermediate_symlink(self, tmp_path):
        outside = tmp_path.parent / "outside_dir"
        outside.mkdir(exist_ok=True)
        (outside / "secret.txt").write_text("leaked")
        (tmp_path / "hop").symlink_to(outside, target_is_directory=True)
        try:
            open_within(str(tmp_path), "hop/secret.txt", os.O_RDONLY)
            raise AssertionError("should have raised PermissionError")
        except PermissionError:
            pass

    def test_rejects_escaping_final_symlink_with_resolve_final_false(self, tmp_path):
        outside = tmp_path.parent / "outside_file.txt"
        outside.write_text("secret")
        (tmp_path / "evil").symlink_to(outside)
        try:
            open_within(str(tmp_path), "evil", os.O_RDONLY, resolve_final=False)
            raise AssertionError("should have raised PermissionError")
        except PermissionError:
            pass

    def test_follows_final_symlink_with_default_resolve_final(self, tmp_path):
        (tmp_path / "real.txt").write_text("target-content")
        (tmp_path / "link.txt").symlink_to("real.txt")
        fd = open_within(str(tmp_path), "link.txt", os.O_RDONLY)
        try:
            assert os.read(fd, 1024) == b"target-content"
        finally:
            os.close(fd)

    def test_file_not_found_raises_oserror(self, tmp_path):
        try:
            open_within(str(tmp_path), "nonexistent.txt", os.O_RDONLY)
            raise AssertionError("should have raised FileNotFoundError")
        except FileNotFoundError:
            pass

    def test_nonexistent_base_dir_raises_permission_error(self, tmp_path):
        try:
            open_within(str(tmp_path / "does-not-exist"), "file.txt", os.O_RDONLY)
            raise AssertionError("should have raised PermissionError")
        except PermissionError:
            pass

    def test_fallback_without_dir_fd_refuses_a_final_symlink(self, tmp_path, monkeypatch):
        """The Windows fallback (no O_NOFOLLOW/dir_fd) refuses the endpoint link."""
        outside = tmp_path.parent / "outside_fallback.txt"
        outside.write_text("secret")
        (tmp_path / "evil").symlink_to(outside)
        # Force the branch every platform without openat takes (Windows).
        monkeypatch.setattr(os, "supports_dir_fd", set())
        try:
            open_within(str(tmp_path), "evil", os.O_RDONLY, resolve_final=False)
            raise AssertionError("should have raised PermissionError")
        except PermissionError:
            pass

    def test_fallback_without_dir_fd_opens_a_regular_file(self, tmp_path, monkeypatch):
        (tmp_path / "plain.txt").write_text("hello")
        monkeypatch.setattr(os, "supports_dir_fd", set())
        fd = open_within(str(tmp_path), "plain.txt", os.O_RDONLY, resolve_final=False)
        try:
            assert os.read(fd, 1024) == b"hello"
        finally:
            os.close(fd)


class TestWireRelpaths:
    """SSOT extraction of every path key carried by an event payload."""

    def test_single_keys(self):
        assert wire_relpaths({"filepath": "a/b.txt"}) == ["a/b.txt"]
        assert wire_relpaths({"path": "a"}) == ["a"]

    def test_both_keys_returned(self):
        # The smuggling case: both keys present — the caller must see both.
        assert wire_relpaths({"filepath": "ok.txt", "path": "../evil"}) == ["ok.txt", "../evil"]

    def test_empty_and_non_string_ignored(self):
        assert wire_relpaths({"filepath": "", "path": None}) == []
        assert wire_relpaths({"filepath": 123}) == []
        assert wire_relpaths({}) == []


class TestWireSymlinkTarget:
    """``wire_symlink_target``: targets are made portable for wire replication.

    An absolute target refers to the sender's filesystem layout: if sent
    verbatim, every other peer would recreate a link pointing into the
    sender's tree. The SSOT converts in-bucket absolute targets to a path
    relative to the link's directory (rsync ``munge-symlinks`` semantics)
    and rejects escaping ones.
    """

    def test_relative_target_verbatim(self, tmp_path):
        assert wire_symlink_target(str(tmp_path / "sub" / "ln"), "../f.txt", str(tmp_path)) == (
            "../f.txt"
        )

    def test_absolute_in_bucket_target_relative_to_link_parent(self, tmp_path):
        target = tmp_path / "real.txt"
        target.write_text("x")
        # Link lives in sub/: relative target must be "../real.txt".
        link = tmp_path / "sub" / "ln"
        link.parent.mkdir(exist_ok=True)
        assert wire_symlink_target(str(link), str(target), str(tmp_path)) == "../real.txt"

    def test_same_directory_absolute_target(self, tmp_path):
        target = tmp_path / "real.txt"
        target.write_text("x")
        link = tmp_path / "ln"
        assert wire_symlink_target(str(link), str(target), str(tmp_path)) == "real.txt"

    def test_escaping_absolute_target_rejected(self, tmp_path):
        outside = tmp_path.parent / "outside.txt"
        outside.write_text("secret")
        assert wire_symlink_target(str(tmp_path / "ln"), str(outside), str(tmp_path)) is None

    def test_empty_target_rejected(self, tmp_path):
        assert wire_symlink_target(str(tmp_path / "ln"), "", str(tmp_path)) is None

    def test_nul_target_rejected(self, tmp_path):
        assert wire_symlink_target(str(tmp_path / "ln"), "x\x00y", str(tmp_path)) is None


class TestIsSafeSymlinkTarget:
    def test_unknown_target_is_unsafe(self, tmp_path):
        assert not is_safe_symlink_target(str(tmp_path / "ln"), None, str(tmp_path))

    def test_relative_target_within_bucket(self, tmp_path):
        assert is_safe_symlink_target(str(tmp_path / "sub" / "ln"), "../f.txt", str(tmp_path))

    def test_absolute_target_within_bucket(self, tmp_path):
        target = tmp_path / "f.txt"
        assert is_safe_symlink_target(str(tmp_path / "ln"), str(target), str(tmp_path))

    def test_absolute_target_outside_bucket(self, tmp_path):
        assert not is_safe_symlink_target(str(tmp_path / "ln"), "/etc/passwd", str(tmp_path))

    def test_relative_target_escaping_bucket(self, tmp_path):
        assert not is_safe_symlink_target(str(tmp_path / "ln"), "../../outside.txt", str(tmp_path))

    def test_empty_target_rejected(self, tmp_path):
        assert not is_safe_symlink_target(str(tmp_path / "ln"), "", str(tmp_path))

    def test_malformed_target_returns_false_not_raises(self, tmp_path):
        # A remote symlink event with an unresolvable target (embedded NUL
        # byte) must be rejected, not blow up the event-apply path.
        assert not is_safe_symlink_target(str(tmp_path / "ln"), "x\x00y", str(tmp_path))
        assert not is_safe_symlink_target(str(tmp_path / "ln"), "\x00", str(tmp_path))


class TestBasename:
    """``basename`` matches ``Path.name`` on the host platform."""

    def test_posix_paths(self):
        from hsync_common.path_validation import basename

        assert basename("/bucket/a/b.txt") == "b.txt"
        assert basename("foo/") == "foo"
        assert basename("") == ""

    def test_windows_backslash_paths_when_sep_is_backslash(self, monkeypatch):
        import ntpath
        from types import SimpleNamespace

        import hsync_common.path_validation as pv

        monkeypatch.setattr(pv, "os", SimpleNamespace(sep="\\", path=ntpath))

        assert pv.basename("C:\\bucket\\a\\b.txt") == "b.txt"
        assert pv.basename("C:\\bucket\\a\\") == "a"

    def test_backslash_follows_the_platform_separator(self):
        from hsync_common.path_validation import basename

        # POSIX: a backslash is a legal filename character; Windows: it is the
        # native separator and splits just like Path.name does there.
        expected = "a\\b.txt" if os.sep == "/" else "b.txt"
        assert basename("/bucket/a\\b.txt") == expected


class TestExtendedPathPrefix:
    def test_strips_the_drive_and_unc_prefix(self):
        from hsync_common.path_validation import _strip_extended_prefix

        assert _strip_extended_prefix("\\\\?\\C:\\bucket\\a") == "C:\\bucket\\a"
        assert _strip_extended_prefix("\\\\?\\UNC\\server\\share\\a") == "\\\\server\\share\\a"
        assert _strip_extended_prefix("/bucket/a") == "/bucket/a"


class TestLateBindingSymlinkTargets:
    """A ``..`` after a name makes a target's meaning depend on later swaps."""

    def test_classification(self):
        assert not has_late_binding_parent_ref("../../lib/x")
        assert not has_late_binding_parent_ref("./../a/b")
        assert not has_late_binding_parent_ref("a/b/c")
        assert has_late_binding_parent_ref("a/..")
        assert has_late_binding_parent_ref("s/x/../y")
        assert has_late_binding_parent_ref("../a/../b")
        assert has_late_binding_parent_ref("/srv/bucket/a/../b")

    def test_swap_cannot_retarget_an_accepted_link_outside(self, tmp_path):
        """Regression: ``a -> s/x/..`` escaped once ``s/x`` became ``s/x -> ..``."""
        bucket = tmp_path / "attacker"
        (bucket / "s" / "x").mkdir(parents=True)
        assert not is_safe_symlink_target(str(bucket / "a"), "s/x/..", str(bucket))
        assert wire_symlink_target(str(bucket / "a"), "s/x/..", str(bucket)) is None
        # The swapped-in link itself is still a legitimate leading-``..`` target.
        assert is_safe_symlink_target(str(bucket / "s" / "x"), "..", str(bucket))


class TestLinksStayConfined:
    def test_move_that_would_rebase_a_link_outside_is_refused(self, tmp_path):
        bucket = tmp_path / "b"
        (bucket / "d" / "e").mkdir(parents=True)
        os.symlink("../../f", bucket / "d" / "e" / "g")
        assert links_stay_confined(bucket / "d" / "e", bucket / "e2", str(bucket)) is False

    def test_move_inside_the_bucket_is_allowed(self, tmp_path):
        bucket = tmp_path / "b"
        (bucket / "d" / "e").mkdir(parents=True)
        os.symlink("../f", bucket / "d" / "e" / "g")
        assert links_stay_confined(bucket / "d" / "e", bucket / "x" / "e", str(bucket))

    def test_regular_entries_beside_links_are_skipped(self, tmp_path):
        bucket = tmp_path / "b"
        (bucket / "d" / "sub").mkdir(parents=True)
        (bucket / "d" / "f").write_text("x")
        os.symlink("sub", bucket / "d" / "ln")
        assert links_stay_confined(bucket / "d", bucket / "x" / "d", str(bucket))

    def test_moved_link_itself_is_checked(self, tmp_path):
        bucket = tmp_path / "b"
        (bucket / "d").mkdir(parents=True)
        os.symlink("../f", bucket / "d" / "ln")
        assert links_stay_confined(bucket / "d" / "ln", bucket / "ln", str(bucket)) is False

    def test_a_link_already_pointing_outside_does_not_block_the_move(self, tmp_path):
        # A local, never-synced link (``venv -> /usr/lib``) is refused wherever it
        # is used; refusing the rename of its parent would only diverge the trees.
        bucket = tmp_path / "b"
        (bucket / "proj").mkdir(parents=True)
        os.symlink("/usr/lib", bucket / "proj" / "venv")
        os.symlink("a/../b", bucket / "proj" / "late")
        assert links_stay_confined(bucket / "proj", bucket / "archive" / "proj", str(bucket))

    def test_plain_file_is_always_confined(self, tmp_path):
        bucket = tmp_path / "b"
        bucket.mkdir()
        (bucket / "f").write_text("x")
        assert links_stay_confined(Path(bucket / "f"), bucket / "g", str(bucket))
