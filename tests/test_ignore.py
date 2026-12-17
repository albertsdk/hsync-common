# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.ignore.IgnoreMatcher."""

import tempfile
from pathlib import Path

import pytest

from hsync_common.constants import HSYNCIGNORE_FILENAME, HSYNCKEEP_FILENAME
from hsync_common.ignore import (
    IgnoreMatcher,
    get_active_matcher,
    literal_pattern,
    negated_pattern,
    set_active_matcher,
    should_skip,
)


@pytest.fixture
def bucket():
    """Yield a temporary bucket root used for matcher tests."""
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


def _write_ignore(bucket: Path, content: str) -> None:
    (bucket / HSYNCIGNORE_FILENAME).write_text(content, encoding="utf-8")


class TestDefaults:
    """Built-in default patterns are always active (industry standard).

    Only OS cache files and editor/office temporary files are excluded.
    Dotfiles in general (.env, .config, .git …) are synchronised normally.
    """

    def test_no_ignore_file_excludes_os_cache(self, bucket):
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".DS_Store") is True
        assert m.matches("Thumbs.db") is True
        assert m.matches("document.txt") is False

    def test_no_ignore_file_syncs_dotfiles(self, bucket):
        """Dotfiles are NOT excluded by default (industry standard)."""
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".env") is False
        assert m.matches(".config") is False
        assert m.matches(".gitignore") is False

    def test_hsynckeep_always_kept(self, bucket):
        _write_ignore(bucket, "*\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches(HSYNCKEEP_FILENAME) is False

    def test_partial_file_always_ignored(self, bucket):
        m = IgnoreMatcher(str(bucket))
        assert m.matches("document.txt.part") is True

    def test_editor_safe_save_temp_ignored(self, bucket):
        """GNOME GIO safe-save temp files (.goutputstream-*) are excluded."""
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".goutputstream-ABCD12") is True
        assert m.matches("sub/.goutputstream-XYZ") is True
        # The final file is NOT ignored
        assert m.matches("hello.txt") is False

    def test_browser_download_temp_ignored(self, bucket):
        """Chromium browser download temp files (*.crdownload) are excluded."""
        m = IgnoreMatcher(str(bucket))
        assert m.matches("report.crdownload") is True
        assert m.matches("sub/large-file.zip.crdownload") is True
        # The final file (after download completes) is NOT ignored
        assert m.matches("report.pdf") is False
        assert m.matches("large-file.zip") is False

    def test_internal_files_always_ignored(self, bucket):
        # Engine-owned state files must never be synced: a peer that could
        # push them would rewrite the victim's sync behaviour via the sync
        # channel itself (poisoned .hsyncignore / .hsynctombstones).
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".hsyncignore") is True
        assert m.matches(".hsyncfolder") is True
        assert m.matches(".hsyncstate") is True
        assert m.matches(".hsynctombstones") is True
        assert m.matches("sub/.hsyncignore") is True
        assert m.matches("sub/.hsyncfolder") is True

    def test_default_patterns_cannot_be_disabled(self, bucket):
        """Default patterns are always active — there is no way to disable them."""
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".DS_Store") is True
        assert m.matches("Thumbs.db") is True
        assert m.matches("backup.bak") is True
        assert m.matches("temp.tmp") is True


