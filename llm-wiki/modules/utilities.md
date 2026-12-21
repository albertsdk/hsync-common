# HSYNC Common Library — Cross-cutting utilities

Leaf helpers shared by every project. Check here before writing any new
formatting/hashing/parsing helper (DRY rule in `AGENTS.md`).

## constants.py

- `HSYNC_VERSION = "1.2.5"` (`hsync_common/constants.py::HSYNC_VERSION`) — ecosystem version SSOT.
- Wire headers `HEADER_CLIENT_NAME/CLIENT_VERSION/SERVER_VERSION/PROTOCOL_VERSION`
  plus `HEADER_CHECKSUM_SHA256` (`hsync_common/constants.py::HEADER_CLIENT_NAME`) — REST header names shared
  by client, server and the Android mirror; the checksum header is canonical for
  full-file server/master/seeder responses. `CLIENT_NAME_PATTERN`
  (`hsync_common/constants.py::CLIENT_NAME_PATTERN`) +
  `is_valid_client_name` (`hsync_common/constants.py::is_valid_client_name`) validate the slug shape used by server middleware.
- Wire content types `CONTENT_TYPE_OCTET_STREAM` / `CONTENT_TYPE_JSON`
  (`hsync_common/constants.py::CONTENT_TYPE_OCTET_STREAM`) — media types shared by the Python client/server and the
  Kotlin mirrors.
- Sentinel / engine filenames: `.hsynckeep` (`hsync_common/constants.py::HSYNCKEEP_FILENAME`),
  `.hsyncignore` (`hsync_common/constants.py::HSYNCIGNORE_FILENAME`),
  `.hsyncfolder` (`hsync_common/constants.py::HSYNCFOLDER_FILENAME`), plus the state-layout
  names `HSYNC_STATE_DIR_ENV` / `HSYNC_STATE_DB_ENV` and the
  `syncstate`/`server` subdir + `index.db`/auth DB filenames
  (`hsync_common/constants.py::SYNCSTATE_DIRNAME`,
  `hsync_common/constants.py::AUTH_DB_FILENAME`, whose stem is an invalid bucket
  name so no `<bucket>.db` can collide with it); leftover `.hsynctombstones` / `.hsyncstate`
  (`hsync_common/constants.py::HSYNCTOMBSTONES_FILENAME`) stay
  rejected on the wire (ADR-0025).
- State-dir resolution: `default_state_dir` (`hsync_common/state_paths.py::default_state_dir`)
  owns the `HSYNC_STATE_DIR` → `$XDG_STATE_HOME/hsync` → `~/.local/state/hsync`
  order, and `state_path` (`hsync_common/state_paths.py::state_path`) joins a relative item
  under it while honouring a per-item env override. Every client/rendezvous state
  file (device identity, server/rendezvous trust stores, p2p pins, rendezvous
  identity) resolves through it, so one state-dir override moves them together.
- Adaptive chunk tiers: `CHUNK_SIZE_SMALL/MEDIUM/LARGE`
  (`hsync_common/constants.py::CHUNK_SIZE_SMALL`) gated by
  `FILE_SIZE_SMALL/MEDIUM` (`hsync_common/constants.py::FILE_SIZE_SMALL`). The sub-1MB tier is 256 KiB so a
  typical burst file is read in a single iteration; measured on the HTTPS apply
  path with incompressible payloads, 8 KiB vs 256 KiB changed 5.5 → 4.3 ms
  CPU/file for a 200 KiB file, while above ~1 MiB the tier is neutral (the
  transfer itself dominates). `hsync-common/tests/test_hashing.py` guards the
  intent.
- `PARTIAL_DOWNLOAD_SUFFIX = ".part"` (`hsync_common/constants.py::PARTIAL_DOWNLOAD_SUFFIX`).
- `HOSTNAME_PATTERN` (`hsync_common/constants.py::HOSTNAME_PATTERN`) — bare hostname/IPv4 charset SSOT, consumed by
  `endpoint.py` and re-exported by `hsync_client.config.constants`.
- Network defaults: `RDV_DEFAULT_PORT` (`hsync_common/constants.py::RDV_DEFAULT_PORT`, rdv/1 UDP),
  `SERVER_DEFAULT_PORT` (`hsync_common/constants.py::SERVER_DEFAULT_PORT`, sync server TCP)
  and `SERVER_FALLBACK_PORT` (`hsync_common/constants.py::SERVER_FALLBACK_PORT`, 443) are the
  single defaults for every consumer (server `Settings.port`, client bare-host CLI and
  startup port resolution, desktop endpoint grammar/trust pre-flight/probe). The fallback
  port is tried only for an address left on the default port; the
  `hsync_common/endpoint.py::server_fallback_url` helper builds it.
  `hsync_common/endpoint.py::url_host_port` is the one "which default port for this
  URL" rule: it returns `(host, port)` with the port always resolved (`None` for a
  URL with no host or an out-of-range port).
- Far-future mtime clamp: `CORRECTED_MTIME_MAX_FUTURE_SKEW`
  (`hsync_common/constants.py::CORRECTED_MTIME_MAX_FUTURE_SKEW`, ADR-0023) is the only
  definition; consumers reach it through the `clock.py` clamp helpers.

## endpoint.py (shared `HOST[:PORT]` parser)

- `parse_host_port(raw) -> HostPort` (`hsync_common/endpoint.py::parse_host_port`) — the single parser for
  the combined host/port form accepted by every `hsync*` CLI. Grammar: `host`,
  `IPv4`, `host:port`, `IPv4:port`, `[IPv6]`, `[IPv6]:port`; a bare IPv6 literal
  (more than one `:`) is host-only. Port must be 1–65535; URL-like input and
  empty hosts are rejected with `ValueError`.
- `HostPort` (`hsync_common/endpoint.py::HostPort`) frozen dataclass: `host` (unbracketed) +
  `port: int | None`; `authority` brackets an IPv6 host for URLs/display.
- `normalize_bare_endpoint` (`hsync_common/endpoint.py::normalize_bare_endpoint`) — the single
  canonicalization for scheme-less `HOST[:PORT]` values (unbracketed host when no
  port, else `[IPv6]:port`; empty ⇒ `None`). Consumers: `hsync-client`
  (`HSYNC_RENDEZVOUS_SERVER_TRUST` keys, single-endpoint trust commands) and
  `hsync-desktop`
  (`hsync-desktop/hsync_desktop/engine/endpoints.py::normalize_rendezvous_server_endpoints`) so the GUI field and the
  client env var cannot normalize differently.
- `parse_endpoint_list(raw, *, strict=False, default_port=None) -> tuple[HostPort, ...]`
  (`hsync_common/endpoint.py::parse_endpoint_list`) — the single parser for an ordered
  comma-separated list of scheme-less endpoints (one destination per entry,
  duplicates collapsed case-insensitively). `default_port` fills entries that
  carry none, so `a` and `a:443` are one endpoint, not two leases.
  `strict=True` raises on the first invalid/empty/duplicate entry (the repeatable
  CLI option); `strict=False` drops it (the env form,
  `HSYNC_RENDEZVOUS_SERVER_ENDPOINTS`). Empty input yields `()`.
- `normalize_endpoint_list(raw, *, strict=False) -> str | None`
  (`hsync_common/endpoint.py::normalize_endpoint_list`) — the operator-facing canonical form
  (entries canonicalized by `normalize_bare_endpoint`, re-joined with `,`, no
  spaces, an omitted port stays omitted). Written back by the desktop/wizard
  field so the GUI value is byte-identical to the parsed one.
- `build_https_url(hp, default_port)` (`hsync_common/endpoint.py::build_https_url`) — canonical HTTPS URL for
  a parsed endpoint (port always explicit); used by `hsync-client` CLI and env.
- `parse_https_url(raw)` (`hsync_common/endpoint.py::parse_https_url`) — validates an explicit `https://` URL
  (optional port/path, IPv6-bracketed) and returns it unchanged; path is allowed
  only in this form.
- `build_url(scheme, host, port, path)` + `format_authority(host, port)`
  (`hsync_common/endpoint.py::build_url`) — the only host+port composites/URL builders: bracket IPv6 and
  normalize a pre-bracketed host (no double bracket). Used by `hsync-client`
  p2p, `hsync-desktop`, and the Android parity mirror.
- `parse_port_list(raw, *, strict=False) -> tuple[int, ...]`
  (`hsync_common/endpoint.py::parse_port_list`) — the single parser for a comma-separated UDP
  port list (order preserved, tokens `1..65535`, ASCII digits only).
  `strict=True` raises `ValueError` on the first invalid token or duplicate
  (consumed by `hsync-rendezvous` `run --listen-ports`); `strict=False` drops
  invalid/duplicate tokens (consumed by `hsync-client`
  `HSYNC_RENDEZVOUS_SERVER_EXTRA_PORTS`).
  Empty input yields `()`; each caller enforces its own minimum.
- `is_valid_endpoint_host(host) -> bool` (`hsync_common/endpoint.py::is_valid_endpoint_host`) —
  the dialable-host grammar of the wire: IPv4/IPv6 literal (bracketed or bare) or
  LDH hostname, rejecting control characters, path/authority separators, empty
  labels, labels > 63 chars, IPv4-shaped non-addresses and non-routable IP
  literals (unspecified, loopback, link-local, multicast, reserved; private LAN
  ranges remain valid). Consumed by the
  rendezvous `protocol.Endpoint` model and by this mirror's `_validate_endpoint`,
  so an advertised `endpoints[].host` is the same grammar on both ends. The
  canonical dotted-quad and hostname branches bypass the general
  `ipaddress.ip_address` string parser (`inet_pton` plus a canonical round-trip
  for IPv4, the hostname regex otherwise), avoiding the parser/exception overhead
  on the rendezvous register hot path without changing the accepted set.
- Consumers: `hsync-client` `cli.py` (rendezvous-server/server/trust host args),
  `hsync-rendezvous` `cli.py` (`run --listen-host HOST[:PORT]`), `hsync-server`
  `__main__.py` (`--host HOST[:PORT]`). The same grammar applies to the
  environment: `HSYNC_SERVER_URL` (`host`, `host:port`, `[IPv6]`, `[IPv6]:port`,
  or a full `https://…[/path]`) and `HSYNC_RENDEZVOUS_SERVER_ENDPOINTS` (same, no
  scheme/path, comma-separated list).

