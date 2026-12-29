# Protocol

`hsync-common` defines the versioned wire protocol shared by all HSYNC
consumers. This includes handshake negotiation, capability advertisement, LAN
election, pairing, and JSON-Schema contracts.

## Protocol versions

The protocol version is the single source of truth:

```python
from hsync_common.protocol.handshake import (
    PROTOCOL_VERSION_REST,
    PROTOCOL_VERSION_WS,
    PROTOCOL_VERSION_P2P,
)
```

Consumers advertise their supported version during connection setup. A mismatch
causes the connection to be refused.

The `rdv/1` rendezvous channel (QUIC/UDP and TLS/TCP, ALPN `hsync-rdv/1`) has its
frames defined in `hsync_common/protocol/rendezvous.py` (`PROTOCOL_VERSION_RDV`),
shared by the client and the rendezvous node; it is advertised
alongside the others as `protocol_version.rdv` in the capabilities document.
See [Rdv/1 rendezvous protocol](rdv-protocol.md).

## Capabilities

Peers advertise capabilities during the handshake:

- `compression` — zstd transfer support
- `delta` — rsync-style block sync support
- `vector_clocks` and `tombstones` — causal synchronization metadata
- `https` and `never_master` — p2p transport/election behavior
- `index` — supports the read-only inventory protocol (stores and compares the
  inventories peers publish)
