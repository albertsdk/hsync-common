# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Generic per-key store registry (fork-safe, thread-safe).

The client's per-folder version/tombstone stores and the server's per-bucket
equivalents need the same memoization: a cache keyed by folder or bucket, a
per-key lock, and a post-fork reset because inherited SQLite handles are
invalid in a forked child. This module owns that recipe once.

Consumers: ``hsync-server`` (``versions.py`` / ``tombstones.py`` via
``store_registry``), ``hsync-client`` (``sync_state.py`` / ``tombstones.py``).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable

from hsync_common.models.sqlstore import reset_state_db_cache

__all__ = ["PerKeyStores"]


class PerKeyStores[T]:
    """Memoized per-key store registry for one store type."""

    def __init__(self) -> None:
        self._stores: dict[str, T] = {}
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        self._pid: int | None = None

    def _rebind_after_fork(self) -> None:
        """Drop SQLite handles inherited across a fork: a child never reuses them."""
        current = os.getpid()
        if self._pid is None:
            self._pid = current
            return
        if self._pid != current:
            self._stores.clear()
            self._locks.clear()
            reset_state_db_cache()
            self._pid = current

    def lock(self, key: str) -> threading.RLock:
        """Return the per-key ``RLock`` used to serialize store mutations."""
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._locks[key] = lock
            return lock

    def get_or_create(self, key: str, factory: Callable[[], T]) -> T:
        """Return the cached store for *key*, building it on first use.

        *factory* builds a fully loaded (``.load()`` already called) store;
        it runs at most once per key and never concurrently with itself.
        """
        self._rebind_after_fork()
        store = self._stores.get(key)
        if store is None:
            with self.lock(key):
                store = self._stores.get(key)
                if store is None:
                    store = factory()
                    self._stores[key] = store
        return store

    def peek(self, key: str) -> T | None:
        """Return the cached store for *key* without loading one."""
        return self._stores.get(key)

    def evict(self, key: str) -> None:
        """Drop the cached store for *key*; its lock is kept for current holders.

        Consumers: ``hsync-server`` (bucket deletion), so a re-created bucket
        loads its state afresh instead of reusing the deleted one's mirror.
        """
        self._stores.pop(key, None)

    def clear(self) -> None:
        """Drop every cached store and lock (tests / process teardown)."""
        self._stores.clear()
        self._locks.clear()
