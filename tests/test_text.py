# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.text helpers."""

import json
from concurrent.futures import ThreadPoolExecutor
from json import loads

import pytest

from hsync_common.text import (
    compact_json_bytes,
    compact_json_str,
    escape_loguru_markup,
    safe_json_for_log,
    split_csv,
)


class TestEscapeLoguruMarkup:
    def test_doubles_curly_braces(self):
        assert escape_loguru_markup("a {b} c") == "a {{b}} c"

    def test_doubles_each_brace_independently(self):
        assert escape_loguru_markup("{a} and {b}") == "{{a}} and {{b}}"

    def test_escapes_opening_angle_bracket(self):
        assert escape_loguru_markup("foo.<locals>.bar") == r"foo.\<locals>.bar"

    def test_escapes_braces_and_angle_brackets_together(self):
        assert escape_loguru_markup("{a}<b>") == r"{{a}}\<b>"

    def test_passthrough_when_no_markup(self):
        assert escape_loguru_markup("no markup here") == "no markup here"

    def test_empty_string(self):
        assert escape_loguru_markup("") == ""


class TestSafeJsonForLog:
    def test_dict_is_serialized_and_escaped(self):
        result = safe_json_for_log({"key": "value"})
        assert "{{" in result
        assert "}}" in result

    def test_no_unescaped_braces_remain(self):
        result = safe_json_for_log({"a": {"b": 1}})
        # After removing the escaped form, no stray single braces should remain.
        assert "{" not in result.replace("{{", "")
        assert "}" not in result.replace("}}", "")

    def test_string_payload_is_quoted(self):
        # json.dumps("hello") yields '"hello"' which has no braces.
        assert safe_json_for_log("hello") == '"hello"'

    def test_unserializable_value_is_logged_as_text(self):
        """Pydantic's error details carry the exception a validator raised."""
        assert safe_json_for_log({"error": ValueError("bad")}) == '{{"error": "bad"}}'

    def test_unescaping_yields_valid_json(self):
        payload = {"a": 1, "b": [True, None, "x"]}
        result = safe_json_for_log(payload)
        roundtripped = loads(result.replace("{{", "{").replace("}}", "}"))
        assert roundtripped == payload


class TestCompactJson:
    """One canonical wire encoding: no whitespace, raw UTF-8, no NaN."""

    def test_str_and_bytes_agree(self):
        payload = [{"path": "dati-\u010d", "size": 3}]

        assert compact_json_bytes(payload) == compact_json_str(payload).encode("utf-8")

    def test_is_compact_and_keeps_unicode(self):
        encoded = compact_json_str({"a": 1, "b": "x y"})

        assert encoded == '{"a":1,"b":"x y"}'
        assert compact_json_str({"p": "\u010d"}) == '{"p":"\u010d"}'

    def test_rejects_nan(self):
        with pytest.raises(ValueError):
            compact_json_bytes({"v": float("nan")})

    def test_roundtrips(self):
        payload = {"peers": [{"cid": "abc", "port": 443}], "count": 1}

        assert loads(compact_json_bytes(payload)) == payload

    def test_matches_dumps_with_the_canonical_options(self):
        """The shared encoder is a speed-up only: the bytes stay identical."""
        payloads = [
            {"path": "dir/\u010d \U0001f600", "size": 0, "mtime": 1.5e9, "deleted": False},
            [None, True, -1, 2**70, 0.1, 'a"b\\c\n'],
            {"nested": {"vclock": {"A": 1, "B": 2}}, "empty": [], "obj": {}},
            "plain",
        ]
        for payload in payloads:
            expected = json.dumps(
                payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            assert compact_json_str(payload) == expected

    def test_shared_encoder_is_safe_across_threads(self):
        payloads = [{"i": i, "items": list(range(i % 50))} for i in range(400)]
        expected = [compact_json_bytes(p) for p in payloads]

        with ThreadPoolExecutor(max_workers=8) as pool:
            for _ in range(5):
                assert list(pool.map(compact_json_bytes, payloads)) == expected


class TestSplitCsv:
    @pytest.mark.parametrize("value", [None, "", "   ", ",", " , ,, "])
    def test_blank_input_yields_empty_list(self, value):
        assert split_csv(value) == []

    def test_strips_and_drops_empty_items(self):
        assert split_csv(" a, b ,,c ,") == ["a", "b", "c"]

    def test_single_item(self):
        assert split_csv("only") == ["only"]

    def test_keeps_order_and_duplicates(self):
        assert split_csv("b,a,b") == ["b", "a", "b"]
