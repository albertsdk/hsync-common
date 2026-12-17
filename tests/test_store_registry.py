# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for the shared per-key store registry."""

from __future__ import annotations

from hsync_common.models.store_registry import PerKeyStores


def test_get_or_create_memoizes_per_key():
    registry: PerKeyStores[int] = PerKeyStores()
    calls: list[str] = []

    def factory() -> int:
        calls.append("built")
        return 7

    assert registry.get_or_create("folder-a", factory) == 7
    assert registry.get_or_create("folder-a", factory) == 7
    assert calls == ["built"]
    assert registry.peek("folder-a") == 7
    assert registry.peek("folder-b") is None


def test_clear_drops_stores_and_locks():
    registry: PerKeyStores[int] = PerKeyStores()
    registry.get_or_create("folder-a", lambda: 7)
    lock = registry.lock("folder-a")

    registry.clear()

    assert registry.peek("folder-a") is None
    assert registry.lock("folder-a") is not lock


def test_evict_drops_one_store_and_keeps_its_lock():
    registry: PerKeyStores[object] = PerKeyStores()
    first = registry.get_or_create("a", object)
    other = registry.get_or_create("b", object)
    lock = registry.lock("a")

    registry.evict("a")
    registry.evict("missing")

    assert registry.peek("a") is None
    assert registry.get_or_create("a", object) is not first
    assert registry.peek("b") is other
    assert registry.lock("a") is lock
