# HSYNC Common Library — Decisions

Ecosystem-wide decisions are ADRs under [`../docs/internal/adr/`](../docs/internal/adr/README.md)
(committed, human-readable) — the *why* behind the SSOT this library exposes.
This page maps each ADR to the code it governs. New ADR: copy
[`template.md`](../docs/internal/adr/template.md), add it to the ADR index, and list
the governed code here.

## ADR → code

| ADR | Governs (code) |
| --- | --- |
| [0001 server-vs-p2p-modes](../docs/internal/adr/0001-server-vs-p2p-modes.md) | client run modes; p2p stack vs REST stack |
| [0002 p2p-master-election](../docs/internal/adr/0002-p2p-master-election.md) | `hsync_common/protocol/p2p.py::election_sort_key`, `::elect_master` |
| [0003 tombstone-gossip](../docs/internal/adr/0003-tombstone-gossip.md) | `hsync_common/models/tombstone.py::tombstone_merge_decision`; `hsync_common/models/tombstone_store.py::TombstoneStore` |
| [0004 desktop-subprocess-contract](../docs/internal/adr/0004-desktop-subprocess-contract.md) | `hsync_common/protocol/events.py`; `hsync_common/protocol/capabilities.py` |
| [0005 protocol-versioning](../docs/internal/adr/0005-protocol-versioning.md) | `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST` (hard-fail handshake) |
| [0007 content-addressed-storage](../docs/internal/adr/0007-content-addressed-storage.md) | `hsync-server/hsync_server/hashes.py`; `hsync_common/models/file.py::File` |
| [0008 client-accounts](../docs/internal/adr/0008-client-accounts.md) | server-only (`hsync-server/hsync_server/auth.py`); common has no auth code |
| [0009 rest-websocket-transport](../docs/internal/adr/0009-rest-websocket-transport.md) | `hsync_common/protocol/schemas.py` + `protocol/ws/ws-schema.json` |
| [0010 zstandard-compression](../docs/internal/adr/0010-zstandard-compression.md) | `hsync_common/compression.py` |
| [0011 resumable-upload](../docs/internal/adr/0011-resumable-upload.md) | `hsync-server/hsync_server/api/files/upload.py`; `hsync_common/upload_status.py::probe_resumable_upload` |
| [0012 rate-limiting](../docs/internal/adr/0012-rate-limiting.md) | `hsync-server/hsync_server/rate_limiter.py`; `hsync_common/ratelimit.py::TokenBucketLimiter` |
| [0013 hsyncignore-gitignore-syntax](../docs/internal/adr/0013-hsyncignore-gitignore-syntax.md) | `hsync_common/ignore.py::IgnoreMatcher` |
| [0014 multi-repo-strategy](../docs/internal/adr/0014-multi-repo-strategy.md) | this repo is the SSOT: path dependencies, golden fixtures, ADR index |
| [0015 mass-deletion-guard](../docs/internal/adr/0015-mass-deletion-guard.md) | client-side (`hsync-client/hsync_client/sync/`); common has no code |
| [0016 delta-transfer](../docs/internal/adr/0016-delta-transfer.md) | `hsync_common/delta/`; `hsync_common/models/delta.py` |
| [0017 p2p-slave-outbound-event-reliability](../docs/internal/adr/0017-p2p-slave-outbound-event-reliability.md) | `hsync-client/hsync_client/p2p/ws/`; Android mirror |
| [0018 origin-based-log-labels](../docs/internal/adr/0018-origin-based-log-labels.md) | `hsync_common/labels.py::ActionLabel`, `::resolve_label` |
| [0020 p2p-security-model](../docs/internal/adr/0020-p2p-security-model.md) | `hsync_common/protocol/pairing.py`; `hsync_common/ssl_utils.py`; client TOFU pinning; Android `PinStore.kt` |
| [0022 causal-vector-clock-conflict-model](../docs/internal/adr/0022-causal-vector-clock-conflict-model.md) | `hsync_common/models/version.py::resolve_three_way`; `hsync_common/models/version_store.py::SyncStateStore`; `Capability.vector_clocks` |
| [0023 corrected-mtime-tie-break](../docs/internal/adr/0023-corrected-mtime-tie-break.md) | `hsync_common/clock.py`; `hsync_common/constants.py` skew guard; `resolve_three_way` tie-break |
| [0024 capability-negotiation](../docs/internal/adr/0024-capability-negotiation.md) | `hsync_common/protocol/handshake.py`; `hsync_common/protocol/schemas.py::P2P_TXT_KEYS` |
| [0025 sqlite-external-state-store](../docs/internal/adr/0025-sqlite-external-state-store.md) | `hsync_common/models/sqlstore.py::StateDb`; `hsync_common/models/folder.py`; `hsync_common/path_validation.py::INTERNAL_FILENAMES` |
| [0026 permission-special-bits-policy](../docs/internal/adr/0026-permission-special-bits-policy.md) | `hsync_common/permissions.py` (`PERMISSION_MASK`, `REMOTE_PERMISSION_MASK`, `OWNER_DIRECTORY_ACCESS`) |
| [0027 p2p-leadership-lease](../docs/internal/adr/0027-p2p-leadership-lease.md) | `hsync_common/labels.py::ActionLabel.MASTER_YIELD`; client rendezvous plan + master yield path |
| [0028 p2p-peer-assisted-download](../docs/internal/adr/0028-p2p-peer-assisted-download.md) | `hsync_common/protocol/peer_download.py`; `Capability.peer_download`; optional UI-event `source_cid` |
| [0029 explicit-opt-in-unauthenticated-p2p-writes](../docs/internal/adr/0029-explicit-opt-in-unauthenticated-p2p-writes.md) | `hsync_common/protocol/pairing.py::p2p_write_requires_key` |
| [0030 p2p-seeder-capacity-advertisement](../docs/internal/adr/0030-p2p-seeder-capacity-advertisement.md) | `hsync_common/protocol/peer_download.py` (`serve_slots`); `hsync_common/protocol/handshake.py::build_p2p_auth` |
| [0034 rendezvous-tls-trust](../docs/internal/adr/0034-rendezvous-tls-trust.md) | `hsync_common/protocol/pairing.py::parse_fingerprint`, `::fingerprint_matches`; `hsync_common/ssl_utils.py` |
| [0036 server-tls-trust-unification](../docs/internal/adr/0036-server-tls-trust-unification.md) | `hsync_common/protocol/tls_trust.py::evaluate_tls_trust`; client `hsync trust`; desktop trusted-keys dialog; Android `RendezvousTrust` |
| [0037 shared-service-identity-model](../docs/internal/adr/0037-shared-service-identity-model.md) | `hsync_common/ssl_utils.py` (ECDSA P-256, shared validity, unencrypted key) |
| [0038 rendezvous-endpoint-candidate-list](../docs/internal/adr/0038-rendezvous-endpoint-candidate-list.md) | `hsync_common/protocol/rendezvous.py::RdvPeer`; client `dial_candidates` |
| [0039 combined-rendezvous](../docs/internal/adr/0039-combined-rendezvous.md) | client `hsync_client/p2p/rendezvous/` hybrid plan; `hsync_common/protocol/events.py` (`rendezvous` plan) |
| [0040 p2p-master-trust-policy](../docs/internal/adr/0040-p2p-master-trust-policy.md) | `hsync_common/protocol/tls_trust.py` (`resolve_self_signed_policy`, `evaluate_tls_trust`); fixture `master_trust_scenarios`; Android `Pairing.kt` |
| [0044 rename-propagates-as-a-move](../docs/internal/adr/0044-rename-propagates-as-a-move.md) | REST artifact `protocol/rest/openapi.json`; causal move stays in the per-repo stores |
| [0046 one-log-line-grammar](../docs/internal/adr/0046-one-log-line-grammar.md) | `hsync_common/logger.py::LOG_LINE_RE`, `::format_log_line`; desktop renderer/parser |
| [0052 peer-mesh-capabilities](../docs/internal/adr/0052-peer-mesh-capabilities.md) | `hsync_common/protocol/handshake.py::Capability` (`peer_download`, `publishes_index`, `index`); client `hsync_client/p2p/peer_roles.py` |
| [0053 streamed-compressed-serve](../docs/internal/adr/0053-streamed-compressed-serve.md) | download response contract of master and server; `hsync-client/hsync_client/p2p/endpoints/download.py::_DownloadEndpointsMixin._handle_download`; `hsync-server/hsync_server/api/files/download.py::download_file`; Android `P2PServer.kt` |
| [0054 clock-free-election](../docs/internal/adr/0054-clock-free-election.md) | `hsync_common/protocol/p2p.py::ElectionCandidate` (no timestamp); `hsync_common/clock.py::ClockOffsetStore`; `hsync_common/models/arbitration.py::decide_arbitration` (untrusted clock ⇒ SHA-256 fallback); Android `Election.kt`, `TimeSync.kt` |
| [0055 leadership-terms-and-clock-uncertainty](../docs/internal/adr/0055-leadership-terms-and-clock-uncertainty.md) | `hsync_common/protocol/p2p.py::ElectionCandidate.epoch`; `hsync_common/clock.py::ClockOffsetStore.uncertainty`; `resolve_three_way` (`mtime_uncertainty`) |
| [0058 exclusion-reporting](../docs/internal/adr/0058-exclusion-reporting.md) | `hsync_common/ignore.py::IgnoreMatcher.explain`, `::ExclusionReason`; desktop exclusion report |
| [0059 periodic-full-check](../docs/internal/adr/0059-periodic-full-check.md) | `hsync_common/defaults.py::RESYNC_DEFAULT`; client `hsync_client/sync/cycle.py::periodic_resync` (`0` disables) |
| [0060 last-sync-is-engine-state](../docs/internal/adr/0060-last-sync-is-engine-state.md) | `hsync_common/protocol/events.py::UiEventDict.synced_at`; source `hsync-client/hsync_client/state/sync_state.py::synced_at_for_relpath` |
| [0041 serving-side-status-pass-events](../docs/internal/adr/0041-serving-side-status-pass-events.md) (applied-sync plan events) | `hsync_common/protocol/events.py::UiEventName.sync_plan_start`, `::sync_plan_end` |
| [0062 role-transition-drain](../docs/internal/adr/0062-role-transition-drain.md) | client `hsync_client/p2p/master_status.py::MasterSyncStatus.stop`; desktop fail-closed comparison |
| [0063 coherent-file-metadata-snapshot](../docs/internal/adr/0063-coherent-file-metadata-snapshot.md) | `hsync_common/models/file.py::File.get`; `hsync_common/hashing.py::compute_sha256_stream` |
| [0064 download-bounded-by-response-framing](../docs/internal/adr/0064-download-bounded-by-response-framing.md) | `hsync_common/constants.py::HEADER_UNCOMPRESSED_SIZE`; client `hsync_client/transfer/download.py` validation |
| [0070 early-transfer](../docs/internal/adr/0070-early-transfer.md) | `hsync_common/protocol/stream_sessions.py`; `hsync_common/stream_store.py::StreamStore`; `Capability.early_transfer`; server `hsync-server/hsync_server/api/files/streams.py`; client `hsync-client/hsync_client/p2p/endpoints/streams.py`, `hsync-client/hsync_client/transfer/early_transfer.py` |
| [0071 early-download](../docs/internal/adr/0071-early-download.md) | `hsync_common/protocol/stream_reads.py`; `hsync_common/stream_reads.py::StreamReads` (`open_upload` for complete files); `Capability.early_download`; server `hsync-server/hsync_server/stream_sessions.py::stream_reads`, `hsync-server/hsync_server/api/files/staged_upload.py::StagedUploadRoute`; client reader `hsync-client/hsync_client/transfer/early_download.py::EarlyDownloads`, p2p source `hsync-client/hsync_client/p2p/endpoints/streams.py::stream_reads` |