- `publishes_index` — publishes its own inventory right now
- `early_transfer` — accepts sessions for files that are still being written
  (see [Early-transfer sessions](#early-transfer-sessions))
- `early_download` — copies those sessions before they are committed (see
  [Early reads](#early-reads)); only then does the peer receive session frames
- `peer_download` — serves file blocks to other peers (read-only seeder
  semantics)
- `readonly_permissions` — the device's local filesystem can represent only the
  owner-write bit (Windows): permission-only comparisons are projected to it

The registry is `hsync_common.protocol.handshake.Capability`; the desktop-facing
capability document is in `hsync_common.protocol.capabilities`. Capabilities are
optional within a protocol version and are used only by intersection.

## WebSocket authentication

The first frame on a WebSocket connection must be an `auth` message:

```json
{
  "type": "auth",
  "token": "ACCOUNT_TOKEN",
  "label": "DEVICE_NAME",
  "protocol_version": "ws/1",
  "app_version": "1.0.0",
  "capabilities": []
}
```

`label` is the [device name](authentication.md#device-name). The server replies
with `{"type": "auth", "status": "ok", ...}` on success, or
closes the connection with a specific error code on failure.

## p2p election & Pairing

p2p-specific protocol details (master election, TOFU pinning, strict pairing,
p2p-key write policy) are documented in the authoritative
[p2p Protocol specification](p2p-protocol.md).

The canonical implementations live in:
- `hsync_common.protocol.p2p` — election algorithm
- `hsync_common.protocol.pairing` — trust/pairing rules

## Early-transfer sessions

A receiver that advertises `early_transfer` accepts a large new file while it is
still being written ([ADR-0070](internal/adr/0070-early-transfer.md)). The
central server and the p2p master expose the same endpoints under
`/api/v1/buckets/{bucket}`. Every request carries the sender's `cid` in the query.

| Request | Body | Success |
| --- | --- | --- |
| `POST /files/streams` | `StreamOpenRequest` | `201` `StreamOpenResponse` |
| `PUT /files/streams/{stream_id}/blocks?offset=&size=&compressed=` | block bytes, raw or one zstd frame | `200` `StreamProgressResponse` |
| `GET /files/streams/{stream_id}` | — | `200` `StreamProgressResponse` |
| `POST /files/streams/{stream_id}/commit` | `StreamCommitRequest` | `201`, as for an upload |
| `DELETE /files/streams/{stream_id}` | — | `200` |

`offset` is a multiple of `STREAM_BLOCK_SIZE` and never past the received length.
`size` is the decoded length of the body, at most `STREAM_MAX_WRITE_BYTES`; only
the last block of the file may be shorter than a block.

| Status | Meaning for the sender |
| --- | --- |
| `404` | the session is unknown or expired: use the ordinary upload |
| `409` | the destination exists or changed: the ordinary upload arbitrates. With `Retry-After`: another request is using the session, try again |
| `429`, `503` | wait for `Retry-After` and repeat the same request |

The models and limits are in `hsync_common.protocol.stream_sessions`.

### Early reads

The other devices can copy a session while it is open, and a large new file while
an ordinary upload of it arrives ([ADR-0071](internal/adr/0071-early-download.md)). The master or server sends
three frames on the WebSocket of every device that advertises `early_download`,
except the one that sends the file:

| Frame | Fields | Sent |
| --- | --- | --- |
| `stream_open` | `read_id`, `path`, `block_size`, `available`; for an upload also `size`, `sha256sum` | at open, after a rename, and to a device that connects later |
| `stream_progress` | `read_id`, `available` | at most once per second, and as a keep-alive |
| `stream_closed` | `read_id`, `outcome`; for `committed` also `path`, `size`, `sha256sum` | at commit (before the file event) or discard |

`read_id` only gives access to these read endpoints, authorized like a download:

| Request | Success |
| --- | --- |
| `GET /files/stream-reads/{read_id}/blocks?offset=` | `200` whole blocks, at most `STREAM_READ_MAX_BYTES`; `204` nothing further yet |
| `GET /files/stream-reads/{read_id}/manifest` | `200` `StreamManifest` with the SHA-256 of every block |

| Status | Meaning for the reader |
| --- | --- |
| `400` | `offset` is not the start of a block |
| `404` | the session was discarded, or its manifest has expired |
| `409` | no manifest yet: the session is still open |
| `503` | wait for `Retry-After` |

A block may change after it was read. The reader compares its own block digests
with the manifest, fetches the missing and different ones with ordinary `Range`
downloads, and publishes the file only when its SHA-256 is the committed one. No
frame is needed for correctness: without them the file is downloaded as usual.

An interrupted upload keeps its `read_id` for one lease. When the sender repeats or
resumes it, `stream_open` arrives again under the same `read_id`, possibly with a
smaller `available`; the reader keeps the blocks it holds.

The models and limits are in `hsync_common.protocol.stream_reads`; the conditions
under which an upload is announced are in `hsync_common.stream_reads`.

## Directory deletions

A `deleted` event whose `src` is a directory carries `src.files`: the files and
links the sender knew under it, each `{filepath, sha256sum, version}` with a
bucket-relative path (`sha256sum` is `null` for a link). The field is mandatory
and may be empty; an event without it, or with a malformed entry, is refused.

The receiver removes a local file only if the list covers it: same content, or a
listed version clock that dominates the local one
(`hsync_common.deletions.deletion_covers`). It keeps anything unlisted or newer,
together with its parent directories, and announces it again. A tree whose list
does not fit one WebSocket message is sent as file deletions first, followed by
the directory event with the remaining entries.

The P2P master's `DELETE /files` with `is_dir=true` takes the same list as a
JSON body `{"files": [...]}`, at most 4 MiB and 50000 entries.

## JSON-Schemas

Wire format contracts are generated as JSON-Schema and committed as golden
fixtures:

| Channel | Schema location |
|---------|-----------------|
| REST | `protocol/rest/openapi.json` |
| WebSocket | `protocol/ws/ws-schema.json` |
| p2p TXT | `protocol/p2p/txt-schema.json` |
| p2p WebSocket | `protocol/p2p/wss-schema.json` |
| p2p peer-source request/response | `protocol/p2p/sources-schema.json` |

Cross-language parity tests (Python + Kotlin) require both implementations to
produce identical results before an ecosystem protocol change is complete.

## See also

- [p2p Protocol specification](p2p-protocol.md) — detailed p2p rendezvous, election,
  pairing, and security specification.
- [Models guide](models.md) — data models used in protocol messages.
- [Internal architecture](internal/architecture.md) — detailed protocol package
  structure.
