# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Built-in ignores cover only OS, editor and browser artifacts, and are negatable."""

from pathlib import Path

import pytest

from hsync_common.constants import DEFAULT_IGNORE_PATTERNS
from hsync_common.ignore import IgnoreMatcher

# One name matched by each built-in pattern.
SAMPLES = {
    ".DS_Store": ".DS_Store",
    "._*": "._photo.jpg",
    ".Spotlight-V100": ".Spotlight-V100",
    ".Trashes": ".Trashes",
    "Thumbs.db": "Thumbs.db",
    "Thumbs.db:encryptable": "Thumbs.db:encryptable",
    "ehthumbs.db": "ehthumbs.db",
    "ehthumbs_vista.db": "ehthumbs_vista.db",
    "desktop.ini": "desktop.ini",
    "~$*": "~$report.docx",
    ".*.sw?": ".notes.txt.swp",
    "*~": "notes.txt~",
    ".~lock.*#": ".~lock.report.odt#",
    ".goutputstream-*": ".goutputstream-AB12CD",
    "*.crdownload": "movie.mkv.crdownload",
    "*.tmp": "scratch.tmp",
}


@pytest.mark.parametrize("name", ["report.bak", "cache.temp", "4913", "file-2024-01-15-120000"])
def test_names_that_hold_user_data_are_synced(name, tmp_path):
    assert not IgnoreMatcher(str(tmp_path)).matches(name)


def test_every_default_has_a_sample():
    assert set(SAMPLES) == set(DEFAULT_IGNORE_PATTERNS)


@pytest.mark.parametrize("pattern", DEFAULT_IGNORE_PATTERNS)
def test_negation_reincludes_each_default(pattern, tmp_path):
    name = SAMPLES[pattern]
    assert IgnoreMatcher(str(tmp_path)).matches(name)
    (tmp_path / ".hsyncignore").write_text("!" + pattern.replace("#", "\\#") + "\n")

    assert not IgnoreMatcher(str(tmp_path)).matches(name)


def test_the_documented_list_is_the_built_in_one():
    page = (Path(__file__).parents[1] / "docs" / "ignore-file.md").read_text()
    section = page.split("## Default patterns", 1)[1].split("\n## ", 1)[0]
    block = section.split("```text\n", 1)[1].split("```", 1)[0]

    assert tuple(block.split()) == DEFAULT_IGNORE_PATTERNS
