# HSYNC Common Library — Cross-cutting utilities

Leaf helpers shared by every project. Check here before writing any new
formatting/hashing/parsing helper (DRY rule in `AGENTS.md`). Each helper has one
owner here; consumers wrap only their own concern (store, lock, HTTP mapping).

## Map

| Area | Entry points | Role |
| --- | --- | --- |
| constants | `hsync_common/constants.py::HSYNC_VERSION`, `::HEADER_CLIENT_NAME`, `::HSYNCKEEP_FILENAME` | version, header names, content types, sentinel/state filenames, chunk tiers, default ports |
| state dir | `hsync_common/state_paths.py::default_state_dir`, `::state_path` | one state-dir override moves every client/rendezvous state file |
| endpoint | `hsync_common/endpoint.py::parse_host_port`, `::parse_endpoint_list` | the only `HOST[:PORT]` grammar and URL builders |
| range / hashing | `hsync_common/http_range.py::parse_range_header`, `hsync_common/hashing.py::sha256_hex` | resume ranges; digests |
| delta | `hsync_common/delta/plan.py::plan_delta_download`, `hsync_common/delta/reconstruct.py::reconstruct_and_verify`, `hsync_common/delta/token_store.py::DeltaTokenStore` | rsync-style matching, planning, rebuild proof, single-use tokens |
| early transfer | `hsync_common/stream_store.py::StreamStore`, `hsync_common/models/file.py::File.get_with_blocks` | receiver sessions for files still being written: addressing, lease, staging cleanup; one-pass block digests |
| early download | `hsync_common/stream_reads.py::StreamReads` | what other devices may read before a commit: frames, block reads, manifest retention; the host delivers frames and authorizes requests |
| compression | `hsync_common/compression.py::should_compress`, `::decompress_data`, `::decompress_file_to_file` | Zstandard gates/streams |
| permissions | `hsync_common/permissions.py::apply_remote_permissions` | octal SSOT + receiver-side apply |
| net / paths | `hsync_common/net.py::normalize_peer_ip`, `hsync_common/net.py::source_budget_key`, `hsync_common/net.py::parse_ip_literal`, `hsync_common/path_validation.py::validate_remote_relpath`, `hsync_common/transfer_paths.py::transfer_sidecar` | peer identity, remote-path safety, transfer artifacts |
| fs | `hsync_common/fs.py::atomic_write_bytes`, `::rmtree_converging`, `hsync_common/symlink_fs.py::materialize_symlink` | durable writes, recovery records, symlinks |
| upload | `hsync_common/upload_status.py::probe_resumable_upload`, `::partial_upload_body`, `::resync_upload_body` | upload-status decision, 202 bodies |
| file locks | `hsync_common/filelock.py::try_lock` | instance and trust-store locks; an `OSError` means the filesystem cannot lock, never that a holder exists |
| settings errors | `hsync_common/env.py::describe_settings_error` | operator report of invalid `HSYNC_*` variables, without values |
| ignore | `hsync_common/ignore.py::IgnoreMatcher` | `.hsyncignore` matcher |
| TLS | `hsync_common/ssl_utils.py::load_or_create_service_identity`, `hsync_common/tls_context.py::verified_ssl_context` | service identity, client contexts |
| logging | `hsync_common/logger.py::build_message_transform`, `hsync_common/labels.py::ActionLabel` | log grammar, action labels |
| clock | `hsync_common/clock.py::ClockOffsetStore` | corrected-mtime basis (ADR-0023/0054/0055) |
| arbitration | `hsync_common/models/arbitration.py::arbitrate_upload_for_store` | causal upload gate |
| sentinel | `hsync_common/models/sentinel.py::ensure_sentinel` | `.hsynckeep` lifecycle |
| defaults | `hsync_common/defaults.py::MAX_WAIT_TIMEOUT_DEFAULT` | CLI/GUI shared defaults and bounds |
| device name | `hsync_common/device_name.py::is_valid_device_name`, `::default_device_name`, `::device_display_name` | grammar and display form of the `label` shown next to a CID |
| runtime | `hsync_common/runtime.py::detect_container`, `::effective_cpu_count` | container/TTY/cgroup detection |
| pools | `hsync_common/pools.py::get_singleton_executor` | process-wide lazy thread pools, stored on the owning module |
| misc | `hsync_common/format.py::parse_size`, `hsync_common/coercion.py::coerce_int`, `hsync_common/text.py::compact_json_bytes`, `hsync_common/exit_codes.py::ExitCode` | formatting, lenient coercion, JSON, exit codes |
| NAT | `hsync_common/upnp.py::discover_igd`, `hsync_common/stun.py::binding_response` | IGD client, RFC 5389 codec |
| listing / disk / rate | `hsync_common/listing.py::iter_bucket_entries`, `hsync_common/disk.py::check_free_space`, `hsync_common/disk.py::is_disk_full`, `hsync_common/ratelimit.py::TokenBucketLimiter`, `::KeyedCounter` | bucket listing, free-space guards and full-disk classification, token bucket, per-key slots |
| releases | `hsync_common/releases.py::fetch_latest_release`, `hsync_common/releases.py::is_newer` | newest GitHub release from the pinned `releases/latest` redirect, SemVer precedence; desktop and server release checks (ADR-0048, ADR-0068) |

