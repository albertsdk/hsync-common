# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Only names in the HSYNC namespace are engine-owned transfer artifacts."""

import pytest

from hsync_common.constants import (
    PARTIAL_DELTA_LIT_SUFFIX,
    PARTIAL_DELTA_SUFFIX,
    PARTIAL_DOWNLOAD_SUFFIX,
)
from hsync_common.ignore import IgnoreMatcher
from hsync_common.models.file import is_hidden_file, is_partial_file
from hsync_common.path_validation import is_internal_name


@pytest.mark.parametrize(
    "name", ["video.mkv.part", "video.mkv.delta.part", "video.mkv.delta.part.lit", "a/b.part"]
)
def test_a_user_part_file_is_an_ordinary_file(name, tmp_path):
    assert not is_partial_file(name)
    assert not is_internal_name(name)
    assert not is_hidden_file(name)
    assert IgnoreMatcher(str(tmp_path)).explain(name) is None


@pytest.mark.parametrize(
    "suffix", [PARTIAL_DOWNLOAD_SUFFIX, PARTIAL_DELTA_SUFFIX, PARTIAL_DELTA_LIT_SUFFIX]
)
def test_every_transfer_artifact_carries_the_hsync_namespace(suffix):
    assert suffix.endswith(".hsync-part")
    assert is_partial_file(f"dir/video.mkv{suffix}")
    assert is_internal_name(f"video.mkv{suffix}".upper())
