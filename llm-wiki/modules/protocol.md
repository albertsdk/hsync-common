# HSYNC Common Library — `protocol/` package

Versioned wire contract + generators. This is the SSOT; never redefine these
constants in consumers.

## handshake.py — versions, capabilities, WS + p2p-WSS auth

| Symbol | Location | Purpose |
| ------ | -------- | ------- |
| `PROTOCOL_VERSION_REST/WS/P2P` | `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST` | `api/1`, `ws/1`, `p2p/2` |
| `Capability` (StrEnum) | `hsync_common/protocol/handshake.py::Capability` | feature tokens; `ALL_CAPABILITIES` `hsync_common/protocol/handshake.py::ALL_CAPABILITIES`; includes `delta`, `vector_clocks`, `index` (publishes a read-only inventory), p2p `peer_download`
(serves blocks, ADR-0028) and `readonly_permissions` (lossy host: only the owner-write bit
is representable, so permission-only comparisons project onto it) |
| `encode_capabilities` / `decode_capabilities` | `hsync_common/protocol/handshake.py::encode_capabilities` | tokens ⇄ enum set |
| `WsAuthRequest` / `WsAuthResponse` TypedDicts | `hsync_common/protocol/handshake.py::WsAuthRequest` | WS auth frames |
| `WsPresenceFrame` / `build_ws_presence` | `hsync_common/protocol/handshake.py::WsPresenceFrame` | server → client presence frame (connected/total) |
| `build_ws_auth_request` | `hsync_common/protocol/handshake.py::build_ws_auth_request` | client/android → server (protocol_version, app_version, capabilities, token) |
| `build_ws_auth_ok` / `build_ws_auth_error` | `hsync_common/protocol/handshake.py::build_ws_auth_ok` | server → client (ok lists server caps; error carries client_protocol_version) |
| `P2PAuthRequiredFrame` / `P2PAuthFrame` / `P2PAuthResultFrame` / `P2PHelloFrame` | `hsync_common/protocol/handshake.py::P2PAuthRequiredFrame` | p2p master⇄slave handshake TypedDicts (ADR-0024) |
| `build_p2p_auth_required` / `build_p2p_auth` / `build_p2p_auth_ok` / `build_p2p_auth_failed` / `build_p2p_hello` | `hsync_common/protocol/handshake.py::build_p2p_auth_required` | p2p-WSS frame builders: greeting, auth frame (+token/cid), ok/failed replies, hello (both directions) |

Strict policy: a protocol-version mismatch is a **hard fail** (server replies
error / 426; peers disconnect / auth refused). Capabilities are feature flags
within a version — intersection semantics, never cross-version negotiation
(ADR-0024).

## rendezvous.py — `rdv/1` wire contract (ADR-0032, ADR-0033)

The `rdv/1` frames are defined once, here, as strict pydantic models, and both
ends of the wire use them: `hsync-client` builds requests and parses replies,
the `hsync-rendezvous` daemon parses requests and serializes replies.
`hsync-rendezvous/protocol-spec/rdv-1.md` specifies the semantics (sessions,
authorization, rate limits, relay); everything else conforms to the generated
schema and vectors below (ADR-0033).

- Typing rules (`hsync_common/protocol/rendezvous.py::_WireModel`):
  `strict=True` (no coercion: `1` is not `true`, `"5"` is not `5`),
  `extra="forbid"`, `frozen=True`. `null` is accepted only by a field declared
  `X | None`, where it means absent; clients omit absent values
  (`model_dump_json(exclude_none=True)`), the node emits them as `null`.
- Frames: requests `RdvRegister` / `RdvRefresh` / `RdvLeave` / `RdvQuery` /
  `RdvRelayListen` / `RdvRelayPing` / `RdvRelayConnect` / `RdvRelayAttach`,
  dispatched on `type` by `RDV_FRAME_ADAPTER`
  (`hsync_common/protocol/rendezvous.py::RDV_FRAME_ADAPTER`); replies `RdvAck` /
  `RdvResponse` / `RdvRelayListening` / `RdvRelayIncoming` / `RdvRelayOk` /
  `RdvRelayError` via `RDV_REPLY_ADAPTER`
  (`hsync_common/protocol/rendezvous.py::RDV_REPLY_ADAPTER`). `protocol_version`
  and `type` are required on every frame; `RdvResponse` enforces
  `count == len(peers)`.
- Refusal codes: `RdvQueryError` (`response.error`: `token_required` /
  `rate_limited` / `overloaded`) and `RdvError` (`relay_error.error`: the same
  codes plus `relay_unavailable`).
- `RdvPeer` (`hsync_common/protocol/rendezvous.py::RdvPeer`) requires every
  relayed field except the nullable `group` / `adv_mac`: a relayed peer always
  carries the full election advertisement. Its `endpoints` is the peer's
  candidate list as the node relays it (an endpoint-less peer carries `[]` and
  `reachable=false`), so the client can prefer a host/LAN candidate over the
  NATed public one.
