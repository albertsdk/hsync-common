# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
JSON Schema contracts for the WebSocket and LAN/mDNS channels.

Companion to the REST OpenAPI snapshot: this module builds the WS, LAN TXT/WSS,
and LAN peer-source payload schemas *from the Python source of truth* — the
handshake constants/capabilities, peer-download bounds, and shared event/file
models — so the committed snapshots under ``ws/`` and ``p2p/`` cannot silently
drift from the code.
Regenerate them with ``scripts/export_protocol_schemas.py`` and guard them
with the matching drift-check test.

JSON Schema (draft 2020-12) is used for both channels — the alternative the
design review allows over an AsyncAPI/YAML document — to avoid extra runtime
dependencies and to mirror the existing REST JSON contract exactly.
"""

from __future__ import annotations

from typing import Any

from hsync_common.constants import CONTENT_TYPE_JSON
from hsync_common.device_name import DEVICE_NAME_MAX_LENGTH
from hsync_common.ids import CID_PATTERN
from hsync_common.models.event import EventName
from hsync_common.models.file import FileDict
from hsync_common.models.presence import ActivityState, ConnectionState, InventoryState
from hsync_common.path_validation import MAX_REMOTE_RELPATH_BYTES

from .handshake import (
    PROTOCOL_VERSION_P2P,
    PROTOCOL_VERSION_WS,
    Capability,
    encode_capabilities,
)
from .peer_download import (
    P2P_INVENTORY_ACK_REASON_MAX_LENGTH,
    P2P_INVENTORY_MAX_ENTRIES,
    P2P_INVENTORY_MAX_FRAME_BYTES,
    P2P_SERVE_SLOTS_MAX,
    P2P_SERVE_SLOTS_MIN,
    P2P_SOURCES_MAX_BODY_BYTES,
    P2P_SOURCES_MAX_CANDIDATES,
    P2P_SOURCES_MAX_FILES,
    P2P_WIRE_INT_MAX,
)
from .stream_reads import STREAM_READ_MAX_BYTES

__all__ = [
    "JSON_SCHEMA_DIALECT",
    "P2P_TXT_KEYS",
    "P2P_TXT_OPTIONAL_KEYS",
    "P2P_TXT_REQUIRED_KEYS",
    "build_p2p_sources_schema",
    "build_p2p_txt_schema",
    "build_p2p_wss_schema",
    "build_ws_schema",
]

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

# Canonical mDNS/TXT keys advertised on the LAN channel — single source of truth
# for ``p2p/txt-schema.json``. Boolean flags are advertised only when true.
P2P_TXT_REQUIRED_KEYS: tuple[str, ...] = (
    "cid",
    "bucket",
    "version",
    "protocol",
    "sync_direction",
)
P2P_TXT_OPTIONAL_KEYS: tuple[str, ...] = (
    "group",
    "https",
    "cert_fp",
    "compression",
    "delta",
    "server_ready",
    "prefer_master",
    "never_master",
    "inbound",
    "epoch",
    "heartbeat",
    "peer_download",
    "readonly_permissions",
)
P2P_TXT_KEYS: tuple[str, ...] = P2P_TXT_REQUIRED_KEYS + P2P_TXT_OPTIONAL_KEYS

# A TXT boolean flag is a string present only when the value is true.
_TXT_BOOL_FLAG: dict[str, Any] = {"type": "string", "enum": ["true"]}

# Reusable "nullable primitive" schema fragments shared by the file/dir/symlink
# object builders, so the three entity schemas cannot drift on the same shape.
_NULLABLE_STR: dict[str, Any] = {"type": ["string", "null"]}
_NULLABLE_INT: dict[str, Any] = {"type": ["integer", "null"]}
_NULLABLE_NUM: dict[str, Any] = {"type": ["number", "null"]}


def _capability_tokens() -> list[str]:
    """Wire capability tokens, derived from the :class:`Capability` registry."""
    return encode_capabilities(Capability)


def _capabilities_array() -> dict[str, Any]:
    """JSON Schema for a handshake capabilities list (WS and LAN)."""
    return {
        "type": "array",
        "items": {"enum": _capability_tokens()},
        "uniqueItems": True,
    }


def _p2p_cid() -> dict[str, Any]:
    """Strict schema for the canonical 21-character LAN client ID."""
    return {
        "type": "string",
        "pattern": CID_PATTERN,
        "minLength": 21,
        "maxLength": 21,
    }


def _p2p_relpath() -> dict[str, Any]:
    """Schema-level bounds for a path also checked by validate_remote_relpath."""
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_REMOTE_RELPATH_BYTES,
        "x-maxUtf8Bytes": MAX_REMOTE_RELPATH_BYTES,
        "description": (
            "Canonical bucket-relative path. Implementations additionally apply "
            "validate_remote_relpath, including its UTF-8 byte and component limits."
        ),
    }


def _p2p_sha256() -> dict[str, Any]:
    """Canonical lowercase SHA-256 digest schema."""
    return {"type": "string", "pattern": r"^[0-9a-f]{64}$", "minLength": 64, "maxLength": 64}


def _p2p_wire_int() -> dict[str, Any]:
    """Non-negative signed 64-bit integer used by the p2p control frames."""
    return {"type": "integer", "minimum": 0, "maximum": P2P_WIRE_INT_MAX}


def _p2p_sources_request_file() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "P2PSourceFile",
        "properties": {"path": _p2p_relpath(), "sha256": _p2p_sha256()},
        "required": ["path", "sha256"],
        "additionalProperties": False,
    }


def _p2p_serve_slots() -> dict[str, Any]:
    """Seeder concurrent-read capacity advertised on a LAN frame or candidate."""
    return {
        "type": "integer",
        "minimum": P2P_SERVE_SLOTS_MIN,
        "maximum": P2P_SERVE_SLOTS_MAX,
        "description": (
            "Concurrent peer-download response bodies this seeder accepts; the "
            "requester uses it as its per-seeder admission limit (ADR-0028)."
        ),
    }


def _p2p_source_candidate() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "P2PSourceCandidate",
        "properties": {
            "cid": _p2p_cid(),
            "download_url": {
                "type": "string",
                "format": "uri",
                "pattern": r"^https://",
                "x-host": "ip-literal",
                "x-explicitPort": True,
                "description": (
                    "Complete HTTPS /api/v1/buckets/{bucket}/files/download endpoint "
                    "with an explicit port and bracketed IPv6 literal."
                ),
            },
            "cert_fp": _p2p_sha256(),
            "compression": {"type": "boolean"},
            "serve_slots": _p2p_serve_slots(),
        },
        "required": ["cid", "download_url", "cert_fp", "compression", "serve_slots"],
        "additionalProperties": False,
    }


def build_p2p_sources_schema() -> dict[str, Any]:
    """Build the batch LAN peer-source REST payload schema (ADR-0028).

    Consumers: hsync-client source lookup, the Android protocol mirror, the
    schema exporter, and protocol drift tests.
    """
    request_file = _p2p_sources_request_file()
    response_file = {
        "type": "object",
        "title": "P2PSourcesResponseFile",
        "properties": {
            "path": _p2p_relpath(),
            "sha256": _p2p_sha256(),
            "sources": {
                "type": "array",
                "items": {"$ref": "#/$defs/sourceCandidate"},
                "maxItems": P2P_SOURCES_MAX_CANDIDATES,
                "uniqueItems": True,
                "description": "At most one candidate per normalized CID.",
            },
        },
        "required": ["path", "sha256", "sources"],
        "additionalProperties": False,
    }
    request = {
        "type": "object",
        "title": "P2PSourcesRequest",
        "properties": {
            "cid": _p2p_cid(),
            "files": {
                "type": "array",
                "items": {"$ref": "#/$defs/requestFile"},
                "minItems": 1,
                "maxItems": P2P_SOURCES_MAX_FILES,
                "uniqueItems": True,
                "description": "Each normalized path occurs exactly once.",
            },
        },
        "required": ["cid", "files"],
        "additionalProperties": False,
    }
    response = {
        "type": "object",
        "title": "P2PSourcesResponse",
        "properties": {
            "files": {
                "type": "array",
                "items": {"$ref": "#/$defs/responseFile"},
                "minItems": 1,
                "maxItems": P2P_SOURCES_MAX_FILES,
                "uniqueItems": True,
                "description": "Each normalized path occurs exactly once.",
            }
        },
        "required": ["files"],
        "additionalProperties": False,
    }
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": f"https://hsync.dev/protocol/{PROTOCOL_VERSION_P2P}/files/sources",
        "title": f"HSYNC p2p peer sources ({PROTOCOL_VERSION_P2P})",
        "description": (
            "Request/response contract for POST "
            "/api/v1/buckets/{bucket}/files/sources (ADR-0028). Generated from "
            "hsync_common.protocol.schemas; do not hand-edit."
        ),
        "x-contentType": CONTENT_TYPE_JSON,
        "x-maxBodyBytes": P2P_SOURCES_MAX_BODY_BYTES,
        "$defs": {
            "requestFile": request_file,
            "sourceCandidate": _p2p_source_candidate(),
            "responseFile": response_file,
            "request": request,
            "response": response,
        },
        "request": {"$ref": "#/$defs/request"},
        "response": {"$ref": "#/$defs/response"},
    }


def _event_names() -> list[str]:
    """File-event discriminators, derived from :class:`EventName`."""
    return [e.value for e in EventName]


def _file_object() -> dict[str, Any]:
    """JSON Schema for a serialized :class:`File` (keys from ``FileDict``)."""
    return {
        "type": "object",
        "title": "File",
        "properties": {
            "filepath": _NULLABLE_STR,
            "name": _NULLABLE_STR,
            "ctime": _NULLABLE_INT,
            "mtime": _NULLABLE_INT,
            "size": {"type": "integer"},
            "sha256sum": _NULLABLE_STR,
            "permissions": _NULLABLE_STR,
            "version": {
                "type": "object",
                "title": "VersionInfo",
                "description": (
                    "Causal version metadata joined from the version store "
                    "(ADR-0022). Optional: absent ⇒ empty vector clock."
                ),
                "properties": {
                    "vclock": {
                        "type": "object",
                        "additionalProperties": {"type": "integer", "minimum": 0},
                        "description": "Node cid → logical counter.",
                    },
                    "version_id": {"type": "string"},
                    "origin_cid": _NULLABLE_STR,
                    "ts": _NULLABLE_INT,
                    "corrected_mtime": {
                        "type": "integer",
                        "description": (
                            "Clock-offset-corrected modification time used as the "
                            "chronological tie-break on concurrent divergence "
                            "(ADR-0023). 0 or absent ⇒ unknown, hash fallback."
                        ),
                    },
                },
                "required": ["vclock", "version_id", "origin_cid", "ts"],
                "additionalProperties": False,
            },
        },
        "required": sorted(FileDict.__required_keys__),
        "additionalProperties": False,
    }


def _deleted_entry_object() -> dict[str, Any]:
    """JSON Schema for one entry of a directory deletion."""
    return {
        "type": "object",
        "title": "DeletedEntry",
        "properties": {
            "filepath": {"type": "string", "minLength": 1},
            "sha256sum": _NULLABLE_STR,
            "version": _file_object()["properties"]["version"],
        },
        "required": ["filepath", "sha256sum"],
        "additionalProperties": False,
    }


def _dir_object() -> dict[str, Any]:
    """JSON Schema for a serialized :class:`Dir`."""
    return {
        "type": "object",
        "title": "Dir",
        "properties": {
            "path": _NULLABLE_STR,
            "permissions": _NULLABLE_STR,
            "recursive": {
                "type": "boolean",
                "description": (
                    "On a `deleted` event the directory deletion applies "
                    "recursively, limited to what `files` lists. Optional: "
                    "absent ⇒ non-recursive."
                ),
            },
            "files": {
                "type": "array",
                "description": (
                    "Mandatory on a `deleted` event, possibly empty: the files and "
                    "links the sender knew under the directory. The receiver keeps "
                    "whatever is not listed, or newer than listed."
                ),
                "items": _deleted_entry_object(),
            },
        },
        "required": ["path", "permissions"],
        "additionalProperties": False,
    }


def _symlink_object() -> dict[str, Any]:
    """JSON Schema for a serialized :class:`Symlink`."""
    return {
        "type": "object",
        "title": "Symlink",
        "properties": {
            "type": {"const": "symlink"},
            "filepath": _NULLABLE_STR,
            "name": _NULLABLE_STR,
            "target": _NULLABLE_STR,
            "ctime": _NULLABLE_NUM,
            "mtime": _NULLABLE_NUM,
        },
        "required": ["type", "filepath", "name", "target"],
        "additionalProperties": False,
    }


def _event_message() -> dict[str, Any]:
    """JSON Schema for a file-system event frame (``EventDict``, both ways)."""
    return {
        "type": "object",
        "title": "FileEvent",
        "description": "File-system event exchanged over the WebSocket (EventDict).",
        "properties": {
            "cid": {"type": "string"},
            "name": {"enum": _event_names()},
            "bucket": {"type": "string"},
            "src": {"$ref": "#/$defs/entity"},
            "dst": {"oneOf": [{"$ref": "#/$defs/entity"}, {"type": "null"}]},
        },
        "required": ["cid", "name", "bucket", "src"],
        "additionalProperties": False,
        "if": {
            "properties": {
                "name": {"const": EventName.deleted.value},
                "src": {"required": ["path"]},
            },
            "required": ["name", "src"],
        },
        "then": {"properties": {"src": {"required": ["files"]}}},
    }


def _entity_defs() -> dict[str, Any]:
    """Shared ``$defs`` for the file/dir/symlink entities and the file event."""
    return {
        "file": _file_object(),
        "dir": _dir_object(),
        "symlink": _symlink_object(),
        "entity": {
            "oneOf": [
                {"$ref": "#/$defs/file"},
                {"$ref": "#/$defs/dir"},
                {"$ref": "#/$defs/symlink"},
            ]
        },
        "fileEvent": _event_message(),
    }


def _device_label() -> dict[str, Any]:
    """Device name attached to a CID (``hsync_common.device_name``)."""
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": DEVICE_NAME_MAX_LENGTH,
        "description": (
            "Device name: display text without control or invisible characters "
            "(hsync_common.device_name.is_valid_device_name). Never an identity."
        ),
    }


def _auth_request() -> dict[str, Any]:
    """Client → server authentication frame (``WsAuthRequest``)."""
    return {
        "type": "object",
        "title": "AuthRequest",
        "properties": {
            "type": {"const": "auth"},
            "token": {"type": "string"},
            "label": _device_label(),
            "app_version": {"type": "string"},
            "protocol_version": {"const": PROTOCOL_VERSION_WS},
            "capabilities": _capabilities_array(),
        },
        "required": [
            "type",
            "token",
            "label",
            "app_version",
            "protocol_version",
            "capabilities",
        ],
        "additionalProperties": False,
    }


def _auth_ok() -> dict[str, Any]:
    """Server → client successful auth reply (``WsAuthResponse`` ok)."""
    return {
        "type": "object",
        "title": "AuthOk",
        "properties": {
            "type": {"const": "auth"},
            "status": {"const": "ok"},
            "protocol_version": {"const": PROTOCOL_VERSION_WS},
            "app_version": {"type": "string"},
            "capabilities": _capabilities_array(),
        },
        "required": ["type", "status", "protocol_version", "app_version", "capabilities"],
        "additionalProperties": False,
    }


def _auth_error() -> dict[str, Any]:
    """Server → client auth rejection (``WsAuthResponse`` error)."""
    return {
        "type": "object",
        "title": "AuthError",
        "properties": {
            "type": {"const": "auth"},
            "status": {"const": "error"},
            "protocol_version": {"const": PROTOCOL_VERSION_WS},
            "error": {"type": "string"},
            "client_protocol_version": {"type": "string"},
        },
        "required": ["type", "status", "protocol_version", "error", "client_protocol_version"],
        "additionalProperties": False,
    }


def _heartbeat(kind: str) -> dict[str, Any]:
    """Heartbeat frame schema (``ping`` from server, ``pong`` from client)."""
    return {
        "type": "object",
        "title": kind.capitalize(),
        "properties": {"type": {"const": kind}},
        "required": ["type"],
        "additionalProperties": False,
    }


def _presence() -> dict[str, Any]:
    """Server → client presence frame (``WsPresenceFrame``)."""
    return {
        "type": "object",
        "title": "Presence",
        "properties": {
            "type": {"const": "presence"},
            "connected": {"type": "integer", "minimum": 0},
            "total": {"type": "integer", "minimum": 0},
        },
        "required": ["type", "connected", "total"],
        "additionalProperties": False,
    }


def build_ws_schema() -> dict[str, Any]:
    """Build the WebSocket channel JSON Schema from the Python source of truth."""
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": f"https://hsync.dev/protocol/{PROTOCOL_VERSION_WS}",
        "title": f"HSYNC WebSocket protocol ({PROTOCOL_VERSION_WS})",
        "description": (
            "Wire contract for the real-time event WebSocket. Generated from "
            "hsync_common.protocol.schemas; do not hand-edit."
        ),
        "$defs": {
            **_entity_defs(),
            "authRequest": _auth_request(),
            "authOk": _auth_ok(),
            "authError": _auth_error(),
            "ping": _heartbeat("ping"),
            "pong": _heartbeat("pong"),
            "presence": _presence(),
            **_stream_defs(),
        },
        "clientToServer": {
            "oneOf": [
                {"$ref": "#/$defs/authRequest"},
                {"$ref": "#/$defs/pong"},
                {"$ref": "#/$defs/fileEvent"},
            ]
        },
        "serverToClient": {
            "oneOf": [
                {"$ref": "#/$defs/authOk"},
                {"$ref": "#/$defs/authError"},
                {"$ref": "#/$defs/ping"},
                {"$ref": "#/$defs/presence"},
                {"$ref": "#/$defs/fileEvent"},
                {"$ref": "#/$defs/streamOpen"},
                {"$ref": "#/$defs/streamProgress"},
                {"$ref": "#/$defs/streamClosed"},
            ]
        },
    }


def _p2p_auth_required() -> dict[str, Any]:
    """LAN master → slave greeting frame (``P2PAuthRequiredFrame``)."""
    return {
        "type": "object",
        "title": "P2PAuthRequired",
        "properties": {
            "type": {"const": "auth_required"},
            "protocol_version": {"const": PROTOCOL_VERSION_P2P},
            "capabilities": _capabilities_array(),
        },
        "required": ["type", "protocol_version", "capabilities"],
        "additionalProperties": False,
    }


def _p2p_auth() -> dict[str, Any]:
    """LAN slave → master auth frame (``P2PAuthFrame``)."""
    return {
        "type": "object",
        "title": "P2PAuth",
        "properties": {
            "type": {"const": "auth"},
            "cid": {"type": "string"},
            "label": _device_label(),
            "protocol_version": {"const": PROTOCOL_VERSION_P2P},
            "capabilities": _capabilities_array(),
            "serve_slots": _p2p_serve_slots(),
        },
        "required": ["type", "cid", "label", "protocol_version", "capabilities"],
        "additionalProperties": False,
    }


def _p2p_auth_result(kind: str) -> dict[str, Any]:
    """LAN master → slave auth reply (``P2PAuthResultFrame`` ok/failed)."""
    success = kind == "ok"
    properties: dict[str, Any] = {
        "type": {"const": "auth"},
        "status": {"const": kind},
        "protocol_version": {"const": PROTOCOL_VERSION_P2P},
    }
    required = ["type", "status", "protocol_version"]
    if success:
        properties["capabilities"] = _capabilities_array()
        required.append("capabilities")
    else:
        properties["reason"] = {"type": "string"}
        required.append("reason")
    return {
        "type": "object",
        "title": f"P2PAuth{'Ok' if success else 'Failed'}",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _p2p_hello() -> dict[str, Any]:
    """LAN hello frame, both directions (``P2PHelloFrame``)."""
    return {
        "type": "object",
        "title": "P2PHello",
        "properties": {
            "type": {"const": "hello"},
            "protocol_version": {"const": PROTOCOL_VERSION_P2P},
            "capabilities": _capabilities_array(),
            "cid": {"type": "string"},
            "label": _device_label(),
            "serve_slots": _p2p_serve_slots(),
        },
        "required": ["type", "protocol_version", "capabilities"],
        "dependentRequired": {"cid": ["label"], "label": ["cid"]},
        "additionalProperties": False,
    }


def _p2p_inventory_upsert() -> dict[str, Any]:
    """LAN seeder inventory upsert entry."""
    return {
        "type": "object",
        "title": "P2PInventoryUpsertEntry",
        "properties": {
            "path": _p2p_relpath(),
            "sha256": _p2p_sha256(),
            "size": _p2p_wire_int(),
        },
        "required": ["path", "sha256", "size"],
        "additionalProperties": False,
    }


def _p2p_inventory_delete() -> dict[str, Any]:
    """LAN seeder inventory delta deletion entry."""
    return {
        "type": "object",
        "title": "P2PInventoryDeleteEntry",
        "properties": {"path": _p2p_relpath(), "deleted": {"const": True}},
        "required": ["path", "deleted"],
        "additionalProperties": False,
    }


def _p2p_inventory_frame(mode: str) -> dict[str, Any]:
    """LAN inventory snapshot/delta frame with mode-specific entry rules."""
    snapshot = mode == "snapshot"
    entries: dict[str, Any] = {
        "type": "array",
        "items": {"$ref": "#/$defs/inventoryUpsert" if snapshot else "#/$defs/inventoryEntry"},
        "maxItems": P2P_INVENTORY_MAX_ENTRIES,
        "uniqueItems": True,
        "description": "Each normalized path occurs exactly once in the frame.",
    }
    if not snapshot:
        entries["minItems"] = 1
    frame = {
        "type": "object",
        "title": f"P2PInventory{'Snapshot' if snapshot else 'Delta'}",
        "properties": {
            "type": {"const": "inventory"},
            "gen": _p2p_wire_int(),
            "seq": _p2p_wire_int(),
            "mode": {"const": mode},
            "more": {"type": "boolean"} if snapshot else {"const": False},
            "entries": entries,
        },
        "required": ["type", "gen", "seq", "mode", "more", "entries"],
        "additionalProperties": False,
    }
    if snapshot:
        frame["allOf"] = [
            {
                "if": {"properties": {"entries": {"maxItems": 0}}, "required": ["entries"]},
                "then": {
                    "properties": {
                        "seq": {"const": 0},
                        "more": {"const": False},
                    }
                },
            }
        ]
    return frame


def _p2p_inventory_ack(status: str) -> dict[str, Any]:
    """LAN inventory acknowledgement for one exact status."""
    rejected = status == "rejected"
    properties: dict[str, Any] = {
        "type": {"const": "inventory_ack"},
        "gen": _p2p_wire_int(),
        "seq": _p2p_wire_int(),
        "status": {"const": status},
    }
    required = ["type", "gen", "seq", "status"]
    if rejected:
        properties["reason"] = {
            "type": "string",
            "pattern": r"^[a-z][a-z0-9_]{0,63}$",
            "maxLength": P2P_INVENTORY_ACK_REASON_MAX_LENGTH,
        }
        required.append("reason")
    return {
        "type": "object",
        "title": f"P2PInventoryAck{status.capitalize()}",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _p2p_file_progress() -> dict[str, Any]:
    """Receiver's delivered-byte report for a file crossing the peer link.

    Bidirectional on ``p2p/3``: ``masterToSlave`` carries the master's stored
    bytes for a peer's upload; ``slaveToMaster`` carries the slave's received
    bytes for a file the master is serving. See
    :mod:`hsync_common.protocol.transfer_progress`.
    """
    return {
        "type": "object",
        "title": "P2PFileProgress",
        "properties": {
            "type": {"const": "file_progress"},
            "file": {"type": "string"},
            "transferred": _p2p_wire_int(),
            "total": _p2p_wire_int(),
            "transfer_id": {"type": "string", "minLength": 1, "maxLength": 64},
        },
        "required": ["type", "file", "transferred", "total"],
        "additionalProperties": False,
    }


def _stream_read_id() -> dict[str, Any]:
    return {"type": "string", "pattern": r"^[0-9a-f]{32}$"}


def _stream_open() -> dict[str, Any]:
    """Announcement of a readable transfer session (ADR-0071).

    The three stream frames are the same on the server and the p2p channel; they
    go only to connections that advertise ``early_download``. See
    :mod:`hsync_common.protocol.stream_reads`.
    """
    return {
        "type": "object",
        "title": "StreamOpen",
        "properties": {
            "type": {"const": "stream_open"},
            "read_id": _stream_read_id(),
            "path": _p2p_relpath(),
            "block_size": {"type": "integer", "minimum": 1, "maximum": STREAM_READ_MAX_BYTES},
            "available": _p2p_wire_int(),
            "size": _p2p_wire_int(),
            "sha256sum": _p2p_sha256(),
        },
        "required": ["type", "read_id", "path", "block_size", "available"],
        "additionalProperties": False,
    }


def _stream_progress() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "StreamProgress",
        "properties": {
            "type": {"const": "stream_progress"},
            "read_id": _stream_read_id(),
            "available": _p2p_wire_int(),
        },
        "required": ["type", "read_id", "available"],
        "additionalProperties": False,
    }


def _stream_closed() -> dict[str, Any]:
    ended = {"type": {"const": "stream_closed"}, "read_id": _stream_read_id()}
    committed = {
        **ended,
        "outcome": {"const": "committed"},
        "path": _p2p_relpath(),
        "size": _p2p_wire_int(),
        "sha256sum": _p2p_sha256(),
    }
    discarded = {**ended, "outcome": {"const": "discarded"}}
    return {
        "title": "StreamClosed",
        "oneOf": [
            {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
            for properties in (committed, discarded)
        ],
    }


def _stream_defs() -> dict[str, Any]:
    return {
        "streamOpen": _stream_open(),
        "streamProgress": _stream_progress(),
        "streamClosed": _stream_closed(),
    }


def _p2p_presence() -> dict[str, Any]:
    """Master's authoritative group roster control frame.

    ``slaveToMaster`` never carries it: membership is owned by the serving
    authority (the model in :mod:`hsync_common.models.presence`). The enum values
    are derived from that model so the wire contract cannot drift from it.
    """
    return {
        "type": "object",
        "title": "P2PGroupPresenceFrame",
        "properties": {
            "type": {"const": "presence"},
            "presence": {"$ref": "#/$defs/groupPresence"},
        },
        "required": ["type", "presence"],
        "additionalProperties": False,
    }


def _p2p_group_presence() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "P2PGroupPresence",
        "properties": {
            "authority_cid": {"type": "string", "minLength": 1},
            "authority_instance": {"type": "string", "minLength": 1},
            "generation": _p2p_wire_int(),
            "revision": _p2p_wire_int(),
            "updated_at": {"type": "number"},
            "devices": {"type": "array", "items": {"$ref": "#/$defs/groupDevice"}},
        },
        "required": [
            "authority_cid",
            "authority_instance",
            "generation",
            "revision",
            "devices",
            "updated_at",
        ],
        "additionalProperties": False,
    }


def _p2p_group_device() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "P2PGroupDevice",
        "properties": {
            "cid": {"type": "string", "minLength": 1},
            "label": _device_label(),
            "role": {"type": "string", "minLength": 1},
            "connection": {"enum": [state.value for state in ConnectionState]},
            "activity": {"enum": [state.value for state in ActivityState]},
            "inventory": {"enum": [state.value for state in InventoryState]},
            "last_seen": {"type": ["number", "null"]},
            "backlog": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/groupBacklog"}]},
        },
        "required": [
            "cid",
            "label",
            "role",
            "connection",
            "activity",
            "inventory",
            "last_seen",
            "backlog",
        ],
        "additionalProperties": False,
    }


def _p2p_group_backlog() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "P2PGroupBacklog",
        "properties": {
            "pending_here": _p2p_wire_int(),
            "pending_there": _p2p_wire_int(),
            "held": _p2p_wire_int(),
        },
        "required": ["pending_here", "pending_there", "held"],
        "additionalProperties": False,
    }


def build_p2p_wss_schema() -> dict[str, Any]:
    """Build the LAN WebSocket JSON Schema from the Python SSOT.

    Codifies the master⇄slave handshake frames (ADR-0024): they exchange the
    capability registry over the authenticated channel, so the mDNS/TXT record
    is not the only capability source on the LAN. Inventory publication and its
    acknowledgements extend ``p2p/3`` under ADR-0028.
    """
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": f"https://hsync.dev/protocol/{PROTOCOL_VERSION_P2P}/wss",
        "title": f"HSYNC p2p WebSocket protocol ({PROTOCOL_VERSION_P2P})",
        "description": (
            "Wire contract for the p2p master⇄slave WebSocket handshake and "
            "peer inventory channel (ADR-0024, ADR-0028). Generated from "
            "hsync_common.protocol.schemas; do not hand-edit."
        ),
        "x-maxMessageBytes": P2P_INVENTORY_MAX_FRAME_BYTES,
        "$defs": {
            **_entity_defs(),
            "authRequired": _p2p_auth_required(),
            "auth": _p2p_auth(),
            "authOk": _p2p_auth_result("ok"),
            "authFailed": _p2p_auth_result("failed"),
            "hello": _p2p_hello(),
            "inventoryUpsert": _p2p_inventory_upsert(),
            "inventoryDelete": _p2p_inventory_delete(),
            "inventoryEntry": {
                "oneOf": [
                    {"$ref": "#/$defs/inventoryUpsert"},
                    {"$ref": "#/$defs/inventoryDelete"},
                ]
            },
            "inventorySnapshot": _p2p_inventory_frame("snapshot"),
            "inventoryDelta": _p2p_inventory_frame("delta"),
            "inventory": {
                "oneOf": [
                    {"$ref": "#/$defs/inventorySnapshot"},
                    {"$ref": "#/$defs/inventoryDelta"},
                ]
            },
            "inventoryAckOk": _p2p_inventory_ack("ok"),
            "inventoryAckResync": _p2p_inventory_ack("resync"),
            "inventoryAckRejected": _p2p_inventory_ack("rejected"),
            "inventoryAck": {
                "oneOf": [
                    {"$ref": "#/$defs/inventoryAckOk"},
                    {"$ref": "#/$defs/inventoryAckResync"},
                    {"$ref": "#/$defs/inventoryAckRejected"},
                ]
            },
            "fileProgress": _p2p_file_progress(),
            **_stream_defs(),
            "groupBacklog": _p2p_group_backlog(),
            "groupDevice": _p2p_group_device(),
            "groupPresence": _p2p_group_presence(),
            "presence": _p2p_presence(),
        },
        "masterToSlave": {
            "oneOf": [
                {"$ref": "#/$defs/authRequired"},
                {"$ref": "#/$defs/authOk"},
                {"$ref": "#/$defs/authFailed"},
                {"$ref": "#/$defs/hello"},
                {"$ref": "#/$defs/fileEvent"},
                {"$ref": "#/$defs/inventoryAck"},
                {"$ref": "#/$defs/fileProgress"},
                {"$ref": "#/$defs/presence"},
                {"$ref": "#/$defs/streamOpen"},
                {"$ref": "#/$defs/streamProgress"},
                {"$ref": "#/$defs/streamClosed"},
            ]
        },
        "slaveToMaster": {
            "oneOf": [
                {"$ref": "#/$defs/auth"},
                {"$ref": "#/$defs/hello"},
                {"$ref": "#/$defs/fileEvent"},
                {"$ref": "#/$defs/inventory"},
                {"$ref": "#/$defs/fileProgress"},
            ]
        },
    }


def build_p2p_txt_schema() -> dict[str, Any]:
    """Build the LAN/mDNS TXT-record JSON Schema from the Python source of truth."""
    properties: dict[str, Any] = {
        "cid": {"type": "string"},
        "bucket": {"type": "string"},
        "version": {"type": "string", "description": "Semantic app version (informational)."},
        "protocol": {"const": PROTOCOL_VERSION_P2P},
        "sync_direction": {"type": "string"},
        "group": {"type": "string"},
        "https": _TXT_BOOL_FLAG,
        "cert_fp": {"type": "string", "description": "TLS certificate fingerprint."},
        "compression": _TXT_BOOL_FLAG,
        "delta": _TXT_BOOL_FLAG,
        "server_ready": _TXT_BOOL_FLAG,
        "epoch": {
            "type": "string",
            "description": (
                "Leadership term: a decimal integer, bumped when this node "
                "starts serving. The highest term wins a tie between two "
                "serving incumbents after a partition heal. A Lamport "
                "counter, never a timestamp."
            ),
        },
        "prefer_master": _TXT_BOOL_FLAG,
        "never_master": _TXT_BOOL_FLAG,
        "inbound": {
            **_TXT_BOOL_FLAG,
            "description": (
                "This node has a confirmed externally dialable data-plane "
                "endpoint (e.g. a successful UPnP mapping), so it can serve "
                "without the relay. Part of the election: a reachable node "
                "out-ranks a relay-only one, after server_ready/prefer_master."
            ),
        },
        "peer_download": {
            **_TXT_BOOL_FLAG,
            "description": (
                "This node serves file blocks to other peers (read-only seeder "
                "semantics, ADR-0028). Absent when block serving is disabled, "
                "even if the node still publishes its inventory."
            ),
        },
        "readonly_permissions": {
            **_TXT_BOOL_FLAG,
            "description": (
                "This node's local filesystem can represent only the owner-write "
                "bit (Windows): permission-only comparisons are projected to it."
            ),
        },
        "heartbeat": {
            "type": "string",
            "pattern": r"^[0-9]+$",
            "description": (
                "Monotonic liveness counter, incremented on every periodic "
                "re-announce. Opaque: receivers only rely on it changing so "
                "their staleness sweep sees fresh records for otherwise "
                "quiescent peers. Never part of the election."
            ),
        },
    }
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": f"https://hsync.dev/protocol/{PROTOCOL_VERSION_P2P}",
        "title": f"HSYNC p2p mDNS/TXT record ({PROTOCOL_VERSION_P2P})",
        "description": (
            "Contract for the mDNS service TXT record. All values are strings "
            "(mDNS encoding). Generated from hsync_common.protocol.schemas."
        ),
        "type": "object",
        "properties": properties,
        "required": list(P2P_TXT_REQUIRED_KEYS),
        "additionalProperties": False,
    }
