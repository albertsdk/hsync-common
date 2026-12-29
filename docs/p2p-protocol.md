# P2P Discovery & Master Election

This document is the human-readable companion to the machine-checked sources of
truth for the p2p channel. It exists so the Python client (`hsync_client`,
`PeerManager`) and the Android client (`com.hsync.android.p2p`, `P2PManager`)
cannot drift: both consume the same canonical algorithm and are validated against
the same golden fixtures.

| Concern | Single source of truth |
|---|---|
| TXT record keys / schema | `hsync_common.protocol.schemas` (`P2P_TXT_KEYS`, `build_p2p_txt_schema`) |
| WSS handshake + inventory frames / schema | `hsync_common.protocol.handshake` (`build_p2p_*`), `hsync_common.protocol.peer_download` (`build_p2p_inventory_*`), `hsync_common.protocol.schemas` (`build_p2p_wss_schema`) |
| Peer-source REST payloads / schema | `hsync_common.protocol.peer_download` (`build_p2p_sources_*`, strict validators), `hsync_common.protocol.schemas` (`build_p2p_sources_schema`) |
| Full-download checksum header | `hsync_common.constants.HEADER_CHECKSUM_SHA256` (`X-Checksum-SHA256`) |
| Election algorithm | `hsync_common.protocol.p2p` (`rank_election_candidates`, `elect_master`, `election_sort_key`) |
| Pairing / trust policy | `hsync_common.protocol.pairing` (`evaluate_pin`, `p2p_write_requires_key`) + `hsync_common.protocol.tls_trust` (`TrustPolicy`, `evaluate_tls_trust`, `resolve_self_signed_policy`) |
| Tunnel substream framing | `hsync_common.protocol.relay_tunnel` (`encode_substream`, `decode_substream_header`) |
| Kotlin mirror | `com.hsync.android.p2p.Election`, `com.hsync.android.p2p.Pairing`, `com.hsync.android.data.api.Protocol` |
| Cross-language scenarios | `protocol/fixtures/p2p-election-scenarios.json`, `protocol/fixtures/p2p-pairing-scenarios.json`, `protocol/fixtures/p2p-sources-*.json`, `protocol/fixtures/p2p-wss-*.json`, `protocol/fixtures/p2p-peer-auth.json`, `protocol/fixtures/p2p-relay-substream.json` |

## mDNS / TXT record

Each peer announces itself over mDNS/NSD. All TXT values are strings (mDNS
encoding); boolean flags are advertised **only when true**. The canonical key set
lives in `P2P_TXT_KEYS`; do not introduce keys outside it.

**Required keys**

| Key | Type | Notes |
|---|---|---|
| `cid` | string | Unique client id; strictly alphanumeric (`[A-Za-z0-9]{21}`), so it always starts with a letter or digit; final election tiebreaker. |
| `bucket` | string | Bucket served/synced. |
| `version` | string | Semantic app version (informational only). |
| `protocol` | string | p2p protocol version (`p2p/3`); mismatched peers are ignored. |
| `sync_direction` | string | `bidirectional` (preferred), `upload-only`, `download-only`. |

**Optional keys** (present only when meaningful/true): `group`, `https`,
`cert_fp`, `compression`, `delta`, `server_ready`, `prefer_master`,
`never_master`, `inbound`, `epoch`, `heartbeat`, `peer_download`,
`readonly_permissions`.

`inbound` marks a node that confirms an externally dialable data-plane endpoint
(e.g. a successful UPnP mapping): it can serve every peer without the relay, so
it out-ranks a relay-only node in the election.

`compression` and `delta` are advertised only when the feature is enabled on
that node. Per the canonical rule, a boolean flag is advertised only when
true, so an absent key means "false". Causal version metadata (ADR-0022) and
deletion gossip (ADR-0003) are hard dependencies of the sync/conflict model and
are negotiated over the authenticated WSS handshake (ADR-0024), never the TXT
record.