- Field types: `Cid` (`hsync_common/ids.py::CID_PATTERN`), `BucketName`
  (`hsync_common/path_validation.py::BUCKET_NAME_PATTERN`), `Group` (1..128),
  `BucketToken` / `AdvMac` / `RelayId` (lowercase hex), `EndpointHost`
  (`hsync_common/endpoint.py::is_valid_endpoint_host`: an IP literal or LDH name
  a third party can dial), `CertificateFingerprint`
  (`hsync_common/protocol/pairing.py::parse_fingerprint`: a full SHA-256
  digest). Bounds: `CAPACITY_MAX`, `CONNECTED_MAX`, `QUERY_LIMIT_DEFAULT` /
  `QUERY_LIMIT_MAX` and `hsync_common/protocol/p2p.py::EPOCH_MAX`.
  `SyncDirection` is the `hsync_common/protocol/pairing.py::SYNC_DIRECTIONS`
  vocabulary (pinned by a test).
- `PROTOCOL_VERSION_RDV`, `RDV_ALPN`, `RDV_IDLE_TIMEOUT`, `RELAY_ID_LEN`; the
  default listener port is `hsync_common/constants.py::RDV_DEFAULT_PORT`
  (consumers: hsync-rendezvous CLI `--port` default and hsync-client bare-host
  default).
- `build_rdv_schema` (`hsync_common/protocol/rendezvous.py::build_rdv_schema`)
  generates the committed JSON Schema (`RDV_SCHEMA_PATH`); grammars that are not
  regular expressions (`endpoints[].host`, `cert_fp`) carry their rule as a
  field description.

### rdv_tokens.py — tokens and the advertisement MAC

- `derive_bucket_token` (`hsync_common/protocol/rdv_tokens.py::derive_bucket_token`,
  `HMAC-SHA256(key, "rdv/1-token"||node_fp||bucket)`, bound to the node
  certificate fingerprint normalized via `parse_fingerprint`; `ValueError` on a
  malformed fingerprint), `is_valid_bucket_token`, `constant_time_equals`,
  `verify_bucket_token`. Consumers: the client (token on demand) and the daemon
  (authorization).
- Advertisement MAC (ADR-0066): `advertisement_mac` / `verify_advertisement_mac`
  / `is_valid_advertisement_mac` (`hsync_common/protocol/rdv_tokens.py::advertisement_mac`)
  bind the election advertisement to `cid`/`bucket`/`group`/normalized
  `cert_fp` under the group key (domain `rdv/1-adv`, length-prefixed fields,
  `None` group distinct from `""`). The client signs and verifies; the daemon
  only shape-checks `adv_mac` (the `AdvMac` field type).