## http_range.py

- `parse_range_header` (`hsync_common/http_range.py::parse_range_header`): the single parser for a
  resumed download's `Range` header (`bytes=1000-`, `bytes=0-99`, `bytes=-500`),
  returning `(start, end)` with `end` exclusive, or `None` when the header is
  absent, malformed, multi-range, or outside `[0, size)`. Shared by the two
  serving endpoints — `hsync_client/p2p/server.py` (master download) and
  `hsync_server/api/files/download.py` — so a resume cannot succeed against one
  implementation and fail against the other. Both answer `None` for a present
  header with `416` + `Content-Range: */size`.

## hashing.py

- `is_sha256_hex` (`hsync_common/hashing.py::is_sha256_hex`): wire-facing digest-shape gate — required
  before `hmac.compare_digest` (raises `TypeError` on non-ASCII input).
- `is_lower_sha256_hex` (`hsync_common/hashing.py::is_lower_sha256_hex`): lowercase-only variant, single
  definition for the tombstone keys and the peer-download keys
  (`tombstone._is_valid_key`, `peer_download._is_lower_sha256`).
- `verify_sha256_digest` (`hsync_common/hashing.py::verify_sha256_digest`): the
  constant-time comparison both upload receivers use. It gates both operands
  through `is_sha256_hex` before `compare_digest` (non-ASCII would raise); the
  comparison is case-sensitive, matching the wire field. Consumers: the client P2P upload integrity check and the
  server `_verify_upload_checksum`.
- `sha256_hex` (`hsync_common/hashing.py::sha256_hex`): the producer twin — the
  privacy-preserving key derivation shared by the tombstones
  (`_util.tombstone_key`, `models/arbitration.conflicted_copy_name`), the server (`auth._cache_key`),
  the client (`p2p_inventory.default_p2p_inventory_path`, `identity.InstanceLock`),
  and the desktop (`deletion_risk` posture id). The only inline
  `hashlib.sha256(...).hexdigest()` left is over **bytes** (e.g.
  `p2p_inventory` frame hashing) or streamed file digests, which this str-keyed
  helper does not cover.
- `adaptive_chunk_size` (`hsync_common/hashing.py::adaptive_chunk_size`) picks a tier from file size.
- `compute_sha256` (`hsync_common/hashing.py::compute_sha256`) + async `compute_sha256_async`
  (`hsync_common/hashing.py::compute_sha256_async`) — the async variant imports `asyncio` **inside** the
  coroutine, so importing this module (e.g. through
  `protocol.pairing` on the client CLI fast path) never pays the `asyncio`
  startup cost; keep it that way when refactoring.
- `compute_sha256_stream` (`hsync_common/hashing.py::compute_sha256_stream`) hashes an already-open
  descriptor (`BinaryDigestSource` — the narrow `readinto`/`readable` protocol
  the single-pass C hasher needs), so a caller can pair the digest with the
  `fstat` results of that same descriptor. Consumer:
  `hsync_common/models/file.py::File.get` (coherent metadata snapshot,
  ADR-0063).
- `digest_of_descriptor` (`hsync_common/hashing.py::digest_of_descriptor`) is the
  bounded/rewinding variant: reads at most `length` bytes (or EOF), then seeks
  back to 0. Consumers: the client P2P download checksum and the server download
  path, which hash the same descriptor they serve (`ADR-0063`).

## delta/rolling_checksum.py

- `compute_signatures(filepath, block_size)` (streamed, bounded memory) and
  `signatures_for_data(data, block_size)` (in-memory twin for fixture/test
  builders) share the same per-chunk weak+strong helper, so the two paths
  cannot drift.
- `find_matches_to_sink` / `find_matches_file_to_sink` stream the literal
  payload to a `LiteralSink` (`hsync_common/delta/rolling_checksum.py::LiteralSink`
  — only `write` and `tell`), so the serving side can park it on disk through
  `BoundedLiteralSink` (`hsync_common/delta/literals.py::BoundedLiteralSink`),
  which stops writing past `DELTA_MAX_LITERAL_SIZE` without raising.
- The matcher core (`hsync_common/delta/rolling_checksum.py::_find_matches`) is
  two nested loops: the outer one opens a fresh window (`zlib.adler32`) at the
  start and after each copied block, the inner one slides byte by byte with the
  inlined `adler32_roll` until a strong match. The inner loop is the whole cost
  of a changed region, so it holds no fresh-window branch or state flag; plain
  `bytes`/`bytearray` inputs are indexed directly instead of through the
  `memoryview`.
- `plan_delta_download` (`hsync_common/delta/plan.py::plan_delta_download`) — the
  serving side's download-delta decision: bounded match into the literal file,
  then a `DeltaDownloadRefusal` (`literal_payload_too_large`, or
  `too_many_changed_blocks` with its ratio; the literal file is deleted and
  `DeltaDownloadRefusal.payload` builds the `{delta: false, …}` body) or a
  `DeltaDownloadPlan` (ops, literal size, ratio). Metrics, logging, payload
  compression and token issuance stay with the callers. Consumers:
  `hsync-server/hsync_server/api/files/delta/signatures.py::post_delta_signatures`
  and `hsync-client/hsync_client/p2p/delta.py::handle_delta_signatures_post`.
- `reconstruct_and_verify` (`hsync_common/delta/reconstruct.py::reconstruct_and_verify`) — the
  receiver-side invariant: apply the ops into the caller's `*.delta.part`, then
  prove the rebuild with `expected_sha256` + `expected_size`, raising
  `ReconstructionMismatch` (`hsync_common/delta/reconstruct.py::ReconstructionMismatch`, a
  `DeltaError` whose `details["reason"]` is `MISMATCH_HASH`/`MISMATCH_SIZE`).
  Consumers: server `api/files/delta/apply.py`, client
  `p2p_delta.handle_delta_apply` and `delta_transfer.download_file_delta`, each
  mapping the reason to its own error surface.

## compression.py (Zstandard, level 3)

- `should_compress` (`hsync_common/compression.py::should_compress`) — size/extension gate.
- `compress_data`/`decompress_data` (`hsync_common/compression.py::compress_data`),
  `compress_file_to_file` (`hsync_common/compression.py::compress_file_to_file`) — streaming src→dst compression with
  memory bounded by the read chunk (production upload paths).
- `decompress_data(data, max_output_size=...)` enforces a hard cap on the
  decompressed size via a capped streaming read — mandatory for wire-supplied
  payloads (anti decompression-bomb). `decompress_stream`
  (`hsync_common/compression.py::decompress_stream`) is the
  streaming variant for HTTP response bodies (yields capped chunks).
- Thresholds: `MIN_SIZE_FOR_COMPRESSION` 10 KB (`hsync_common/compression.py::MIN_SIZE_FOR_COMPRESSION`),
  upload `MIN_SIZE_FOR_UPLOAD` 32 KB (`hsync_common/compression.py::MIN_SIZE_FOR_UPLOAD`),
  p2p `MIN_SIZE_FOR_P2P` 100 KB (`hsync_common/compression.py::MIN_SIZE_FOR_P2P`) — the
  download direction reuses the `MIN_SIZE_FOR_COMPRESSION` floor;
  `PRECOMPRESSED_EXTENSIONS` frozenset (`hsync_common/compression.py::PRECOMPRESSED_EXTENSIONS`);
  encoding token `CONTENT_ENCODING_ZSTD` (`hsync_common/compression.py::CONTENT_ENCODING_ZSTD`).
  Direction-aware level SSOT: `compression_level` (`hsync_common/compression.py::compression_level`)
  returns `COMPRESSION_LEVEL_FAST` for upload/p2p and `COMPRESSION_LEVEL` for
  download.
- **Thread safety**: zstd instances are **per-thread** via
  `_ThreadLocalZstd` (`hsync_common/compression.py::_ThreadLocalZstd`, a `threading.local()`
  subclass) held in `_zstd_tls` (`hsync_common/compression.py::_zstd_tls`). A decompressor is
  NOT safe for concurrent `decompressobj()` calls — a single module-level
  shared instance corrupted streams (and, with zstandard ≥ 0.25, crashed the
  interpreter) when parallel transfers decompressed simultaneously
  (`hsync-client` parallel downloads/`decompress_stream`). Compression uses the
  per-thread compressor cache (`_compressor_for`, `hsync_common/compression.py::_compressor_for`),
  so no shared mutable decompressor state is ever exposed. Consumers: `hsync-client`
  (parallel transfer threads), `hsync-server` (upload/delta ingestion),
  mirrored fixtures/tests.

## permissions.py (octal SSOT)

- `mode_to_octal` (`hsync_common/permissions.py::mode_to_octal`), `octal_to_mode` (`hsync_common/permissions.py::octal_to_mode`),
  `is_valid_octal_permissions` (`hsync_common/permissions.py::is_valid_octal_permissions`),
  `get_permissions` (`hsync_common/permissions.py::get_permissions`);
  `PERMISSION_MASK = 0o7777` (`hsync_common/permissions.py::PERMISSION_MASK`). Used by `File`/`Dir` and the server upload
  form.
- **Asymmetric special-bits policy** (ADR-0026, `../docs/internal/adr/0026-permission-special-bits-policy.md`):
  - *Read/serialize* keeps the full 12 bits — `mode_to_octal` masks to
    `PERMISSION_MASK = 0o7777`, so a local `setuid` file is transmitted as
    `"4755"` and a special-bit chmod is detected as a permission change (client
    snapshot key uses `st_mode & 0o7777`).
  - *Apply* strips them: `REMOTE_PERMISSION_MASK = 0o777` (`hsync_common/permissions.py::REMOTE_PERMISSION_MASK`) and
    `sanitize_remote_permissions` (`hsync_common/permissions.py::sanitize_remote_permissions`) drop setuid/setgid/sticky from
    peer-supplied strings, so `"4755"` is applied as `"755"`. A remote peer can
    never create a setuid/setgid/sticky object on this host.
  - *Directory floor*: `OWNER_DIRECTORY_ACCESS = 0o700` (`hsync_common/permissions.py::OWNER_DIRECTORY_ACCESS`) is OR-ed onto
    peer-supplied directory modes by the apply helper so a peer `000` can never
    lock the storage owner out of its own tree.
