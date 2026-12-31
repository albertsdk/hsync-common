# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the lazy-singleton executor factory."""

import threading
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

from hsync_common.pools import get_singleton_executor


@pytest.fixture
def module():
    """A module owning one pool, shut down after the test."""
    owner = types.ModuleType("pool_owner")
    yield owner
    owner._pool.shutdown(wait=False, cancel_futures=True)


def test_fixed_pool_is_singleton_and_ignores_worker_count(module):
    first = get_singleton_executor(module, "_pool", max_workers=3, thread_name_prefix="t")
    same = get_singleton_executor(module, "_pool", max_workers=3, thread_name_prefix="t")
    other_size = get_singleton_executor(module, "_pool", max_workers=8, thread_name_prefix="t")
    assert first is same
    assert first is other_size
    assert first._max_workers == 3


def test_resizable_pool_is_replaced_on_worker_count_change(module):
    def pool(workers: int) -> ThreadPoolExecutor:
        return get_singleton_executor(
            module, "_pool", max_workers=workers, thread_name_prefix="t", resizable=True
        )

    small = pool(2)
    large = pool(5)
    assert small is not large
    assert large._max_workers == 5
    assert pool(5) is large
    with pytest.raises(RuntimeError):
        small.submit(int)


def test_concurrent_first_uses_share_one_pool(module):
    barrier = threading.Barrier(8)

    def first_use() -> ThreadPoolExecutor:
        barrier.wait(timeout=10)
        return get_singleton_executor(module, "_pool", max_workers=2, thread_name_prefix="t")

    with ThreadPoolExecutor(max_workers=8) as callers:
        futures = [callers.submit(first_use) for _ in range(8)]
        pools = {id(future.result(timeout=10)) for future in futures}
    assert pools == {id(module._pool)}