## Invariants & gotchas

### device name
- Wire field `label`, UI term "Device name". Display text only: never an identity,
  a trust input or a selection key; duplicates are legal. Mandatory in the WS and
  p2p handshakes and the presence bootstrap; never in mDNS TXT or `rdv/1`.
- `is_valid_device_name` judges received text and never repairs it;
  `sanitize_device_name` is only for text from the system. The Kotlin mirror is
  pinned by `device-name-scenarios`.

### constants / state dir / endpoint
- Wire header names, content types and `HEADER_CHECKSUM_SHA256` (canonical for
  full-file server/master/seeder responses) are shared with the Android mirror;
  `is_valid_client_name` is the slug rule the server middleware uses.
- `.hsynctombstones` / `.hsyncstate` leftovers stay **rejected on the wire**
  (ADR-0025). `AUTH_DB_FILENAME`'s stem is an invalid bucket name so no
  `<bucket>.db` can collide with it.
- State-dir order is `HSYNC_STATE_DIR` → `$XDG_STATE_HOME/hsync` →
  `~/.local/state/hsync`; every client/rendezvous state file resolves through
  `state_path` (per-item env override honoured).
- Default ports (`RDV_DEFAULT_PORT`, `SERVER_DEFAULT_PORT`,
  `SERVER_FALLBACK_PORT`) are the single defaults for every consumer. The
  fallback port is tried only for an address left on the default port
  (`hsync_common/endpoint.py::server_fallback_url`); `::url_host_port` is the one
  "which default port for this URL" rule.
- `CORRECTED_MTIME_MAX_FUTURE_SKEW` is defined only in `constants.py`; consumers
  reach it through the `clock.py` clamp helpers.
- `endpoint.py` is the **only** `HOST[:PORT]` parser (`parse_host_port`: host,
  IPv4, `[IPv6]`, bare IPv6 = host-only, port 1–65535; URL-like/empty rejected).
  `normalize_endpoint_list` is the single canonical form so the GUI field and the
  client env var cannot normalise differently
  (`hsync-desktop/hsync_desktop/engine/endpoints.py::normalize_rendezvous_server_endpoints`).
- `parse_endpoint_list`: `default_port` fills portless entries so `a` and `a:443`
  are one endpoint, not two leases; `strict=True` raises on the first bad/empty/
  duplicate entry (repeatable CLI option), `strict=False` drops it (env form).
  `parse_port_list` follows the same strict/lenient split.
- `build_url`/`format_authority` are the only host+port composers (bracket IPv6,
  no double bracket). `parse_https_url` is the only form allowing a path.
- `is_valid_endpoint_host` is the wire's dialable-host grammar (rejects
  unspecified/loopback/link-local/multicast/reserved literals; private LAN stays
  valid) shared with the rendezvous model, so `endpoints[].host` is the same on
  both ends. Its IPv4/hostname fast paths avoid `ipaddress` on the register hot
  path without changing the accepted set.

### http_range / hashing
- `parse_range_header` is the single parser for resumed downloads
  (`(start, end)`, end exclusive; `None` on absent/malformed/multi-range/out of
  range). Server and p2p master share it so a resume cannot succeed on one and
  fail on the other; both answer a present-but-`None` header with `416` +
  `Content-Range: */size`.
