# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.coercion."""

import math

import pytest

from hsync_common.coercion import coerce_float, coerce_int, is_strict_int


class TestCoerceInt:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(7, 7), (3.9, 3), ("12", 12), (" -4 ", -4), (0, 0), (-2, -2)],
    )
    def test_numeric_values_are_coerced(self, raw, expected):
        assert coerce_int(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [None, True, False, "", "12x", "nan", float("nan"), float("inf"), [], {}],
    )
    def test_non_numeric_values_mean_unknown(self, raw):
        assert coerce_int(raw) is None


class TestCoerceFloat:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(7, 7.0), (1.5, 1.5), (" 2.5 ", 2.5), ("1e3", 1000.0), (0, 0.0)],
    )
    def test_numeric_values_are_coerced(self, raw, expected):
        assert coerce_float(raw) == expected

    @pytest.mark.parametrize("raw", [None, True, False, "", "nope", [], {}])
    def test_non_numeric_values_mean_unknown(self, raw):
        assert coerce_float(raw) is None

    def test_non_finite_values_are_returned_for_the_caller_to_bound(self):
        # ``inf``/``nan`` spellings parse like float(): bounding them (and thus
        # rejecting them) is the caller's contract, e.g. the corrected-mtime clamp.
        infinite = coerce_float(float("inf"))
        assert infinite is not None and math.isinf(infinite)
        not_a_number = coerce_float("nan")
        assert not_a_number is not None and math.isnan(not_a_number)


class TestIsStrictInt:
    @pytest.mark.parametrize(
        ("value", "kwargs"),
        [(0, {}), (7, {}), (1, {"minimum": 1}), (65535, {"minimum": 1, "maximum": 65535})],
    )
    def test_bounded_ints_are_accepted(self, value, kwargs) -> None:
        assert is_strict_int(value, **kwargs)

    @pytest.mark.parametrize(
        ("value", "kwargs"),
        [
            (True, {}),
            (False, {}),
            (-1, {}),
            (0, {"minimum": 1}),
            (65536, {"maximum": 65535}),
            (1.0, {}),
            ("1", {}),
            (None, {}),
        ],
    )
    def test_everything_else_is_refused(self, value, kwargs) -> None:
        assert not is_strict_int(value, **kwargs)