- Apply: `apply_remote_permissions` (`hsync_common/permissions.py::apply_remote_permissions`)
  is the single receiver-side applier (sanitize → mode → OR-floor for
  directories → `chmod`; `skip_if_equal` avoids a redundant syscall and returns
  `None`). Consumers wrap it only for their own concern: client
  `hsync-client/hsync_client/utils/permissions.py::set_permissions`/`set_permissions_on_dir` (sync,
  `skip_if_equal=True`, debug log) and server
  `hsync-server/hsync_server/api/fs_metadata.py::set_permissions`/`set_directory_permissions`
  (`await to_thread(...)`). Metadata-only `PATCH …/files/permissions` (client
  `patch_permissions_remote`, server `api/files/permissions.py`) routes through
  the same wrappers.
- A lossy host is a first-class case: `_IS_WINDOWS` (`hsync_common/permissions.py::_IS_WINDOWS`)
  selects the branch where `canonical_permissions`
  (`hsync_common/permissions.py::canonical_permissions`) maps a stat result to the
  canonical pair (`644`/`755`; `444`/`555` when read-only) and
  `_apply_windows_permissions` (`hsync_common/permissions.py::_apply_windows_permissions`)
  writes or clears only the Read-only attribute. `canonical_permissions` is the
  single stat→mode mapping: `get_permissions` (`hsync_common/permissions.py::get_permissions`),
  `File.get` (`hsync_common/models/file.py::File.get`) and
  `Dir.get` (`hsync_common/models/dir.py::Dir.get`) all call it, so the canonical
  pair reaches every listing/upload path, not only the one-shot helper.
  `has_owner_write`
  (`hsync_common/permissions.py::has_owner_write`) is the portable
  writable/read-only bit and `local_permissions_are_lossy`
  (`hsync_common/permissions.py::local_permissions_are_lossy`) tells a consumer
  when to project a permission comparison onto it (the client announces this as
  the `readonly_permissions` capability). Tests: `hsync-common/tests/test_permissions.py`,
  `hsync-client/tests/test_security_inbound.py`.

## net.py (peer-address normalization)

- `normalize_peer_ip(value)` (`hsync_common/net.py::normalize_peer_ip`) maps an
  IPv4-mapped IPv6 source (`::ffff:a.b.c.d`, what a dual-stack listener reports
  for an IPv4 peer) to the plain IPv4 form; non-mapped values and hostnames pass
  through, an optional `%scope` suffix is ignored while parsing. One host must
  present one identity wherever it is observed: peer records, per-IP rate-limit
  keys, connection budgets and duplicate-identity checks all key on this string.
- Consumers: `hsync-client` (P2P master peer records),
  `hsync-server` (`hsync_server/rate_limiter.py::resolve_client_ip` /
  `::get_client_ip`, so the HTTP limiter and the WS slot budget agree),
  `hsync-rendezvous` (per-source budgets).
- `is_loopback_host(host)` (`hsync_common/net.py::is_loopback_host`) accepts
  `localhost`, IPv4 `127.0.0.0/8` and IPv6 `::1` (bracketed and `%scope` forms)
  after one normalization; hostnames are not loopback. Consumers:
  `hsync-server` (cleartext-bind guard) and `hsync-rendezvous` (plaintext metrics
  bind guard).

## path_validation.py

- `basename` (`hsync_common/path_validation.py::basename`): last path component without a
  `Path` allocation (hot scan path; used by `File`, `is_partial_file`,
  `IgnoreMatcher.matches`).
- Char/name guards: `has_forbidden_chars`, `has_control_chars`,
  `is_reserved_name`, `has_problematic_trailing`.
- `is_valid_filename` (`hsync_common/path_validation.py::is_valid_filename`), traversal guards
  `has_dotdot_component` (`hsync_common/path_validation.py::has_dotdot_component`),
  `is_safe_path_component` (`hsync_common/path_validation.py::is_safe_path_component`),
  `safe_resolve_path` (`hsync_common/path_validation.py::safe_resolve_path`).
- Bucket names: `BUCKET_NAME_PATTERN` (`hsync_common/path_validation.py::BUCKET_NAME_PATTERN`),
  `is_valid_bucket_name` (`hsync_common/path_validation.py::is_valid_bucket_name`).
- `is_within_dir` (`hsync_common/path_validation.py::is_within_dir`): symlink-resolved
  confinement of an already-joined absolute path to a base directory
  (`allow_root=False` also rejects the base itself); the server's WebSocket
  event handlers use it through
  `hsync_server/api/events_handlers/validation.py::is_path_within_bucket`.
- `is_valid_group_name` (`hsync_common/path_validation.py::is_valid_group_name`):
  the P2P group-name rule (`GROUP_NAME_PATTERN`:
  start alphanumeric, then alphanumerics/`.`/`_`/`-`, max
  `MAX_GROUP_NAME_LENGTH`), shared by `hsync-client`
  (`--group`, `HSYNC_P2P_GROUP` validator) and `hsync-desktop`
  (`hsync-desktop/hsync_desktop/settings/validators.py::_validate_group_name`),
  so the GUI and the CLI accept exactly the same names.
- `is_valid_filename` is the **portable-name policy** every device shares: no
  `< > : " / \ | ? *` or control characters, no trailing dot or space, no reserved
  name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, with or without an
  extension), components under 255 bytes. A name outside it is never rewritten:
  the server refuses it (`HSYNC-1007`) and the client leaves the local entry out
  of the run and reports it.
