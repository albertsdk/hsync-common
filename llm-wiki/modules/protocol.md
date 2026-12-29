# HSYNC Common Library — `protocol/` package

Versioned wire contract + the generators that publish it. This is the SSOT:
consumers never redefine these constants.

## Map

| Component | Entry point | Role |
| --- | --- | --- |
| handshake | `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST`, `::Capability`, `::build_ws_auth_request`, `::build_p2p_auth_required` | versions, capability tokens, WS auth + presence frames, p2p-WSS handshake frames |
| rendezvous | `hsync_common/protocol/rendezvous.py::RDV_FRAME_ADAPTER`, `::build_rdv_schema` | `rdv/1` strict pydantic frames |
| rdv tokens | `hsync_common/protocol/rdv_tokens.py::derive_bucket_token`, `::advertisement_mac` | bucket token + advertisement MAC |
| rdv fixtures | `hsync_common/protocol/rdv_fixtures.py::build_rdv_fixtures` | conformance vectors |
| capabilities | `hsync_common/protocol/capabilities.py::build_capabilities`, `::parse_capabilities` | `--capabilities-json` document |
| events | `hsync_common/protocol/events.py::UiEventName`, `::build_event`, `::parse_event_line` | UI/telemetry event stream |
| p2p | `hsync_common/protocol/p2p.py::election_sort_key`, `::rank_election_candidates`, `::elect_master` | election + p2p-only paths/codes |
| rest | `hsync_common/protocol/rest.py::REST_PATH_TEMPLATES`, `::rest_bucket_path` | REST path SSOT shared with the server |
| pairing / trust | `hsync_common/protocol/pairing.py::evaluate_pin`, `hsync_common/protocol/tls_trust.py::evaluate_tls_trust` | TOFU pin, p2p-key policy, trust policies |
| cli report | `hsync_common/protocol/cli_report.py::ResetReport` | `hsync … --json` payloads the desktop reads |
| peer download | `hsync_common/protocol/peer_download.py::validate_p2p_sources_request` | strict sources/inventory/ACK wire contract |
| progress | `hsync_common/protocol/transfer_progress.py::build_p2p_file_progress` | p2p delivery-progress frame |
| schemas | `hsync_common/protocol/schemas.py::build_ws_schema`, `::build_p2p_wss_schema` | JSON Schema builders (draft 2020-12) |
| fixtures | `hsync_common/protocol/fixtures.py::build_fixtures` | cross-language golden fixtures |
| paths | `hsync_common/protocol/__init__.py::dump_contract` | artifact path constants + canonical dump/load |

## Invariants & gotchas

### Versions & handshake
- A protocol-version mismatch is a **hard fail** (server error/426; peers
  disconnect). Capabilities are feature flags *within* a version — intersection
  semantics, never cross-version negotiation (ADR-0024).
- `readonly_permissions` (lossy host: only the owner-write bit is representable)
  and `index`/`peer_download` are capability tokens; the member list is
  `Capability` / `ALL_CAPABILITIES`.

### `rdv/1` (ADR-0033)
- Frames are defined once, here, and used by both `hsync-client` and the
  `hsync-rendezvous` daemon; `hsync-rendezvous/protocol-spec/rdv-1.md` holds the
  semantics.
- `hsync_common/protocol/rendezvous.py::_WireModel`: `strict=True` (no coercion),
  `extra="forbid"`, `frozen=True`. `null` is accepted only by a field declared
  `X | None`, meaning absent; clients omit absent values, the node emits `null`.
- `protocol_version` and `type` are required on every frame; `RdvResponse`
  enforces `count == len(peers)`.
- `RdvPeer` requires the full election advertisement (only `group`/`adv_mac` are
  nullable); `endpoints` is the candidate list as relayed (`[]` +
  `reachable=false` when none) so a client can prefer a LAN candidate.
- Field grammars reuse the SSOT validators (`CID_PATTERN`, `BUCKET_NAME_PATTERN`,
  `is_valid_endpoint_host`, `parse_fingerprint`, `SYNC_DIRECTIONS`); grammars that
  are not regexes travel as field descriptions in the schema.
- Tokens: `derive_bucket_token` is HMAC bound to the node certificate
  fingerprint. The **advertisement MAC** (ADR-0066) binds the election
  advertisement to cid/bucket/group/cert_fp under the group key (domain
  separated, length-prefixed, `None` group ≠ `""`); the client signs and verifies,
  the daemon only shape-checks. The group key is the token's only entropy, so
  both ends enforce `MIN_GROUP_KEY_CHARS`; user passphrases go through
  `derive_group_key` (scrypt, per-bucket salt) into the same 64-hex key; the Kotlin
  mirror is `hsync-android/app/src/main/java/com/hsync/android/util/GroupKey.kt::GroupKey`.