- `is_sha256_hex` must gate wire digests before `hmac.compare_digest` (it raises
  `TypeError` on non-ASCII). `verify_sha256_digest` is the constant-time,
  case-sensitive upload check. `is_lower_sha256_hex` is the lowercase-only form
  (tombstone and peer-download keys); `is_lower_hex` checks the same shape at any
  length (nonces, secrets, bucket tokens). `sha256_hex` is the privacy-preserving key
  derivation for **str** inputs; bytes/streamed digests stay inline.
- `compute_sha256_async` imports `asyncio` **inside** the coroutine so importing
  `hashing` (e.g. via `protocol.pairing` on the client CLI fast path) never pays
  asyncio startup — keep it that way.
- `compute_sha256_stream` hashes an open descriptor so the digest pairs with that
  descriptor's `fstat` (ADR-0063); `digest_of_descriptor` is the bounded/rewinding
  variant used where a path hashes the descriptor it serves.

### delta
- `compute_signatures` (streamed) and `signatures_for_data` share one per-chunk
  helper so the paths cannot drift. Literal output goes to a `LiteralSink`;
  `BoundedLiteralSink` stops writing past `DELTA_MAX_LITERAL_SIZE` without raising.
  `hsync_common/delta/literals.py::compress_literal_payload` replaces the parked raw
  file with a zstd one and always removes the raw file.
- The matcher inner loop (`hsync_common/delta/rolling_checksum.py::_find_matches`)
  is the whole cost of a changed region: keep it free of fresh-window branches
  and state flags.
- `plan_delta_download` yields a `DeltaDownloadRefusal` (literal too large / too
  many changed blocks; literal file deleted; `.payload` builds the `{delta:
  false}` body) or a `DeltaDownloadPlan`. Metrics, logging, payload compression
  and token issuance stay with the callers (server `post_delta_signatures`,
  client `hsync_client/p2p/delta.py::handle_delta_signatures_post`).
- `reconstruct_and_verify` is the receiver-side invariant: apply ops into the
  caller's `*.delta.hsync-part`, then **prove** the rebuild with `expected_sha256` +
  `expected_size`, raising `ReconstructionMismatch`; each consumer maps the reason
  to its own error surface.
- `DeltaTokenStore`: single-use, TTL + count/storage caps, optional per-account
  caps (`0` disables) so one account cannot fill the global budget; the server
  maps either refusal to `DeltaRefusalReason.delta_budget_exhausted`.

### compression
- Gates: `should_compress`, thresholds (`MIN_SIZE_FOR_*`),
  `PRECOMPRESSED_EXTENSIONS`; `compression_level` is the direction-aware level
  SSOT (fast for upload/p2p, higher for download).
- `decompress_data(..., max_output_size=)` enforces a hard cap through a capped
  streaming read — **mandatory for wire-supplied payloads** (decompression
  bomb); `decompress_stream` is the capped streaming variant for HTTP bodies.
- **Thread safety**: zstd instances are per-thread
  (`hsync_common/compression.py::_ThreadLocalZstd`). A shared decompressor corrupted
  streams (and crashed the interpreter on zstandard ≥ 0.25) under parallel
  transfers; never reintroduce a module-level shared instance.

### permissions (ADR-0026)
- **Asymmetric special-bits policy**: read/serialize keeps all 12 bits
  (`PERMISSION_MASK`, so a chmod of setuid is detected and `"4755"` is
  transmitted); **apply** strips them (`REMOTE_PERMISSION_MASK`,
  `sanitize_remote_permissions`) so a peer can never create a
  setuid/setgid/sticky object here. `OWNER_DIRECTORY_ACCESS` (`0o700`) is OR-ed
  onto peer directory modes so a peer `000` cannot lock the owner out.
- `apply_remote_permissions` is the single receiver-side applier (sanitize →
  mode → dir floor → `chmod`; `skip_if_equal` avoids a redundant syscall). Client
  (`hsync-client/hsync_client/utils/permissions.py::set_permissions`) and server
  (`hsync-server/hsync_server/api/fs_metadata.py::set_permissions`) only wrap it;
  the metadata-only `PATCH …/files/permissions` routes through the same wrappers.