- Wire-facing remote-path validation (`hsync_common/path_validation.py::validate_remote_relpath`):
  `INTERNAL_FILENAMES`
  (`.hsyncignore`/`.hsyncfolder`/`.hsyncstate`/`.hsynctombstones`), `is_internal_name`
  (also matches `*.part`; comparison is case-insensitive so case variants
  like `.HSYNCIGNORE`/`x.PART` are rejected on case-insensitive
  filesystems), `validate_remote_relpath` (rejects `..`, absolute
  paths, drive letters, `\`, forbidden/control chars, reserved names,
  problematic trailing chars, internal artifacts), `resolve_within`
  (validation + `resolve()`/`relative_to()` confinement; new
  `resolve_final=False` kwarg: the final component is NOT dereferenced, so
  delete/replace/symlink-materialisation operate on the LINK entry — a
  dangling link is a real directory entry and must be removable, while
  intermediate directory symlinks stay confined),
  `wire_symlink_target` (rsync `munge` semantics: an ABSOLUTE in-bucket
  target is converted to a path relative to the link's directory for wire
  replication — the sender's filesystem layout must never reach peers — and the
  result always uses POSIX separators; an escaping target or one carrying an
  embedded NUL returns `None`; a relative late-binding target also returns
  `None`),
  `has_late_binding_parent_ref` (`hsync_common/path_validation.py::has_late_binding_parent_ref`):
  a target that has a `..` after a name component (`s/x/..`, `/b/x/../..`)
  re-resolves through whatever `s/x` becomes later, so a check passed now can be
  escaped by a later swap of `s/x` for a link. `is_safe_symlink_target` and
  `wire_symlink_target` reject such targets outright: `..` is accepted only as a
  leading run of a relative target,
  `links_stay_confined` (`hsync_common/path_validation.py::links_stay_confined`):
  moving a directory rebases the relative links inside it, so every rename
  (server WS `rename` handler, server REST rename, client P2P master rename,
  client inbound `renamed` event) refuses a move that turns a link confined now
  into one escaping at its destination; a link that already points outside is
  refused wherever it is used, so it does not block the move,
  `is_safe_symlink_target` (SSOT, shared with the server; a link with no known
  target is never safe; an embedded NUL is
  rejected explicitly, since `Path.resolve(strict=False)` is lexical on a missing
  target). Confinement compares the Win32 extended-length form without its
  `\\?\`/`\\?\UNC\` prefix (`_comparable_path`), so an in-bucket link is not
  falsely rejected while the returned path keeps its original spelling for
  long-path access. Every component
  that can dereference a local path (client scan `sync.get_files_local`,
  client upload `transfer.upload_file`, p2p master listing/download
  `p2p_server`, server listing/download `api/files/*`, WS event handlers)
  uses it to refuse symlinks whose target escapes the bucket.
- Event-payload path keys: `WIRE_PATH_KEYS` + `wire_relpaths`
  (`hsync_common/path_validation.py::wire_relpaths`) —
  SSOT for the set of path-carrying keys (`filepath`, `path`) used by both
  the server relay gate and the client dispatcher.

## transfer_paths.py (same-directory transfer artifacts)

- `transfer_sidecar` (`hsync_common/transfer_paths.py::transfer_sidecar`): the
  single naming rule for the sibling artifacts a transfer writes before its
  atomic commit — `<final>.part`, `<final>.delta.part` (+ parked `.lit`),
  `<final>.backup`. It keeps the readable `<final><suffix>` shape while it fits,
  and otherwise returns `.<sha256(name)><suffix>.part.part` in the same
  directory, so a filename already at the 255-byte component limit can still be
  uploaded, resumed, rebuilt from a delta, snapshotted or swept.
- `needs_compact_name` (`hsync_common/transfer_paths.py::needs_compact_name`):
  the UTF-8 byte test behind it (`MAX_PATH_COMPONENT_BYTES`), reused by callers
  that must recognise an artifact from its own name.
- The compact name always ends in `.part`, so `is_internal_name`
  (`hsync_common/path_validation.py::is_internal_name`) keeps every variant out of
  listings, scans and the wire.
- Consumers: `hsync-server` (`hsync-server/hsync_server/api/files/upload.py::upload_file`,
  `hsync-server/hsync_server/api/files/download.py::download_file`,
  `hsync-server/hsync_server/api/files/list.py::get_upload_status`,
  `hsync-server/hsync_server/api/files/delta/apply.py::delta_apply`,
  `hsync-server/hsync_server/history.py::capture_file`,
  `hsync-server/hsync_server/maintenance.py::_copy_payload`) and `hsync-client`
  (`hsync-client/hsync_client/transfer/download.py::_prepare_download_target`,
  `hsync-client/hsync_client/delta_transfer.py`,
  `hsync-client/hsync_client/p2p/delta.py::handle_delta_apply`,
  `hsync-client/hsync_client/p2p/endpoints/upload.py::_UploadEndpointsMixin._open_upload_destination`).

## fs.py (durable writes, recovery records, converging delete)

- `atomic_write_bytes` / `atomic_write_text` (`hsync_common/fs.py::atomic_write_bytes`,
  `hsync_common/fs.py::atomic_write_text`): write-through-temp + `fsync` + atomic
  `replace`, owner-only by default — the one durability recipe shared by every
  small state file (client ready/trust/identity stores, rendezvous identity/stats,
  server history and trash entry records).
- `atomic_copy` (`hsync_common/fs.py::atomic_copy`): publish an existing file
  atomically by staging it in a `<dst>.part` sibling (`hsync_common/transfer_paths.py::transfer_sidecar`
  with `PARTIAL_DOWNLOAD_SUFFIX`, which the scan and the wire skip), `shutil.copy2`
  (mode/mtime preserved), `fsync`, `replace_with_retry`, and unlink the `.part` on
  any failure. Consumer: `hsync-server` (history snapshot, restore) — the copy
  path an overwrite/restore needs when it cannot hardlink across volumes.
- `move_with_cross_device_fallback` (`hsync_common/fs.py::move_with_cross_device_fallback`):
  `replace_with_retry` first; on `EXDEV` stages a written-through copy in
  `<dst><partial_suffix>`, fsyncs and renames it, then unlinks the source.
  Consumer: `hsync-client` trash move/restore (two former local copies).
- `replace_with_retry` / `remove_with_retry` / `clear_read_only`
  (`hsync_common/fs.py::replace_with_retry`, `hsync_common/fs.py::remove_with_retry`,
  `hsync_common/fs.py::clear_read_only`): `os.replace`/`os.remove` with the bounded
  Windows read-only/sharing retry (clears the attribute on both ends, backs off a
  few times); POSIX stays a single syscall. Consumers: the `hsync-client` sync
  engine and `trash.py`, through `hsync_client/utils/fs_ops.py`, which re-exports
  them.
- Recovery-store records — the trash and the history are the same envelope, so it
  has one definition: `read_json_record` (`hsync_common/fs.py::read_json_record`)
  reads and hands the payload to the caller's parser (a missing/unreadable/
  malformed record is *skipped*, never raised: one damaged entry must not abort a
  sweep) and `write_json_record` (`hsync_common/fs.py::write_json_record`) persists
  the canonical form (`indent=2`, sorted keys, trailing newline, atomic, explicit
  mode). Consumers: `hsync-client` `trash._read_entry`/`_write_entry` and
  `hsync-server` `history._read_entry`/`_write_entry`.
- `apply_recorded_metadata` (`hsync_common/fs.py::apply_recorded_metadata`) — the
  best-effort post-restore re-application of a record's `mtime_ns` + `mode`: the
  bytes are already in place, so a filesystem without POSIX modes (or one that
  refuses the timestamp) must not turn a completed restore into an error.
  Consumers: `hsync-client` trash restore and `hsync-server` history restore
  (previously two identical copies).
- `rmtree_converging` (`hsync_common/fs.py::rmtree_converging`) — recursive delete
  that retries when a writer already past the in-flight window lands an entry
  mid-removal (`ENOTEMPTY`); a missing tree is a no-op, any other error and the
  last attempt's error propagate. Consumers: `hsync-client`
  (`p2p_server._handle_delete`) and `hsync-server` (`handle_deleted_event`).

- `create_symlink_or_skip` (`hsync_common/fs.py::create_symlink_or_skip`) — creates
  a symlink, or logs once per path and returns `False` when the host cannot
  (Windows without Developer Mode, `ENOTSUP` filesystem); ordinary POSIX
  permission errors still propagate. Consumers: `hsync-client` (`event_dispatch`,
  `transfer`, `p2p_server`) and `hsync-server` (`api/files/symlinks.py`).

## upload_status.py (resumable-upload decision)

- `probe_resumable_upload` (`hsync_common/upload_status.py::probe_resumable_upload`)
  owns the order and exact messages of the upload-status endpoint: complete-file
  checksum match, `resume_disabled` (receive-only share), a `.part` at/over the
  expected size (removed), a resumable offset, or a fresh start. The server passes
  its freshness-cached `get_sha256_hash`, the LAN master `compute_sha256`.
  Consumers: `hsync-server` (`hsync-server/hsync_server/api/files/list.py::get_upload_status`) and
  `hsync-client` (`p2p_server._handle_upload_status`).
- `parse_upload_byte_count` (`hsync_common/upload_status.py::parse_upload_byte_count`)
  decodes the upload's `offset`/`size` form fields: absent or empty is `0`, ASCII
  decimal digits are the value, anything else raises `ValueError` naming the
  field (no silent restart or uncapped write). Consumer: the `hsync-client` P2P
  master (`hsync-client/hsync_client/p2p/endpoints/upload.py::_UploadEndpointsMixin._open_upload_destination`);
  mirrored by `hsync-android/app/src/main/java/com/hsync/android/p2p/P2PUploadForm.kt::parseUploadByteCount`.
  The server applies the same domain through `Form(ge=0)`.

## symlink_fs.py (symlink materialisation)

- `materialize_symlink` (`hsync_common/symlink_fs.py::materialize_symlink`):
  target confinement through `is_safe_symlink_target`, same-target idempotency,
  file/link replacement, empty-directory removal, non-empty-directory refusal and
  host-without-symlink-support skip, returning a `SymlinkResult`
  (`hsync_common/symlink_fs.py::SymlinkResult`). Callers keep transport-specific
  echo marking and HTTP mapping. Consumers: `hsync-client` (`transfer`,
  `event_dispatch`, `p2p_server`) and `hsync-server`
  (`hsync-server/hsync_server/api/files/symlinks.py::create_symlink`).

## ignore.py (.hsyncignore matcher)

- `IgnoreMatcher` (`hsync_common/ignore.py::IgnoreMatcher`, pathspec-backed). Process-global active
  matcher: `set_active_matcher` (`hsync_common/ignore.py::set_active_matcher`), `get_active_matcher` (`hsync_common/ignore.py::get_active_matcher`),
  `should_skip` (`hsync_common/ignore.py::should_skip`). `.part` files and `INTERNAL_FILENAMES` are always
  excluded. `_to_relative` strips the bucket root as **resolved or as given**
  (a share reached through a symlink — macOS `/var` → `/private/var` — must match
  either way), normalises native separators (`C:\dir\name`) to `/` before the
  comparison, and strips only a
  leading `./`, so user patterns can match dotfiles. Without any custom pattern
  (no `.hsyncignore`, no extras) the literal defaults are a frozenset lookup
  and only the glob defaults stay in the spec; a custom pattern may negate a
  default, so the split is disabled as soon as one exists.
- When no rule is a negation, `reload` also compiles the spec into one regex
  (`hsync_common/ignore.py::_combined_include_regex`, stored as
  `_CompiledSpec.fast`): without a `!` rule the last match is an exclusion
  whenever any rule matches, so the union is the same verdict, and basename
  globs share their `(?:.+/)?` prefix, scanned once instead of once per rule.
  `matches` applies pathspec's `normalize_file` and searches it; a negation,
  mixed flags or an uncompilable union leave `fast` as `None` and the per-rule
  spec decides. `explain` always uses the spec (it needs the rule index).
- `matches` (`hsync_common/ignore.py::IgnoreMatcher.matches`) is the scan hot
  path; `explain` (`hsync_common/ignore.py::IgnoreMatcher.explain`) is the
  diagnostic entry point and returns an
  `ExclusionReason` (`hsync_common/ignore.py::ExclusionReason`) naming the layer
  and, for `.hsyncignore`, the 1-based line — it reads pathspec's
  `CheckResult.index` against the provenance table (`_CompiledSpec`,
  `hsync_common/ignore.py::_CompiledSpec`) published atomically with the spec,
  so a concurrent `reload` can never pair a spec with another rule table.
  Consumers: hsync-desktop (exclusion report, row tooltip, editor preview).
- `set_extra_patterns` (`hsync_common/ignore.py::IgnoreMatcher.set_extra_patterns`)
  and the `ignore_text` constructor argument change the inputs of a live matcher
  (Settings edits, unsaved editor text); consumers: hsync-desktop.
- `literal_pattern` (`hsync_common/ignore.py::literal_pattern`) /
  `negated_pattern` (`hsync_common/ignore.py::negated_pattern`) build a rule from
  a path: anchored at the bucket root (which also neutralises a leading `!`/`#`),
  glob characters escaped, trailing space escaped, folder rules ending with `/`,
  and `ValueError` for an empty path or a name with a line break or a backslash
  (the matcher normalises `\` as a separator, so no rule could match it). The
  negation must be appended after the rule it cancels; it also outranks a
  built-in default, but **not** a later extra pattern. Consumers: hsync-desktop
  (the file list's exclude/include row action).

## ssl_utils.py (TLS identity)

- `SERVICE_CERT_VALIDITY_DAYS` (7305) — the shared 20-year validity for
  self-signed service identities (ADR-0037); `build_self_signed_certificate`
  (`hsync_common/ssl_utils.py::build_self_signed_certificate`) backdates `NotBefore` by one day for clock skew.
- `generate_ecdsa_private_key` (`hsync_common/ssl_utils.py::generate_ecdsa_private_key`, P-256) — the key type of every HSYNC
  service identity (ADR-0037); `generate_rsa_private_key` (`hsync_common/ssl_utils.py::generate_rsa_private_key`,
  `DEFAULT_KEY_SIZE = 2048`) and `generate_ed25519_private_key` (`hsync_common/ssl_utils.py::generate_ed25519_private_key`) are
  alternate generators that `build_self_signed_certificate` also accepts
  (RSA/ECDSA/Ed25519, `PrivateKey` type alias; Ed25519 signs with no hash
  parameter), used by tests.
- Serialization: PEM cert/key, unencrypted PKCS#8
  `serialize_private_key_unencrypted` (`hsync_common/ssl_utils.py::serialize_private_key_unencrypted`; RSA, ECDSA or Ed25519).
- Fingerprints: `compute_cert_fingerprint`, `verify_cert_fingerprint` — the DER
  SHA-256 domain shared with the service trust contract (ADR-0034/ADR-0037).
- Persistence: `write_pem_keypair` (`hsync_common/ssl_utils.py::write_pem_keypair`) /
  `load_pem_keypair` (`hsync_common/ssl_utils.py::load_pem_keypair`) — the single implementation
  of "write an identity pair with permission-enforced files" (key `0o600`,
  directory `0o700`, modes in `KEY_FILE_MODE`/`PUBLIC_CERT_FILE_MODE`/
  `IDENTITY_DIR_MODE`; each file goes through `atomic_write_bytes` with its
  final mode from creation, so the key is never readable by others mid-write)
  and of loading one back (ECDSA-only validation, stable
  fingerprint). Consumers: `hsync-server` (server TLS certificate, public
  `0o644` cert) and `hsync-client` (P2P master identity, owner-only pair).
- Identity operations: `create_service_identity` (`hsync_common/ssl_utils.py::create_service_identity`,
  always regenerates — rotation) and `load_or_create_service_identity`
  (`hsync_common/ssl_utils.py::load_or_create_service_identity`, loads when both files exist,
  else generates) returning `ServiceIdentity`
  (`hsync_common/ssl_utils.py::ServiceIdentity`: cert/key PEM, fingerprint, paths, `created`,
  `not_valid_after`). Consumers supply only subject/SAN/file modes:
  `hsync-server` `ssl_utils.generate_self_signed_cert` (rotation) and
  `ensure_certificates` (an operator-provided pair is used as-is, any key type),
  `hsync-client` `ssl_utils.load_or_create_master_cert`. The rendezvous keeps its
  own combined-PEM load/rotate (single-file identity + key/cert match check) but
  generates through the same in-memory `generate_service_keypair`
  (`hsync_common/ssl_utils.py::generate_service_keypair`), which
  `create_service_identity` also uses.

## tls_context.py (stdlib-only client contexts and probes)

- `unverified_ssl_context` (`hsync_common/tls_context.py::unverified_ssl_context`) /
  `verified_ssl_context` (`hsync_common/tls_context.py::verified_ssl_context`) are the
  single context builders for TOFU/pinning and chain trust; the verified one takes
  an optional PEM anchor and never swallows a missing/unreadable CA error.
- `fetch_peer_certificate` (`hsync_common/tls_context.py::fetch_peer_certificate`) — one
  raw TLS handshake (SNI + timeout), returning the presented DER certificate and
  propagating `OSError`/`ssl.SSLError` so each caller keeps its own fallback.
  Consumers: `hsync-client` `server_trust.py` server probes and
  `hsync-desktop` server probes.

## exit_codes.py (one-shot process contract)

- `ExitCode` (`hsync_common/exit_codes.py::ExitCode`) — the stable numeric values
  (`0` OK, `1` fatal, `2..5` completed-cycle verdicts, `6` folder unavailable)
  shared by the client process and the desktop's fatal-exit classification. `exit_code_for_result`
  (`hsync_common/exit_codes.py::exit_code_for_result`) owns the severity order
  (folder unavailable > transfer errors > deletion guard > conflicts > OK).

## logger.py

- `BaseInterceptHandler` (`hsync_common/logger.py::BaseInterceptHandler`) routes stdlib logging into loguru with
  markup escaping. `LEVEL_STYLES` (`hsync_common/logger.py::LEVEL_STYLES`); rotation defaults and
  `get_rotation_config` (`hsync_common/logger.py::get_rotation_config`); `build_record_formatter`
  (`hsync_common/logger.py::build_record_formatter`); `configure_handlers` (`hsync_common/logger.py::configure_handlers`).
- **Sink message transform**: `build_message_transform` (`hsync_common/logger.py::build_message_transform`)
  is the single `message_transform` both projects install. With `colors=True` it
  backslash-escapes an unparsed `<` (`escape_unparsed_angle_brackets`,
  `hsync_common/logger.py::escape_unparsed_angle_brackets`; an already-escaped `\<` is left
  alone, because `BaseInterceptHandler` escaped a stdlib record already) and
  colorizes the action labels; a plain/file sink uses `colors=False`. Both variants
  then append any `json_data` payload the record carries (`json_payload`,
  `hsync_common/logger.py::json_payload`, which accepts both loguru `extra` shapes).
  Consumers: `hsync-client/logger.py` and `hsync-server/logger.py` — the escaping is
  what keeps a `<fp>`-style placeholder in a path or a recovery hint from making the
  colorized sink raise and drop the record.
- **The log-line grammar (ADR 0046)** lives here too, so every project writes one
  shape (`<ts> - [pid] [fields…] LEVEL: msg`) whatever its sink:
  `LOG_LEVELS` (`hsync_common/logger.py::LOG_LEVELS`, derived from `LEVEL_STYLES`: the level
  vocabulary), `LOG_LINE_RE` (`hsync_common/logger.py::LOG_LINE_RE`: the parser, tolerating
  timestamps without fractional seconds, `message` = first line only) and
  `format_log_line` (`hsync_common/logger.py::format_log_line`: the renderer for producers
  without loguru, rejecting an unknown level). `format_timestamp`
  (`hsync_common/logger.py::format_timestamp`) delegates to
  `hsync_common/logger.py::_render_timestamp`, which converts an aware instant to UTC before
  appending `Z` (a naive one is taken as UTC). Consumers: `hsync-desktop`
  renders with `hsync-desktop/hsync_desktop/main_window/ui.py::UiBuildMixin._append_desktop_log`
  and parses with `hsync-desktop/hsync_desktop/log_style.py::_fallback_runs`
  (level coloring) plus `hsync-desktop/hsync_desktop/engine/process.py::HsyncEngine._on_stdout`
  (recent-error harvest).

## labels.py (action-label & colorization SSOT)

Single source of truth for the bracketed action labels emitted in client/server
log lines (e.g. `[DOWNLOAD]`, `[LOCAL CREATE]`, `[REMOTE MODIFY]`) and their
loguru colorization. Labels follow the **two-level origin rule** (ADR 0018):
`LOCAL `/`REMOTE ` prefixes mark watching events by origin (this node's watcher
vs peer-caused / inbound dispatch); the empty prefix is reserved for
reconciliation, transfers, previews and server lines.

- `ActionLabel` (`hsync_common/labels.py::ActionLabel`) — `StrEnum` of every label: sync ops
  (`DOWNLOAD`/`UPLOAD`/`RESUME`/`MOVE`/`DELETE`/`CREATE`/`MODIFY`/
  `RENAME`/`PERMISSION`/`SYMLINK`/`IN_SYNC`/`SKIP`/`CONFLICT`/
  `GUARD`/`TOMBSTONE`), dry-run preview (`SYNCED`/`TO_*`), local-origin watcher
  (`LOCAL_*`), remote-origin / inbound (`REMOTE_*`), security/warnings
  (`SECURITY`/`NO_MASTER`/`MASTER_CONFLICT`/`MASTER_TAKEOVER`/`MASTER_YIELD`/
  `MASTER_UNREACHABLE`/`INSECURE_MASTER`/`PAIRING_NEEDED`/`FINGERPRINT_CHANGED`/`AUTH_REQUIRED`/`WATCHER_ERROR` — the
  client emits the latter when its local file watcher cannot start because the
  kernel inotify limits are exhausted, category `warning`), infrastructure
  (`WS`), lifecycle phase (`INITIAL_SYNC` — emitted by the client at the start
  of a run's first full reconcile, category `phase`), readiness state (`READY`
  — emitted by the client when watcher + event channel are up, category `create`).
- `LABEL_CATEGORIES` (`hsync_common/labels.py::LABEL_CATEGORIES`) — semantic category → loguru color tag pair
  (transfer→cyan, upload/create→green, modify/rename→blue, delete→red,
  permission/infrastructure→magenta, in_sync→dim, warning→yellow, security→red,
  phase→bold white). Labels are grouped by *kind* of operation, not one color
  per label.
- `_LABEL_CATEGORY_MAP` (`hsync_common/labels.py::_LABEL_CATEGORY_MAP`) — label → category (the binding table);
  `LABEL_STYLES` (`hsync_common/labels.py::LABEL_STYLES`) is the derived label → color-tag view consumed by
  `colorize_labels`.
- `colorize_labels(message, use_colors)` (`hsync_common/labels.py::colorize_labels`) — wraps every known
  label in the message with its category's color tags; a no-op when
  `use_colors=False`. Labels are processed **longest-first** so that shorter
  labels (e.g. `[DOWNLOAD]`) are never substituted inside longer prefixed
  labels (e.g. `[REMOTE DOWNLOAD]`), preventing corrupted double-wrapping.
  Wired into the loguru `message_transform` of both client
  (`hsync_client/telemetry/logger.py`) and server (`hsync_server/logger.py`) formatters.
- `resolve_label(prefix, name)` (`hsync_common/labels.py::resolve_label`) — resolves a label stem (with optional
  `""`/`"LOCAL "`/`"REMOTE "` prefix) to its bracketed string via
  `ActionLabel`, falling back to verbatim interpolation for unregistered debug
  tags. Shared by the watchdog handlers (`BaseFileEventHandler._label`) and the
  inbound event dispatcher (`event_dispatch._tag`) so the two transports cannot
  drift apart.

> `LABEL_STYLES`/`ActionLabel` live only here: client
> (`hsync-client/hsync_client/config/constants.py::ActionLabel`) and server (`hsync-server/hsync_server/constants.py::ActionLabel`)
> re-export `ActionLabel` from here.

## clock.py (clock-offset SSOT, ADR-0023)

- `compute_clock_offset` (`hsync_common/clock.py::compute_clock_offset`) / `measure_clock_offset` (`hsync_common/clock.py::measure_clock_offset`):
  NTP-style HTTP/RTT offset against the server/master `/api/v1/time` endpoint
  (client-server mode).
  `measure_clock_offset` returns `None` on non-200 or when `timestamp` is
  missing/null/bool/non-numeric/non-finite — a malformed payload degrades the
  measurement, it never raises into the caller.
- SNTP (explicit opt-in): `parse_ntp_hosts` (`hsync_common/clock.py::parse_ntp_hosts`) parses the
  `HSYNC_NTP_HOSTS` CSV and `parse_ntp_targets` (`hsync_common/clock.py::parse_ntp_targets`)
  normalises it to `(host, port)` entries (defaults are never probed automatically),
  `measure_clock_offset_ntp` (`hsync_common/clock.py::measure_clock_offset_ntp`, median of several UDP round-trips, RFC
  4330) and `measure_clock_offset_ntp_multi` (`hsync_common/clock.py::measure_clock_offset_ntp_multi`, probes hosts in order
  until one answers). All failures ⇒ `None`; the caller keeps any trusted basis
  (the serving node's local clock or a measured anchor) and sync never blocks. `_sntp_probe_once` (`hsync_common/clock.py::_sntp_probe_once`)
  uses a *connected* UDP socket: a dead endpoint surfaces ICMP
  port/host-unreachable as an immediate `ECONNREFUSED` (fails in ~0s instead
  of blocking for the full per-probe timeout) and datagrams from other
  sources are kernel-filtered.
- Process-local store: `ClockOffsetStore` (`hsync_common/clock.py::ClockOffsetStore`) + module singleton
  `offset_store` + `correct_mtime()` (`hsync_common/clock.py::correct_mtime`) — `corrected_mtime =
  local_mtime + measured_offset` (int), consumed when a version is
  self-recorded/advertised. `begin_epoch` / `end_epoch` freeze that basis for
  one sync cycle so a late probe cannot mix clocks mid-cycle (consumer:
  `hsync-client` `sync()`). Never persisted, never writes the system clock.
  Anchors are ranked (`hsync_common/clock.py::ClockSource` +
  `CLOCK_SOURCE_PRECEDENCE`): `local` < `rendezvous` < `ntp` < `master` <
  `server`. `MASTER` is a consumer-side label only (never a wire value);
  `LOCAL` is the serving node's own clock basis and is reportable. Writers, one
  rule each: `record_measured` (`hsync_common/clock.py::ClockOffsetStore.record_measured`)
  adopts a measurement only when its source outranks the anchor in force and
  composes the root distance as `rtt/2 + reference_uncertainty`;
  `record_local_basis` (`hsync_common/clock.py::ClockOffsetStore.record_local_basis`)
  installs the serving node's own clock (offset 0, source `LOCAL`);
  `revoke` (`hsync_common/clock.py::ClockOffsetStore.revoke`) drops only the
  trust that source established; `record_untrusted` (`hsync_common/clock.py::ClockOffsetStore.record_untrusted`)
  states that no reference answered. `is_trusted()` (`hsync_common/clock.py::ClockOffsetStore.is_trusted`)
  also requires `age() <= CLOCK_OFFSET_MAX_AGE_SECONDS` for a measured anchor;
  `LOCAL` does not expire because it is the clock itself, not a claim about it.
  `observe()` revokes trust on a wall/monotonic divergence above
  `CLOCK_STEP_THRESHOLD_SECONDS` (a time-daemon step, a suspended VM). A host
  that cannot vouch for its clock advertises `0` (unknown) for its side of the
  corrected-mtime tie-break, so content identity decides (ADR-0054). A slave
  adopts a serving node's `LOCAL` basis only when its round trip is within
  `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS`, otherwise it records no trust and
  reports `clock_mismatch`. The
  comparator never reads local trust: a mtime difference inside the fixed
  `CORRECTED_MTIME_TIE_BREAK_BOUND_SECONDS` guard (passed as `mtime_uncertainty`
  to `models/version.py::resolve_three_way`) is not an order (ADR-0023/0055).
  Android mirrors all of it in `TimeSync.kt`.
- Anti conflict-engineering: `clamp_wire_corrected_mtime` (`hsync_common/clock.py::clamp_wire_corrected_mtime`) clamps
  peer-supplied corrected mtimes beyond
  `constants.CORRECTED_MTIME_MAX_FUTURE_SKEW = 300 s`; the receiver-side guard
  used by every consuming hub is `clamp_incoming_corrected_mtime` (`hsync_common/clock.py::clamp_incoming_corrected_mtime`,
  reference = `now_corrected()` at `hsync_common/clock.py::now_corrected`, i.e. `correct_mtime(time.time())`).
  Wired in: `hsync-server` upload/delta-apply, client p2p master upload and
  remote decode; Android mirror `TimeSync.kt`.
- Metadata convergence: `constants.MTIME_PROPAGATION_TOLERANCE_SECONDS = 1 s`
  is the divergence threshold above which a content-identical `touch` is
  propagated. Consumers: `hsync-client` `sync.get_sync_actions` /
  `sync_state.mtime_diverges`, `hsync-server`
  `apply_metadata_to_existing_file`, client LAN PATCH handler.
- `uncorrect_mtime` (`hsync_common/clock.py::uncorrect_mtime`, inverse of `correct_mtime`) converts a
  wire-supplied corrected time back to the local raw clock before writing it to
  the filesystem. Consumers: `hsync-client` (`sync._apply_local_mtime`, LAN
  master PATCH handler), `hsync-android` mirror.
- Android mirror: `TimeSync.kt` (same SNTP + HTTP/RTT algorithms).

> SNTP parameters (`NTP_PORT`, `NTP_TIMEOUT_SECONDS`, `NTP_PROBES_PER_HOST`,
> `CORRECTED_MTIME_MAX_FUTURE_SKEW`) live in the `constants.py` Clock
> Synchronisation section. `HSYNC_NTP_HOSTS` is explicit-only: no public host is
> probed without it.

## hsync_common/models/arbitration.py (causal upload gate, ADR-0022)

- `decide_arbitration` (`hsync_common/models/arbitration.py::decide_arbitration`) — pure decision
  for an incoming version against the stored one: tolerant wire-vclock parse,
  `resolve_three_way`, then the outcome mapping
  (`accepted` / `accepted_conflict_won` / `superseded` / `conflict_lost`) plus
  the clock and corrected mtime the receiver must record. Persistence-free: the
  caller reads/applies its own store.
- `plan_self_record` (`hsync_common/models/arbitration.py::plan_self_record`) — the out-of-band
  anti-aliasing advance (disk content ≠ stored base) as a `SelfRecord`
  (`hsync_common/models/arbitration.py::SelfRecord`), applied by the caller under its own CID.
- `apply_self_record` (`hsync_common/models/arbitration.py::apply_self_record`) — the whole
  anti-aliasing step both receivers run: `plan_self_record` on the store's current
  version, the write under the receiver's cid, and the re-read record to arbitrate
  against. `persist=True` (the server) flushes at once, because a `reset_cache()` or
  a restart must not lose an advance that listings keep advertising; the P2P master
  keeps the default and flushes at its cycle boundary
  (`hsync-client/hsync_client/state/sync_state.py::flush`). The store parameter is the
  structural `hsync_common/models/arbitration.py::VersionStoreLike` protocol, so both
  `SyncStateStore` bindings satisfy it without a common base class.
- `arbitrate_upload_for_store` (`hsync_common/models/arbitration.py::arbitrate_upload_for_store`) —
  the store-bound entry point: `apply_self_record` (skipped for a `None` relpath,
  i.e. when the receiver cannot derive one) followed by `decide_arbitration`.
  Consumers: `hsync-server/hsync_server/arbitration.py` and
  `hsync-client/hsync_client/arbitration.py`, so only the store/CID binding stays
  project-specific.
- `conflicted_copy_name` (`hsync_common/models/arbitration.py::conflicted_copy_name`) — canonical
  `<stem>_conflicted_copy_<ts>_<cid>.<ext>` loser path (ADR-0021). A name that would exceed the
  component limit (`hsync_common/transfer_paths.py::needs_compact_name`) uses the stem's digest
  instead, keeping the marker; the extension is kept only when it still fits. The server and the
  P2P master (client) both call it directly, so their conflict copies are bounded identically.
- Consumers: `hsync-server/hsync_server/arbitration.py` and `hsync-client/hsync_client/arbitration.py`
  (thin store/CID bindings), shared tests.

## hsync_common/models/tombstone_store.py (record/clear glue, ADR-0003)

- `record_deletion_marker` (`hsync_common/models/tombstone_store.py::record_deletion_marker`) — record
  one marker, then `prune()` + `save()`: the marker reaches disk before the caller
  answers a peer, and expired ones are dropped on the same write.
- `clear_deletion_marker` (`hsync_common/models/tombstone_store.py::clear_deletion_marker`) — drop one
  marker and save only when one existed, so a re-created file with no prior
  deletion pays no SQLite transaction.
- Both are re-exported from `models/tombstone.py` and keep only the caller-specific
  parts outside (which store, which lock: the server's per-bucket registry vs the
  client's per-folder cache). Consumers: `hsync-server/hsync_server/tombstones.py` and
  `hsync-client/hsync_client/state/tombstones.py`.

## hsync_common/models/sentinel.py (`.hsynckeep` lifecycle)

- `ensure_sentinel` (`hsync_common/models/sentinel.py::ensure_sentinel`) — create the marker only
  when the directory has no syncable entry; `dir_has_syncable_entry`
  (`hsync_common/models/sentinel.py::dir_has_syncable_entry`) is that read-only rule
  (a subdirectory counts as content) exposed to callers such as the client's
  empty-directory verdict; `prune_sentinel`
  (`hsync_common/models/sentinel.py::prune_sentinel`) drops the marker once the
  directory holds content, so a marker always means "empty here". `is_sentinel_file`
  (`hsync_common/models/sentinel.py::is_sentinel_file`) and `remove_empty_dir`
  (`hsync_common/models/sentinel.py::remove_empty_dir`, `keep_root` guard) own the reverse rule.
- `prune_empty_ancestors(dir_path, keep_root=...)`
  (`hsync_common/models/sentinel.py::prune_empty_ancestors`) removes the empty
  chain up to (but never including) the bucket root and returns the count.
  Consumers: server delete (`api/file_utils.py`) and the client P2P master
  delete handler.
- Consumers: server delete path (`api/file_utils.py`) and client
  (`sync.ensure_sentinel` / `sync.prune_sentinel` and the
  `sync.ensure_hsynckeep_files` walk, the P2P watchers,
  `utils.paths.safe_rmdir_if_empty`), so both leave the same tree.

## hsync_common/delta/token_store.py (single-use download tokens)

- `DeltaTokenStore` (`hsync_common/delta/token_store.py::DeltaTokenStore`) — TTL + count/storage
  caps, lazy expiry, cached storage accounting, atomic payload adoption
  (`issue` / `issue_from_file` / `lookup` / `is_expired` / `consume` /
  `discard` / `reset`). `DeltaTokenEntry` (`hsync_common/delta/token_store.py::DeltaTokenEntry`)
  carries `bucket`/`compressed`/`meta`; `TokenStoreFull` /
  `TokenStoreStorageFull` are the two capacity refusals. The optional
  per-account caps (`max_tokens_per_account`, `max_storage_bytes_per_account`,
  enforced by `DeltaTokenStore._reserve_account_locked` against the
  `account_id` passed to `issue`/`issue_from_file`) stop one account from
  filling the global budget; `0` disables them. The server maps either refusal
  to the `delta_budget_exhausted` member of
  `hsync_common/delta/plan.py::DeltaRefusalReason`.
- Consumers: `hsync-server/api/files/delta/tokens.py` (metrics + bucket dir) and
  `hsync-client/p2p_delta.py` (process temp dir), tests.

## defaults.py (CLI/GUI shared defaults)

- User-facing defaults that must agree between the `hsync` CLI and the desktop
  GUI, which cannot import the client package: `HTTP_TIMEOUT_DEFAULT`,
  `STABILITY_DELAY_DEFAULT`, `RECONNECT_DELAY_DEFAULT`,
  `SYNC_DIRECTION_DEFAULT`, `MAX_CONCURRENT_TRANSFERS_DEFAULT`,
  `MASS_DELETE_GUARD_DEFAULT`, `MASS_DELETE_THRESHOLD_DEFAULT`,
  `MASS_DELETE_PERCENT_DEFAULT`, `MIN_FREE_DISK_SPACE_DEFAULT`,
  `MAX_INBOUND_SIZE_MB_DEFAULT`, `BANDWIDTH_MIN_BPS`, `BANDWIDTH_MAX_BPS`,
  `MAX_WAIT_TIMEOUT_DEFAULT`, `P2P_SERVE_BLOCKS_DEFAULT`,
  `P2P_FETCH_FROM_PEERS_DEFAULT`, `P2P_PUBLISH_INVENTORY_DEFAULT`,
  `P2P_PEER_READ_CAP_DEFAULT`, `P2P_PEER_SOURCES_MAX_DEFAULT`,
  `DELETION_POLICIES`, `DELETION_POLICY_DEFAULT` and the trash bounds
  `TRASH_RETENTION_DAYS_DEFAULT`, `TRASH_RETENTION_DAYS_MAX`,
  `TRASH_QUOTA_PERCENT_DEFAULT`, `TRASH_QUOTA_FLOOR_MB_DEFAULT`,
  `TRASH_MAX_SIZE_MB_DEFAULT`.
- The **trash bounds** (`TRASH_*`) are read by `hsync-client`
  (`hsync-client/hsync_client/sync/trash.py::trash_settings` and
  `hsync_common/models/trash.py::TrashSettings.budget`) and by `hsync-desktop`
  (`hsync-desktop/hsync_desktop/settings/cli_args.py::get_trash_retention_days`);
  the defaults are re-exported by `hsync-desktop/hsync_desktop/config.py` for the
  settings spin boxes, so a value the GUI emits is one the CLI accepts. The budget is a **share of the filesystem
  hosting the trash** with a floor (the recycle-bin model); an explicit
  `--trash-max-size` overrides both and `0` means "derive it".
- `DELETION_POLICIES` (`propagate`/`keep`) is the deletion-policy vocabulary
  shared by `hsync-client` (`--deletion-policy` / `HSYNC_DELETION_POLICY`, read
  once through
  `hsync-client/hsync_client/config/model.py::deletions_are_kept`), `hsync-desktop`
  (aliased as `hsync-desktop/hsync_desktop/config.py::DELETION_POLICIES`, used by
  the Sync-tab combo and the backup badge) and the Kotlin mirror
  `hsync-android/app/src/main/java/com/hsync/android/domain/model/DeletionPolicy.kt::DeletionPolicy`.
- `MIN_FREE_DISK_SPACE_DEFAULT`/`_MIN`/`_MAX` are **bytes** (500 MiB / 0 /
  100 GiB): the unit `shutil.disk_usage` reports. The operator-facing form is a
  size string parsed by `hsync_common/format.py::parse_size` (see `disk.py` below); the
  desktop derives its MB spin-box bounds with `hsync_common/disk.py::BYTES_PER_MB`.
- The accepted range of every bounded knob lives here too: the `*_MIN`/`*_MAX`
  pairs for HTTP timeout, stability delay, max-wait timeout, reconnect delay,
  resync interval, concurrent transfers, free-space/inbound caps and the p2p
  caps (`hsync_common/defaults.py::MAX_WAIT_TIMEOUT_MIN`). The CLI validates against them and
  the GUI clamps to them, so a value the GUI emits is always accepted by the CLI.
- `MAX_WAIT_TIMEOUT_DEFAULT` (`hsync_common/defaults.py::MAX_WAIT_TIMEOUT_DEFAULT`) is the
  upper bound on one upload slot's stability wait. The wait ends as soon as
  size+mtime settle, so it does not penalise large files; keeping it short bounds
  how long a pooled slot can be parked by a file that never settles.
- `hsync_client.config.constants` and `hsync_desktop.config` re-export the values and
  bounds under their own names; GUI-only guardrails (a taller minimum than the
  CLI allows) and GUI-exclusive defaults stay in `hsync_desktop/config.py`.
  Consumers: `hsync-client`, `hsync-desktop`, tests
  (`hsync-common/tests/test_defaults_bounds.py`,
  `hsync-desktop/tests/test_defaults_parity.py`,
  `hsync-client/tests/test_cli_option_parity.py`).

## runtime.py (container / TTY / cgroup detection)

- `ContainerInfo` (`hsync_common/runtime.py::ContainerInfo`) — frozen dataclass: `is_container`,
  `runtime`, `method` (which probe produced the verdict).
- `detect_container` (`hsync_common/runtime.py::detect_container`) — probes in precedence order:
  `container` env var, `/.dockerenv`, `/run/.containerenv`, runtime markers in
  `/proc/1/cgroup` (docker / podman / kubernetes / containerd). Never raises.
- `is_tty_interactive` (`hsync_common/runtime.py::is_tty_interactive`) — True only when stdin **and** stdout
  are TTYs; False in containers without `-t`, systemd units, cron, pipes.
- `color_output_enabled` (`hsync_common/runtime.py::color_output_enabled`, `hsync_common/runtime.py::ColorMode`) — color
  gate SSOT used by the client/server loggers and forced by the Desktop (which
  captures the client's pipe): `auto` = TTY + `NO_COLOR` env (no-color.org),
  `always` = forced (wins over `NO_COLOR`), `never` = off. An unknown mode raises.
- `effective_cpu_count` (`hsync_common/runtime.py::effective_cpu_count`) — host
  `os.cpu_count()` bounded by the cgroup CPU quota (fractional quotas round up).
  Consumers: `hsync-server` compression workers and `hsync-client` transfer
  worker sizing; the memory cap remains client-specific.
- `get_memory_limit_bytes` (`hsync_common/runtime.py::get_memory_limit_bytes`) / `get_cpu_quota_cores`
  (`hsync_common/runtime.py::get_cpu_quota_cores`) — cgroup v2 (`memory.max`, `cpu.max`) with v1 fallback;
  the memory limit resolves the process's **own** (possibly nested) cgroup from
  `/proc/self/cgroup` first (`_process_cgroup_memory_limit`), so a systemd
  `MemoryMax=` or a service slice is honoured, then falls back to the mount root.
  `None` = unlimited/unknown. Unlike `os.cpu_count()`, the CPU quota reflects
  container limits, not host hardware. Consumers: `hsync-client`
  (`_get_optimal_workers` now uses `effective_cpu_count` and keeps the memory
  limit as an additional cap inside containers, 8 MiB/worker budget; on bare
  metal the memory probe is `None` and only the CPU count applies),
  `hsync-rendezvous` (`resources.py`), `runtime_summary`.
- `total_memory_bytes` (`hsync_common/runtime.py::total_memory_bytes`) / `available_memory_bytes`
  (`hsync_common/runtime.py::available_memory_bytes`) — `sysconf` physical RAM and
  `/proc/meminfo` `MemAvailable` capped by the cgroup limit; `None` when the
  source is unreadable (the rendezvous then applies its conservative fallback).
- `runtime_summary` (`hsync_common/runtime.py::runtime_summary`) — one-line startup log line composed
  from the probes above; logged by both client (`run_sync`) and server
  (`__main__`) at startup.

## format.py / time_utils.py / text.py / env.py / coercion.py / exceptions.py

- `format_bytes` (`hsync_common/format.py::format_bytes`) renders binary units with a **space
  before the unit** (`"500 B"`, `"1.5 MB"`, the SI convention and the Android app's form) in logs
  and UI alike; `parse_size` (`hsync_common/format.py::parse_size`) is
  its inverse: it parses `"500MB"`/`"2GB"`/`"0"` (binary multiples, `K`/`KiB`
  spellings accepted, `require_unit=True` rejects a bare non-zero number) into
  bytes, and is the single parser behind `--min-free-disk-space`,
  `HSYNC_MIN_FREE_DISK_SPACE`, the WD OS5 field and `hsync-client/hsync_client/utils/throttle.py::parse_bandwidth`;
  `format_duration` (`hsync_common/format.py::format_duration`)
  — `subsecond=True` renders sub-second durations as `"120ms"` / `"5.2s"` for
  transfer timing; default `False` preserves the whole-second compact style.
- `mbps_to_bps` / `bps_to_mbps` (`hsync_common/format.py::mbps_to_bps`,
  `hsync_common/format.py::bps_to_mbps`) are the shared MB/s ↔ B/s conversion
  with the `BANDWIDTH_MIN_BPS`/`BANDWIDTH_MAX_BPS` clamp; consumers are the
  desktop settings dialog, bandwidth dialog and status-bar action.
- `format_local_minutes` (`hsync_common/time_utils.py::format_local_minutes`)
  renders an epoch timestamp as local `YYYY-MM-DD HH:MM` (invalid/zero values
  render empty). Consumers: client trash list, server history list, desktop
  trash dialog.
- `time_utils.to_epoch` (`hsync_common/time_utils.py::to_epoch`) treats **naive datetimes as UTC**
  (matching naive ISO strings): deterministic across hosts, independent of the
  caller's local timezone. `to_iso` and `conflict_timestamp` reject naive
  datetimes instead.
- `escape_loguru_markup` (`hsync_common/text.py::escape_loguru_markup`), `safe_json_for_log` (`hsync_common/text.py::safe_json_for_log`),
  `compact_json_str` / `compact_json_bytes` (`hsync_common/text.py::compact_json_str`): the single canonical compact
  wire-JSON encoder (`ensure_ascii=False`, `allow_nan=False`, `separators=(",", ":")`), shared by
  the hsync-client LAN payloads (byte responses and `aiohttp`/`websockets` text frames),
  the hsync-server streamed listing body and `protocol.peer_download` limits.
- `load_env_file` (`hsync_common/env.py::load_env_file`).
- `coerce_int` / `coerce_float` (`hsync_common/coercion.py::coerce_int`,
  `hsync_common/coercion.py::coerce_float`) are the single lenient conversion for
  values that arrive untyped (wire JSON, persisted rows, config/env strings):
  `int`/`float`/numeric `str` are accepted while `bool`, `None` and non-numeric
  values yield `None`, so the caller applies its own default. Shared by the model
  parsers (`models/version.py`, `models/tombstone.py`, `models/version_store.py`,
  `models/trash.py`) and `clock.py::parse_incoming_corrected_mtime`;
  `coerce_float` returns `inf`/`nan`, so a bounded caller checks `math.isfinite`.
- `is_strict_int` (`hsync_common/coercion.py::is_strict_int`) is the strict
  counterpart for typed fields: an `int` (never a `bool`) within
  `minimum..maximum`. The protocol validators and model parsers use it instead of a
  local `isinstance` chain; `hsync_common/protocol/peer_download.py::is_wire_int`
  binds it to the signed 64-bit wire range for `peer_download` and
  `transfer_progress`.
- `HSyncError` base (`hsync_common/exceptions.py::HSyncError`) with `to_dict()` JSON
  serialization; each project subclasses it with its own `error_code` /
  `default_message`.

> Human-facing summaries of compression/constants: `../docs/architecture.md`.

## upnp.py (SSDP/SOAP IGD client, SSRF-hardened)

- `discover_igd(timeout=2.0, local_ip=None)` (`hsync_common/upnp.py::discover_igd`) — M-SEARCH over SSDP,
  then a reply gate that refuses an off-LAN source, a non-http(s)/non-private-IP
  `LOCATION`, and a `LOCATION` host different from the reply source
  (`_location_host_matches_source`). Tests and the `hsync-rendezvous` SSDP fuzz
  target monkeypatch `_igd_service_from_location` (looked up at call time).
- Validators: `is_lan_unicast_address` (RFC1918 + ULA `fc00::/7`; no link-local,
  loopback or public), `is_private_http_location` (http(s) IP-literal only; no
  hostname/userinfo), `_control_url_on_base` (relative only; no host escape),
  `no_redirect_urlopen` / `_NoRedirect` (a 3xx is never followed).
- SOAP: `build_add_mapping_soap` / `build_delete_mapping_soap`,
  `add_port_mapping` / `delete_port_mapping`, `parse_soap_error`; `_soap_post`
  accepts an `http_post` transport seam. Every XML body (description and SOAP
  fault) goes through `_parse_bounded_xml`: read capped at `_MAX_XML_BODY_BYTES`
  and refused when it carries `<!DOCTYPE`/`<!ENTITY`, so a device cannot expand
  entities beyond the bytes it sent.
- Consumers: `hsync-client` `upnp.py` (`UpnpMapper`, TCP), `hsync-rendezvous/python`
  `upnp.py` (`UpnpManager`, UDP; re-exports the core for its tests/fuzz).

## stun.py (RFC 5389 binding codec, one wire contract for two repositories)

The direct p2p data plane needs the server-reflexive address of the exact UDP
socket a peer will hole-punch from: the node answers a binding request on its
QUIC/UDP port, the peer publishes what it learns, and the *master* answers the
same request on its own data socket. The encoder therefore lives here, not in
either consumer:

- `build_binding_request(transaction_id)` / `new_transaction_id()` — the bare
  20-byte request; the id is what a response must echo.
- `is_binding_request(data, max_request_bytes=...)` — strict (type `0x0001`,
  magic cookie `0x2112A442`, attribute length a multiple of four and within the
  caller's bound, no trailing bytes).
- `binding_response(data, host, port, max_request_bytes=...)` — type `0x0101`
  with one `XOR-MAPPED-ADDRESS` (0x0020) built from the datagram source: IPv4
  (32-byte answer), IPv6 (44-byte, XOR also against the transaction id), and an
  IPv4-mapped IPv6 source answered as IPv4.
- `parse_binding_response(data, transaction_id)` → `MappedAddress` — refuses a
  response that echoes another id, so an off-path datagram cannot set a peer's
  public endpoint. `MappedAddress` is also the client's single public-address
  type (`hsync-client/hsync_client/net/stun.py::observed_address` builds one from
  the rendezvous `ack`).
- Policy stays in the consumers: the node passes `limits.STUN_MAX_REQUEST_BYTES`
  and owns the per-source token bucket; the client passes its own bound and owns
  the probe timeout/retry budget. No function keeps state.
- Consumers: `hsync-rendezvous/python` (`hsync-rendezvous/python/src/hsync_rendezvous/transport/stun.py::StunResponder`),
  `hsync-client` (`stun.py` probe/parse, `p2p_direct.py` master answer), tests.


## listing.py (bucket listing SSOT)

The bucket listing published to peers is the same on every surface — hidden /
ignored entries filtered, symlinks emitted structurally and never dereferenced,
bucket-relative paths, deterministic order, streamed JSON array body:

- `file_entry` (`hsync_common/listing.py::file_entry`) accepts the already-resolved
  bucket-relative path (`rel=`) so a caller that also needs it for the version
  JOIN does not compute it twice.
- `iter_json_array` (`hsync_common/listing.py::iter_json_array`) — `[` / items / `]`
  generator using `compact_json_bytes`, **batched** up to `batch_bytes` (64 KiB):
  `StreamingResponse` iterates a sync generator with one
  `anyio.to_thread.run_sync` per yielded chunk, so one fragment per entry cost
  ~0.4 ms/file of thread hops on the server; batching removes them while peak
  memory stays O(batch + one entry). Consumed by the server's
  `StreamingResponse` (`get_files`, `get_dirs`) and the P2P master listing.
- `iter_dir_entries` (`hsync_common/listing.py::iter_dir_entries`) — `{path, permissions}` per
  directory (dir-symlinks skipped); server `GET …/dirs` and client
  `p2p_server._handle_list_dirs`.
- `iter_bucket_entries` (`hsync_common/listing.py::iter_bucket_entries`) — `(abs_path,
  Symlink | None)` walk with the hidden filters and the
  `is_safe_symlink_target` confinement check; `start_dir` (server subdirectory
  listing), `skip_suffixes` (server `BACKUP_SUFFIX`) and
  `include_dir_symlinks` (server lists dir-symlinks, the client's sync scan does
  not). The per-entry link probe is `hsync_common/listing.py::_is_symlink`:
  `os.path.islink` from Python 3.14, where `Path.is_symlink` is exactly that;
  older versions keep `Path.is_symlink`, which re-raises some `lstat` errors. Consumers: `hsync-client` `sync.iter_bucket_entries` (wrapper) and
  `p2p_server._handle_list_files`, `hsync-server`
  `api/files/list.py._iter_file_entries`.
- `file_entry` (`hsync_common/listing.py::file_entry`) / `symlink_entry`
  (`hsync_common/listing.py::symlink_entry`) — the wire dict with a bucket-relative
  `filepath` (a path outside the bucket is kept verbatim); `symlink_entry`
  returns `None` for an escaping target.

## disk.py (free-space guards)

- `check_free_space` (`hsync_common/disk.py::check_free_space`) — the single "can this
  filesystem hold the write" rule: `free >= reserve_bytes + incoming_bytes`,
  returning `FreeSpaceCheck` (`hsync_common/disk.py::FreeSpaceCheck`: `ok`, `free_bytes`,
  `required_bytes`, `error`, plus `free_mb`/`required_mb` for messages). A probe
  failure (`OSError`) yields `ok=True` + `error`, never a rejection; a
  non-positive reserve disables the check. The reserve is always **bytes**: the
  unit `shutil.disk_usage` reports and the one every consumer stores.
- One operator surface exists for that reserve: a size string (`"500MB"`,
  `"2GB"`, `"0"` = disabled) parsed by `hsync_common/format.py::parse_size` into bytes —
  `--min-free-disk-space` (client), `HSYNC_MIN_FREE_DISK_SPACE` (server,
  `hsync-server/hsync_server/config.py::Settings.validate_min_free_disk_space`), the desktop spin box
  (whole MB, emitted as `"<n>MB"`) and the WD OS5 form.
- Consumers: `hsync-server` `hsync-server/hsync_server/api/limits.py::ensure_disk_space`,
  `hsync-client` `transfer.py` (per-download guard), `p2p_server.py`
  (LAN-master upload guard) and `hsync-client/hsync_client/main_logic.py::_check_disk_space` (startup
  check) — all in bytes.
- `share_of_volume_bytes` (`hsync_common/disk.py::share_of_volume_bytes`) — the size
  budget of a **recovery store**: `percent` of the hosting volume's total, never
  below `floor_mb`. Probes the nearest existing ancestor of the store root, and
  falls back to the floor when the probe fails. Consumers: the client trash
  budget (`hsync_common/models/trash.py::TrashSettings.budget`) and the
  server history retention (`hsync-server/hsync_server/history_maintenance.py::default_bounds`).

## ratelimit.py (shared token bucket)

- `TokenBucketLimiter(capacity, refill, window, max_keys=...)` (`hsync_common/ratelimit.py::TokenBucketLimiter`) —
  RAM-only, monotonic, lazy refill; `allow`/`has_tokens`/`retry_after`/
  `evict_stale`; `max_keys` evicts the LRU key so IP/bucket churn cannot grow the
  map unbounded (peeks never refresh recency, only a real `allow` does).
- Consumers: `hsync-client` `p2p_server` (per-IP new-request admission;
  `P2P_REQ_RATE_*`), `hsync-rendezvous/python` `ratelimit.py` (facade over the
  shared class for its admission/query/register limits).
