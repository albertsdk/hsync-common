# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Versioned wire-protocol contract, shared across every HSYNC component.

This package is the single source of truth for the on-the-wire contract.
The REST surface is captured as a committed OpenAPI snapshot exported
from the FastAPI server; both the server (drift check) and any client
tooling read it from here instead of re-deriving payload shapes by hand.

The snapshot is serialized through :func:`dump_openapi` so the exporter and
the drift-check test always agree byte-for-byte; never hand-edit the JSON.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# Root of the protocol contract directory (this package), resolved from the
# installed/editable location so consumers locate it without relative guessing.
PROTOCOL_DIR = Path(__file__).resolve().parent

# Canonical location of the committed REST OpenAPI snapshot.
REST_OPENAPI_PATH = PROTOCOL_DIR / "rest" / "openapi.json"

# Canonical locations of the committed WebSocket and p2p JSON Schemas
# (generated from hsync_common.protocol.schemas; never hand-edit them).
WS_SCHEMA_PATH = PROTOCOL_DIR / "ws" / "ws-schema.json"
P2P_TXT_SCHEMA_PATH = PROTOCOL_DIR / "p2p" / "txt-schema.json"
P2P_WSS_SCHEMA_PATH = PROTOCOL_DIR / "p2p" / "wss-schema.json"
# Consumed by hsync-client source lookup, the Android mirror, and drift tests.
P2P_SOURCES_SCHEMA_PATH = PROTOCOL_DIR / "p2p" / "sources-schema.json"
# Generated from the ``rdv/1`` models (``rendezvous.build_rdv_schema``).
RDV_SCHEMA_PATH = PROTOCOL_DIR / "rdv" / "rdv-schema.json"

# Canonical directory of the committed golden protocol fixtures (generated from
# hsync_common.protocol.fixtures; consumed as cross-language test inputs).
FIXTURES_DIR = PROTOCOL_DIR / "fixtures"

# Sibling hsync-rendezvous mirrors of the ``rdv/1`` artifacts: the
# ``rendezvous-*`` fixtures and the schema, consumed by its language-neutral
# black-box suite and by the C node, which cannot import these models (ADR-0033).
RENDEZVOUS_FIXTURES_DIR = FIXTURES_DIR.parents[3] / "hsync-rendezvous" / "fixtures"
RENDEZVOUS_SCHEMA_MIRROR_PATH = (
    FIXTURES_DIR.parents[3] / "hsync-rendezvous" / "protocol-spec" / "rdv-1.schema.json"
)

# Sibling Android test-resource mirror of FIXTURES_DIR. The Android contract
# test consumes byte-identical copies of the golden fixtures; resolved from the
# monorepo root (FIXTURES_DIR.parents[3]). Single source of truth for both the
# sync script and the cross-language parity test.
ANDROID_FIXTURES_DIR = (
    FIXTURES_DIR.parents[3]
    / "hsync-android"
    / "app"
    / "src"
    / "test"
    / "resources"
    / "protocol"
    / "fixtures"
)


def dump_contract(schema: dict[str, Any]) -> str:
    """Serialize a contract document to its canonical on-disk representation.

    Keys are sorted and the output is indented so every committed snapshot is
    diff-friendly and the exporter/drift-check produce identical bytes.
    """
    import json

    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def load_contract(path: Path) -> dict[str, Any]:
    """Load a committed contract snapshot from ``path``."""
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def dump_openapi(schema: dict[str, Any]) -> str:
    """Serialize an OpenAPI schema to its canonical on-disk representation."""
    return dump_contract(schema)


# Public surface of the protocol package. The in-repo drift checks only need
# the dump side (`dump_openapi`); committed snapshots can be read generically
# via ``load_contract``.
__all__ = [
    "ANDROID_FIXTURES_DIR",
    "FIXTURES_DIR",
    "P2P_SOURCES_SCHEMA_PATH",
    "P2P_TXT_SCHEMA_PATH",
    "P2P_WSS_SCHEMA_PATH",
    "PROTOCOL_DIR",
    "RDV_SCHEMA_PATH",
    "RENDEZVOUS_FIXTURES_DIR",
    "RENDEZVOUS_SCHEMA_MIRROR_PATH",
    "REST_OPENAPI_PATH",
    "WS_SCHEMA_PATH",
    "dump_contract",
    "dump_openapi",
    "load_contract",
]