- Lossy hosts (Windows): `canonical_permissions` is the single stat→mode mapping
  (`644`/`755`, `444`/`555` read-only) used by `get_permissions`, `File.get`,
  `Dir.get`; `has_owner_write` / `local_permissions_are_lossy` tell a consumer
  when to project comparisons onto the owner-write bit (the
  `readonly_permissions` capability).

### net
- `normalize_peer_ip` maps an IPv4-mapped IPv6 source to plain IPv4 so one host
  has one identity in peer records, per-IP rate-limit keys, connection budgets
  and duplicate-identity checks (client master, `hsync_server/rate_limiter.py::resolve_client_ip`,
  rendezvous). `is_loopback_host` backs the server's cleartext-bind guard and the
  rendezvous metrics-bind guard; hostnames other than `localhost` are not loopback.
- `source_budget_key` is the one budget key (IPv4 address, IPv6 /64) for the
  server's per-client limits and every rendezvous per-source budget; exact-peer
  checks (ownership, allowlists) keep the observed address.

### path_validation (security-critical)
- **Portable-name policy** (`is_valid_filename`): no `< > : " / \ | ? *`/control
  chars, no trailing dot/space, no reserved device names, components < 255
  bytes. A name outside it is **never rewritten**: the server refuses it
  (`HSYNC-1007`), the client leaves the entry out and reports it.
