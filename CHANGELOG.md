# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `SyncStateStore.record_local_edit`, `confirm` and `confirmed_hash` keep the last agreed content hash (`synced_hash`, table `unconfirmed_edits`) while no other replica has confirmed a local edit.
- `filelock.exclusive_lock` holds a cross-process lock for the length of a block.
- Device names: `device_name.py` holds the grammar, the host-name default and the display form of the human-readable name shown next to a CID; the `device-name-scenarios` fixture pins it across languages.
- The WebSocket and P2P handshakes and the presence bootstrap require the device name as `label`; an invalid one is refused with `invalid_label` (HTTP 400 on the bootstrap). The CID stays the only identity.
- UI events about a peer carry `peer_name` next to `peer_cid` when the name is known.
- `links_stay_confined` checks that a move keeps every symlink under it inside the bucket.
- `DeltaTokenStore` per-account caps (`max_tokens_per_account`, `max_storage_bytes_per_account`) and the `delta_budget_exhausted` refusal reason.
- `REST_ADMIN_CLIENT_ROLE_PATH` and the `SetRoleRequest`/`AccountRole` schemas in the OpenAPI snapshot.
- `is_disk_full` (`disk.py`) tells a full disk, an exhausted quota (`ENOSPC`, `EDQUOT`) or a full SQLite database apart from other errors, through the exception's cause and context chain.
- Helpers shared by the client and the server: `content_digest_matches`, `parse_delta_apply_request`, `decompress_file_to_file`, `partial_upload_body` / `resync_upload_body`, `vacuum_state_dbs` / `incremental_vacuum_state_dbs`, `describe_settings_error`, `parse_ip_literal` and `SECONDS_PER_DAY`.
- Early transfer of large files (ADR-0070, ADR-0071): `protocol/stream_sessions.py` and `protocol/stream_reads.py` hold the wire models, `stream_store.py` and `stream_reads.py` the receiving and serving registries, with the `stream-session-scenarios` and `stream-read-scenarios` fixtures.
- `hashing.BlockDigester` and `compute_block_digests` hash a file and its blocks in one pass.
- `fs.open_regular` opens a file only when no link has taken its place; `nearest_existing_dir` keeps `prune_empty_ancestors` from removing directories that were there before.

### Changed

- OpenAPI snapshot: the admin bucket history is paged (`limit`, `cursor`, `q`; `total`, `next_cursor`) and admin audit entries carry `detail`.
- `compact_json_str` / `compact_json_bytes` reuse one encoder instead of building one per call: same bytes, about a quarter less time per encoded object.
- The `transfer_paths` documentation names the server's overwrite snapshot `.backup.part.part`.
- Dependencies: cryptography 51 (OpenSSL 4.1 in the prebuilt wheels) and zstandard 0.26 (zstd 1.6); the compressed format stays compatible.

### Fixed

- `load_or_create_service_identity` creates the keypair under a lock: processes that start together share one identity instead of each creating its own.
- `StateDb.incremental_vacuum` frees up to the requested number of pages per call instead of one.
- `filelock.try_lock` raises when the filesystem cannot lock the file, instead of reporting another holder (POSIX).
- `discover_igd` targets a UPnP port mapping at the address this host routes toward the router that answered, instead of `0.0.0.0`.

### Security

- Symlink confinement refuses late-binding targets (`..` after a name, `has_late_binding_parent_ref`).

## [1.2.0] - 2026-12-05

### Added

- `IgnoreMatcher.explain` (`ignore.py::IgnoreMatcher.explain`) returns the
  `ExclusionReason` behind a verdict — the layer that decided (`default`,
  `hsyncignore`, `extra`, `internal`), the pattern and, for an ignore-file rule,
  its line, so a caller can say *which* rule excludes a path.
- `literal_pattern` / `negated_pattern` (`ignore.py::literal_pattern`,
  `ignore.py::negated_pattern`) build an anchored, escaped rule for one path and
  its `!` re-include, refusing a name that cannot be written on one line.
- `fs_profile.py` (`FsKind`, `profile_for`) detects the filesystem behind a path
  (Linux mountinfo, Windows volume info, macOS `statfs`) and `fs_identity.py`
  (`content_identity`, `open_file_identity`) derives the change identity from it.