- `MIN_GROUP_KEY_CHARS` / `validate_group_key` are the key-strength floor both
  ends enforce (the group key is the token's only entropy). A user-typed
  passphrase goes through `validate_group_passphrase` / `derive_group_key`
  (scrypt with the cost in `hsync_common/protocol/rdv_tokens.py::_GROUP_KEY_N`
  / `::_GROUP_KEY_P`, fixed salt `hsync-p2p-group-key/v1`, at least 12 chars)
  and is materialised as the same 64-hex key; the Kotlin mirror is
  `hsync-android/app/src/main/java/com/hsync/android/util/GroupKey.kt::GroupKey`.

### peer_auth.py — peer tokens

- `derive_peer_token` (`hsync_common/protocol/peer_auth.py::derive_peer_token`,
  `HMAC-SHA256(group_key, "p2p/2-peer-token"||receiver cert fingerprint)`,
  fingerprint normalized via `parse_fingerprint`; `ValueError` on a malformed
  fingerprint) is the only credential a peer presents: REST `Authorization:
  Bearer` (`::peer_bearer`) and the WSS `auth` frame `token`. The receiver
  checks it against its own certificate with `verify_peer_token` (constant
  time); `is_valid_peer_token` is the shape check and the schema pattern. The
  group key never travels, and a token captured by an impostor is valid only
  for the impostor's own certificate. Vectors: the `p2p-peer-token` fixture;
  Kotlin mirror `hsync-android/app/src/main/java/com/hsync/android/util/PeerToken.kt::PeerToken`.

### rdv_fixtures.py — conformance vectors

- `build_rdv_fixtures` (`hsync_common/protocol/rdv_fixtures.py::build_rdv_fixtures`)
  builds the `rendezvous-*` golden fixtures: one valid frame per frame type
  (each validated through its adapter while it is built), the
  `rendezvous-invalid-frames` vectors (each a valid frame with one mutation,
  tagged `request`/`reply`; the builder fails if the models accept one) and the
  `rendezvous-fingerprint` parse/match scenarios. `REGISTER_ADVERTISEMENT` /
  `FIXTURE_ADV_KEY` are shared with the `p2p-rendezvous-adv-mac` vectors.
- `scripts/sync_protocol_mirrors.py` copies the `rendezvous-*` fixtures and the
  schema into `hsync-rendezvous` (`RENDEZVOUS_FIXTURES_DIR`,
  `RENDEZVOUS_SCHEMA_MIRROR_PATH`), where the language-neutral black-box suite
  replays them against any node implementation.
- Consumers: `hsync-client` (rdv rendezvous plan, data relay), `hsync-rendezvous`
  (the node), the Android parity tests (fixtures only).

## capabilities.py — `--capabilities-json` document

- `CAPABILITIES_SCHEMA_VERSION = 1` (`hsync_common/protocol/capabilities.py::CAPABILITIES_SCHEMA_VERSION`); the desktop accepts
  only this version.
- `ProtocolVersions` (`hsync_common/protocol/capabilities.py::ProtocolVersions`) carries `rest`, `ws`, `p2p`, `rdv`;
  `CapabilitiesDoc` (`hsync_common/protocol/capabilities.py::CapabilitiesDoc`) is the document TypedDict.
- `build_capabilities` (`hsync_common/protocol/capabilities.py::build_capabilities`) aggregates the supported subcommands, the
  per-subcommand CLI option flags, the protocol versions and the events schema
  version.
- `parse_capabilities` (`hsync_common/protocol/capabilities.py::parse_capabilities`) accepts only the current schema version and rejects missing keys
  **and** wrong field types (`_field_types_valid` `hsync_common/protocol/capabilities.py::_field_types_valid`; the document crosses a
  process boundary, so a malformed `subcommands`/`cli_options`/`capabilities`
  must be refused, not mis-parsed).
- `supports_cli_option` (`hsync_common/protocol/capabilities.py::supports_cli_option`, scoped to one subcommand or on the union of
  all) and `supports_subcommand` (`hsync_common/protocol/capabilities.py::supports_subcommand`) back the desktop gating. Emitted by
  the client `--capabilities-json` global flag, consumed by desktop to
  enable/disable controls.

## events.py — UI/telemetry event stream

- `EVENTS_SCHEMA_VERSION` (`hsync_common/protocol/events.py::EVENTS_SCHEMA_VERSION`): the only
  accepted envelope version; `hsync_common/protocol/events.py::parse_event_line`
  rejects any other outright.
- `UiEventName` StrEnum (`hsync_common/protocol/events.py::UiEventName`) — the structured events emitted by the
  client and consumed by desktop/android (incl. `sync_paused`,
  `transfer_failed`, `transfer_deferred`, `fingerprint_changed`, `auth_required`,
  `pairing_needed`, `duplicate_identity`, `security_rejected`, `rendezvous`,
  `no_master`, `no_peers`,
  `comparison_end(outcome=awaiting_inventory|no_comparable_devices)`, `folder_size`, `ready`).
- A transfer attempt has three terminal outcomes, and the event names the one that
  happened: `transfer` (committed), `transfer_failed` (gave up) and
  `transfer_deferred` (the source no longer holds the version its listing
  described, so the path is retried in a scheduled window). `transfer_deferred`
  carries `attempts` and `retry_in` (seconds) as required fields
  (`hsync_common/protocol/events.py::_REQUIRED_PAYLOAD`), because the streak and
  the wait are the client's facts — a front-end states them instead of inferring
  them from the clock.
- `ConnectionErrorCode` StrEnum (`hsync_common/protocol/events.py::ConnectionErrorCode`) — the
  stable transport-failure cause attached to an `error` event with
  `reason="connection"` (`dns|refused|timeout|tls|unreachable|proxy|unknown`), optional
  `code` on `UiEventDict` (`hsync_common/protocol/events.py::UiEventDict`). Additive: an
  older reader ignores it, and a missing code means the reader falls back to its generic
  reason.
- One fact per event (ADR 0050): `status` carries the link state only
  (`disconnected|connecting|connected|waiting|error`) and `activity` the
  data-movement phase (`syncing|idle`), each published by a single funnel in the
  client (`hsync_client/telemetry/events.py::set_link_status` and
  `hsync_client/telemetry/events.py::begin_activity` / `hsync_client/telemetry/events.py::end_activity`),
  so a cycle running on a live link leaves the link `connected`.
- `ready` marks the end of startup validation: the client emits it once, after
  every fatal configuration check and before its run loop. A consumer treats an
  exit before it as a **startup failure** (the Desktop engine's safety net), and
  the client emits `error` with `reason="startup"` for a known fatal startup
  error before exiting.
- `no_peers` is emitted by the client when a p2p one-shot aborts because no peer
  was discovered (`P2P_NO_PEER`).
- `temporary_host_ready` (`hsync_common/protocol/events.py::UiEventName.temporary_host_ready`)
  is emitted by a temporary-share creator once its serving stack is live. It
  carries `cid` and `fingerprint` (the serving certificate) and is the only
  signal a front-end may use to publish an invite; it is distinct from `ready`,
  which only marks the end of startup validation.
- `comparison_end(outcome=awaiting_inventory|no_comparable_devices)` is emitted by a serving master when it cannot classify its share
  yet: `reason="no_device"` (nothing connected) or `reason="awaiting_inventory"`
  (a device is connected but has not published its inventory). It is never a
  verdict on the files, and a consumer shows a waiting/unknown state.
- `comparison_start` / `comparison_end` (`hsync_common/protocol/events.py::UiEventName.comparison_start`)
  bracket the comparison **this front-end asked for**: only `comparison_end`
  satisfies the confirmation state that leads to a sync request.
- `comparison_start` / `comparison_end`
  (`hsync_common/protocol/events.py::UiEventName.comparison_start`) bracket a **serving
  device's** classification pass — emitted around every pass of
  `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus.run_now`, whatever
  triggered the pass. They are the serving-side counterpart of the preview
  pair: a consumer renders a comparison in progress on either start and settles
  its summary on either end, but a pass never confirms a pending sync.
- `sync_plan_start` / `sync_plan_end`
  (`hsync_common/protocol/events.py::UiEventName.sync_plan_start`) bracket the
  **transfer queue of an applied cycle**, emitted by
  `hsync-client/hsync_client/sync/cycle.py::sync` once the plan is final and before the
  first transfer. They exist so a cycle with no preview (periodic resync,
  reconnect catch-up, one-shot) still lists its `to_download`/`to_upload` rows at
  plan time. They announce transfers only: deletes, renames and empty directories
  are applied inline with their own events, and the full action plan stays the
  preview contract. Like a serving pass, this pair never confirms a pending sync.
- `device_status` (`hsync_common/protocol/events.py::UiEventName.device_status`) is emitted
  inside that bracket, one row per live device: `held` (identities it published),
  `pending_here` (its identities the share lacks) and `pending_there` (share
  identities it does not hold). It lets a consumer report the **worst device**
  instead of a union that hides which device lags (ADR 0042).
- `file_status` carries `holders` / `devices` (live devices holding the identity
  out of the devices compared) and `synced_at`: the moment this device last
  agreed on the path's shared version (epoch seconds, `0` when the causal state
  holds no agreement yet), read through
  `hsync-client/hsync_client/state/sync_state.py::synced_at_for_relpath`. It is a
  required field of that event
  (`hsync_common/protocol/events.py::_REQUIRED_PAYLOAD`), so a front-end dates a
  row from the engine instead of its own clock. `comparison_end(outcome=awaiting_inventory|no_comparable_devices)` carries
  `devices` / `expected` while a connected device has not committed its inventory
  snapshot — a pass never classifies a partial group.
- `dir_status` (`hsync_common/protocol/events.py::UiEventName.dir_status`) reports a
  **directory’s own verdict**: `path` is the bucket-relative directory (no
  sentinel, no trailing slash) and `state` is `synced` / `to_upload` /
  `to_download` / `to_delete`. An empty directory travels as its internal
  `.hsynckeep` sentinel, which never reaches the stream (it is not user
  content): the verdict is derived from the sentinel identity the peer side
  holds, so it is the signal that names the directory a front-end renders.
  A marker only suggests emptiness (a copy creates the directory before its
  files), so the producer reports a directory only when it is empty on every
  side it can inspect — and never the bucket root. A consumer must not count it
  as a file (ADR 0049).
- `preview_skipped` (`reason="deletion_policy"`, `count`, `size`) and
  `preview_warning` / `sync_paused` (`reason`, `deletes`, `local`, `side`) carry
  the facts a confirmation cannot derive: deletions the policy dropped before
  they reached the stream, and a deletion plan the guard will pause (ADR 0043).
  `side` is `local` (deletions held on this device) or `remote` (deletions this
  device would send to the others); with `local` it is the guard's population of
  local files, with `remote` the tracked files whose removal was held.
- `warning` is the non-fatal counterpart of `error`: the run continues (a file
  watcher degraded to polling, a rendezvous unreachable), so a consumer must never
  treat it as a failure. It carries `message` (the publisher's **English
  diagnostic sentence**, logged by the consumer and never shown as UI text),
  `source` (`hsync_common/protocol/events.py::WarningSource`, a stable subsystem
  identifier the front-end keys its dedup and notification category on) and
  `reason` (`hsync_common/protocol/events.py::WarningReason`, the case class the
  consumer localizes). Both are required
  (`hsync_common/protocol/events.py::_REQUIRED_PAYLOAD`) and validated against
  the enums by `hsync_common/protocol/events.py::build_event`: a value outside
  the vocabulary is rejected at the publisher, because a front-end could only
  echo the English sentence for it. One cause per member — a condition with two
  different texts, or one reason reused for two causes, is a vocabulary defect
  to fix in the enum, not a detail to encode in `message`.
  `transient` marks a condition that heals itself (unreadable files recovered by
  the next scan, real-time events queued too fast, a file that kept changing):
  a consumer shows those as an ephemeral notice and never as a persistent
  problem. The structured facts the localized sentence needs travel beside the
  cause — optional `needed`/`limit` for a bounded resource (inotify watches, open
  descriptors), `path` (folder root, watched folder), `count` (invalid names,
  case collisions), `port` (a NAT mapping), `fingerprint` / `peer_cid` (a
  first-use identity) — as integers and paths, never inside the sentence. The
  client deduplicates the stream per `(source, message)` window before emitting,
  so a flapping condition cannot become a notification storm, which is why the
  message must not embed varying detail (paths, counters).
- `warning_cleared` is the other edge of `warning`: it carries the same `source`
  and says the condition that source reported no longer holds (the watcher was
  restored to inotify, an election gave the group a primary, the rendezvous
  answered again). A front-end keys its problems list on `source`, so this is
  what retracts the entry — without it a warning outlives the problem it
  described. Only the transition is published (the client tracks the standing
  sources), so a consumer never has to guard against a retraction that was never
  raised.
- Invariant: every `file_status` / `rename_status` burst is bracketed by exactly
  one of the three pairs (`preview_*`, `status_pass_*`, `sync_plan_*`), so no
  consumer has to infer the end of a burst (no quiet-period timers).
- `folder_size` carries `local_bytes` (files present on this device) and
  `total_bytes` (remote/master listing sizes plus local-only files pending
  upload). The client emits it once per distinct pair after fetching its
  listings; full-share runs only (scoped runs skip it), so a GUI can show the
  shared folder's size without a second disk walk.
- `rendezvous` carries `plan` (`mdns` | `mdns+rendezvous`) and, with the rendezvous plan,
  the `rendezvous` host: the client emits it once at `hsync p2p` startup so a GUI
  can surface the active rendezvous plan instead of silently degrading to mDNS.
  The payload is a flat optional-field object; `parse_event_line` ignores
  unknown event names.
- `progress` carries `file`, `transferred`, `total` and `op` (`download` |
  `upload`). The throttled progress of every in-flight transfer — received files
  included — reports that a file is not on disk yet. An applied cycle's plan row
  (`sync_plan_*`) is now the first source for a file's existence, `progress`
  confirms its transfer started, and progress stays the only source for live
  transfers that have no plan. Consumers must use `op` to decide the direction
  instead of assuming one.
- `UiEventDict` (`hsync_common/protocol/events.py::UiEventDict`) includes optional `source_cid` only for a
  successful verified peer-served full download; build/serialize/parse:
  `build_event` (`hsync_common/protocol/events.py::build_event`), `serialize_event` (`hsync_common/protocol/events.py::serialize_event`),
  `parse_event_line` (`hsync_common/protocol/events.py::parse_event_line`).

## p2p.py — p2p wire SSOT (master election + p2p-only paths)

- Realtime control-plane path: `P2P_WS_EVENTS_PATH` (`hsync_common/protocol/p2p.py::P2P_WS_EVENTS_PATH`) template and
  `p2p_ws_events_path(bucket, cid)` (`hsync_common/protocol/p2p.py::p2p_ws_events_path`); the master registers the
  template, the client builds the concrete path, and the Android mirror
  (`PeerDownloadContracts.kt`) matches it. The bucket prefix comes from
  `protocol.rest`.
- Departure close code: `P2P_WS_CLOSE_GOING_AWAY` (`hsync_common/protocol/p2p.py::P2P_WS_CLOSE_GOING_AWAY`)
  is the close a master sends its slaves when its process shuts down, so they
  elect the successor without waiting for the peer timeout (semantics in
  `docs/p2p-protocol.md`, *Failover timing*). Android mirror:
  `hsync-android/app/src/main/java/com/hsync/android/data/api/Protocol.kt::P2P_WS_CLOSE_GOING_AWAY`.
- Admission delay: `P2P_ADMISSION_RETRY_AFTER_S` (`hsync_common/protocol/p2p.py::P2P_ADMISSION_RETRY_AFTER_S`)
  is the `Retry-After` a serving listener sends on its 503/429 admission
  refusals; a requester treats it as a deferral (`docs/p2p-protocol.md`,
  *Load shedding*). Android mirror:
  `hsync-android/app/src/main/java/com/hsync/android/data/api/Protocol.kt::P2P_ADMISSION_RETRY_AFTER_S`.
- p2p-only endpoint `P2P_FILES_SOURCES_SUFFIX` (`hsync_common/protocol/p2p.py::P2P_FILES_SOURCES_SUFFIX`): source resolution
  has no hsync-server counterpart; its concrete path is built with
  `rest_bucket_path`.
- `ElectionCandidate` dataclass (`hsync_common/protocol/p2p.py::ElectionCandidate`).
- Ordering key `election_sort_key` (`hsync_common/protocol/p2p.py::election_sort_key`): `server_ready` →
  highest `epoch` (the leadership term) → `prefer_master` → `inbound` → bidirectional
  `sync_direction` → lowest `cid`. The term is a Lamport counter opened by
  `ElectionCandidate` producers when a node starts serving, so a partition heal keeps
  the newest mandate (ADR-0055); producers clamp it to `EPOCH_MAX`
  (`hsync_common/protocol/p2p.py::EPOCH_MAX`), the wire domain bound. SSOT ranking
  `rank_election_candidates` (`hsync_common/protocol/p2p.py::rank_election_candidates`) returns the full ranked list
  (never_master filtered out); `elect_master` (`hsync_common/protocol/p2p.py::elect_master`) is its
  winner-only projection; `SYNC_DIRECTION_BIDIRECTIONAL` (`hsync_common/protocol/p2p.py::SYNC_DIRECTION_BIDIRECTIONAL`).
  The full direction vocabulary is `SYNC_DIRECTIONS` (`hsync_common/protocol/pairing.py::SYNC_DIRECTIONS`,
  CLI/UI order), the one set the `rdv/1` validator, the client CLI/preview and the
  desktop settings/temporary-share code check against.
  No component reads a clock (ADR-0054): no candidate, TXT key or `rdv/1` field carries a timestamp.
- The client `hsync_client/p2p/peers.py` consumes `rank_election_candidates` for
  master, successor and the prefer_master conflict subset; android
  `Election.kt` mirrors the ordering; parity is pinned by the
  `p2p-election-scenarios` fixture.

## rest.py — REST surface SSOT (paths shared with hsync-server)

- `REST_API_PREFIX` (`hsync_common/protocol/rest.py::REST_API_PREFIX`), service paths (`REST_HEALTH_PATH`
  `hsync_common/protocol/rest.py::REST_HEALTH_PATH`,
  `REST_METRICS_PATH`, `REST_TIME_PATH`) and the admin surface.
- `REST_BUCKETS_PREFIX` (`hsync_common/protocol/rest.py::REST_BUCKETS_PREFIX`) plus the `REST_*_SUFFIX` constants
  (`hsync_common/protocol/rest.py::REST_BUCKETS_PREFIX`), with `rest_bucket_base` (`hsync_common/protocol/rest.py::rest_bucket_base`),
  `rest_bucket_path` (`hsync_common/protocol/rest.py::rest_bucket_path`),
  `rest_bucket_template` (`hsync_common/protocol/rest.py::rest_bucket_template`) and `rest_delta_data_path`
  (`hsync_common/protocol/rest.py::rest_delta_data_path`).
- Full-URL builders `rest_url` / `rest_health_url` / `rest_time_url` / `rest_buckets_url`
  (`hsync_common/protocol/rest.py::rest_url`) join a base URL with those canonical paths;
  `http_to_ws` (`hsync_common/protocol/rest.py::http_to_ws`) derives the events URL. Consumers:
  `hsync-client` (`main_logic`, `runtime_resolvers`, `timesync`, `config_build`, `p2p_handler`,
  `autotune`) never hand-write the paths.
- `REST_PATH_TEMPLATES` (`hsync_common/protocol/rest.py::REST_PATH_TEMPLATES`) is the whole named surface, compared
  **byte-for-byte** with the committed OpenAPI snapshot (`hsync_common/protocol/__init__.py::REST_OPENAPI_PATH`) by
  `tests/test_protocol_rest.py`; a server route change fails that test until
  this module is updated, so clients cannot drift.
- Consumers: `hsync-client` (server API requests, peer-download mirror), `hsync-server`
  (route registration) and the Android mirror (`PeerDownloadContracts.kt`).

## pairing.py — TOFU pin + p2p-key policy

- `PinDecision` StrEnum (`hsync_common/protocol/pairing.py::PinDecision`); `normalize_fingerprint`
  (`hsync_common/protocol/pairing.py::normalize_fingerprint`); `evaluate_pin` (`hsync_common/protocol/pairing.py::evaluate_pin`).
- Rendezvous trust primitives (ADR-0034): `parse_fingerprint` (`hsync_common/protocol/pairing.py::parse_fingerprint`)
  normalizes `sha256:<hex>` / bare hex to lowercase 64-char hex (rejects invalid),
  `fingerprint_matches` (`hsync_common/protocol/pairing.py::fingerprint_matches`) compares constant-time against a pin
  set.
  Consumers: `hsync-client` rendezvous pinning; future C/Android parity.
- P2P master trust is the `TrustPolicy` of the self-signed transports
  (`hsync_common/protocol/tls_trust.py::TrustPolicy`, ADR-0040): `evaluate_tls_trust`
  (`hsync_common/protocol/tls_trust.py::evaluate_tls_trust`) is the rule and
  `resolve_self_signed_policy` (`hsync_common/protocol/tls_trust.py::resolve_self_signed_policy`)
  resolves flag > env > `DEFAULT_SELF_SIGNED_POLICY` (`hsync_common/protocol/tls_trust.py::DEFAULT_SELF_SIGNED_POLICY`,
  `ask`), rejecting the non-pinning `chain`/`none`.
  `auto` (`hsync_common/protocol/tls_trust.py::TrustPolicy`, ADR-0041) is a
  meta-policy resolved by `resolve_auto_policy`
  (`hsync_common/protocol/tls_trust.py::resolve_auto_policy`): a stored pin wins
  (`strict`), else `chain` when the certificate is CA-valid, else `accept-new`
  (TOFU). `evaluate_tls_trust` refuses an unresolved `auto`.
- `is_write_direction` (`hsync_common/protocol/pairing.py::is_write_direction`) + `p2p_write_requires_key`
  (`hsync_common/protocol/pairing.py::p2p_write_requires_key`); write directions set `hsync_common/protocol/pairing.py::_WRITE_DIRECTIONS`. ADR-0029 makes every
  write-capable run require a key unless the explicit dangerous
  `allow_unauthenticated_writes` opt-in is set.

## cli_report.py — `hsync … --json` payloads consumed by a front-end

- The desktop never imports `hsync-client`: it reads the binary's `--json` output.
  These classes are that contract (client produces, front-end consumes), so a field
  rename cannot drift between the two processes.
- `ResetReport` (`hsync_common/protocol/cli_report.py::ResetReport`) —
  `hsync state reset --json`; `from_payload` tolerates a field the consumer does not
  read and rejects a payload carrying none of the known keys.
- `TrashListRow` (`hsync_common/protocol/cli_report.py::TrashListRow`) — one
  `hsync trash list --json` row: `from_record` builds it from a stored
  `TrashEntry` (`hsync_common/models/trash.py::TrashEntry`), `to_payload` is the
  exact wire shape, `from_payload` parses it back (a row without a path is `None`).
- `TrashAddReport` (`hsync_common/protocol/cli_report.py::TrashAddReport`) —
  `hsync trash add --json` (`added` + one `path`/`message` per refusal).
- `RestoreReport`, `RestoreAllReport`, `EmptyReport`
  (`hsync_common/protocol/cli_report.py::RestoreReport`) — `hsync trash restore|empty --json`;
  they keep the client's `restored`/`attempted` verdicts and the `problems` map.
- Consumers: `hsync-client` (serialises them; `hsync-client/hsync_client/cli/app.py`,
  `hsync-client/hsync_client/trash.py`, `hsync-client/hsync_client/state/reset.py`)
  and `hsync-desktop` (`hsync-desktop/hsync_desktop/engine/cli.py`).

## peer_download.py — strict p2p peer-download wire contract

- Payload TypedDicts cover batch source request/response candidates,
  snapshot/delta inventory entries and frames, and cumulative ACKs
  (`hsync_common/protocol/peer_download.py::validate_p2p_sources_request`).
- `validate_p2p_sources_request` / `validate_p2p_sources_response` and matching
  builders enforce exact keys, canonical normalized paths, lowercase hashes,
  CID/candidate uniqueness, IP-literal HTTPS endpoints, 500-file/8-candidate
  limits, and the 2 MiB compact-payload ceiling (`hsync_common/protocol/peer_download.py::validate_p2p_sources_request`).
- `validate_p2p_inventory_frame` / `validate_p2p_inventory_ack` and matching
  builders enforce mode-specific entries, non-boolean signed-64-bit counters,
  duplicate-path rejection, terminal empty snapshots, strict ACK reasons, and
  the shared 2 MiB/500-entry bounds (`hsync_common/protocol/peer_download.py::validate_p2p_inventory_frame`).

## transfer_progress.py — p2p delivery-progress frame

- The `file_progress` frame carries the **receiver's** delivered bytes for a
  transfer crossing the peer link, so a sender never renders the bytes it handed
  to its transport as if they had arrived
  (`hsync_common/protocol/transfer_progress.py::build_p2p_file_progress`,
  `validate_p2p_file_progress`; keys `type`, `file`, `transferred`, `total`,
  optional `transfer_id`). The upload request carries the uploader's attempt id
  as a form field, and a served download returns it as
  `P2P_TRANSFER_ID_HEADER`, so an echo addresses the exact activity row.
- It is **bidirectional** on `p2p/2`: `masterToSlave` carries the master's stored
  bytes for a peer's upload, `slaveToMaster` the slave's received bytes for a file
  the master is serving (`hsync_common/protocol/schemas.py::build_p2p_wss_schema`).
  `file` is a canonical bucket-relative path; the counts are non-negative wire
  integers and a known `total` bounds `transferred`.

## schemas.py — JSON-Schema builders (draft 2020-12)

- Dialect const `hsync_common/protocol/schemas.py::JSON_SCHEMA_DIALECT`; p2p TXT key sets
  `hsync_common/protocol/schemas.py::P2P_TXT_REQUIRED_KEYS`/`hsync_common/protocol/schemas.py::P2P_TXT_OPTIONAL_KEYS`/`hsync_common/protocol/schemas.py::P2P_TXT_KEYS` include the
  optional `peer_download` block-serving flag. Live seeder capacity is not a TXT
  fact: it travels on the authenticated handshake (ADR-0030), and the key is
  absent on a node that serves no blocks.
- `build_ws_schema` (`hsync_common/protocol/schemas.py::build_ws_schema`), `build_p2p_wss_schema` (`hsync_common/protocol/schemas.py::build_p2p_wss_schema`; pins
  auth/hello plus inventory/ACK and the bidirectional `file_progress` frame,
  ADR-0024/0028),
  `build_p2p_sources_schema` (`hsync_common/protocol/schemas.py::build_p2p_sources_schema`), and `build_p2p_txt_schema`
  (`hsync_common/protocol/schemas.py::build_p2p_txt_schema`) derive
  enums/objects and bounds from `handshake`, `peer_download`, `events`, and the
  `models/` types. Shared capabilities-array schema is `_capabilities_array`.

## fixtures.py — cross-language golden fixtures

- `build_fixtures` (`hsync_common/protocol/fixtures.py::build_fixtures`) assembles file-event, master/seeder p2p TXT,
  peer source request/response, inventory/ACK, election, pin/write-policy,
  pairing, group presence (`p2p-wss-presence`, `p2p-presence-bootstrap`),
  rendezvous advertisement-MAC and bucket-token vectors (`p2p-rendezvous-adv-mac`,
  `p2p-rendezvous-bucket-token`, key `FIXTURE_ADV_KEY`) and causal scenarios from the SSOT builders. The Kotlin suite replays the same
  presence fixtures.
- The **delta fixtures** (`delta-signatures`, `delta-instructions`,
  `delta-apply-metadata`) are generated by the real matching engine
  (`_delta_example`: 1 MB LCG base, 4 KB blocks, block 1 replaced) via
  `delta.signatures_for_data` + `find_matches`, so `sum(op.length) ==
  new_size` holds by construction and the apply-metadata keys are exactly
  `DeltaApplyMetadata.to_dict()` — no hand-written numbers. Pinned by
  `TestDeltaFixtureCoherence` in `test_protocol_fixtures.py`.
- Consumed by Python drift tests and copied into Android test resources for
  parity (`test_protocol_schemas.py`, android `ProtocolContractTest`).
- The **`trash-contract` fixture is not a wire message**: it is the sync-trash
  record/policy contract of ADR-0056, built by
  `build_trash_contract` (`hsync_common/models/trash.py::build_trash_contract`)
  from the layout names, the id patterns, the defaults, the restore vocabulary
  and one computed verdict per case of `is_safe_relpath` /
  `parse_trash_entry`, plus `prune_cases`: whole sweep scenarios whose verdicts
  come from `plan_trash_sweep` (`hsync_common/models/trash.py::plan_trash_sweep`),
  each carrying the unusable entry directories a sweep must discard
  (`broken`/`discarded`, with the kinds named by the fixture's `broken_kinds`:
  a missing record, a missing payload, a payload of the wrong size).
  It is what makes the Android store's constants, parsers and sweep fail a test
  when they drift (`TrashContractParityTest`), and the client pins the same
  values in `hsync-client/tests/test_trash_contract.py` (which replays the sweep
  scenarios through `prune_store`); the fixture is covered by the same
  drift/mirror assertions as the frames.

## __init__.py — paths & (de)serialization

- Artifact path constants: `REST_OPENAPI_PATH` (`hsync_common/protocol/__init__.py::REST_OPENAPI_PATH`),
  `WS_SCHEMA_PATH` (`hsync_common/protocol/__init__.py::WS_SCHEMA_PATH`),
  `P2P_TXT_SCHEMA_PATH` (`hsync_common/protocol/__init__.py::P2P_TXT_SCHEMA_PATH`),
  `P2P_WSS_SCHEMA_PATH` (`hsync_common/protocol/__init__.py::P2P_WSS_SCHEMA_PATH`),
  `P2P_SOURCES_SCHEMA_PATH` (`hsync_common/protocol/__init__.py::P2P_SOURCES_SCHEMA_PATH`),
  `RDV_SCHEMA_PATH` (`hsync_common/protocol/__init__.py::RDV_SCHEMA_PATH`),
  `FIXTURES_DIR` (`hsync_common/protocol/__init__.py::FIXTURES_DIR`),
  `RENDEZVOUS_FIXTURES_DIR` (`hsync_common/protocol/__init__.py::RENDEZVOUS_FIXTURES_DIR`),
  `RENDEZVOUS_SCHEMA_MIRROR_PATH` (`hsync_common/protocol/__init__.py::RENDEZVOUS_SCHEMA_MIRROR_PATH`),
  `ANDROID_FIXTURES_DIR` (`hsync_common/protocol/__init__.py::ANDROID_FIXTURES_DIR`).
- Canonical dump/load: `dump_contract`/`load_contract` (`hsync_common/protocol/__init__.py::dump_contract`),
  with `dump_openapi` (`hsync_common/protocol/__init__.py::dump_openapi`) reusing them.

## Change checklist

Editing any of the above ⇒ rerun `scripts/export_protocol_schemas.py`
(+ `hsync-server/scripts/export_openapi.py` for REST), regenerate fixtures, and confirm
`tests/test_protocol_schemas.py` / `test_capabilities.py` stay green. Update the
Kotlin mirrors (`Protocol.kt`, `Election.kt`, `Pairing.kt`) in the same change.

A **release bump** touches the same artifact: the REST snapshot's `info.version`
*is* `hsync_common/constants.py::HSYNC_VERSION`. `scripts/dev/bump-python-version.sh`
stamps it directly — a version-only bump changes nothing else in the snapshot, so
re-running the generator is unnecessary — and re-checks the file at the end.
`hsync-server/scripts/export_openapi.py` stays the only way to regenerate the
snapshot after an **API** change, and
`tests/test_protocol_rest.py::TestRestSnapshotVersion` plus
`tests/test_openapi_contract.py` keep the two in step.

> Decision rationale (versioning, election, tombstones, conflict model):
> [../decisions.md](../decisions.md) → `../../docs/internal/adr/`.
