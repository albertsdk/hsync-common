# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""``try_lock`` tells a holder from a filesystem that cannot lock."""

from __future__ import annotations

import errno
import os

import pytest

from hsync_common import filelock

fcntl = pytest.importorskip("fcntl")


@pytest.fixture
def fd(tmp_path):
    descriptor = os.open(tmp_path / "dir.lock", os.O_RDWR | os.O_CREAT, 0o600)
    yield descriptor
    os.close(descriptor)


def test_a_holder_is_reported_as_false(tmp_path, fd):
    other = os.open(tmp_path / "dir.lock", os.O_RDWR)
    try:
        assert filelock.try_lock(other) is True
        assert filelock.try_lock(fd) is False
    finally:
        os.close(other)


def test_an_unsupported_lock_is_not_reported_as_a_holder(fd, monkeypatch):
    def refuse(_fd, _operation):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(fcntl, "flock", refuse)
    with pytest.raises(OSError, match="No locks available"):
        filelock.try_lock(fd)