- `transfer_paths.py`: `transfer_sidecar`/`needs_compact_name`, the single naming
  rule for the sibling artifacts a transfer writes before its atomic commit
  (`.part`, `.delta.part` + parked `.lit`, `.backup`). A filename at the 255-byte
  component limit gets a bounded, internal `<digest><suffix>.part.part` sibling
  instead of failing with `ENAMETOOLONG`, while a name that leaves room keeps the
  readable `<final><suffix>` artifact name. Shared by the server and the
  client/P2P master (the server keeps `hsync_server/arbitration.py` for the
  bounded conflict-copy name).
- The sync trash contract (ADR-0056): `TrashEntry` and the store layout
  (`trash_root`, `entry_dir`, `entry_payload_path`, `parse_trash_entry`,
  `is_safe_relpath`, `trash_root_inside_folder`) in
  `hsync_common/models/trash.py`, with the retention window and size budget
  defaults next to the deletion policy.
- `Capability.publishes_index`: inventory publishing is its own capability, advertised
  beside `index`, `peer_download` and the transfer capabilities.
- TXT key `epoch` and the matching `rdv/1` field: the leadership term that ranks between
  two serving masters.
- `ActionLabel.CLOCK_SYNC` / `ActionLabel.CLOCK_DEGRADED` (`[CLOCK SYNC]` / `[CLOCK
  DEGRADED]`), so a front-end can surface degraded temporal mode.
- `payload_size` in `DeltaApplyMetadata`/`DeltaApplyMetadataDict`: the literal
  payload's wire bytes (post-compression), the progress total both ends report
  for an upload delta. Part of the `delta-apply-metadata` golden fixture.
- The `readonly_permissions` capability
  (`hsync_common/protocol/handshake.py::Capability`) marks a node whose local
  filesystem represents only the owner-write bit; absence means full POSIX modes.
  The P2P TXT SSOT declares the matching `readonly_permissions` flag
  (`hsync_common/protocol/schemas.py::P2P_TXT_OPTIONAL_KEYS`), so a Windows
  node's mDNS record validates against the published schema.
- TLS trust policy `auto` (`hsync_common/protocol/tls_trust.py::TrustPolicy.auto`
  and `resolve_auto_policy`): prefer a stored pin, then standard CA validation,
  then trust-on-first-use; `evaluate_tls_trust` refuses an unresolved `auto`
  (ADR-0051).
- The installation DB keeps a node-global monotonic clock counter
  (`counters` table, `StateDb.next_counter`/`raise_counter`): every persisted
  version and tombstone raises the floor, so a node can never mint a counter it
  already published — the node-scope anti-aliasing invariant (ADR-0022 §6).
- `set_sha256_cache_provider` / `reset_sha256_cache_provider`
  (`hsync_common/models/file.py`): a host can route `File.get`'s checksum cache
  to a cache it already owns, so the server listing shares its preloaded
  `FILE_HASHES` instead of hashing into the 10k client LRU.
- `file_entry(..., rel=...)` (`hsync_common/listing.py::file_entry`) accepts the
  already-resolved bucket-relative path, so a caller that also needs it for the
  version JOIN does not compute it twice.
- Admin REST routes for a bucket's preserved versions
  (`hsync_common/protocol/rest.py::REST_ADMIN_BUCKET_HISTORY_PATH` and
  `hsync_common/protocol/rest.py::REST_ADMIN_BUCKET_HISTORY_RESTORE_PATH`), with
  the regenerated OpenAPI snapshot, so a deployment without a shell can list and
  restore them.

### Changed

- The ignore matcher publishes its compiled rules with their provenance as one
  immutable value, so a concurrent reload can never pair a spec with another
  rule table.
- The SHA-256 cache identity now follows the filesystem: `(size, mtime_ns,
  ctime_ns)` on POSIX and network mounts, the file ID instead of `ctime_ns` on
  Windows NTFS/ReFS, and `(size, mtime_ns)` on FAT. The cache provider takes one
  opaque identity (`get(path, identity)` / `set(path, sha, identity)`).
- The master election never reads a clock: `startup_time` is gone from the candidate,
  the TXT record and `rdv/1`; the ordering is readiness, leadership term, preference,
  reachability, direction, then CID.
- A compressed p2p serve is streamed into a chunked body for a file of any size (no
  `Content-Length`, no `Accept-Ranges`); `p2p-protocol.md` states the byte-addressed XOR
  compressed contract.
- The corrected-mtime tie-break requires a measured, unexpired clock and ignores
  differences inside the measurement error (`mtime_uncertainty`); without a trusted
  clock both sides fall back to content identity.
