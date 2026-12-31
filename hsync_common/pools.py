# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Process-wide bounded executor pools (lazy singletons).

A pool kept for the life of the process keeps its worker threads, and what they
hold per thread, warm between uses. The singleton reference is stored as an
**attribute of the owning module**, so a test suite can shut it down and clear
it between tests.

Consumers: ``hsync-client`` (transfer executor, p2p slave operations, remote
uploads), ``hsync-server`` (download compression).
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType

__all__ = ["get_singleton_executor"]

# Guards singleton creation only; execution never contends here.
_create_lock = threading.Lock()


def get_singleton_executor(
    module: ModuleType,
    attr: str,
    *,
    max_workers: int,
    thread_name_prefix: str,
    resizable: bool = False,
) -> ThreadPoolExecutor:
    """Return the module-level singleton pool stored at ``module.attr``.

    Created lazily on first use. With ``resizable=True`` a cached pool whose
    worker count differs from *max_workers* is replaced (old instance shut
    down without waiting, in-flight transfers keep running to completion) —
    used by the client's transfer executor, whose size follows the autotuned
    ``MAX_CONCURRENT_TRANSFERS``. Non-resizable pools keep their fixed size.

    Args:
        module: Module object holding the singleton attribute.
        attr: Attribute name of the cached ``ThreadPoolExecutor`` (or None).
        max_workers: Pool size.
        thread_name_prefix: Worker thread name prefix (debugging).
        resizable: Replace the cached pool when the worker count changes.
    """
    executor = getattr(module, attr, None)
    if executor is not None and (not resizable or executor._max_workers == max_workers):
        return executor
    with _create_lock:
        # Re-check under the lock: another thread may have created it.
        executor = getattr(module, attr, None)
        if executor is None or (resizable and executor._max_workers != max_workers):
            if executor is not None:
                executor.shutdown(wait=False)
            executor = ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix=thread_name_prefix
            )
            setattr(module, attr, executor)
        return executor