### Peer authentication (`peer_auth.py`)
- `p2p/3` mutual challenge-response: `hsync_common/protocol/peer_auth.py::server_proof`
  (covers the election state too) and `::client_proof` over a length-prefixed
  `PeerAuthTranscript` naming bucket, group, both CIDs, both nonces and the
  serving certificate fingerprint; then a CID-bound session token. The group key
  never travels. Vectors: `p2p-peer-auth` fixture; Kotlin mirror
  `hsync-android/app/src/main/java/com/hsync/android/util/PeerAuth.kt::PeerAuth`.
- The serving peer proves first: a listener hands anyone offline-guessing
  material, so passphrase strength is the bound.

### Tunnel framing (`relay_tunnel.py`)
- `hsync_common/protocol/relay_tunnel.py::encode_substream` /
  `::decode_substream_header`: the 9-byte `kind|stream id|length` header that
  multiplexes REST + WSS connections over one relayed or direct tunnel
  (`DATA`/`CLOSE`/`PING`, payload ≤ `SUBSTREAM_MAX_PAYLOAD` = 64 KiB). The node
  never parses it; peers must agree byte for byte. Vectors: `p2p-relay-substream`
  fixture; consumers `hsync-client` (`p2p/transport/tunnel.py`) and the Android
  mirror.

### Rendezvous fixtures
- `build_rdv_fixtures` validates every valid frame through its adapter and fails
  if the models accept an invalid vector. `scripts/sync_protocol_mirrors.py`
  copies `rendezvous-*` fixtures + schema into `hsync-rendezvous`.

### Capabilities document
- Crosses a process boundary: `parse_capabilities` accepts only the current
  `CAPABILITIES_SCHEMA_VERSION` and rejects missing keys **and** wrong field
  types (a malformed document is refused, not mis-parsed). The desktop gates
  controls on `supports_cli_option` / `supports_subcommand`.

### Events (`events.py`)
- `EVENTS_SCHEMA_VERSION` is the only accepted envelope version;
  `parse_event_line` rejects others and ignores unknown event names.
- A transfer has three terminal outcomes, one event each: `transfer`,
  `transfer_failed`, `transfer_deferred` (source no longer holds the listed
  version; retried in a scheduled window; carries `attempts`/`retry_in`; with
  `op=upload`, a served file changed and the peer refetches it by itself).
  Required payload fields live in `_REQUIRED_PAYLOAD`.
- **One fact per event** (ADR 0050): `status` = link state only, `activity` =
  data-movement phase, each published by a single client funnel
  (`hsync-client/hsync_client/telemetry/events.py::set_link_status`,
  `::begin_activity`/`::end_activity`) so a cycle on a live link leaves it `connected`.
- `ready` is emitted once, after every fatal startup check and before the run
  loop; an exit before it is a **startup failure**. `temporary_host_ready` is the
  only signal that may publish an invite (distinct from `ready`).