- Path identity is independent of the host separator and Unicode form:
  `_split_path_components`/`_strip_prefix_components`
  (`hsync_common/models/_util.py`) split on `/` and `\` and compare
  NFC-normalized components, so a listing produced on Windows keys the same
  local state as one produced on Linux and an NFD macOS name matches its NFC
  peer.
- The permission model maps a lossy host instead of rejecting it: on Windows
  `get_permissions` reports the canonical `644`/`755` pair (`444`/`555` when
  read-only) and `apply_remote_permissions` writes or clears only the Read-only
  attribute; `has_owner_write` and `local_permissions_are_lossy`
  (`hsync_common/permissions.py`) expose the portable bit and the host's
  lossiness. The mapping is one function
  (`canonical_permissions`) so the `File`/`Dir` metadata paths a peer reads emit
  the same canonical modes instead of the synthetic NTFS `666`/`777`.
- The ignore matcher serves the literal default names from a set when no custom
  pattern exists (~9 fewer regexes per scanned entry); a `.hsyncignore` or an
  extra pattern still compiles the full spec, so negations keep working.

### Fixed

- Ignore rules apply again to a share reached through a symlinked path (macOS
  reaches every temporary folder through `/var` → `/private/var`, and a home or a
  mount can be an alias): the bucket-relative form is computed from the resolved
  root **or** the root as given, so `.hsyncignore`, the built-in defaults and the
  extra patterns no longer silently stop matching every entry.
- A path handed over with native separators (`C:\dir\name`, what `os.scandir`
  yields on Windows) is normalised before it is matched against the POSIX rules,
  so those rules apply to a scanned share there instead of matching nothing.
- `iter_json_array` (`hsync_common/listing.py`) batches its output (64 KiB):
  `StreamingResponse` dispatches one worker-thread hop per yielded chunk, so one
  fragment per entry dominated a large listing. The JSON bytes are unchanged
  and peak memory stays O(batch + one entry).
- Symlink replication on Windows no longer skips in-bucket links: the
  `\\?\`/`\\?\UNC\` extended-length form that `readlink`/`resolve` can return is
  compared without its prefix, a target carrying an embedded NUL is rejected, and
  the wire target always uses POSIX separators (a backslash would be a literal
  filename character on every other peer).
- `is_valid_filename` (`hsync_common/path_validation.py`) enforces the 255-byte
  component cap its portable-name policy already documented, so an overlong name
  is refused instead of reaching the filesystem write (`ENAMETOOLONG`).
- `open_within(..., resolve_final=False)` refuses a link at the endpoint on
  Windows too: the fallback without `O_NOFOLLOW`/`dir_fd` checks the final entry
  with `lstat` (symlink or junction) instead of following it into its target.
- A `.hsynckeep` marker left behind in a directory that later received content is
  dropped again (`hsync_common/models/sentinel.py::prune_sentinel`), and the
  marker's emptiness rule is exposed read-only
  (`hsync_common/models/sentinel.py::dir_has_syncable_entry`) so a status pass can
  consult it without creating anything.

## [1.1.0] - 2026-11-11

### Added

- The `activity` UI event reports the data-movement phase (`syncing`/`idle`)
  on its own axis: `status` carries the link state only, so a cycle running on
  a live link leaves it `connected`.
- The `rdv/1` rendezvous channel is transport-neutral in the shared code:
  `RDV_TRANSPORTS`, `RDV_TRANSPORT_DEFAULT`, `RDV_TRANSPORT_STAGGER_S` and
  `RDV_TCP_FALLBACK_TTL_S` name the QUIC/UDP and TLS/TCP options, and
  `hsync_common.tls_context` provides the certificate-free client TLS context
  without pulling `cryptography` into the CLI startup path.
- The `X-Client-Id` request header constant (`HEADER_CLIENT_ID`), carrying the
  requester CID so the P2P master can bucket relayed peers (which all arrive
  from the loopback address) by identity.

### Changed

- The master election prefers a node that confirms an externally dialable
  endpoint (`inbound`); the mDNS TXT schema and the `rdv/1` register/peer
  mirrors carry it, and a reachable node out-ranks a relay-only one.
- The data-relay docs (ADR-0047, `rdv-protocol.md`) state that the peers
  multiplex their loopback connections inside the opaque relay stream, which the
  node never parses.

### Fixed

- The wiki anchor checker accepts a `file.py::Class.attribute` anchor that
  points at a bare annotated declaration (`_link_down: bool`) or at a
  `self.x = ...` assignment instead of reporting it as a broken anchor.