A device name is never advertised, neither in the TXT record nor in `rdv/1`: it
travels only on an established session (see
[Device name](authentication.md#device-name)).

`readonly_permissions` marks a lossy permission host (NTFS): its local files
carry only the Read-only attribute, so permission-only comparisons are projected
to the owner-write bit. It travels in the TXT record so a peer knows the master's
model before the WSS handshake; absence means full POSIX modes.

`peer_download` means the node serves file blocks to other peers (read-only
seeder semantics, ADR-0028). A serving master publishes it when its
`POST .../files/sources` endpoint is available; this TXT flag gates initial and
one-shot lookup before WSS. After an authenticated handshake the WSS capability is
authoritative, and so is the seeder's live capacity advertisement (ADR-0030):
whether a peer can serve *right now* is decided only by its authenticated session
with the master, never by a discovery-time hint. A stale or spoofed hint can at
worst cause a failed source lookup or peer attempt, followed by the mandatory
master fallback. The key is absent on a node that serves no blocks, whatever its
inventory settings are.

Endpoint-material keys are optional at the record level because a node advertises
them only while it serves an endpoint. A master or seeder, however, **must**
advertise both `https` (`"true"`) and `cert_fp` (the lowercase SHA-256
fingerprint clients pin). A peer that advertises a serving role without them is
invalid and must not be contacted. Non-serving slaves need not advertise either.

## Cross-network channel (`rdv/1`)

The same election inputs reach the election through the `rdv/1` rendezvous
channel ([rdv-protocol.md](rdv-protocol.md)): `register` carries
`server_ready`, `prefer_master`, `never_master`, `inbound` and `epoch`, plus
`sync_direction` (optional; defaults `false`/`false`/`false`/`false`/`0`/
`bidirectional`) and every `query` peer echoes them, so a
peer discovered through the rendezvous channel ranks exactly like an mDNS
discovered one. A changed value requires a new
`register`. The rendezvous never interprets them, and the data plane
authenticates identity by certificate pinning. A client with a group key signs
its advertisement with `adv_mac` (`HMAC-SHA256` over `cid`, `bucket`, `group`,
`cert_fp` and the six election fields, keyed with the group key; ADR-0066). The
rendezvous relays it unchanged. A keyed client honours a rendezvous peer's
advertisement only when the MAC verifies; any other rendezvous peer stays
listed but is non-electable (`server_ready`, `prefer_master` and `inbound`
false, `never_master` true, `epoch` 0). A keyless client cannot tell a forged
advertisement from a real one, so for it they remain **unauthenticated
claims**, like the advisory `capacity` hint.

The mDNS record and the `rdv/1` channel are complementary, not exclusive: a
client always advertises and browses mDNS, and adds the rendezvous channel when one
is configured. Both feed **one** peer state, so a peer seen through both updates a
single entry (the election sees one candidate set) and the local network needs no
round trip through the node.

A source that stops for good is **disabled on its own** (ADR-0045): the rendezvous
source that cannot confirm the node's identity stops its lease loop and is never
contacted again, while the remaining sources keep feeding the shared peer state,
so rendezvous degrades instead of failing. Identity is established on the data
plane by certificate pinning, never by the rendezvous layer, so a refused source
costs reachability and never trust.

The registering peer's `endpoints[]` are relayed in full as each `query` peer's
candidate list (`RdvPeer.endpoints`), so the requester can prefer a host/LAN
candidate over the NATed public one and fall back to the next (ICE-lite). This is
what lets two peers behind the same NAT — where the public endpoint has no
hairpin route on most home routers — still connect over the local path. The
relayed order is the peer's external-reachability preference; the requester's
own-network priority is a client-side policy and never an authority.

A candidate is a **dial path**, not an address: `proto` is `tcp` (the HTTPS/WSS
data plane) or `udp` (the QUIC socket peers hole-punch to), so the same
`host:port` over both protocols is two candidates and is never collapsed into
one. A node advertises both tiers, most useful first — the `udp` server-reflexive
endpoint (no inbound port, no NAT hairpin), the `tcp` server-reflexive one, the
`tcp` endpoint of the default-route interface, then the `udp` one and the
remaining interfaces — because only the first four declared endpoints are
relayed and both direct tiers must survive that bound.

### Relayed data plane

Candidate fallback cannot help when **no** candidate is dialable: two peers that
are each behind carrier-grade NAT (mobile data, a hotspot behind a carrier) have
no endpoint that accepts an inbound connection. The rendezvous then carries the
data plane itself, pairing the elected master with the requester over the same
`rdv/1` channel (`relay_listen` / `relay_incoming` / `relay_connect` /
`relay_attach`; frames and bounds in
[`rdv-protocol.md`](rdv-protocol.md#data-relay)).

- **Last resort only.** The `tcp` candidates are always tried first, in the shared
  host/LAN-first order, then the direct tier, and the relay is opened only after
  both failed this round. A peer with one reachable address never pays for it.
- **Opaque TLS.** The relayed bytes *are* the peers' HTTPS+WSS session: the node
  forwards them without terminating or inspecting them, so the master's
  certificate pin remains the only identity proof and the node sees no content.
- **Client shape.** The requester exposes the tunnel as a loopback TCP endpoint
  (`RelayDialer`) and the master accepts relayed sessions by bridging them to its
  own `listen_port` (`RelayAcceptor`, started and stopped with the serving role).
  Logs and UI keep showing the master's real address: only the transport is
  loopback.
- **Substream framing.** One paired stream carries every connection of the sync
  cycle: the peers multiplex them with the header
  `kind (1) | stream id (4, BE) | payload length (4, BE) | payload`
  (`hsync_common.protocol.relay_tunnel`; vectors in `p2p-relay-substream.json`).
  `DATA` (1) carries at most 64 KiB of one connection, and the serving side opens
  its local connection to `listen_port` lazily on a stream id's first `DATA`;
  `CLOSE` (2) ends a connection in both directions and its id is never reused in
  that tunnel; `PING` (3, stream id `0`, empty) is the keepalive and is ignored on
  receipt. A header announcing more than 64 KiB ends the whole tunnel; an unknown
  kind is read and dropped, never delivered to a connection. The node never
  parses this layer, and the direct tier below uses the same framing.
- **Session idle, not directional.** Both client sides treat a relayed session
  as idle only when no byte moves in *either* direction for the idle timeout: a
  long unidirectional upload — whose HTTP reply arrives only once the request
  ends — is never dropped by its silent reply leg. The requester also pings the
  node on a dedicated control stream so the node's idle timeout (QUIC/UDP or
  TLS/TCP) never expires the tunnel between sessions.
- **Node shape.** The rendezvous relays token-gated buckets (every bucket of a
  private node); `--relay-open-buckets` also relays open ones, and `--no-relay`
  (`HSYNC_RENDEZVOUS_RELAY=0`) disables relaying. It applies host-derived session
  ceilings, an operator-set aggregate byte rate, an idle limit and per-session
  limits (4 GiB and 3600 s by default), after which the requester pairs a new
  session on the same tunnel. A refused bucket, or a node without the relay,
  answers `relay_unavailable` and creates no state.
- **Not a peer-download path.** Peer-assisted serving
  ([ADR-0028](internal/adr/0028-p2p-peer-assisted-download.md)) keeps using direct
  seeder endpoints: a seeder that cannot be reached directly is skipped and the
  block is served by the master, so a fully relayed group still syncs (through one
  hop) instead of stalling.

### Direct data plane (punched QUIC)

A pair of peers behind ordinary (port-preserving or endpoint-independent) NATs
does not need the relay: each side opens its own mapping by sending, and the two
mappings make a bidirectional path. The tier sits between the candidate probe and
the relay and reuses the same tunnel abstraction as the relayed path, so the
HTTPS/WSS session inside it is unchanged.

- **Candidate.** A master that serves publishes a `udp` candidate in the same
  `endpoints[]` list as its `tcp` ones (`proto`, `host`, `port`), derived from a
  single per-process data socket STUN-observed against the node (spec
  `rdv/1` §STUN). A peer that publishes only a `udp` candidate is still dialable:
  it is a legitimate punch target, never a probe target.
- **Punch.** The dialer sends a fixed 8-byte punch datagram to the peer's udp
  candidate for a bounded window
  (`hsync_client/config/constants.py::P2P_QUIC_PUNCH_WINDOW_S`,
  `hsync_client/p2p/transport/direct.py::_PUNCH_BURST` datagrams), and the accepting side
  answers with the same burst on its own data socket. The burst is what opens the
  *master's* mapping towards a dialer its NAT has never seen; without it, the
  dialer's first `Initial` is dropped.
- **QUIC.** Once the mapping is open both sides run QUIC with ALPN `hsync-p2p/1`
  (`hsync_client/config/constants.py::DIRECT_ALPN`) on that same socket, with the master
  presenting its persistent device certificate. The dialer verifies the
  fingerprint after the handshake and before any application byte; a mismatch
  fails the tier instead of falling through to an unpinned path.
- **Session.** The dialer exposes the tunnel as a loopback TCP endpoint and the
  acceptor bridges each QUIC stream to its own `listen_port`, exactly as the
  relayed data plane does, so the data plane's framing, repair loop and idle
  policy are shared by both tunnels.
- **Liveness.** An open direct session is data-plane liveness, like an open relay
  session: the peer is not reaped while it is up, and a path change drops it
  without touching the elector's view.

## Group presence

The serving master is the single source of truth for the p2p roster. It records
discovery hints, admitted WebSocket sessions and admitted HTTPS bootstrap
sessions in one coordinator (`hsync_common.models.presence.GroupPresence`) and publishes the
snapshot on two lifecycle stages:

- **HTTPS bootstrap.** An admitted peer fetches `GET /api/v1/presence` during its
  initial sync, before the steady-state WebSocket exists. The request must name
  `protocol_version=p2p/3`, the `cid` and the device name as `label` (an invalid
  one returns `400`); it may declare `publishes_index` (absence means the
  capability is unknown and the peer is not expected to block a comparison); the
  first request for a CID issues a short-lived token bound to the caller address
  and the current serving stint, and later polls present it. A rejected request
  (wrong protocol, stale token) changes neither the roster nor the lease. The
  endpoint returns `protocol_version`, `presence` and the token. The token only
  correlates the bootstrap: it grants no write access and never bypasses the
  existing bucket/role/transport checks. Only the serving master answers; a
  non-serving device returns `503` instead of publishing a replica's roster.
  Each accepted poll renews a bounded lease, authenticated data-plane requests
  renew it too, and an active served transfer keeps the peer live even if its
  control socket closes. A peer that stops polling and has no transfer reaches
  `offline` without a WebSocket close.
- **WebSocket control frame.** On admission and after every roster change the
  master broadcasts `{"type": "presence", "presence": {...}}`. A slave dispatches
  this frame before file-event handling and applies the snapshot; the slave's
  HTTPS poll stops when the initial sync ends and this channel takes over. The
  master also sends the current snapshot immediately after
  admitting a slave. The frame is master→slave only and is codified in
  `hsync_common/protocol/p2p/wss-schema.json` (`presence`/`groupPresence`
  definitions, enums derived from `hsync_common/models/presence.py`).

The snapshot has independent connection (`discovered`/`connected`/`offline`),
activity (`unknown`/`idle`/`transferring`) and inventory
(`unknown`/`pending`/`published`/`not_applicable`) axes, plus a bounded offline
grace. The master derives `activity` from the data-plane serves it hands to a
peer (counting concurrent serves) and attaches each device's `backlog` from the
last completed comparison, clearing it when the latest pass cannot complete
(awaiting a pending publisher, or no comparable device) so a stale verdict never
survives. `up_to_date` is therefore a verified zero backlog rather than a
connected link, a published index, or the device's inventory size. It does not
carry transfer paths or per-file progress. A bootstrap-admitted peer is
connected from its first accepted presence request and carries the declared
`publishes_index`, so it is visible during the initial sync and a publishing one
is `pending` (blocking a certified comparison) until it commits its inventory;
a non-publishing peer is `not_applicable`. Arbitrary authenticated data-plane
requests never add roster members. Each device carries its declared name as
`label`; one whose name is unknown carries the first 8 characters of its CID.
The `authority_cid`, opaque `authority_instance`,
`generation` and `revision` identify the serving stint and invalidate stale
snapshots. The observing device's own CID travels in the local `group_presence`
UI event envelope (`self_cid`), never in the shared snapshot, so a front-end marks
"this device" without trusting a broadcast field; server-mode account counts keep
their separate `presence` frame and `peers` event.

## Time authority (`GET /api/v1/time`)

Every `corrected_mtime` the group compares is measured against one clock
(ADR-0023, ADR-0055); the election itself never reads a clock (ADR-0054). The
sync server in client-server mode and the elected master in p2p answer the
**same** body, defined once in
`hsync-common/hsync_common/models/time.py::TimeSyncReply`:

```json
{
  "timestamp": 1767225600.125,
  "reference": "ntp",
  "uncertainty_s": 0.012,
  "age_s": 41.7
}
```

| Field | Meaning |
| --- | --- |
| `timestamp` | The answering node's clock basis (Unix epoch seconds): its wall clock adjusted by the anchor it reports (identity for `server`/`local`). Always present: the consumer derives the offset from its own round trip |
| `reference` | What anchors the answering node's clock. `local` means the serving node's own clock is the group basis; `null` means it has no basis |
| `uncertainty_s` | The answering node's own root distance (its half round trip plus its reference's error) |
| `age_s` | Age of that measurement, in seconds |

### What each authority may name

* The **sync server** answers `reference: "server"` with both measurement fields
  `null`: it is the reference by definition, nothing measured its clock.
* A **p2p master** answers `"local"` with both fields `null` when it has no
  external anchor: its own clock is the group basis and every consumer verifies
  the round trip. With an external anchor it answers `"ntp"` or `"rendezvous"`
  with its own `uncertainty_s` and `age_s`, or `null` when it has no basis.
* `"master"` is **not** a wire value. The wire vocabulary is its own type
  (`hsync_common/models/time.py::WireReference`), strictly smaller than the
  store's `ClockSource`: a master reports what anchors *its own* clock, so a
  chained master→master reference cannot even be constructed on the serving side
  and is rejected by the consumer
  (`hsync-client/hsync_client/net/timesync.py::_vouches`,
  `hsync-android/app/src/main/java/com/hsync/android/util/TimeSync.kt::TimeSync.adoptAuthorityReply`).

### How a consumer measures it

A slave records `t1` before the request and `t3` after it, and adopts the reply
only when all of the following hold:

1. the body validates whole (`parse_time_sync_reply`): finite `timestamp`, a
   known `reference`, and the two measurement fields present exactly for a
   measured anchor;
2. `reference` matches the mode: `server` for the sync server,
   `local`/`ntp`/`rendezvous` for a p2p master;
3. `age_s` is within `CLOCK_OFFSET_MAX_AGE_SECONDS` when present;
4. a measured offset is plausible (`|offset| <= 1 h`); a `local` basis is
   stricter — `|offset| + rtt/2 + uncertainty_s` must be within
   `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, otherwise the consumer records no
   trust and reports `clock_mismatch`.

It then records `offset = t2 - (t1 + rtt/2)` with source `MASTER` (or `SERVER`)
and a root distance of `rtt/2 + uncertainty_s`. The store adopts it only when
that source outranks the anchor in force, so a late SNTP result can never
demote the master that anchors the group, and a master that stops vouching
revokes its own grant without touching a better local anchor
(`hsync_common/clock.py::ClockOffsetStore`). A `local` mismatch drops every
anchor this host held, so the group keeps one basis.

The master's endpoint is an **authenticated** GET (the p2p key); the sync
server's is public, because a client needs a reference before it holds a
bucket-scoped credential. Losing the basis (`clock_unanchored`) or failing to
align with a `local` basis (`clock_mismatch`) is reported once as a structured
`clock` warning and retracted when a usable basis is adopted again.

The same body is published as a JSON Schema
(`hsync_common/models/time.py::time_sync_reply_schema`), which the sync server
attaches to its route so the committed OpenAPI snapshot documents it; the aiohttp
p2p master has no OpenAPI surface, so the table above is its contract.

## Master ⇄ slave WebSocket handshake

The master serves the REST data plane and this WebSocket control plane on the
**same single TLS port** (single HTTPS/WSS listener); the realtime endpoint is
`wss://<master>:<port>/api/v1/buckets/{bucket}/events/{cid}`, defined once as
`hsync_common.protocol.p2p.P2P_WS_EVENTS_PATH` (with
`p2p_ws_events_path(bucket, cid)` for the concrete slave path).

The connecting slave and the master exchange the **capability registry on the
WSS connection itself** (ADR-0024), on both the authenticated and the
unauthenticated path. The frames are built by
`hsync_common.protocol.handshake` builders and are pinned by
`protocol/p2p/wss-schema.json` and the `p2p-wss-*` golden fixtures (mirrored in
Android):

1. The master greets first:
   - **With a p2p key** — `{"type": "auth_required", "protocol_version": "p2p/3", "capabilities": [...]}`.
   - **Without a p2p key** — `{"type": "hello", "protocol_version": "p2p/3", "capabilities": [...]}` (the slave replies with the same shape plus its `cid` and `label`; a reply without a valid one is closed).

   A slave holding a key refuses any greeting other than `auth_required`, under every trust policy. With a key the upgrade itself must carry a session (`Authorization: Bearer <session_token>` and `X-Client-Id`, see [Peer authentication](#peer-authentication)); without one it is answered `401`.
2. On the auth path the slave replies
   `{"type": "auth", "cid", "label", "protocol_version", "capabilities"}`; the
   master validates the CID format **first**, then the `protocol_version` (hard
   fail → `{"type": "auth", "status": "failed", "reason": "protocol_incompatible"}`),
   then that the `cid` is the one of the session that admitted the upgrade
   (`"reason": "invalid_frame"`), then the `label` (`"reason": "invalid_label"`). Success is
   `{"type": "auth", "status": "ok", "protocol_version", "capabilities"}`.
   The slave's frame also carries `serve_slots` (1–32) **while it serves peer
   downloads**: the master records it with the publisher session and echoes it to
   requesters as their per-seeder admission limit (ADR-0030). A non-integer or
   out-of-range value, or a slot count without the `peer_download` capability, is
   refused as a protocol violation; omitting it means "not a source candidate".

Semantics:

- **The authenticated reply is the authoritative capability source.** The slave
  adopts the master's advertised set from the auth reply into its transfer
  gates; the TXT values are a discovery-time hint only. mDNS data is
  unauthenticated and can be stale, so it never decides the session.
- **Intersection, never negotiation.** A feature is used only when both sides
  advertise it; an absent capability degrades the feature (delta → full
  transfer, compression → raw bytes, no `vector_clocks` → empty clock), never an
  error. Unknown tokens are silently ignored.
- **The hello path is coherence only.** Without a `P2P_KEY` neither the CID, the
  name nor the capabilities are authenticated: the values are logged, never trusted for
  gating decisions on the master side; the slave keeps using the TXT values
  unless it later authenticates.
- `peer_download` follows the same intersection rule. A slave serves blocks only
  when its own block serving is enabled **and** it advertises the capability, and
  it sends `serve_slots` only in that case.
- `index` and `publishes_index` are two different statements. `index` means the
  node supports the inventory protocol (it can store and compare the inventories
  peers publish) and is advertised by every node of this version; the serving
  role always does. `publishes_index` means the node publishes its **own**
  inventory right now: a device that publishes is admitted with an inventory
  session, and one that does not publishes nothing to admit, so the master
  reports the share without that device's rows. A node whose inventory
  publishing is off therefore still advertises `index` — otherwise the devices
  that do publish would stop being admitted.
- A `protocol_version` mismatch anywhere in the handshake is a **hard failure**
  (auth refused / peer treated as invalid), exactly like the WS channel.

## Peer-assisted full-file download (ADR-0028)

Peer assistance is an optimization for **full regular-file downloads only**.
The master remains tracker, causal arbiter, event relay, and guaranteed source.
Uploads, deletes, renames, permission changes, tombstones, symlinks and delta
transfer remain master-coordinated. When delta applies, the requester tries the
existing delta-to-master path first; only its full-transfer fallback may use a
peer.

Every slave may seed and publish inventory while it runs, one-shot and dry-run
sessions included; the Android client seeds only in continuous mode. Eligibility is not a
function of file size: a listed file is looked up whenever a live seeder
advertises its exact `(path, SHA-256)`, and the requester then respects that
seeder's advertised `serve_slots` capacity. Missing capability, an empty source
list, or any peer failure selects the master without changing sync correctness.

### Batch source lookup

- Each `sources` list has 0–8 unique CIDs. `serve_slots` is the capacity the
  seeder advertised on its authenticated handshake (1–32); the requester admits at
  most that many concurrent reads per CID, waiting a bounded interval for a slot
  before falling back to the master, so it never discovers the limit by provoking
  refusals (ADR-0030). A candidate is never returned for a CID without a live
  advertisement.

The master-only endpoint is:

```http
POST /api/v1/buckets/{bucket}/files/sources
Content-Type: application/json
```

Request:

```json
{
  "cid": "RequesterCid123456789",
  "files": [
    {
      "path": "dir/a.bin",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    }
  ]
}
```

Response:

```json
{
  "files": [
    {
      "path": "dir/a.bin",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "sources": [
        {
          "cid": "SeederPeerX1234567890",
          "download_url": "https://192.0.2.10:8443/api/v1/buckets/bucket-1/files/download",
          "cert_fp": "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
          "compression": true,
          "serve_slots": 2
        }
      ]
    }
  ]
}
```

The machine-readable contract is `protocol/p2p/sources-schema.json`; strict
builders and validators live in `hsync_common.protocol.peer_download`.

- Request and response objects reject unknown properties. A body is at most
  2 MiB and must use `application/json`.
- `cid` is required and must match `[A-Za-z0-9]{21}`. If that CID already has a
  live WSS owner, the master rejects a claim from another address with 403;
  one-shot requesters without a WSS binding remain valid.
- `files` contains 1–500 entries. `path` is canonical bucket-relative output of
  `validate_remote_relpath`; every normalized path appears exactly once. Hashes
  are exactly 64 lowercase hex characters. Identical hashes at different paths
  are valid. Bad shape/CID/path/hash/duplicate or content type returns 400; an
  encoded body over 2 MiB returns 413.
- The route bucket must exactly match the serving bucket. A response is a list,
  preserving identity as `(path, sha256)` rather than collapsing it into a
  path-keyed map.
- Each `sources` list has 0–8 unique CIDs. The requester and master are omitted
  by CID; distinct peers may legitimately share one IP address. A candidate is
  included only for exact indexed hash membership, a WSS session address that
  matches its advertised endpoint, and a currently alive peer.
- `download_url` is the complete HTTPS `.../files/download` endpoint with an
  explicit port in `1..65535`. Hosts are current peer IP literals; IPv6 literals
  are bracketed and zone identifiers are rejected. `cert_fp` is canonical
  lowercase 64-hex. Clients append query parameters only.
- Candidate ranking partitions same-subnet peers first (IPv4 `/24`, IPv6 `/64`)
  and uses injectable randomness inside each partition. This is a proximity
  bias, never proof of identity or authority.
- A seeder does not expose this POST; unsupported methods return 405. Lookup
  failure, 404/405, malformed candidates, or an empty list is master-only
  fallback, not a sync failure.

The exact seeder request is:

```text
GET {download_url}?filename=<percent-encoded-normalized-path>&sha256=<lowercase-hex>&cid=<requester-cid>
```

Missing or repeated parameters, an invalid path/hash/CID, or a hash that no
longer matches the opened regular file is rejected (400 for malformed input,
409 for current-content mismatch). Seeders expose only `GET /health`,
`GET /time`, and this file download; list, write, delta, tombstone and source
routes return 405. Their active response-body concurrency is capped (default 2,
valid range 1–32) and **advertised on the handshake** as `serve_slots`, so a
requester knows the limit in advance and does not fire attempts that must be
refused. Saturation still answers 503 before opening the file, now with a
`Retry-After` delay: the requester defers that source for exactly that interval
instead of counting it as a health failure (ADR-0030).

The seeder hashes and streams the same no-follow opened regular-file descriptor,
rejecting identity/size mutation. Its response uses the canonical
`X-Checksum-SHA256` header. The requester still treats every source header as
untrusted and commits only after the complete decoded body matches the listing
hash. Peer candidates are tried before the master; partial bytes survive only
an interrupted body, never a completed hash/range/size failure.

A response is either **byte-addressed** (`Content-Length`, `Accept-Ranges`,
`Range` honoured with 206) or **compressed** (`Content-Encoding: zstd` on a
chunked body whose length is unknown up front), never both: a compressed body
cannot be byte-addressed, so a range request is always answered with raw
bytes. Compressing is negotiated per request (`Accept-Encoding: zstd`) and is
open to a file of any size — the frame is produced while it is sent, so the
serving side holds one read chunk of memory and writes no temporary copy.

### Inventory frames

Inventory extends `p2p/3`. Slave to master snapshot:

```json
{
  "type": "inventory",
  "gen": 1,
  "seq": 0,
  "mode": "snapshot",
  "more": true,
  "entries": [
    {
      "path": "a.bin",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "size": 123
    }
  ]
}
```

Complete delta upsert and delete frames are independent transactions:

```json
{"type":"inventory","gen":1,"seq":8,"mode":"delta","more":false,"entries":[{"path":"b.bin","sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","size":456}]}
```

```json
{"type":"inventory","gen":1,"seq":9,"mode":"delta","more":false,"entries":[{"path":"a.bin","deleted":true}]}
```

Master to slave acknowledgement:

```json
{"type":"inventory_ack","gen":1,"seq":7,"status":"ok"}
```

`status` is exactly `ok`, `resync`, or `rejected`. A rejected ACK also carries a
required lowercase machine reason matching `[a-z][a-z0-9_]{0,63}`, for example
`quota` or `invalid`; other statuses must not carry `reason`.

Wire and state-machine rules:

1. All objects are strict. Paths and hashes use the same canonical rules as the
   source endpoint. `gen`, `seq`, and `size` are non-boolean integers in
   `0..2^63-1`. Every frame is at most 2 MiB and has at most 500 entries.
2. A snapshot has one generation and contiguous `seq=0..N`. Snapshot entries
   have exactly `path`, `sha256`, and `size`; deletion entries are delta-only.
   The master stages chunks and exposes the previous committed snapshot until
   terminal `more=false` atomically replaces it. Empty inventory is one terminal
   `seq=0` snapshot with an empty `entries` list.
3. Missing or out-of-order snapshot sequence discards that session's staging
   and returns `(gen, expected_seq, resync)`. A terminal commit returns cumulative
   `(gen, N, ok)`. A retransmitted terminal frame after a lost ACK is ACKed
   idempotently only when its canonical payload digest matches the committed
   terminal frame; a mismatch returns `resync`.
4. Deltas begin only after the terminal snapshot ACK. Each delta is non-empty,
   has `more=false`, and commits independently. Upserts have exactly
   `path,sha256,size`; deletes exactly `path,deleted=true`. Larger queues are
   split into consecutive independently ACKed frames. A duplicate
   `seq <= last_applied` is ACKed without reapplying; a gap returns `resync`.
5. Duplicate normalized paths inside one frame are invalid. Structural errors
   reject/close publication; individual bad entries are never silently dropped
   into an otherwise committed frame.
6. Final-snapshot/delta ACK timeout is 15 seconds: resend the same frame once,
   then reconnect and start a new generation/snapshot. One existing WSS receive
   loop demultiplexes ACKs from file events; a second `recv()` is forbidden.
7. Every admitted WSS connection owns an opaque server session token. Only the
   current token may mutate or purge that CID. Disconnect purges holders only
   when the disconnecting connection still owns the CID; replacement
   connections are unaffected.
8. Per-CID quota is committed plus staged rows, at most 2,000,000. The global
   quota counts both tables, at most 20,000,000. At most 64 publisher sessions
   exist and snapshot staging expires after five minutes. Expired staging is
   reclaimed before frame admission; quota check and mutation share one
   transaction.
9. `rejected` drops only that session's staging and disables further publication
   for it. The previous committed snapshot stays visible until the owner
   disconnects, and ordinary master sync continues.
10. A live resnapshot resolves/cancels an outstanding delta, increments `gen`,
    resets `seq=0`, and leaves prior committed rows visible until terminal
    commit. Local mutations during scanning/staging queue as post-ACK deltas;
    ACKs from older generations are ignored.

Successful existing `transfer` UI events may include `source_cid` only for a
peer-served, fully verified full transfer. Master downloads, delta downloads,
and failed peer attempts followed by master success omit it. URLs and
fingerprints never appear in structured events; no new event names are added.

### Delivery progress

An upload's progress belongs to the **receiver**: the sender knows only what it
handed to its transport (the socket, TLS, a relay's buffers), while the master
knows what it stored. While a peer uploads a file, the master reports its stored
bytes on **that peer's own session** — unicast, never broadcast, since no other
slave is part of that transfer:

```json
{"type":"file_progress","file":"docs/report.bin","transferred":1048576,"total":4194304,"transfer_id":"8f14e45fceea167a5a36dedd4bea2543"}
```

`file` is the bucket-relative path the peer declared, `transferred` the bytes the
master has written (the decompressed bytes when the peer sent zstd) and `total`
the file size the peer declared, or `0` when it declared none — the sender keeps
its own total then. Counts are non-boolean integers in `0..2^63-1` and a known
`total` bounds `transferred`. `transfer_id` is optional: the uploader sends its
attempt id as an upload form field and the master echoes it; a served download
returns the serving attempt id in `X-Hsync-Transfer-Id` and the receiver echoes
it back. It lets a front-end close the exact attempt row instead of a path. The
frame is informational: a sender renders the
samples it receives and falls back to its own counter when none arrive, so a
master that never sends it changes nothing else.

### Transfer sessions

The master hosts the
[early-transfer sessions and early reads](protocol.md#early-transfer-sessions) of
its slaves. It also opens a **local session** for a file that grows on the master
itself: readers get blocks from that file, never the last whole one, and a rename
announces the session again with its new path. An ordinary upload of a large new file
is readable while the master receives it.

Both need a group key: without one the handshake does not authenticate
capabilities. A temporary share has no sessions. When the master yields, every
session ends; a slave that connects to another master downloads normally.

## Group partitioning

`group` is a strict partition key: a peer is visible only when its group is
**exactly equal** to the local group. "No group" (null/blank) is itself a
distinct partition, so an ungrouped peer matches only other ungrouped peers.
Peers in a different partition are dropped before election.

## Master election

Election decides only **who serves** the transport hub (the HTTPS/WSS server
peers connect to and that relays file events). It confers **no authority over
conflicts**: every node resolves concurrently with vector clocks
([ADR-0022](internal/adr/0022-causal-vector-clock-conflict-model.md)), so the
elected master never wins a divergence by role.

Election runs on every discovery change (peer added, updated, removed), when the
local `server_ready` state changes, and on a **periodic staleness sweep**: every
discovery wake (and every slave WebSocket drop) re-evaluates each peer's
heartbeat, expires peers whose announce has not been seen within the configured
peer timeout, and re-runs the election. A peer that crashes hard sends no
goodbye and no further announce, so without this sweep the surviving peers would
otherwise keep a dead master's record indefinitely (the two-node failure mode).
The candidate set is the local node plus every alive, group-compatible peer.
`never_master` nodes are carried into the set but **excluded** by the algorithm.

Liveness has two layers. The **WebSocket link is authoritative** for the
master<->slave channels: a peer with a live WSS connection is alive regardless
of mDNS staleness. For the **slave<->slave** channel (no WSS link) liveness is
carried by a **heartbeat**: every peer re-announces its TXT record at
`HSYNC_HEARTBEAT_INTERVAL` with an incremented opaque `heartbeat` counter, and
zeroconf only re-delivers a TXT record when its *value* changes — so the
counter is what makes a quiescent-but-alive peer's `last_seen` stay fresh.
mDNS staleness is therefore the **fallback** that detects a hard crash: a dead
peer stops heartbeating and its record goes stale within the peer timeout,
without the false "idle peer = dead" demotions (split-brain) that a value-less
re-announce would cause.

Receivers must also apply a **goodbye grace**: a peer cannot always update its
TXT in place (Android NSD has no `update_service`, so its heartbeat is an
unregister+register cycle) and the unregister broadcasts a goodbye. Honouring
that goodbye immediately would drop live **slave<->slave** peers (no WSS
link) on every Android heartbeat and re-elect. Receivers therefore delay
acting on `remove_service` / `onServiceLost` long enough for the following
announce to cancel the removal. A live WSS link is still an immediate ignore.
A peer that truly left is removed after the grace window (or by the staleness
sweep if it crashed hard).

The eligible candidates are ranked once by the shared helper
`rank_election_candidates` (smallest sort key first, `never_master` filtered
out); `elect_master` is its winner-only projection and consumers needing more
than the winner (successor, conflict reports) use the same ranked list:

1. **`server_ready`** — an already-serving incumbent wins, so a newcomer never
   triggers a needless takeover/split-brain for the same bucket.
2. **highest `epoch`** — the leadership *term*: between two serving peers the
   mandate acquired more recently wins, so a partition heal has a deterministic
   winner. A Lamport counter, never a timestamp.
3. **`prefer_master`** — an operator-preferred master wins over ordinary peers.
4. **`inbound`** — a node with a confirmed externally dialable endpoint is
   preferred over a relay-only one: it serves every peer directly, while the
   other forces them all onto the relay.
5. **`sync_direction`** — a `bidirectional` node is preferred over a one-way one.
6. **`cid`** — the final, deterministic tiebreaker (lowest id wins).

The ranking never reads a clock. Two hosts share no timebase they can trust
without an external reference, so an "earlier start wins" rule would hand
mastership to whichever clock runs fastest; continuity comes from
`server_ready` (the incumbent keeps the role) and the `epoch` term, operator
intent from `prefer_master`, and a cold start is decided by `cid`, which every
host reads identically.

If no candidate is eligible (every node is `never_master`) **no master is
elected**: `elect_master` returns `None`, the role becomes `NONE`, and a parsable
`[NO MASTER]` warning is logged so front-ends can tell the user synchronization
cannot proceed.

### Edge cases

- **Incumbency vs prefer_master.** A serving incumbent (`server_ready=true`) beats
  a newcomer even if the newcomer sets `prefer_master`, because `server_ready`
  ranks above `prefer_master`. The preference still wins once both are at parity on
  readiness (scenario `incumbent-server-ready-wins-over-prefer-master`).
- **prefer_master conflict.** When more than one eligible candidate sets
  `prefer_master`, the best-ranked one wins and the others are logged as
  `[MASTER CONFLICT]` (`conflict_won` / `conflict_lost`).
- **prefer_master takeover.** A remote `prefer_master` peer overriding the local
  non-`prefer_master` incumbent is logged as `[MASTER TAKEOVER]`.
- **never_master.** Such nodes never serve. If they are the only candidates the
  result is `NO_MASTER` (scenario `all-never-master-no-master`).

### Failover timing

The staleness sweep bounds how long the group runs masterless after a hard
crash: the dead master is demoted once its heartbeat has been absent for the
configured peer timeout, and every remaining peer converges on the same
successor because the election is deterministic. Each node also pre-computes
the **successor** (the next-ranked eligible candidate) for operator logging and
diagnostics — it never gates the decision. The peer timeout is a client
operational knob (`HSYNC_PEER_TIMEOUT`) constrained to at least twice the
heartbeat (`HSYNC_HEARTBEAT_INTERVAL`) so a single missed announce can never
flap a live peer into a needless re-election. A slave whose WebSocket to the
master drops clears the master's WSS liveness mark and re-runs the sweep
immediately, but only demotes a master whose record is already stale: a
transient local-link blip leaves the incumbent in place, so the surviving peers
do not split-brain.

**Graceful departure.** A master whose process shuts down closes every slave
WebSocket with close code `P2P_WS_CLOSE_GOING_AWAY` (RFC 6455 *Going Away*,
`hsync_common.protocol.p2p`). That close is positive evidence that the master
stopped, so a slave that receives it removes the master from its candidate set
at once and elects the successor without waiting out the peer timeout. For a
short quarantine it then ignores further records of that CID, because the
master's last mDNS updates are still published while it shuts down; a master
that restarts is re-admitted by its next heartbeat after the window. The mDNS
goodbye cannot replace this signal: the master closes its WebSockets before it
unregisters, and a slave that reconnected in between is marked live, so the
goodbye reaches it as "WSS-connected" and is ignored. A role yield (ADR-0027) is
not a departure — the node stays a live peer — and keeps the normal close
(`1000`). A peer that does not honour the code falls back to the
heartbeat-window failover above.

**Crash with a refused port.** A master that crashes sends no close. A slave
whose WebSocket drops without `1001` dials the master's port once. If the
connection is **refused**, the host is up but no process listens, so the master
is gone: the slave treats it as a departure (same removal and quarantine) and
elects the successor at once. A timeout or an unreachable host proves nothing,
because a link blip looks the same, and leaves the master to the
heartbeat-window failover. A relayed session is not probed: its port is a local
tunnel.

**Cross-network liveness.** A peer discovered through the rendezvous channel is
only re-seen when its CID is drawn in the node's random sample, and samples
arrive at the rendezvous lease cadence
(`HSYNC_RENDEZVOUS_SERVER_REFRESH_INTERVAL`, default 30 s; a client samples faster
in a start-up burst and while it has no master, staying inside the node's query
budget). Such a peer is therefore judged in the unit of that channel —
**answered samples** — with a window of `RENDEZVOUS_MISSED_SAMPLES`: a sample that
does not draw it is a miss, and a query the node refuses or never answers moves
nothing at all, because it carries no information about any peer. The window is
bounded on the other side by the source's own lease
(`RENDEZVOUS_SOURCE_LEASE_S`): evidence that can no longer be refreshed does not
hold a peer either, so a node that went away — or was distrusted and disabled —
cannot keep a dead master alive. The heartbeat window (`HSYNC_PEER_TIMEOUT`,
`≥ 2 × HSYNC_HEARTBEAT_INTERVAL`) keeps judging the peers mDNS announces and never
the ones a discovery server reported, so a live cross-network peer cannot be
expired by a clock that knows nothing about its discovery cadence. Losing the
elected master this way is what the election churns on, so the sweep reports it
explicitly.

### Leadership lease and yield (ADR-0027)

Serving is a **lease**: a node holds the right to serve only while it is the
elected master *and* actually serving. When a live master **loses** the
election — which, because exactly one node serves per healthy partition, only
happens on **network-partition heal** (the two sides elected different masters,
and a `prefer_master` peer wins at parity when they converge) — it **yields
immediately**: it stops its HTTP/WSS servers, revokes its incumbency by
clearing the local `server_ready` flag and updating its mDNS record in place
without `server_ready`, and logs `[MASTER YIELD]`. A yielded node is
therefore no longer an incumbent in any peer's election, closing the *zombie
incumbent* window (a node that had stopped serving but still advertised
`server_ready=true`).

A master's `server_ready` TXT changes are always published
**in place** (`zeroconf.update_service`), never as an unregister+register cycle:
an unregister broadcasts a goodbye that every slave would observe as a spurious
`remove_service` for the master (a "Peer disconnected" + re-election churn) for
a value that only changed for diagnostics. (Android cannot honour this rule —
NSD lacks an in-place TXT update — so its periodic re-announces rely on the
receivers' goodbye grace described above; the grace applies to the heartbeat
re-announce, never to a real mastership flip.)

This is a bounded-incumbency lease, **not** a quorum: a full network partition
can still briefly yield two masters, and the divergence is reconciled causally
on heal ([ADR-0022](internal/adr/0022-causal-vector-clock-conflict-model.md)).
Guaranteeing at-most-one master under partition would require a majority quorum
with fixed membership, which conflicts with the dynamic home/office topology.

## Cross-language parity

`p2p-election-scenarios.json` is generated from the Python source
(`hsync_common.protocol.fixtures`): each scenario stores its candidates and the
winner **computed by `elect_master`** (never hand-written). The file is copied
verbatim into the Android test resources and replayed by both runners:

- Python — `tests/test_protocol_p2p.py`.
- Android — `P2PElectionParityTest` (via `Election.electMaster`).

A divergence on either side fails the parity test instead of becoming a
split-brain in the field. Regenerate after any change with:

```bash
cd hsync-common
.venv/bin/python scripts/export_protocol_schemas.py
```

To regenerate **and** copy the fixtures into `hsync-android` (and the
rendezvous fixtures and schema into `hsync-rendezvous`) in one step, run
`scripts/sync_protocol_mirrors.py` (`--check` verifies only); the parity tests
enforce byte-for-byte equality.

## Causal tombstones (deletion gossip)

Deletion markers exchanged over the p2p gossip channel (`/tombstones` on the
master, see `hsync-client/p2p_server.py`) are **causal** ([ADR-0003](../docs/internal/adr/0003-tombstone-gossip.md)):
each entry carries `sha256`, `version_id`, `origin_cid`, the informational `ts`
and a `vclock` — the stored version clock for the path, merged and ticked by
the deleter. The merge between peers is decided by **causal dominance** of the
clocks, with a deterministic content-based tie-break (content hash, then
version id, then author cid) on true divergence. The deletion timestamp is
never consulted for decisions.

Consequences for the wire protocol:

- A receiving peer **must** validate each entry strictly: without a structurally
  valid `vclock` (non-negative int counters, valid cids, ≤ 256 entries) a marker
  is not a legal deletion and is dropped — it must never be loaded with a
  fabricated empty clock.
- A tombstone causally dominating the local version is positive proof the
  deletion descends from the common history: the deleting peer applies it
  unconditionally (the mass-deletion guard, ADR-0015, exempts these).
- An edit concurrent with (not dominated by) a tombstone resurrects the file:
  the re-created content wins and the tombstone is dropped by the new clock.
- Retransmission of stale markers is harmless: the causal merge keeps the
  dominant clock, so a peer that re-gossips an older entry cannot regress the
  store.

Every peer records its own deletion markers at deletion time — both when it is
serving as master and when it is running as a slave — so correctness never
depends on which role observed the removal nor on the transport being up at
that moment: a slave whose master is temporarily unreachable still records the
marker, and the next reconciliation deletes the stale remote copy on the master
instead of downloading it back. The client-side `delete_remote` action therefore
speaks both transports' DELETE contracts: form fields (`filename`, `cid`)
against the central server and query parameters (`path`, `is_dir`, `cid`)
against the p2p master (`hsync-client/hsync_client/transfer/upload.py::delete_file_remote`).

The tombstone **TTL (default 90 days) is a storage bound only**: correctness
never depends on pruning, because deletion decisions are causal. The
`causal-tombstone-scenarios.json` fixture (generated from the shared algorithm
and copied into the Android test resources) is replayed by the Python and
Android parity tests to guarantee both sides reach the same merge decisions.

## Event propagation and timing

Once roles are settled, file changes flow over the WSS event channel, but the
two directions are deliberately **asymmetric** because the master and the slaves
play different transport roles:

- **Master → slave (metadata push, near-instant).** The master watches its
  local bucket and, the moment a file is closed, broadcasts a `modified` event
  carrying only metadata (path, size, SHA-256) to every connected slave. Slaves
  then **pull** the bytes over HTTPS and verify them against the broadcast hash.
  The master never waits before broadcasting, so propagation is bounded only by
  network latency and the slave's download time.
- **Slave → master (byte push, guarded by a *hybrid* stability check).** A slave
  does not broadcast; it **uploads** the bytes to the master over HTTPS, which
  then re-broadcasts to the other peers. Before each upload the slave runs the
  file-stability guard (`is_file_stable`), which compares the file's size and
  mtime across a quiet interval. The length of that interval depends on **what
  triggered the upload**:
  - **Fast path (`on_closed` / `IN_CLOSE_WRITE`, Linux).** When the kernel
    reports that the writer closed the descriptor, the close itself already
    signals write completion, so the slave performs a single **short re-check**
    (`STABILITY_DELAY_ON_CLOSED` = 0.3 s) and uploads immediately. This brings
    slave→master propagation to **sub-second**, matching the near-instant
    master→slave path.
  - **Slow path (polling / `on_modified` fallback / non-Linux).** Without a
    close signal the slave falls back to the conservative guard
    (`STABILITY_DELAY`, default `FILE_STABILITY_INTERVAL_DEFAULT` = 5 s),
    polling size+mtime until they settle.

  The fast path also **degrades to the slow path** automatically: if the 0.3 s
  re-check still sees the file changing (e.g. a rapid multi-close or an NFS
  chunked write), the guard reverts to the bounded poll.

### Metadata-only changes (a bare `touch`)

A content-identical `touch` (only the mtime moved) is metadata that must still
converge. The touching side emits a `modified` event whose `version` carries the
effective vector clock (`_attach_effective_version`); the receiving side adopts
the mtime locally without transferring bytes (`update_file`). When no reference
has measured the clocks every replica advertises `corrected_mtime = 0`
(ADR-0054), so the corrected-time comparison cannot order the change: the
touching replica therefore mints a new *causal* version for the touch (its
self-record runs with `touch=True`), and a peer adopts it by vclock dominance.
One shared comparator decides every case (`_metadata_only_decision`): with
trusted clocks a non-comparable (equal/concurrent) version breaks the tie by the
caller's role, and with no measured clock the advertised raw mtime decides (the
greater value wins; a far-future value is rejected, never adopted) — clock-free
determinism that is the same on both replicas.

A p2p **slave** that touches a file pushes it with
`PATCH …/files/permissions`. That route carries the ADR-0023 *corrected*
`mtime`; when the slave has no measured clock it sends the `raw_mtime` field
instead, which the master applies verbatim (clamped). The central server exposes
the same `raw_mtime` field for the equivalent REST path. The master's own
watcher then re-broadcasts the `modified` event to the other slaves.

### Why the asymmetry is intentional

The guard lives on the **push** side to avoid uploading a half-written
("torn") file to the master, which is the single source of truth other peers
pull from. The pull side does not need it: the master only advertises a
closed-file's metadata, and the slave's download is checksum-verified against
that metadata, so a transient mismatch is simply re-synced by the next event. A
file that never stabilises within `MAX_WAIT_TIMEOUT` is **rescheduled** rather
than uploaded torn (bounded by `UPLOAD_MAX_RESCHEDULES`).

### Why trusting `on_closed` is safe

`IN_CLOSE_WRITE` is the same completion signal used by industry-standard tools
(lsyncd, Syncthing's watcher). The short re-check absorbs the few edge cases
where a close does not yet mean "done" (NFS, multi-writer rapid close,
non-atomic save-then-reopen). Integrity is then guaranteed **downstream** by the
server regardless of client-side timing: every upload is committed with an
atomic `replace()` and verified against its SHA-256, so a torn or mismatched
body is rejected and re-synced rather than persisted. This makes reducing the
client-side latency safe by construction.

### Latency

Slave-originated changes now propagate in **sub-second** time on Linux (the
common `on_closed` case), aligned with the near-instant master→slave path; the
conservative 5 s guard remains only for platforms/fallbacks without a close
signal.

### Load shedding (`Retry-After`)

The serving listener admits a bounded share of its workers per requesting
host, and a bounded request rate. A request over either limit is refused
before any work: `503` (in-flight share) or `429` (rate), both carrying a
`Retry-After` delay in seconds (`P2P_ADMISSION_RETRY_AFTER_S`,
`hsync_common.protocol.p2p`). A requester treats a refusal that names a
`Retry-After` as a **deferral**: it waits that long and re-sends without
counting the refusal as a failed attempt, within a bounded total time. A
refusal without `Retry-After` (for example a listener that is not serving
any role, during a master handover) is a failure that the requester retries
only within its normal attempt budget. Waiting on it is pointless.

## Security

The election above decides *who serves*; this section decides *who to trust*. The
trust decisions are the single source of truth in
`hsync_common.protocol.pairing`; persistence and I/O live in each client.

### Threat model

The p2p channel is designed for a **trusted network** — a home/office LAN, or a
group reached through a `rdv/1` rendezvous — and degrades safely on an
**untrusted network** (shared/public Wi-Fi):


- Discovery (mDNS/TXT on a LAN, or the rendezvous channel) is **unauthenticated**:
  any host can advertise any `cid`, `bucket` or flag. Discovery data is
  therefore a hint, never proof. The only exception is the rendezvous election
  advertisement of a client that holds a group key: it is ignored unless its
  `adv_mac` verifies, so a stranger on an open bucket cannot take the master
  role.
- The p2p transport is **HTTPS/WSS only**: there is no plain-HTTP path. A master
  serves over TLS and advertises its certificate fingerprint in `cert_fp`. TLS
  gives **confidentiality and integrity** against passive eavesdroppers, but the
  self-signed certificate **does not prove identity** — on its own it cannot
  distinguish the real master from an impostor that generated its own
  certificate. A peer that does not advertise both `https` and `cert_fp` is not a
  valid master and is refused (`[INSECURE MASTER]`).
- `HSYNC_P2P_KEY` is a shared, full-strength group key. A user-typed
  `HSYNC_P2P_PASSPHRASE` (at least 12 characters) is expanded to that key with
  scrypt (`n=2**16, r=8, p=2`, 64 MiB, one of the OWASP password-storage
  profiles; the salt names the bucket, so one passphrase gives unrelated keys in
  different buckets; `hsync_common/protocol/rdv_tokens.py::derive_group_key`)
  before use. The key itself **never travels**: both ends prove they hold it
  (see [Peer authentication](#peer-authentication)). It is shared, not per-peer.

Identity is therefore established by **Trust On First Use (TOFU)** pinning.
Mutation authorization uses the shared key, or an explicit dangerous keyless
write opt-in on both the writing client and the master.

### Master identity (persistent)

A peer's identity is **persistent**, not per-session: each installation owns a
device identity (Syncthing-style) — a stable 21-character device ID plus the
p2p keypair — stored in the device directory (`~/.local/state/hsync/device`,
overridable via `HSYNC_DEVICE_DIR`). The device ID is advertised as the mDNS
`cid` and
anchors the TOFU pin (`(cid, bucket)`), so a restarted master is recognised by
its peers instead of being silently re-pinned, and a rotated keypair (deleted
`*.pem` files with the device ID kept) triggers `[FINGERPRINT CHANGED]` as
intended. The certificate is ECDSA P-256, self-signed, and valid for 20 years —
validity is an operational convenience only, since trust comes from the pinned
fingerprint rather than chain/date validation.

The private key is written as an **unencrypted PKCS#8** PEM, protected solely by
filesystem permissions: the key file is `0o600` inside a `0o700` directory. Each
file is written atomically through a temporary file that carries its final mode
from creation (`hsync_common/ssl_utils.py::write_pem_keypair`), so the key is
never readable by others, not even while it is written. There is no key
password.

### Peer authentication

With a key, TOFU is not enough on its own: before a peer is pinned, counted as
an election candidate or sent anything, both ends prove they hold the key
(`hsync_common/protocol/peer_auth.py`). The requester runs two HTTPS calls on a
connection pinned to the certificate fingerprint it was given:

1. `POST /api/v1/auth/challenge` `{protocol_version, cid, client_nonce}` →
   `{protocol_version, cid, server_nonce, state, proof}`. `state` is the serving
   peer's election input (`server_ready`, `epoch`, `prefer_master`,
   `never_master`, `inbound`, `sync_direction`). The requester verifies `proof`
   over the fingerprint of that very connection.
2. `POST /api/v1/auth/session`
   `{protocol_version, cid, client_nonce, server_nonce, proof}` →
   `{protocol_version, session_token}`.

```text
auth_key = HMAC-SHA256(group_key, "p2p/3-peer-auth")
proof    = hex(HMAC-SHA256(auth_key, transcript))
```

The transcript is a sequence of fields, each prefixed by its 4-byte big-endian
length (`ffffffff` for an absent group, distinct from an empty one): protocol
version, role (`server` or `client`), both nonces (32 bytes), bucket, group,
server CID, client CID and the SHA-256 digest of the serving certificate. The
server transcript is followed by the election state: four flag bytes
(`server_ready`, `prefer_master`, `never_master`, `inbound`), then the epoch (8
bytes) and `sync_direction`, both length-prefixed. Vectors:
`hsync_common/protocol/fixtures/p2p-peer-auth.json`.

A proof relayed from another device names that device's certificate and
verifies nowhere else. A challenge is good once, for 30 s. The session token is
32 random bytes bound to the requester's CID and to the listener that issued it:
it is sent as `Authorization: Bearer <session_token>` with `X-Client-Id`, and a
`cid` query parameter must match it. It expires after 12 h without a request or
a WebSocket using it, and ends when the serving role is retired; the requester
then authenticates again. Both routes answer `404` on a keyless listener, `429`
to a caller that keeps failing and `413` to a body over 2048 bytes.

**Election.** With a key, a remote peer counts in the election only once this
node has connected to it and verified its proof, with the election state of that
proof rather than the advertised one. A node holds back its own claim for at
most 10 s while the first proof is sought, so an advertiser that cannot prove
the key neither takes the role nor stalls the group. Two nodes that cannot
connect to each other may both serve until they can. No value derived from the
passphrase is published in discovery records other than the rendezvous
`adv_mac`, which is keyed with the derived key.

**Peer sources.** A peer-download source is authenticated the same way. Its pin
lives in a store of its own (`<pin file stem>_sources.json`), so it never
becomes a trusted master; a pin of the master store that does not match refuses
it. The master names the source and supplies the hash its content is checked
against, so a first-seen source needs no confirmation of its own; under `strict`
only devices pinned in the master store are used.

**Admission.** A serving peer bounds WebSocket sessions (128 overall, 8 per
caller, 32 keyless) and the greeting size (4096 bytes).

**Residual risk.** The serving peer proves first, so whoever can connect to a
listener obtains material to test passphrase guesses offline. scrypt makes each
guess cost 64 MiB and the group secret's strength bounds the rest: use a random
64-character key, or a long passphrase of unrelated words.

### Certificate pinning (TOFU)

The first `cert_fp` seen for a `(cid, bucket)` is pinned (client store:
`hsync_client.trust.pinning.PinStore`, outside the synced bucket and overridable via
`HSYNC_P2P_PIN_FILE`). Because the transport is HTTPS-only, every master sighting
carries a fingerprint; a missing one is a contract violation and `evaluate_pin`
raises. `evaluate_pin` classifies every (present) later sighting:

| Decision | Meaning | Client behaviour |
|---|---|---|
| `trusted` | first sighting | pin it and proceed |
| `matched` | equals the pin | proceed |
| `changed` | differs from the pin | **refuse** to connect; emit `fingerprint_changed` |

A `changed` fingerprint is treated as a possible man-in-the-middle: the client
logs a parsable `[FINGERPRINT CHANGED]` line, emits the structured event, and
stays in discovery instead of connecting. Re-trusting a legitimately rotated
certificate requires removing the stale pin out of band.

The pin is enforced **at the connection level**, on the very TLS connection that
carries the data, with no separate probe (which would leave a TOCTOU window):

- **REST (`requests`/`urllib3`)** — `FingerprintHTTPAdapter` mounts the pinned
  fingerprint via urllib3's `assert_fingerprint`, so the handshake itself fails if
  the peer certificate does not match. The chain and hostname are intentionally
  not validated: trust is the pinned fingerprint alone.
- **WebSocket (WSS)** — after the handshake completes,
  `verify_peer_cert_fingerprint` checks the live connection's peer certificate
  (`getpeercert(binary_form=True)`) against the pin before any data is exchanged.

### P2P mutation authorization (ADR-0029)

Because a self-signed transport does not authorize mutation, p2p writes fail
closed independently of whether the invocation is interactive:

- When a p2p key is configured, every request requires a session
  (see [Peer authentication](#peer-authentication)). The keyless-write
  setting is ignored and cannot bypass the key.
- With no configured key, mutation is rejected by default. Read endpoints,
  health/time, source lookup, inventory publication, and seeder downloads remain
  available.
- With no configured key, mutation is allowed only when the master explicitly
  enables unauthenticated writes. A write-capable client must independently opt
  in before emitting such a request; its setting cannot override the master.

`p2p_write_requires_key(sync_direction,
allow_unauthenticated_writes=...)` is the canonical client-side rule. It returns
true for `bidirectional` and `upload-only` unless the explicit opt-in is set.
`download-only` never writes and therefore does not require the key.

When a write would have neither a key nor the explicit opt-in, the client logs
`[AUTH REQUIRED]`, emits the `auth_required` event, and exits before sync. The
master independently returns 403 for no-key mutation unless its own dangerous
opt-in is enabled. Upload, delete, rename, permission update, delta apply, and
tombstone mutation all use this same matrix.

### P2P master trust policy (ADR-0040)

TOFU trusts a peer's *first* certificate automatically, which is convenient on a
trusted network but assumes no attacker was already present at first sighting.
The p2p master therefore follows the same SSH-style policy as the rendezvous and the
sync server (`TrustPolicy`, ADR-0036), resolved by
`resolve_self_signed_policy` from `--p2p-trust` > `HSYNC_P2P_TRUST` >
`DEFAULT_SELF_SIGNED_POLICY` (`ask`):

| Policy | First sighting | Later sightings |
|---|---|---|
| `ask` (default) | prompt the operator; fail closed without one | proceed if it matches, refuse a change |
| `accept-new` | pin it silently (TOFU) | proceed if it matches, refuse a change |
| `strict` | refuse until the fingerprint is pinned out of band | proceed if it matches, refuse a change |

`evaluate_tls_trust(policy, stored, observed)` is the canonical rule — the same
pure function the Android mirror replays from the shared fixture. `chain` and
`none` are rejected for this transport: they never pin, which would disable the
master identity check entirely.

Under `ask` the client renders an SSH-style prompt on an interactive terminal and
otherwise emits `pairing_needed` and stays in discovery without connecting; the
desktop and Android raise their own confirmation dialog. The operator confirms the
peer's fingerprint out of band and pins it with
`hsync trust peer add DEVICE_ID sha256:FINGERPRINT --bucket BUCKET_NAME`, after
which the normal pin table applies. `strict` is the unattended equivalent: the
same refusal, without a prompt.

This policy authenticates the master **towards this device**. It does not
authorize devices that connect to a master: that remains the shared key's job
(ADR-0029).

### Security events

Security state is surfaced on the structured channel rather than by
scraping log wording: `fingerprint_changed` (pin mismatch, connection refused),
`auth_required` (write lacks a key and the explicit keyless-write opt-in), and
`pairing_needed` (strict pairing: a first-seen certificate awaiting out-of-band
confirmation).

### CID format enforcement

Every client-ID received from a remote peer (WebSocket auth/hello message, HTTP
query parameter `?cid=`, delta token metadata) **MUST** pass `is_valid_cid()`
(`hsync_common.ids`, pattern `^[A-Za-z0-9]{21}$`, `fullmatch`) before
it is trusted for log lines, echo suppression, or event attribution.  A CID that
fails validation is rejected at the transport level (WebSocket close / HTTP 4xx)
rather than silently falling back to `"unknown"`.  This prevents log injection
and ensures every CID-bearing log line is safe to parse.

The `fullmatch` (vs `match`) guarantee means a trailing `\n` or any other
character outside the alphanumeric set causes rejection, closing the
newline-injection vector documented in the `CID_PATTERN` docstring.
