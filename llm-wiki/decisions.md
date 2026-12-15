# HSYNC Common Library — Decisions

Ecosystem-wide architectural decisions are recorded as ADRs under
[`../docs/internal/adr/`](../docs/internal/adr/README.md) (committed, human-readable). They are the
*why* behind the SSOT this library exposes. This page is the agent index mapping
each ADR to the code it governs.

| ADR | Governs (code) |
| --- | -------------- |
| [0001 server-vs-p2p-modes](../docs/internal/adr/0001-server-vs-p2p-modes.md) | client run modes; p2p stack vs REST stack |
| [0002 p2p-master-election](../docs/internal/adr/0002-p2p-master-election.md) | `hsync_common/protocol/p2p.py::election_sort_key` (`election_sort_key`, `elect_master`) |
| [0003 tombstone-gossip](../docs/internal/adr/0003-tombstone-gossip.md) | `models/tombstone.py` (`tombstone_merge_decision`, hashed keys, TTL 90 storage GC) + `models/tombstone_store.py` (`TombstoneStore` causal merge) |
| [0004 desktop-subprocess-contract](../docs/internal/adr/0004-desktop-subprocess-contract.md) | `protocol/events.py` event stream; `protocol/capabilities.py` |
| [0005 protocol-versioning](../docs/internal/adr/0005-protocol-versioning.md) | `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST` (versions + hard-fail handshake) |
| [0007 content-addressed-storage](../docs/internal/adr/0007-content-addressed-storage.md) | `hsync_server/hashes.py` (`FILE_HASHES`: `SHA256(filepath)→SHA256(content)`, idempotent upload detection); `models/file.py` (content hash model) |
| [0008 client-accounts](../docs/internal/adr/0008-client-accounts.md) | `hsync_server/auth.py` + `auth_store/` package (account tokens, roles, bucket membership); server-only, common defines no auth code |
| [0009 rest-websocket-transport](../docs/internal/adr/0009-rest-websocket-transport.md) | `protocol/schemas.py` (REST schema SSOT); `protocol/ws/ws-schema.json` (WS schema); `hsync_server` implements endpoints |
| [0010 zstandard-compression](../docs/internal/adr/0010-zstandard-compression.md) | `compression.py` (adaptive thresholds, precompressed extension list) |
| [0011 resumable-upload](../docs/internal/adr/0011-resumable-upload.md) | `hsync_server/api/files/upload.py` (offset-based resume, `.part` temp files, atomic rename) |
| [0012 rate-limiting](../docs/internal/adr/0012-rate-limiting.md) | `hsync_server/rate_limiter.py` (slowapi token-bucket, per-IP tiers) |
| [0013 hsyncignore-gitignore-syntax](../docs/internal/adr/0013-hsyncignore-gitignore-syntax.md) | `ignore.py` (`load_hsyncignore`, `pathspec.PathSpec`) |
| [0014 multi-repo-strategy](../docs/internal/adr/0014-multi-repo-strategy.md) | this repository is the SSOT; enforced by path dependencies, golden fixtures, ADR index |
| [0015 mass-deletion-guard](../docs/internal/adr/0015-mass-deletion-guard.md) | `hsync_client/sync/` (`_mass_deletion_blocked`, `mint_missing_base_deletions`, `allow_empty_folder_deletion_once`); client-side guard, common has no code |
| [0016 delta-transfer](../docs/internal/adr/0016-delta-transfer.md) | `delta/decision.py` (Adler32 + SHA-256 matching); `delta/rolling_checksum.py`; `models/delta.py` (wire shapes) |
| [0017 p2p-slave-outbound-event-reliability](../docs/internal/adr/0017-p2p-slave-outbound-event-reliability.md) | `hsync_client/p2p/ws/` (defer-to-close, echo-pair cache); Android mirror |
| [0018 origin-based-log-labels](../docs/internal/adr/0018-origin-based-log-labels.md) | `labels.py` (`ActionLabel`, `resolve_label`, `LOCAL`/`REMOTE` prefix); Kotlin mirror `LogManager.kt` |
| [0020 p2p-security-model](../docs/internal/adr/0020-p2p-security-model.md) | `protocol/pairing.py` (pairing); `ssl_utils.py` (self-signed cert); `hsync_client/trust/pinning.py` (TOFU pinning); Android `PinStore.kt` |
| [0022 causal-vector-clock-conflict-model](../docs/internal/adr/0022-causal-vector-clock-conflict-model.md) | `models/version.py` (`resolve_three_way`, `compare_vclocks`, `tick_vclock`, `merge_vclocks`) + `models/version_store.py` (`SyncStateStore`); `Capability.vector_clocks`; `FileDict.version` |
| [0023 corrected-mtime-tie-break](../docs/internal/adr/0023-corrected-mtime-tie-break.md) | `clock.py` (HTTP/RTT + explicit SNTP multi-host probes, `ClockOffsetStore`/`record_local_basis`/`correct_mtime`, `clamp_wire_corrected_mtime`, local-basis alignment through `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`); `constants.py` (skew guard); `models/version.py` (`corrected_mtime` fields + tie-break in `resolve_three_way`); `HSYNC_NTP_HOSTS` env var (WD OS5 packaging) |
| [0024 capability-negotiation](../docs/internal/adr/0024-capability-negotiation.md) | `protocol/handshake.py` (p2p WSS handshake frames); `protocol/schemas.py` (`build_p2p_wss_schema`, `P2P_TXT_KEYS`); `hsync_client/runtime/capabilities.py` (`local_capabilities`/`adopt_remote_capabilities`); `hsync_client/p2p/ws/` (WSS auth/hello); `hsync_client/p2p/rendezvous/mdns.py` (TXT `vector_clocks`/`tombstones`); `hsync_server/api/events.py` (honest reply caps) |
| [0025 sqlite-external-state-store](../docs/internal/adr/0025-sqlite-external-state-store.md) | `models/folder.py` (`.hsyncfolder` marker, `default_state_dir`); `models/sqlstore.py` (`StateDb`, WAL+FULL, `auto_vacuum=INCREMENTAL`, `vacuum()`/`incremental_vacuum()` + `vacuum_state_db`/`incremental_vacuum_state_db` maintenance); `models/version_store.py` / `models/tombstone_store.py` (SQLite-backed stores); `path_validation.INTERNAL_FILENAMES` (`.hsyncfolder` + legacy rejection); consumers `hsync_server/state_maintenance.py` + `hsync_client/state/maintenance.py` |
| [0026 permission-special-bits-policy](../docs/internal/adr/0026-permission-special-bits-policy.md) | `permissions.py` (`PERMISSION_MASK=0o7777` read/serialize, `REMOTE_PERMISSION_MASK=0o777` + `OWNER_DIRECTORY_ACCESS=0o700` apply); client `utils.py` `set_permissions`/`set_permissions_on_dir`; server `api/utils.py` `set_permissions`/`set_directory_permissions`; tests `test_permissions.py`, `test_security_inbound.py` |
| [0027 p2p-leadership-lease](../docs/internal/adr/0027-p2p-leadership-lease.md) | `labels.py` (`ActionLabel.MASTER_YIELD`); client rendezvous plan `update_server_not_ready` (`p2p_rendezvous*.py`) + `p2p_handler.py` yield path (revoke incumbency on yield) |
| [0028 p2p-peer-assisted-download](../docs/internal/adr/0028-p2p-peer-assisted-download.md) | `protocol/peer_download.py` (strict source/inventory wire models); `protocol/schemas.py` (sources + p2p WSS schemas); `Capability.peer_download`; TXT `peer_download`; `constants.HEADER_CHECKSUM_SHA256`; optional UI-event `source_cid` |
| [0029 explicit-opt-in-unauthenticated-p2p-writes](../docs/internal/adr/0029-explicit-opt-in-unauthenticated-p2p-writes.md) | `protocol/pairing.py` (`p2p_write_requires_key`: explicit opt-in, interactivity is non-authoritative); p2p mutation endpoint policy in consumers |
| [0030 p2p-seeder-capacity-advertisement](../docs/internal/adr/0030-p2p-seeder-capacity-advertisement.md) | `protocol/peer_download.py` (`P2P_SERVE_SLOTS_MIN`/`_MAX`, `is_valid_serve_slots`, required `serve_slots` in `P2PSourceCandidate`); `protocol/handshake.py` (`build_p2p_auth`/`build_p2p_hello` advertisement); `protocol/schemas.py` (candidate + p2p WSS schemas); golden fixtures |
| [0034 rendezvous-tls-trust](../docs/internal/adr/0034-rendezvous-tls-trust.md) | `protocol/pairing.py` (`parse_fingerprint`, `fingerprint_matches`, `FingerprintMismatch`); `ssl_utils.py` (self-signed service identity); `hsync-rendezvous` (persistent `--identity` by default, `--ephemeral` opt-out) + `hsync-client` (`rendezvous_trust.py` pin/TOFU) |
| [0037 shared-service-identity-model](../docs/internal/adr/0037-shared-service-identity-model.md) | `ssl_utils.py` (ECDSA P-256, `SERVICE_CERT_VALIDITY_DAYS`, unencrypted key, backdated `NotBefore`); `hsync-rendezvous` + `hsync-server` identities |
| [0036 server-tls-trust-unification](../docs/internal/adr/0036-server-tls-trust-unification.md) | `protocol/tls_trust.py` (`TrustPolicy.chain`, `evaluate_tls_trust`); client `server_trust.py`/`known_hosts.py` + `hsync trust` namespace; desktop `TrustedKeysDialog` servers tab; Android `RendezvousTrust` mirror |
| [0038 rendezvous-endpoint-candidate-list](../docs/internal/adr/0038-rendezvous-endpoint-candidate-list.md) | `protocol/rendezvous.py` (`RdvPeer.endpoints`, strict `_validate_peer`); hsync-rendezvous (`_to_peer` relays the full candidate list, fixtures); client `p2p_rendezvous_rdv.py` (`_peer_from_wire`) + `p2p_peers.py` (`dial_candidates`) + `p2p_handler.py` (`_select_master_endpoint`, bounded probe + fallback) |
| [0039 combined-rendezvous](../docs/internal/adr/0039-combined-rendezvous.md) | client `p2p_rendezvous_hybrid.py` (`HybridRendezvous`) + `p2p_rendezvous.py` (`build_rendezvous_plan` returns it, `RendezvousPlanState.create_peer_manager`) + `p2p_peers.py` (source-aware merge via `Peer.capabilities_known`); `protocol/events.py` (`rendezvous` plan `mdns`/`mdns+rendezvous`) |
| [0040 p2p-master-trust-policy](../docs/internal/adr/0040-p2p-master-trust-policy.md) | `protocol/tls_trust.py` (`DEFAULT_SELF_SIGNED_POLICY`, `PINNING_POLICIES`, `ensure_pinning_policy`, `resolve_self_signed_policy`, `evaluate_tls_trust`); fixture `master_trust_scenarios`; client `p2p_handler._evaluate_master_pin`; Android `Pairing.kt` |
| [0044 rename-propagates-as-a-move](../docs/internal/adr/0044-rename-propagates-as-a-move.md) | REST contract artifact `protocol/rest/openapi.json` (regenerated from the server's `PATCH .../files`); causal state stays in the per-repo stores (`hsync-server/hsync_server/versions.py::move_version`, `hsync-client/hsync_client/state/sync_state.py::move_base`) |
| [0046 one-log-line-grammar](../docs/internal/adr/0046-one-log-line-grammar.md) | `hsync_common/logger.py::LOG_LINE_RE` / `hsync_common/logger.py::format_log_line` / `hsync_common/logger.py::LOG_LEVELS` (the one `<ts> - [pid] [fields] LEVEL: msg` grammar, UTC timestamps); consumers: `hsync-desktop` (renders via `hsync-desktop/hsync_desktop/main_window/ui.py::UiBuildMixin._append_desktop_log`, parses via `hsync-desktop/hsync_desktop/log_style.py::_fallback_runs` and `hsync-desktop/hsync_desktop/engine/process.py::HsyncEngine._on_stdout`) |
| [0055 leadership-terms-and-clock-uncertainty](../docs/internal/adr/0055-leadership-terms-and-clock-uncertainty.md) | `protocol/p2p.py::ElectionCandidate.epoch` + `::election_sort_key` (the term ranks after readiness); `protocol/schemas.py::P2P_TXT_KEYS` (`epoch`); `protocol/rendezvous.py` (`RdvRegister`/`RdvPeer` `epoch`); `clock.py::ClockOffsetStore.is_trusted`/`::ClockOffsetStore.observe`/`::ClockOffsetStore.uncertainty`; `models/version.py::resolve_three_way` (`mtime_uncertainty`); `labels.py::ActionLabel.CLOCK_SYNC`/`::ActionLabel.CLOCK_DEGRADED`; consumers `hsync-client/hsync_client/p2p/peers.py::PeerManager.set_local_server_ready`, `hsync-client/hsync_client/sync/reconcile.py::_chronological_inputs`, `hsync-android/app/src/main/java/com/hsync/android/p2p/Election.kt`, `hsync-android/app/src/main/java/com/hsync/android/util/TimeSync.kt` |
| [0058 exclusion-reporting](../docs/internal/adr/0058-exclusion-reporting.md) | `ignore.py::IgnoreMatcher.explain` + `::ExclusionReason` + `::_CompiledSpec` (rule provenance published with the spec, `CheckResult.index` mapped back); `::IgnoreMatcher.set_extra_patterns` and the `ignore_text` constructor argument; consumers `hsync-desktop/hsync_desktop/file_panel/exclusions.py::scan_exclusions` and the exclusion report |
| [0059 periodic-full-check](../docs/internal/adr/0059-periodic-full-check.md) | `defaults.py::RESYNC_DEFAULT` (alias `hsync-client/hsync_client/config/constants.py::RESYNC_DEFAULT`, desktop `hsync-desktop/hsync_desktop/config.py::DEFAULT_RESYNC_INTERVAL`); `hsync-client/hsync_client/sync/cycle.py::periodic_resync` (off switch + `_SAFETY_NET_STALL_FACTOR`); flag contract `hsync-client/hsync_client/cli/options.py::_require_resync` (`0` disables), emitted by `hsync-desktop/hsync_desktop/settings/cli_args.py::_append_timing_args` |
| [0060 last-sync-is-engine-state](../docs/internal/adr/0060-last-sync-is-engine-state.md) | `protocol/events.py::UiEventDict.synced_at` + `::_REQUIRED_PAYLOAD` (required on `file_status`, envelope `hsync_common/protocol/events.py::EVENTS_SCHEMA_VERSION`); source of truth `hsync-client/hsync_client/state/sync_state.py::synced_at_for_relpath` (the merge base's `ts`); consumers `hsync-client/hsync_client/preview.py` / `hsync-client/hsync_client/p2p/master_status.py` (emitters), `hsync-desktop/hsync_desktop/sync_stamp.py::SyncStamp` / `::to_display` / `::save_stamp` (per-share moments), `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._record_cycle_outcome`, `hsync-desktop/hsync_desktop/main_window/ui.py::UiBuildMixin._render_sync_stamp`, `hsync-desktop/hsync_desktop/system_tray.py::SystemTray.set_last_sync` |
| [0061 applied-sync-plan-events](../docs/internal/adr/0061-applied-sync-plan-events.md) | `protocol/events.py::UiEventName.sync_plan_start` / `::sync_plan_end` (third bracket pair for an applied cycle's transfer queue); producer `hsync-client/hsync_client/sync/cycle.py::sync` via `hsync-client/hsync_client/telemetry/plan_events.py::emit_sync_plan` / `::emit_file_verdict`; consumer `hsync-desktop/hsync_desktop/engine/process.py::HsyncEngine` → `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._on_sync_plan_ended` |
| [0062 role-transition-drain](../docs/internal/adr/0062-role-transition-drain.md) | barrier `hsync-client/hsync_client/p2p/master_status.py::MasterSyncStatus.stop` / `hsync-client/hsync_client/p2p/master_channel.py::_MasterChannel.retire` / `hsync-client/hsync_client/p2p/handler.py::_retire_master_channel`; desktop fail-closed `hsync-desktop/hsync_desktop/main_window/events.py::EventsMixin._abandon_comparison` / `hsync-desktop/hsync_desktop/main_window/actions.py::ActionsMixin._show_preview_summary` |
| [0054 clock-free-election](../docs/internal/adr/0054-clock-free-election.md) | `protocol/p2p.py::election_sort_key`/`::ElectionCandidate` (no timestamp component); `protocol/schemas.py::P2P_TXT_KEYS` (no `startup_time`); `protocol/rendezvous.py` (`RdvRegister`/`RdvPeer` carry no timestamp); `clock.py::ClockOffsetStore.record(trusted=)`/`::ClockOffsetStore.is_trusted`; `models/arbitration.py::decide_arbitration` and `hsync-client/hsync_client/sync/reconcile.py::_chronological_inputs` (untrusted clock ⇒ 0/0 ⇒ SHA-256 fallback); mirrors `hsync-android/app/src/main/java/com/hsync/android/p2p/Election.kt`, `hsync-android/app/src/main/java/com/hsync/android/util/TimeSync.kt::TimeSync.isTrusted` and `hsync-android/app/src/main/java/com/hsync/android/util/Version.kt::resolveThreeWay`; wire `hsync-rendezvous/protocol-spec/rdv-1.md` |
| [0053 streamed-compressed-serve](../docs/internal/adr/0053-streamed-compressed-serve.md) | the file download response contract for both the p2p master and the server REST download; the server sets `X-Uncompressed-Size` in `hsync-server/hsync_server/api/files/download.py::download_file`; `protocol/rest/` route semantics are per-implementation: `hsync-client/hsync_client/p2p/server.py::P2PEndpointMixin._handle_download` (chunked zstd branch, `_ChunkedBodyWriter`-free `compressobj` loop, file-scale progress), `hsync-android/app/src/main/java/com/hsync/android/p2p/P2PServer.kt` (streamed `ZstdOutputStream`), pinned by `hsync-client/tests/test_p2p_server_compression.py`; `docs/p2p-protocol.md` states the mutually-exclusive byte-addressed/compressed answer |
| [0052 peer-mesh-capabilities](../docs/internal/adr/0052-peer-mesh-capabilities.md) | `protocol/handshake.py::Capability` (`capability.peer_download` serves blocks, `capability.publishes_index` publishes an inventory, `capability.index` is the protocol); capability enum in `protocol/p2p/wss-schema.json`/`protocol/ws/ws-schema.json` + committed fixtures; consumers: client `hsync_client/p2p/peer_roles.py` (the three gates), `capabilities.local_capabilities`, master admission, both front-ends, Android `Protocol.kt` |
| [0063 coherent-file-metadata-snapshot](../docs/internal/adr/0063-coherent-file-metadata-snapshot.md) | `models/file.py::File.get` (one descriptor, `fstat` → digest → `fstat`, published only while `content_identity` is unchanged) + `_read_coherent_snapshot`/`_SNAPSHOT_MAX_ATTEMPTS`; `hashing.py::compute_sha256_stream`; consumers: client watcher broadcast (`hsync-client/hsync_client/file_event_handler.py`) and bucket listing, server listing (`hsync-server/hsync_server/api/files/list.py`) |
| [0064 download-bounded-by-response-framing](../docs/internal/adr/0064-download-bounded-by-response-framing.md) | `constants.py::HEADER_UNCOMPRESSED_SIZE` (emitted by `hsync-server/hsync_server/api/files/download.py` and the master's `_serve_compressed_download`); `hsync-client/hsync_client/transfer/download.py::_incoming_write_cap`/`_validate_download_headers`/`_verify_download_digests` (framed bound, digest identity, size reconciliation, pre-body refusal); `hsync-client/hsync_client/sync/failures.py::_defer_download`/`_download_deferred`/`_clear_download_deferral` (scheduled deferral) |

p2p transport/security specifics (TOFU pinning, p2p-key policy, threat model)
live in [`../docs/p2p-protocol.md`](../docs/p2p-protocol.md) and map to
`protocol/pairing.py` + `ssl_utils.py`.

## House rules (from `AGENTS.md`)

- **Zero backward compatibility**: no shims/migration layers; consumers import
  `hsync_common.*` directly.
- **SSOT discipline**: protocol constants, election, pairing and models are
  defined only here; other repos mirror, never fork.
- New ADRs: copy [`../docs/internal/adr/template.md`](../docs/internal/adr/template.md), add to the
  ADR index and reference the governed code here.

## Path confinement

Path confinement for remote-supplied paths uses `hsync_common.path_validation.open_within` (`hsync_common/path_validation.py::open_within`), which walks every intermediate path component with `O_NOFOLLOW | O_DIRECTORY` via `dir_fd`-based `os.open`, eliminating the TOCTOU window between validation and open. A fallback to `resolve_within` + `open()` exists for platforms without `O_NOFOLLOW`/`dir_fd` support; there `resolve_final=False` refuses a link at the endpoint with an `lstat` check (symlink or junction), so the "never serve what a link points at" rule holds on Windows too — as a check-then-open, since `os.open` cannot express it there.

## Nomenclature and capabilities

- **Nomenclature**: the data-plane contract carries the `p2p/2` version suffix
  (`PROTOCOL_VERSION_P2P`), `ProtocolVersions.p2p`, `P2P_TXT_KEYS`,
  `p2p_write_requires_key`, `protocol/p2p/`, fixtures `p2p-*.json`,
  `docs/p2p-protocol.md`, `P2P*` protocol classes and `P2P_*` bounds. `LAN`
  survives only as a technology name (mDNS/Zeroconf/local area network) and in
  prose.
- **Capabilities**: `CAPABILITIES_SCHEMA_VERSION = 1`; `ProtocolVersions`
  includes `rdv`; `parse_capabilities` requires all four channels. The desktop
  accepts only this schema version, so the boundary is strict.
- **`rdv/1` mirror**: canonical spec/fixtures stay in `hsync-rendezvous`;
  `hsync_common/protocol/rendezvous.py` mirrors the frames (TypedDicts + strict
  `validate_*` helpers, dependency-free like the rest of the package) and the
  token helpers; the mirrored fixtures are drift-tested byte-for-byte against
  `hsync-rendezvous/fixtures/`.
- **Paths have one canonical identity, independent of the host separator**:
  `_split_path_components`/`_strip_prefix_components`
  (`hsync_common/models/_util.py::_split_path_components`,
  `hsync_common/models/_util.py::_strip_prefix_components`) split on `/` and `\`
  and compare NFC-normalized components, so a listing produced on Windows keys
  the same local state as one produced on Linux and a macOS NFD name matches its
  NFC peer. The wire and the persisted key remain POSIX (`/`) between
  components; only the split accepts both separators.
- **A lossy permission host announces itself instead of guessing**: NTFS cannot
  represent group/other bits, so a Windows node publishes the
  `readonly_permissions` capability and both sides then compare only the
  owner-write bit; a full-mode comparison across the two models would otherwise
  re-apply `600`→`644` forever. Absence of the token means full POSIX modes.
