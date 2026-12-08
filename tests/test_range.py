# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.http_range."""

import pytest

from hsync_common.http_range import parse_range_header


class TestParseRangeHeader:
    def test_absent_header_is_not_ranged(self):
        assert parse_range_header(None, 100) is None
        assert parse_range_header("", 100) is None

    def test_open_ended_range(self):
        assert parse_range_header("bytes=10-", 100) == (10, 100)

    def test_closed_range_is_inclusive(self):
        assert parse_range_header("bytes=10-19", 100) == (10, 20)

    def test_closed_range_is_clamped_to_the_body(self):
        assert parse_range_header("bytes=90-1000", 100) == (90, 100)

    def test_suffix_range(self):
        assert parse_range_header("bytes=-25", 100) == (75, 100)

    def test_suffix_longer_than_the_body_covers_it(self):
        assert parse_range_header("bytes=-1000", 100) == (0, 100)

    @pytest.mark.parametrize(
        "value",
        [
            "items=0-1",  # not a byte range
            "bytes=10",  # no separator
            "bytes=x-",  # not numeric
            "bytes=-x",
            "bytes=--5",
            "bytes=100-",  # starts at EOF
            "bytes=150-160",  # entirely past EOF
            "bytes=20-10",  # empty range
            "bytes=0-1,5-6",  # multi-range is outside the contract
        ],
    )
    def test_unsatisfiable_or_malformed_is_invalid(self, value):
        assert parse_range_header(value, 100) is None

    def test_any_range_is_invalid_for_an_empty_body(self):
        assert parse_range_header("bytes=0-", 0) is None
        assert parse_range_header("bytes=-10", 0) is None