p2p transport/security specifics (TOFU pinning, p2p-key policy, threat model):
[`../docs/p2p-protocol.md`](../docs/p2p-protocol.md).

## House rules

- **Zero backward compatibility**: no shims or migration layers.
- **SSOT**: protocol constants, election, pairing and models are defined only
  here; other repos mirror, never fork.

## Cross-cutting invariants

- **Path confinement**: remote-supplied paths open through
  `hsync_common/path_validation.py::open_within` (component-wise
  `O_NOFOLLOW | O_DIRECTORY` via `dir_fd`, no validate-then-open TOCTOU). The
  fallback for platforms without them is `resolve_within` + `open()`; there
  `resolve_final=False` refuses a link at the endpoint with an `lstat` check, so
  "never serve what a link points at" holds on Windows too (as check-then-open).
- **One canonical path identity, independent of host separator**:
  `hsync_common/models/_util.py::_split_path_components` /
  `::_strip_prefix_components` split on `/` and `\` and compare NFC-normalised
  components (Windows and Linux listings key the same state; macOS NFD matches
  NFC). Wire and persisted keys stay POSIX.
- **Strict capabilities document**: the desktop accepts only
  `CAPABILITIES_SCHEMA_VERSION`; `parse_capabilities` requires all channels
  (see [protocol](modules/protocol.md)).
- **`rdv/1` contract** (ADR-0033): strict pydantic models in
  `hsync_common/protocol/rendezvous.py`; schema and conformance vectors are
  generated from them and mirrored into `hsync-rendezvous`
  (`protocol-spec/rdv-1.md` holds the semantics).
- **Nomenclature**: the data plane carries the `p2p/2` suffix
  (`PROTOCOL_VERSION_P2P`, `P2P_*`, `p2p-*` fixtures); `LAN` survives only as a
  technology name (mDNS, local network).
- **A lossy permission host announces itself**: NTFS cannot represent
  group/other bits, so a Windows node publishes `readonly_permissions` and both
  sides compare only the owner-write bit — otherwise `600`→`644` would be
  re-applied forever. Absence of the token means full POSIX modes.
