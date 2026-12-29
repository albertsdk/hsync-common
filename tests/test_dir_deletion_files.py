# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""The file list of a directory deletion and the rule that applies it."""

from __future__ import annotations

import pytest

from hsync_common.deletions import deletion_covers
from hsync_common.models.dir import Dir
from hsync_common.protocol.fixtures import build_fixtures


def _source() -> dict:
    return build_fixtures()["ws-dir-delete-event"]["src"]


def test_list_round_trips_through_the_model(tmp_path):
    source = dict(_source(), path="docs")

    parsed = Dir.from_dict(source, str(tmp_path))

    assert [f.filepath for f in parsed.files] == ["docs/report.txt", "docs/latest"]


@pytest.mark.parametrize(
    "files",
    [
        "docs/a",
        [{"filepath": "docs/a"}],
        [{"filepath": "other/a", "sha256sum": None}],
        [{"filepath": "docs/../a", "sha256sum": None}],
    ],
)
def test_malformed_list_is_refused(tmp_path, files):
    with pytest.raises(ValueError):
        Dir.from_dict({"path": "docs", "permissions": None, "files": files}, str(tmp_path))


def test_coverage_needs_the_same_content_or_a_dominating_clock():
    assert deletion_covers("h", None, "h", None)
    assert deletion_covers("old", {"a": 2}, "new", {"a": 1})
    assert not deletion_covers("old", {"a": 1}, "new", {"a": 1, "b": 1})
