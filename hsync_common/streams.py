# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tolerant stream teardown shared by the tunnel and relay transports.

Both the client's tunnel streams and the rendezvous node's relay streams are
closed from several teardown paths (a peer vanishing, an error, a shutdown), and
closing an already-closing writer must never raise on any of them.

Consumers: ``hsync-client`` (``p2p_tunnel.py``, ``rdv_relay.py``,
``rdv_relay_transport.py``) and ``hsync-rendezvous`` (``relay_wire.py``), through
their own re-export of the name.
"""

from __future__ import annotations

from typing import Any

__all__ = ["close_writer"]


def close_writer(writer: Any) -> None:
    """Close *writer*, tolerating an already-closed or foreign stream.

    The writer is any duck-typed ``asyncio`` stream writer (``is_closing()`` +
    ``close()``). Teardown runs on cancellation and error paths, so raising here
    would replace the real failure with a bookkeeping one: every error is
    swallowed by design.
    """
    try:
        if not writer.is_closing():
            writer.close()
    except Exception:  # teardown must never raise
        pass