class TestDotfilePatterns:
    """_to_relative must strip only leading "./", never the dot of dotfiles."""

    def test_pattern_matches_dotfile(self, bucket):
        _write_ignore(bucket, ".env\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".env") is True
        assert m.matches("document.txt") is False

    def test_pattern_matches_dotfile_with_relative_prefix(self, bucket):
        _write_ignore(bucket, ".secret\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("./.secret") is True

    def test_dotfile_glob(self, bucket):
        _write_ignore(bucket, ".*.log\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches(".debug.log") is True


class TestGitignoreSyntax:
    def test_basic_glob(self, bucket):
        _write_ignore(bucket, "*.log\nnode_modules/\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("server.log") is True
        assert m.matches("logs/app.log") is True
        assert m.matches("node_modules", is_dir=True) is True
        assert m.matches("source.py") is False

    def test_negation_reincludes(self, bucket):
        _write_ignore(bucket, "*.log\n!important.log\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("debug.log") is True
        assert m.matches("important.log") is False

    def test_negation_reincludes_default_pattern(self, bucket):
        """A user can re-include a file excluded by the default patterns."""
        _write_ignore(bucket, "!*.tmp\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("temp.tmp") is False

    def test_directory_only_pattern(self, bucket):
        _write_ignore(bucket, "build/\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("build", is_dir=True) is True
        # File named "build" is NOT matched by "build/"
        assert m.matches("build", is_dir=False) is False

    def test_double_star_recursive(self, bucket):
        _write_ignore(bucket, "**/cache/**\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("foo/cache/x.bin") is True
        assert m.matches("foo/bar/cache/baz/q.bin") is True


class TestPathNormalisation:
    def test_absolute_path_resolved_to_relative(self, bucket):
        _write_ignore(bucket, "secret.txt\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches(str(bucket / "secret.txt")) is True

    def test_root_anchored_pattern_only_matches_at_root(self, bucket):
        # Leading "/" anchors the pattern to the bucket root
        _write_ignore(bucket, "/secret.txt\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("secret.txt") is True
        # Same basename in a subdirectory must NOT match
        assert m.matches("subdir/secret.txt") is False


class TestExtraPatterns:
    def test_extra_patterns_layered_on_top(self, bucket):
        m = IgnoreMatcher(str(bucket), extra_patterns=["*.private"])
        assert m.matches("notes.private") is True


class TestReload:
    def test_reload_picks_up_changes(self, bucket):
        m = IgnoreMatcher(str(bucket))
        assert m.matches("new.tmp") is True  # excluded by default
        _write_ignore(bucket, "!*.tmp\n")
        m.reload()
        assert m.matches("new.tmp") is False  # re-included by .hsyncignore


class TestComments:
    """Verify that comment lines (starting with '#') are properly ignored."""

    def test_comment_lines_are_ignored(self, bucket):
        """Patterns after comment lines should still work."""
        _write_ignore(bucket, "# Ignore log files\n*.log\n# Ignore temp files\n*.tmp\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("server.log") is True
        assert m.matches("data.tmp") is True
        assert m.matches("important.txt") is False

    def test_comment_with_leading_whitespace(self, bucket):
        """Comments with leading spaces/tabs should still be treated as comments."""
        _write_ignore(bucket, "  # This is a comment\n*.log\n\t# Another comment\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("app.log") is True
        assert m.matches("readme.md") is False

    def test_blank_lines_between_patterns(self, bucket):
        """Blank lines should not affect pattern matching."""
        _write_ignore(bucket, "*.log\n\n*.tmp\n\n\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("server.log") is True
        assert m.matches("data.tmp") is True
        assert m.matches("readme.md") is False

    def test_only_comments_and_blanks(self, bucket):
        """A file with only comments and blank lines should match nothing extra."""
        _write_ignore(bucket, "# Everything is a comment\n\n  # indented comment\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("anyfile.txt") is False
        assert m.matches("another.doc") is False

    def test_inline_hash_not_a_comment(self, bucket):
        """A '#' in the middle of a line is literal, not a comment.
        In standard .gitignore, only a '#' at the start of a line
        (possibly after whitespace) is a comment."""
        _write_ignore(bucket, "file#name.log\n")
        m = IgnoreMatcher(str(bucket))
        # The pattern "file#name.log" should literally match a file named "file#name.log"
        assert m.matches("file#name.log") is True
        assert m.matches("file.log") is False

    def test_escaped_hash_is_pattern(self, bucket):
        """A line starting with '\\#' is an escaped hash, treated as a pattern."""
        _write_ignore(bucket, "\\#not_a_comment.log\n")
        m = IgnoreMatcher(str(bucket))
        assert m.matches("#not_a_comment.log") is True
        assert m.matches("not_a_comment.log") is False


class TestActiveMatcher:
    def test_set_and_get_active_matcher(self, bucket):
        m = IgnoreMatcher(str(bucket))
        set_active_matcher(m)
        try:
            assert get_active_matcher() is m
        finally:
            set_active_matcher(None)

    def test_should_skip_uses_active_matcher(self, bucket):
        _write_ignore(bucket, "*.secret\n")
        m = IgnoreMatcher(str(bucket))
        set_active_matcher(m)
        try:
            assert should_skip("foo.secret") is True
            assert should_skip("foo.txt") is False
        finally:
            set_active_matcher(None)

    def test_should_skip_falls_back_to_default_patterns(self):
        from hsync_common.ignore import get_active_matcher

        saved = get_active_matcher()
        set_active_matcher(None)
        try:
            # Default patterns still exclude OS cache files
            assert should_skip(".DS_Store") is True
            assert should_skip("Thumbs.db") is True
            # Dotfiles are NOT excluded
            assert should_skip(".env") is False
            assert should_skip("regular.txt") is False
        finally:
            set_active_matcher(saved)

    def test_should_skip_honours_is_dir(self, bucket):
        # A directory-only pattern ("build/") must match a directory through
        # the process-global helper too, and must NOT match a file.
        _write_ignore(bucket, "build/\n")
        m = IgnoreMatcher(str(bucket))
        set_active_matcher(m)
        try:
            assert should_skip("build", is_dir=True) is True
            assert should_skip("build", is_dir=False) is False
        finally:
            set_active_matcher(None)


class TestLiteralDefaultFastPath:
    """The defaults split into literals + globs must keep gitignore semantics.

    Without a custom pattern the literal basenames are served by a set lookup
    (and the glob defaults stay in the spec); a custom pattern may negate any
    default, so the split is disabled as soon as one exists.
    """

    def test_literal_defaults_match_without_custom_patterns(self):
        from hsync_common.ignore import IgnoreMatcher

        matcher = IgnoreMatcher("")

        assert matcher.matches(".DS_Store")
        assert matcher.matches("/bucket/deep/Thumbs.db")
        assert matcher.matches("folder/4913")
        assert not matcher.matches("/bucket/deep/notes.txt")

    def test_glob_defaults_still_match_without_custom_patterns(self):
        from hsync_common.ignore import IgnoreMatcher

        matcher = IgnoreMatcher("")

        assert matcher.matches("scratch.tmp")
        assert matcher.matches("report.bak")
        assert matcher.matches("download.crdownload")

    def test_custom_negation_can_reinclude_a_literal_default(self):
        from hsync_common.ignore import IgnoreMatcher

        matcher = IgnoreMatcher("", extra_patterns=["!.DS_Store"])

        # The full spec (defaults + negation) is in effect, so the later
        # negation wins — the set-based fast path must not shortcut this.
        assert not matcher.matches(".DS_Store")
        assert matcher.matches("Thumbs.db")


class TestExplain:
    """``explain`` names the rule behind a ``matches`` verdict."""

    def test_synced_path_has_no_reason(self, bucket):
        assert IgnoreMatcher(str(bucket)).explain("notes.txt") is None

    def test_names_the_hsyncignore_rule_and_its_line(self, bucket):
        _write_ignore(bucket, "# caches\n\nbuild/\n*.log\n")
        m = IgnoreMatcher(str(bucket))

        folder = m.explain("build", is_dir=True)
        assert (folder.kind, folder.pattern, folder.line) == ("hsyncignore", "build/", 3)

        nested = m.explain("app/server.log")
        assert (nested.kind, nested.pattern, nested.line) == ("hsyncignore", "*.log", 4)

    def test_names_a_built_in_default(self, bucket):
        m = IgnoreMatcher(str(bucket))

        literal = m.explain(".DS_Store")
        assert (literal.kind, literal.pattern) == ("default", ".DS_Store")

        glob = m.explain("scratch.tmp")
        assert (glob.kind, glob.pattern) == ("default", "*.tmp")

    def test_names_an_extra_pattern(self, bucket):
        m = IgnoreMatcher(str(bucket), extra_patterns=["*.private"])
        reason = m.explain("notes.private")
        assert (reason.kind, reason.pattern, reason.line) == ("extra", "*.private", 0)

    def test_names_engine_owned_names(self, bucket):
        m = IgnoreMatcher(str(bucket))
        assert m.explain(HSYNCIGNORE_FILENAME).kind == "internal"
        # ``is_internal_name`` owns the ``.part`` suffix, the same fold
        # ``matches`` applies, so a transfer artifact explains as internal.
        assert m.explain("download.txt.part").kind == "internal"

    def test_sentinel_is_never_explained(self, bucket):
        _write_ignore(bucket, "*\n")
        assert IgnoreMatcher(str(bucket)).explain(HSYNCKEEP_FILENAME) is None

    def test_reincluded_path_has_no_reason(self, bucket):
        _write_ignore(bucket, "*.log\n!keep.log\n")
        m = IgnoreMatcher(str(bucket))
        assert m.explain("keep.log") is None
        assert m.explain("other.log").pattern == "*.log"

    def test_last_matching_rule_wins(self, bucket):
        # gitignore precedence: the last matching pattern decides, so the
        # explanation must name that one and not the first hit.
        _write_ignore(bucket, "*.log\nlogs/\n")
        assert IgnoreMatcher(str(bucket)).explain("logs", is_dir=True).pattern == "logs/"

    def test_directory_only_pattern_skips_a_file_of_the_same_name(self, bucket):
        _write_ignore(bucket, "build/\n")
        m = IgnoreMatcher(str(bucket))
        assert m.explain("build", is_dir=True) is not None
        assert m.explain("build", is_dir=False) is None

    def test_absolute_path_is_explained(self, bucket):
        _write_ignore(bucket, "/secret.txt\n")
        reason = IgnoreMatcher(str(bucket)).explain(str(bucket / "secret.txt"))
        assert (reason.kind, reason.pattern) == ("hsyncignore", "/secret.txt")

    def test_agrees_with_matches(self, bucket):
        """The two entry points must never disagree (drift guard)."""
        _write_ignore(bucket, "*.log\n!keep.log\nbuild/\n")
        m = IgnoreMatcher(str(bucket), extra_patterns=["*.private"])
        cases = [
            ("keep.log", False),
            ("a.log", False),
            ("build", True),
            ("build", False),
            (".DS_Store", False),
            ("notes.private", False),
            (HSYNCIGNORE_FILENAME, False),
            ("x.part", False),
            (HSYNCKEEP_FILENAME, False),
            ("src/main.py", False),
        ]
        for path, is_dir in cases:
            explained = m.explain(path, is_dir=is_dir) is not None
            assert explained is m.matches(path, is_dir=is_dir), path


class TestIgnoreTextOverride:
    """In-memory rules, so an editor can preview text that is not saved yet."""

    def test_replaces_the_file_on_disk(self, bucket):
        _write_ignore(bucket, "*.saved\n")
        m = IgnoreMatcher(str(bucket), ignore_text="*.draft\n")
        assert m.matches("a.draft") is True
        assert m.matches("a.saved") is False

    def test_line_numbers_follow_the_given_text(self, bucket):
        m = IgnoreMatcher(str(bucket), ignore_text="\n*.draft\n")
        assert m.explain("a.draft").line == 2


class TestSymlinkedBucketRoot:
    """A share reached through a symlink still honours its rules.

    macOS puts temporary folders (and ``/var`` itself) behind a link, so a path
    the caller built from the share it chose and the resolved root the matcher
    keeps are two different strings for the same directory: comparing only one
    of them yields a ``..``-laden relative path that no rule can match, and every
    ignore rule silently stops applying.
    """

    @staticmethod
    def _linked(tmp_path):
        bucket = tmp_path / "bucket"
        bucket.mkdir()
        (bucket / ".hsyncignore").write_text("/secret.txt\n*.log\n", encoding="utf-8")
        link = tmp_path / "link"
        link.symlink_to(bucket)
        return bucket, link

    def test_paths_built_from_the_link_match(self, tmp_path):
        _bucket, link = self._linked(tmp_path)
        matcher = IgnoreMatcher(str(link))

        assert matcher.matches(str(link / "secret.txt")) is True
        assert matcher.matches(str(link / "debug.log")) is True
        assert matcher.matches(str(link / "keep.txt")) is False

    def test_paths_built_from_the_resolved_root_match_too(self, tmp_path):
        bucket, link = self._linked(tmp_path)
        matcher = IgnoreMatcher(str(link))

        assert matcher.matches(str(bucket / "secret.txt")) is True

    def test_the_reason_names_the_rule_through_the_link(self, tmp_path):
        _bucket, link = self._linked(tmp_path)

        reason = IgnoreMatcher(str(link)).explain(str(link / "secret.txt"))

        assert (reason.kind, reason.pattern) == ("hsyncignore", "/secret.txt")

    def test_entries_outside_the_share_stay_synced(self, tmp_path):
        _bucket, link = self._linked(tmp_path)
        matcher = IgnoreMatcher(str(link))

        assert matcher.matches(str(tmp_path / "secret.txt")) is False


class TestNativeSeparators:
    """A path handed over with native separators describes the same entry.

    ``os.scandir`` yields ``C:\\dir\\name`` on Windows while every rule and key is
    POSIX, so comparing the raw string against a ``/``-joined prefix matched
    nothing there: the built-in defaults, the ignore file and the extra patterns
    all silently stopped applying to a scanned share.
    """

    def test_a_windows_style_path_matches_the_same_rule(self, tmp_path):
        (tmp_path / ".hsyncignore").write_text("/secret.txt\n*.log\n", encoding="utf-8")
        matcher = IgnoreMatcher(str(tmp_path))
        native_root = str(tmp_path).replace("/", "\\")

        assert matcher.matches(native_root + "\\secret.txt") is True
        assert matcher.matches(native_root + "\\debug.log") is True
        assert matcher.matches(native_root + "\\keep.txt") is False

    def test_a_windows_style_directory_rule_matches_too(self, tmp_path):
        (tmp_path / ".hsyncignore").write_text("/cache/\n", encoding="utf-8")
        matcher = IgnoreMatcher(str(tmp_path))
        native_root = str(tmp_path).replace("/", "\\")

        assert matcher.matches(native_root + "\\cache", is_dir=True) is True

    def test_the_reason_is_reported_for_a_windows_style_path(self, tmp_path):
        (tmp_path / ".hsyncignore").write_text("/secret.txt\n", encoding="utf-8")
        native_root = str(tmp_path).replace("/", "\\")

        reason = IgnoreMatcher(str(tmp_path)).explain(native_root + "\\secret.txt")

        assert (reason.kind, reason.pattern) == ("hsyncignore", "/secret.txt")


class TestSetExtraPatterns:
    def test_replaces_the_previous_extras(self, bucket):
        m = IgnoreMatcher(str(bucket), extra_patterns=["*.one"])
        m.set_extra_patterns(["*.two"])
        assert m.matches("x.one") is False
        assert m.matches("x.two") is True

    def test_keeps_the_hsyncignore_layer(self, bucket):
        _write_ignore(bucket, "*.log\n")
        m = IgnoreMatcher(str(bucket))
        m.set_extra_patterns(["*.private"])
        assert m.matches("a.log") is True
        assert m.matches("a.private") is True


class TestLiteralPattern:
    """A generated rule must match exactly the path it was built from.

    The desktop writes these rules into a user's ``.hsyncignore``, so a pattern
    that matches one character more (or one file less) is a data-loss-grade bug
    in both directions: it hides files the user meant to sync, or promises an
    exclusion that never happens.
    """

    @pytest.mark.parametrize(
        "name",
        [
            "plain.txt",
            "a[1].txt",
            "bang*.txt",
            "q?.md",
            "!weird.txt",
            "#hash.txt",
            "trailing .txt ",
            " leading.txt",
            "sp ace.txt",
            "uni-à.txt",
            "sub/nested[1].log",
        ],
    )
    def test_round_trip_on_awkward_names(self, bucket, name):
        pattern = literal_pattern(name)
        _write_ignore(bucket, pattern + "\n")
        m = IgnoreMatcher(str(bucket))

        assert m.matches(str(bucket / name)) is True
        # Anchored: a name repeated deeper in the tree is a different entry.
        assert m.matches(str(bucket / "deeper" / name)) is False
        assert m.matches(str(bucket / "unrelated.txt")) is False

    def test_a_folder_rule_matches_the_directory_only(self, bucket):
        _write_ignore(bucket, literal_pattern("cache", is_dir=True) + "\n")
        m = IgnoreMatcher(str(bucket))

        assert m.matches(str(bucket / "cache"), is_dir=True) is True
        # The trailing slash is what keeps a *file* of the same name synced.
        assert m.matches(str(bucket / "cache"), is_dir=False) is False

    def test_the_rule_is_anchored_at_the_bucket_root(self, bucket):
        assert literal_pattern("a/b.txt") == "/a/b.txt"
        assert literal_pattern("/a/b.txt") == "/a/b.txt"

    def test_a_newline_is_refused(self):
        with pytest.raises(ValueError):
            literal_pattern("two\nlines.txt")

    def test_a_backslash_is_refused(self):
        # The matcher normalises ``\`` as a separator, so a rule could never
        # match it: refusing beats writing a rule that silently does nothing.
        with pytest.raises(ValueError):
            literal_pattern("back" + chr(92) + "slash.txt")

    def test_an_empty_path_is_refused(self):
        with pytest.raises(ValueError):
            literal_pattern("/")

    def test_the_negation_cancels_its_own_rule(self, bucket):
        pattern = literal_pattern("debug.log")
        _write_ignore(bucket, f"*.log\n{negated_pattern(pattern)}\n")
        m = IgnoreMatcher(str(bucket))

        assert m.matches(str(bucket / "debug.log")) is False
        assert m.matches(str(bucket / "other.log")) is True

    def test_the_negation_cancels_a_built_in_default(self, bucket):
        _write_ignore(bucket, negated_pattern(literal_pattern("draft.tmp")) + "\n")
        m = IgnoreMatcher(str(bucket))

        assert m.matches(str(bucket / "draft.tmp")) is False
        assert m.matches(str(bucket / "other.tmp")) is True


class TestCombinedRegexFastPath:
    """The single-regex verdict equals the per-rule ``PathSpec`` verdict."""

    _PATHS = (
        "a.tmp",
        "x/y/report.bak",
        "x/.y.swp",
        "node_modules/pkg/index.js",
        "src/node_modules",
        "dist/app.js",
        "sub/dist/app.js",
        "notes.txt",
        "dir.tmp/inner.txt",
        "~$draft.docx",
        "deep/._meta",
        "secret1.txt",
        "a(b",
    )

    @pytest.mark.parametrize(
        "ignore_text",
        [None, "node_modules/\n*.log\n/dist\n**/tmp/**\nsecret?.txt\na\\(b\n"],
    )
    def test_fast_verdict_equals_the_spec(self, ignore_text):
        matcher = IgnoreMatcher("/bucket", ignore_text=ignore_text)
        compiled = matcher._compiled

        assert compiled.fast is not None
        for path in self._PATHS:
            for is_dir in (False, True):
                candidate = path + ("/" if is_dir else "")
                expected = compiled.spec.match_file(candidate)
                assert (compiled.fast.search(candidate) is not None) is expected, candidate

    def test_a_negation_keeps_the_per_rule_spec(self):
        matcher = IgnoreMatcher("/bucket", ignore_text="*.log\n!keep.log\n")

        assert matcher._compiled.fast is None
        assert matcher.matches("/bucket/x.log")
        assert not matcher.matches("/bucket/keep.log")

    def test_a_leading_slash_is_normalised_like_the_spec(self):
        matcher = IgnoreMatcher("/bucket", ignore_text="/dist\n")

        assert matcher.matches("dist/app.js")
        assert not matcher.matches("sub/dist/app.js")
