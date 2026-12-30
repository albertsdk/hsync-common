# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.hashing."""

import asyncio
from hashlib import sha256

from hsync_common.constants import (
    CHUNK_SIZE_LARGE,
    CHUNK_SIZE_MEDIUM,
    CHUNK_SIZE_SMALL,
    FILE_SIZE_MEDIUM,
    FILE_SIZE_SMALL,
)
from hsync_common.hashing import (
    adaptive_chunk_size,
    compute_sha256,
    compute_sha256_async,
    compute_sha256_stream,
    content_digest_matches,
    digest_of_descriptor,
    is_lower_hex,
    is_sha256_hex,
    verify_sha256_digest,
)


class TestIsSha256Hex:
    def test_valid(self):
        assert is_sha256_hex("a" * 64) is True
        assert is_sha256_hex("0123456789abcdef" * 4) is True
        assert is_sha256_hex("A" * 64) is True

    def test_invalid(self):
        assert is_sha256_hex("") is False
        assert is_sha256_hex("a" * 63) is False
        assert is_sha256_hex("a" * 65) is False
        assert is_sha256_hex("g" * 64) is False
        # Non-ASCII would crash hmac.compare_digest: must be rejected up-front.
        assert is_sha256_hex("é" * 64) is False
        assert is_sha256_hex(None) is False
        assert is_sha256_hex(123) is False


class TestIsLowerHex:
    def test_exact_length_lowercase_only(self):
        assert is_lower_hex("0123456789abcdef", 16) is True
        assert is_lower_hex("0123456789abcdef", 32) is False
        assert is_lower_hex("0123456789ABCDEF", 16) is False
        assert is_lower_hex("0123456789abcdeg", 16) is False

    def test_a_trailing_newline_or_another_type_is_refused(self):
        assert is_lower_hex("abc\n", 4) is False
        assert is_lower_hex("abc\n", 3) is False
        assert is_lower_hex(b"abcd", 4) is False
        assert is_lower_hex(None, 4) is False


class TestVerifySha256Digest:
    def test_matches_the_same_digest(self):
        digest = "a" * 64
        assert verify_sha256_digest(digest, digest) is True

    def test_is_case_sensitive_like_the_wire_field(self):
        digest = "a" * 64
        assert verify_sha256_digest(digest, digest.upper()) is False

    def test_rejects_a_mismatch(self):
        assert verify_sha256_digest("a" * 64, "b" * 64) is False

    def test_rejects_malformed_or_missing_values(self):
        digest = "a" * 64
        assert verify_sha256_digest(digest, "") is False
        assert verify_sha256_digest(None, digest) is False
        assert verify_sha256_digest("\u00e9" * 64, digest) is False


class TestAdaptiveChunkSize:
    def test_none(self):
        assert adaptive_chunk_size(None) == CHUNK_SIZE_MEDIUM

    def test_small(self):
        assert adaptive_chunk_size(FILE_SIZE_SMALL - 1) == CHUNK_SIZE_SMALL

    def test_medium(self):
        assert adaptive_chunk_size(FILE_SIZE_SMALL) == CHUNK_SIZE_MEDIUM
        assert adaptive_chunk_size(FILE_SIZE_MEDIUM - 1) == CHUNK_SIZE_MEDIUM

    def test_large(self):
        assert adaptive_chunk_size(FILE_SIZE_MEDIUM) == CHUNK_SIZE_LARGE

    def test_sub_megabyte_files_avoid_many_python_iterations(self):
        """The sub-1MB tier must amortise the per-iteration Python overhead.

        Each download iteration pays a frame read, the throttle wrapper, one
        ``hash.update`` call and a write. Measured on the HTTPS apply path with
        an incompressible 200 KiB payload, an 8 KiB chunk made the file pay 26
        iterations and 5.5 ms CPU/file, while a 256 KiB chunk needs one
        iteration and 4.3 ms/file. Guard the intent so a future "tidy" shrink of
        the tier fails loudly here instead of silently regressing the read loop.
        """
        chunk = adaptive_chunk_size(FILE_SIZE_SMALL - 1)
        assert chunk >= 256 * 1024
        assert (FILE_SIZE_SMALL - 1) // chunk <= 4


class TestComputeSha256:
    def test_matches_hashlib(self, tmp_path):
        data = b"hello hsync" * 5000
        f = tmp_path / "blob.bin"
        f.write_bytes(data)
        assert compute_sha256(str(f)) == sha256(data).hexdigest()

    def test_empty_file(self, tmp_path):
        f = tmp_path / "empty.bin"
        f.write_bytes(b"")
        assert compute_sha256(str(f)) == sha256(b"").hexdigest()

    def test_async_matches_sync(self, tmp_path):
        data = b"async hsync payload" * 1234
        f = tmp_path / "blob.bin"
        f.write_bytes(data)
        result = asyncio.run(compute_sha256_async(str(f)))
        assert result == sha256(data).hexdigest()


class TestComputeSha256Stream:
    """``compute_sha256_stream`` hashes the open descriptor, not the path."""

    def test_matches_hashlib(self, tmp_path):
        data = b"descriptor payload" * 777
        f = tmp_path / "blob.bin"
        f.write_bytes(data)
        with f.open("rb") as stream:
            assert compute_sha256_stream(stream) == sha256(data).hexdigest()

    def test_hashes_from_the_current_position(self, tmp_path):
        f = tmp_path / "split.bin"
        f.write_bytes(b"head-body")
        with f.open("rb") as stream:
            stream.seek(5)
            assert compute_sha256_stream(stream) == sha256(b"body").hexdigest()


class TestDigestOfDescriptor:
    def test_bounded_read_rewinds_and_hashes_only_the_prefix(self, tmp_path):
        f = tmp_path / "bounded.bin"
        f.write_bytes(b"prefix-tail")
        with f.open("rb") as stream:
            digest = digest_of_descriptor(stream, length=6)
            assert digest == sha256(b"prefix").hexdigest()
            assert stream.tell() == 0

    def test_to_eof_reads_from_the_current_position(self, tmp_path):
        f = tmp_path / "tail.bin"
        f.write_bytes(b"head-body")
        with f.open("rb") as stream:
            stream.seek(5)
            assert digest_of_descriptor(stream) == sha256(b"body").hexdigest()
            assert stream.tell() == 0


class TestContentDigestMatches:
    """The guard digest a peer declares may use either hex case."""

    _ACTUAL = sha256(b"content").hexdigest()

    def test_either_hex_case_matches(self):
        assert content_digest_matches(self._ACTUAL, self._ACTUAL) is True
        assert content_digest_matches(self._ACTUAL.upper(), self._ACTUAL) is True

    def test_other_missing_or_malformed_digests_never_match(self):
        for declared in (sha256(b"other").hexdigest(), "", None, "not-a-digest"):
            assert content_digest_matches(declared, self._ACTUAL) is False
        assert content_digest_matches(self._ACTUAL, None) is False
        assert content_digest_matches("", "") is False