- **Burst bracketing**: every `file_status`/`rename_status` burst sits inside
  exactly one of three pairs — `preview_*`, `comparison_*` (a serving device's
  pass, `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus.run_now`)
  or `sync_plan_*` (applied cycle's transfer queue, ADR-0041) — so no consumer
  infers a burst end from quiet periods. Only the preview pair confirms a pending
  sync; the other two never do. `sync_plan_*` announces transfers only (deletes,
  renames, empty dirs have their own events).
- `comparison_end(outcome=awaiting_inventory|no_comparable_devices)` means "cannot
  classify yet", never a verdict on files; a pass never classifies a partial group.
- `file_status.synced_at` is required (epoch s, `0` = no agreement yet) so a
  front-end dates a row from the engine, not its own clock (ADR-0060);
  `device_status` reports the worst device instead of a union (ADR 0042). A
  send-only device has `receives=false`, no `pending_there`, and is in a file's
  `devices` only when it holds the file.
- `dir_status`: a directory's own verdict; the `.hsynckeep` sentinel never
  reaches the stream; only reported when empty on every inspectable side and
  never for the bucket root; consumers must not count it as a file (ADR 0049).
- `preview_skipped` / `preview_warning` / `sync_paused` carry facts a
  confirmation cannot derive (policy-dropped deletions, a plan the guard will
  pause; ADR 0043).
- `warning` is the non-fatal counterpart of `error`: required `source`
  (`WarningSource`) and `reason` (`WarningReason`) are validated by `build_event`
  at the publisher. **One cause per enum member**; `message` is an English
  diagnostic, never UI text, and must not embed varying detail (the client
  dedups per `(source, message)`). Structured facts (`needed`/`limit`, `path`,
  `count`, `port`, `fingerprint`/`peer_cid`/`peer_name`) travel beside it, not inside.
- `peer_name` accompanies `peer_cid` when the client knows the peer's name; it is
  display text, consumers key on `peer_cid`.
  `transient` = self-healing → ephemeral notice. `warning_cleared` (same
  `source`) retracts it; only transitions are published.
- `progress` carries `op` (`download`|`upload`): consumers must use it, never
  assume a direction. `source_cid` appears only on a verified peer-served full
  download. `ConnectionErrorCode` on `error(reason="connection")` is additive.

### p2p (`p2p.py`)
- Election order `election_sort_key`: `server_ready` → highest `epoch` →
  `prefer_master` → `inbound` → bidirectional `sync_direction` → lowest `cid`.
  The epoch is a Lamport term opened when a node starts serving, so a partition
  heal keeps the newest mandate (ADR-0055); producers clamp to `EPOCH_MAX`.
- **No component reads a clock for election** (ADR-0054): no candidate, TXT key or
  `rdv/1` field carries a timestamp. `rank_election_candidates` filters
  `never_master`; `elect_master` is its winner-only projection.
- p2p-only: `P2P_FILES_SOURCES_SUFFIX` (no server counterpart),
  `P2P_WS_CLOSE_GOING_AWAY` (master shutdown close, so slaves elect the successor
  without waiting for the peer timeout), `P2P_ADMISSION_RETRY_AFTER_S`
  (503/429 `Retry-After`, a deferral). Semantics: `../../docs/p2p-protocol.md`.
- Android mirrors paths/codes in `Protocol.kt` / `PeerDownloadContracts.kt` and
  the ordering in `Election.kt`; parity pinned by `p2p-election-scenarios`.

### REST (`rest.py`)
- `REST_PATH_TEMPLATES` is compared **byte-for-byte** with the committed OpenAPI
  snapshot by `tests/test_protocol_rest.py`: a server route change fails until
  this module is updated, so clients cannot drift. Consumers build every URL via
  `rest_url`/`rest_bucket_path`/`http_to_ws`, never by hand.

### Pairing & trust
- ADR-0029: every write-capable p2p run requires a key unless the explicit
  dangerous `allow_unauthenticated_writes` opt-in is set
  (`p2p_write_requires_key`).
- Trust policy: `resolve_self_signed_policy` is flag > env >
  `DEFAULT_SELF_SIGNED_POLICY` (`ask`) and rejects the non-pinning `chain`/`none`
  (ADR-0040). `auto` is a meta-policy resolved by `resolve_auto_policy` (stored
  pin ⇒ `strict`, else CA-valid ⇒ `chain`, else `accept-new`); `evaluate_tls_trust`
  refuses an unresolved `auto`. `resolve_trust_policy` is the one flag/env
  precedence for every pinned transport.
- `parse_fingerprint` normalises `sha256:<hex>`/bare hex to lowercase 64-hex;
  `fingerprint_matches` is constant-time (ADR-0034).

### CLI reports
- The desktop never imports `hsync-client`; it reads the binary's `--json`
  output, so `hsync_common/protocol/cli_report.py` classes are the contract
  (`from_payload` tolerates unknown fields, rejects a payload with none of the
  known keys).

### Peer download & progress
- `peer_download.py` validators enforce exact keys, canonical paths, lowercase
  hashes, uniqueness, IP-literal HTTPS endpoints, signed-64-bit counters and the
  shared payload/entry ceilings (constants in that module); reject duplicates and
  non-terminal empty snapshots.
- `file_progress` carries the **receiver's** delivered bytes (a sender must never
  show bytes handed to its transport as delivered); bidirectional on `p2p/3`;
  addressed by `P2P_TRANSFER_ID_HEADER` echo.
- TXT: live seeder capacity is **not** a TXT fact; it travels on the
  authenticated handshake (ADR-0030).

### Schemas & fixtures
- Schema builders derive enums/objects/bounds from `handshake`, `peer_download`,
  `events` and `models/`; never hand-edit the committed JSON.
- Golden fixtures come from the SSOT builders (never hand-written). Delta
  fixtures are produced by the real matching engine, so `sum(op.length) ==
  new_size` holds by construction (`TestDeltaFixtureCoherence`).
- `trash-contract` is **not a wire message**: the ADR-0056 trash record/policy
  contract built by `hsync_common/models/trash.py::build_trash_contract`;
  Android pins it (`TrashContractParityTest`), the client via
  `hsync-client/tests/test_trash_contract.py`.

## Change checklist

Editing any of the above ⇒ rerun `scripts/export_protocol_schemas.py` (+
`hsync-server/scripts/export_openapi.py` for REST), regenerate fixtures, keep
`tests/test_protocol_schemas.py` / `test_capabilities.py` green, and update the
Kotlin mirrors (`Protocol.kt`, `Election.kt`, `Pairing.kt`) in the same change.

A **release bump**: the REST snapshot's `info.version` *is*
`hsync_common/constants.py::HSYNC_VERSION`; `scripts/dev/bump-python-version.sh`
stamps it directly (no regeneration needed for a version-only bump). After an
**API** change `hsync-server/scripts/export_openapi.py` is the only way to
regenerate; `tests/test_protocol_rest.py::TestRestSnapshotVersion` and
`tests/test_openapi_contract.py` keep them in step.

## See also

[architecture.md](../architecture.md), [decisions.md](../decisions.md),
`../../docs/p2p-protocol.md`, `../../docs/rdv-protocol.md`.