- `validate_remote_relpath` is the wire-facing gate (rejects `..`, absolute,
  drive letters, `\`, forbidden/control chars, internal artifacts).
  `INTERNAL_FILENAMES` + `is_internal_name` (also `*.hsync-part`) compare
  **case-insensitively**, so `.HSYNCIGNORE`/`x.PART` are rejected on
  case-insensitive filesystems.
- `resolve_within(resolve_final=False)` does not dereference the last component:
  delete/replace/symlink-materialisation act on the LINK (a dangling link is a
  real entry and must be removable) while intermediate links stay confined.
- Symlinks: `wire_symlink_target` follows rsync `munge` semantics — an absolute
  in-bucket target becomes relative to the link's directory (the sender's layout
  must never reach peers; POSIX separators); escaping, NUL-carrying and
  late-binding targets return `None`. `has_late_binding_parent_ref` rejects a
  `..` after a name component (`s/x/..`), which a later swap of `s/x` for a link
  could escape: `..` is accepted only as a leading run.
  `links_stay_confined` makes every rename (server WS/REST, p2p master, inbound
  `renamed`) refuse a move that turns a confined relative link into an escaping
  one; a link already pointing outside does not block the move.
  `is_safe_symlink_target` (a link with no known target is never safe; embedded
  NUL rejected) compares Win32 extended-length paths without their prefix
  (`_comparable_path`). **Every** component that can dereference a local path
  (scan, upload, master listing/download, server listing/download, WS handlers)
  must use it.
- `is_within_dir` is the symlink-resolved confinement check (server WS handlers
  use it via `is_path_within_bucket`). `is_valid_group_name` is shared by CLI and
  desktop so both accept exactly the same names. `WIRE_PATH_KEYS` + `wire_relpaths`
  are the one list of path-carrying event keys for the server relay gate and the
  client dispatcher.

### transfer_paths
- `transfer_sidecar` is the single naming rule for transfer artifacts
  (`<final>.hsync-part`, `.delta.hsync-part`, `.delta.lit.hsync-part`, the server's `.backup.hsync-part`): readable while it fits,
  otherwise `.<sha256(name)><suffix>.hsync-part` in the same directory, so a
  255-byte filename can still be uploaded/resumed/rebuilt/snapshotted.
  `needs_compact_name` is the UTF-8 byte test behind it.
- The compact name always ends in `.hsync-part`, so `is_internal_name` keeps every
  variant out of listings, scans and the wire.

### fs
- Durable small-state recipe: `atomic_write_bytes`/`atomic_write_text` (temp +
  `fsync` + atomic replace, owner-only default). `atomic_copy` stages in a
  `<dst>.hsync-part` sibling (never published, skipped by scan/wire), preserves
  mode/mtime and unlinks the `.hsync-part` on any failure (server history/restore
  across volumes). `move_with_cross_device_fallback` handles `EXDEV` with a
  written-through staged copy before unlinking the source.
- `replace_with_retry`/`remove_with_retry`/`clear_read_only`: bounded Windows
  read-only/sharing retry; POSIX stays one syscall (the client re-exports them in
  `hsync_client/utils/fs_ops.py`).
- Recovery records (trash and history share one envelope): `read_json_record`
  **skips** a missing/unreadable/malformed record (one damaged entry must not
  abort a sweep); `write_json_record` persists the canonical form atomically.
- `apply_recorded_metadata` is best-effort post-restore (bytes are already in
  place; a filesystem without POSIX modes must not fail a completed restore).
- `rmtree_converging` retries `ENOTEMPTY` when a writer already past the in-flight
  window (`deletions.py`) lands an entry mid-removal; missing tree = no-op.
- `create_symlink_or_skip` logs once and returns `False` when the host cannot
  symlink (Windows without Developer Mode, `ENOTSUP`); other permission errors
  propagate. `materialize_symlink` adds confinement, same-target idempotency,
  file/link replacement, empty-dir removal, **non-empty-dir refusal**; callers keep
  echo marking and HTTP mapping.

### upload_status
- `probe_resumable_upload` owns the order and messages of the upload-status
  endpoint: checksum match → `resume_disabled` (receive-only share) → `.hsync-part` at/over
  expected size (removed) → resumable offset → fresh start. Server and master
  both use it.
- `parse_upload_byte_count`: absent/empty = `0`, ASCII digits = value, anything
  else raises `ValueError` naming the field (no silent restart or uncapped
  write); mirrored by Android `hsync-android/app/src/main/java/com/hsync/android/p2p/P2PUploadForm.kt::parseUploadByteCount`; the server
  uses `Form(ge=0)`.

### ignore
- `.hsync-part` files and `INTERNAL_FILENAMES` are always excluded. `_to_relative`
  strips the bucket root **as resolved or as given** (macOS `/var` →
  `/private/var`), normalises native separators to `/`, strips only a leading
  `./` so patterns can match dotfiles.
- Fast paths: with no custom pattern, literal defaults are a frozenset lookup;
  a custom pattern may negate a default so that split is disabled as soon as one
  exists. When no rule is a negation, the spec is also compiled to one union
  regex (`_CompiledSpec.fast`) — equivalent because the last match is an
  exclusion whenever any rule matches. A negation or uncompilable union leaves
  `fast=None` and the per-rule spec decides; `explain` always uses the spec.
- `explain` reads provenance from `_CompiledSpec`, published atomically with the
  spec, so a concurrent `reload` can never pair a spec with another rule table.
- `literal_pattern`/`negated_pattern` anchor at the bucket root (neutralising a
  leading `!`/`#`), escape glob/trailing-space, and raise `ValueError` on an empty
  path or a name with a line break/backslash. A negation must be appended after
  the rule it cancels; it outranks a built-in default but **not** a later extra
  pattern. Consumers: hsync-desktop only.

### ssl_utils / tls_context
- All service identities are ECDSA P-256 with the shared validity and a
  one-day backdated `NotBefore` (ADR-0037); RSA/Ed25519 generators exist for
  tests. Private keys are serialised unencrypted PKCS#8.
- `write_pem_keypair`/`load_pem_keypair` own permission-enforced files (key
  `0o600`, dir `0o700`, each file written via `atomic_write_bytes` with its final
  mode from creation; loading validates ECDSA). `create_service_identity`
  always regenerates (rotation); `load_or_create_service_identity` loads when
  both files exist and otherwise creates them under a file lock
  (`hsync_common/filelock.py::exclusive_lock`) with a re-read, so processes that
  start together share one pair. Consumers supply only subject/SAN/modes; an
  operator-provided server pair is used as-is (any key type). The rendezvous
  keeps its own combined-PEM load/rotate but generates via
  `generate_service_keypair`.
- Fingerprints are the DER SHA-256 domain of the trust contract
  (ADR-0034/0037).
- `verified_ssl_context` never swallows a missing/unreadable CA error;
  `fetch_peer_certificate` propagates `OSError`/`ssl.SSLError` so each caller keeps
  its own fallback.

### exit codes
- `ExitCode` values are shared by the client process and the desktop's
  fatal-exit classification; `exit_code_for_result` owns the severity order
  (folder unavailable > transfer errors > deletion guard > conflicts > OK).

### logger / labels
- `build_message_transform` is the single sink transform both projects install:
  with `colors=True` it backslash-escapes an unparsed `<` (an already-escaped `\<`
  is left alone because `BaseInterceptHandler` escaped stdlib records already) —
  without it a `<fp>`-style placeholder makes the colorised sink raise and drop
  the record.
- The **log-line grammar** (ADR-0046, `<ts> - [pid] [fields…] LEVEL: msg`, UTC
  timestamps) lives here: `LOG_LINE_RE` parses (message = first line only),
  `format_log_line` renders for producers without loguru and rejects an unknown
  level.
- Labels follow the **two-level origin rule** (ADR-0018): `LOCAL `/`REMOTE `
  prefixes mark watcher vs peer-caused events; the empty prefix is for
  reconciliation, transfers, previews and server lines. Colors are by operation
  *category* (`LABEL_CATEGORIES`/`_LABEL_CATEGORY_MAP`), not per label.
- `colorize_labels` processes labels **longest-first** so `[DOWNLOAD]` is never
  substituted inside `[REMOTE DOWNLOAD]`. `resolve_label` is shared by the
  watcher handlers and the inbound dispatcher so the two cannot drift.
- `ActionLabel` lives only here; client and server re-export it
  (`hsync-client/hsync_client/config/constants.py`, `hsync-server/hsync_server/constants.py`).

### clock (ADR-0023/0054/0055)
- `corrected_mtime = local_mtime + measured_offset`. The store is process-local:
  **never persisted, never writes the system clock**. `begin_epoch`/`end_epoch`
  freeze the basis for one sync cycle so a late probe cannot mix clocks.
- Measurement failures never raise into the caller; SNTP is **explicit opt-in** (`HSYNC_NTP_HOSTS`, no
  public host probed without it) and sync never blocks on it.
  `_sntp_probe_once` uses a *connected* UDP socket so a dead endpoint fails
  immediately (`ECONNREFUSED`) and foreign datagrams are kernel-filtered.
- Anchors are ranked (`ClockSource`, `CLOCK_SOURCE_PRECEDENCE`); `MASTER` is a
  consumer-side label, never a wire value. `record_measured` adopts a measurement
  only if it outranks the anchor in force; `revoke` drops only the trust that
  source established; `record_untrusted` says no reference answered.
  `is_trusted()` requires a measured anchor to be younger than
  `CLOCK_OFFSET_MAX_AGE_SECONDS` (`LOCAL` never expires: it is the clock itself).
  `observe()` revokes trust on a wall/monotonic divergence (time-daemon step,
  suspended VM).
- A host that cannot vouch for its clock advertises `0` (unknown) for the
  tie-break, so content identity decides. A slave adopts a serving node's `LOCAL`
  basis only when the round trip is within
  `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, else it reports `clock_mismatch`. The
  comparator never reads local trust; a difference inside that fixed bound is not
  an order.
- Anti conflict-engineering: peer-supplied corrected mtimes beyond
  `CORRECTED_MTIME_MAX_FUTURE_SKEW` are clamped by `clamp_wire_corrected_mtime`;
  every receiving hub uses `clamp_incoming_corrected_mtime`. Wire times return to
  the local clock through `uncorrect_mtime` before touching the filesystem.
- `MTIME_PROPAGATION_TOLERANCE_SECONDS` is the divergence above which a
  content-identical `touch` propagates. Android mirrors all of it in `TimeSync.kt`.

### arbitration (ADR-0022)
- `decide_arbitration` is a pure decision (tolerant wire-vclock parse →
  `resolve_three_way` → outcome + clock/corrected mtime to record); persistence
  stays with the caller. `apply_self_record` is the anti-aliasing step both
  receivers run (disk content ≠ stored base ⇒ advance under the receiver's cid
  before arbitrating); the server passes `persist=True` (a restart must not lose
  an advance listings advertise), the master flushes at its cycle boundary.
  `VersionStoreLike` is structural, so both `SyncStateStore` bindings satisfy it.
- `conflicted_copy_name` is bounded identically on server and master: an
  over-long name uses the stem's digest and keeps the marker (ADR-0021).
  Consumers: `hsync-server/hsync_server/arbitration.py`,
  `hsync-client/hsync_client/arbitration.py` (thin store/CID bindings).
- `record_deletion_marker` writes the marker to disk (`prune()` + `save()`)
  **before** the caller answers a peer; `clear_deletion_marker` saves only if a
  marker existed. Lock choice stays with the caller (server per-bucket registry,
  client per-folder cache).

### sentinel (`.hsynckeep`)
- A marker always means "empty here": `ensure_sentinel` only when the directory
  has no syncable entry (a subdirectory counts as content), `prune_sentinel` as
  soon as it holds content. `prune_empty_ancestors` stops before the bucket root.
  A failed commit prunes only the parents it created: `nearest_existing_dir`, taken
  before they are, is its `keep_root`.
  Server delete and client masters/watchers both use these so both leave the same
  tree.

### defaults (CLI/GUI parity)
- User-facing defaults and the `*_MIN`/`*_MAX` bounds that must agree between the
  `hsync` CLI and the desktop (which cannot import the client) live in
  `hsync_common/defaults.py`; the CLI validates against them and the GUI clamps,
  so a GUI value is always CLI-accepted. Client/desktop re-export under their own
  names; GUI-only guardrails stay in `hsync_desktop/config.py`. Parity tests:
  `hsync-common/tests/test_defaults_bounds.py`,
  `hsync-desktop/tests/test_defaults_parity.py`,
  `hsync-client/tests/test_cli_option_parity.py`.
- Free-space defaults are **bytes** (the unit of `shutil.disk_usage`); the
  operator form is a size string through `format.py::parse_size`.
- Trash bounds are a **share of the hosting filesystem** with a floor (recycle-bin
  model); an explicit `--trash-max-size` overrides both, `0` = derive.
  `TrashSettings.budget` is read by client and desktop.
- `DELETION_POLICIES` is the shared deletion-policy vocabulary (client
  `deletions_are_kept`, desktop, Kotlin `DeletionPolicy`).
- `MAX_WAIT_TIMEOUT_DEFAULT` bounds one upload slot's stability wait; kept short
  so a file that never settles cannot park a pooled slot.

### runtime
- `detect_container` never raises; `is_tty_interactive` needs stdin **and**
  stdout TTYs; `color_output_enabled` is the colour gate (`auto` honours
  `NO_COLOR`, `always` wins over it, an unknown mode raises).
- Memory limit resolves the process's **own** cgroup first (honouring systemd
  `MemoryMax=`), then the mount root; `None` = unlimited/unknown. CPU quota
  reflects container limits, unlike `os.cpu_count()`; `effective_cpu_count` sizes
  server compression workers and client transfer workers.

### format / time / text / env / coercion / exceptions
- `format_bytes` puts a **space before the unit** (`"1.5 MB"`); `parse_size` is the
  single parser behind `--min-free-disk-space`, `HSYNC_MIN_FREE_DISK_SPACE`, the
  WD OS5 field and `parse_bandwidth`. `mbps_to_bps` clamps to the bandwidth bounds.
- `time_utils.to_epoch` treats **naive datetimes as UTC** (deterministic across
  hosts); `to_iso`/`conflict_timestamp` reject naive ones.
- `text.compact_json_*` is the one canonical compact wire-JSON encoder
  (`ensure_ascii=False`, `allow_nan=False`, tight separators) for LAN payloads,
  the server listing and `peer_download` limits.
- `coerce_int`/`coerce_float` are the lenient conversion for untyped values:
  `bool`/`None`/non-numeric ⇒ `None`; `coerce_float` can return `inf`/`nan`, so a
  bounded caller checks `math.isfinite`. `is_strict_int` is the strict twin (no
  `bool`, bounded); `peer_download.is_wire_int` binds it to signed 64-bit.
- `HSyncError` base with `to_dict()`; projects subclass it with `error_code` /
  `default_message`.

### upnp / stun
- `discover_igd` is SSRF-hardened: its reply gate refuses an off-LAN source, a
  non-http(s)/non-private-IP `LOCATION`, and a `LOCATION` host different from the
  reply source; `_control_url_on_base` allows relative URLs only;
  `no_redirect_urlopen` never follows a 3xx. Every XML body goes through
  `_parse_bounded_xml` (size cap, refuses `<!DOCTYPE`/`<!ENTITY`). Tests and the
  rendezvous SSDP fuzz target monkeypatch `_igd_service_from_location`.
  `IgdService.local_ip` comes from `_local_ip_toward` (a connected UDP probe):
  the unbound M-SEARCH socket reports `0.0.0.0`.
  Consumers: `hsync-client` `UpnpMapper` (TCP), `hsync-rendezvous/python`
  `UpnpManager` (UDP).
- `stun.py` is one RFC 5389 binding codec for two repositories (the node answers
  on its UDP port, the master answers on its own data socket, the peer publishes
  what it learns). `is_binding_request` is strict (type, cookie, attribute length
  multiple of four within the bound, no trailing bytes);
  `parse_binding_response` refuses a response echoing another transaction id so an
  off-path datagram cannot set a peer's public endpoint. Both responders pass
  `hsync_common/stun.py::STUN_MAX_REQUEST_BYTES` as the bound; policy (rate
  limit, timeouts) stays in consumers; no function keeps state.
  Consumers: `hsync-rendezvous/python/src/hsync_rendezvous/transport/stun.py::StunResponder`,
  `hsync-client/hsync_client/net/stun.py`, and the Kotlin mirror
  `hsync-android/.../data/api/Stun.kt` (ADR-0072). Vectors: `p2p-stun-binding`
  (`protocol/fixtures.py::_stun_binding_vectors`); a codec change regenerates
  them and the Android copy (`scripts/sync_protocol_mirrors.py`).

### listing
- The listing published to peers is identical on every surface: hidden/ignored
  entries filtered, symlinks emitted **structurally** (never dereferenced),
  bucket-relative paths, deterministic order, streamed JSON array.
- `iter_json_array` batches output (`batch_bytes`): `StreamingResponse` costs one
  thread hop per yielded chunk, so per-entry fragments cost ~0.4 ms/file on the
  server; peak memory stays O(batch + one entry).
- `iter_bucket_entries` options differ by consumer on purpose
  (`include_dir_symlinks`: server lists them, the client scan does not;
  `skip_suffixes`, `start_dir`). `_is_symlink` uses `os.path.islink` on Python
  ≥ 3.14, else `Path.is_symlink` (which re-raises some `lstat` errors).
- `file_entry` accepts a pre-resolved `rel=` so callers that also need it for the
  version JOIN compute it once; `symlink_entry` returns `None` for an escaping
  target.

### disk
- `check_free_space`: `free >= reserve_bytes + incoming_bytes`; a probe failure
  (`OSError`) yields `ok=True` + `error`, **never a rejection**; a non-positive
  reserve disables the check. Reserve is always bytes.
- `share_of_volume_bytes` sizes a recovery store: `percent` of the hosting
  volume, never below `floor_mb`; probes the nearest existing ancestor and falls
  back to the floor on failure (client trash budget, server history bounds).

### ratelimit
- `KeyedCounter`: in-flight slots per key, not thread-safe (the caller's lock also
  covers its global limit); a key at zero is dropped so the map stays bounded.
- `TokenBucketLimiter`: RAM-only, monotonic, lazy refill; `max_keys` evicts the
  LRU key so IP/bucket churn cannot grow the map unbounded (peeks never refresh
  recency, only a real `allow` does). Used by the p2p master (per-IP admission)
  and the rendezvous facade.

## Cross-repo contracts

- Anything here that a Kotlin mirror reimplements (`TimeSync.kt`,
  `P2PUploadForm.kt`, `DeletionPolicy.kt`, labels in `LogManager.kt`) must change
  in the same task; fixtures pin the shared behaviour.
- Helpers consumed by the desktop without importing the client (`defaults`,
  `endpoint`, `format`, `path_validation`, `logger` grammar) are the parity
  surface: a signature change updates the desktop in the same task.

## See also

[architecture.md](../architecture.md), [fs-profile.md](fs-profile.md),
`../../docs/utilities.md`, `../../docs/constants.md`.
