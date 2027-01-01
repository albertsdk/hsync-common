# Utilities

`hsync-common` provides cross-cutting utilities used by all consumers.

## Compression (`hsync_common.compression`)

Zstandard (zstd) compression with level 3:

| Function | Description |
|----------|-------------|
| `compress_data` | Compress raw bytes |
| `decompress_data` | Decompress zstd-compressed bytes (optional hard cap on output size for untrusted payloads) |
| `decompress_stream` | Stream-decompress a zstd byte stream with a hard cap on total output (anti decompression-bomb) |
| `should_compress` | Decide if compression is beneficial (10 KB download / 32 KB upload / 100 KB p2p gate) |

The module also exports `PRECOMPRESSED_EXTENSIONS` — a frozen set of 95 file
extensions that are already compressed (archives, images, audio, video, etc.).

Compression support is negotiated between peers during connection setup (see
[Protocol guide](protocol.md)).

## Hashing (`hsync_common.hashing`)

SHA-256 computation with adaptive read chunk sizing (256 KB / 512 KB / 1 MB
depending on file size) and hex digest validation.

## Ignore matcher (`hsync_common.ignore`)

Gitignore-style pattern matching for excluding files from synchronisation.
`IgnoreMatcher` combines three layers:

1. **Default ignore patterns** — built-in patterns for OS cache files
   (`.DS_Store`, `Thumbs.db`, ...) and editor/office temporary files. Always
   active and cannot be disabled.
2. **Per-bucket `.hsyncignore`** — user-defined rules in the bucket root.
3. **Extra patterns** — programmatic patterns (e.g. from CLI `--ignore-pattern`).

`matches(path, is_dir)` is the hot path used by every scan. For diagnostics,
`explain(path, is_dir)` returns an `ExclusionReason(kind, pattern, line)`
naming the rule that decided — `"hsyncignore"` with the 1-based line, `"extra"`,
`"default"`, or `"internal"` for an engine-owned name (`.hsyncfolder`, `*.hsync-part`)
— or `None` when the path is synchronised. It is the library counterpart of
`git check-ignore -v`: a path alone does not say which of a dozen patterns
fired.

Both read the same compiled rules, so they cannot disagree. The bucket-relative
form they compare against is derived from the share path **as resolved or as
given** — a share reached through a symlink (macOS `/var` → `/private/var`, a home
alias, a mount) is the same directory under two strings — and a path handed over
with native separators (`C:\dir\name` from `os.scandir`) is normalised to `/`
first. Comparing only one form, or the raw separators, makes every rule silently
stop matching.

Two members exist
for callers that change the inputs while holding a matcher: `set_extra_patterns`
replaces the programmatic layer, and the `ignore_text` constructor argument
replaces the ignore *file* with in-memory text (used to preview rules a user has
not saved yet).

Writing a rule is the mirror image, and it also lives here because only this
module knows the exact syntax it will later parse: `literal_pattern(rel_path, is_dir)`
builds an anchored, escaped rule that matches exactly that one path (and raises
for a name that cannot be written on one line), while `negated_pattern(rule)`
builds the `!` re-include, which the caller appends *after* the rule it cancels.



## Path validation (`hsync_common.path_validation`)

Safety checks to prevent path manipulation attacks:

| Check | Description |
|-------|-------------|
| Path traversal | Rejects paths containing `../` or absolute paths |
| Null bytes | Rejects paths with embedded null bytes (`\0`) |
| Symlink escape | Validates that resolved symlink targets stay within the allowed directory (`is_safe_symlink_target` — the SSOT used by the client scan/upload guards, the p2p master listing/download, and the server listing/download/WS-event paths). A target with a `..` after a name (`sub/x/..`) is refused, because swapping `sub/x` for a link later would re-aim it; `..` is allowed only at the start of a relative target. `links_stay_confined` refuses a rename that would move a relative link to where it points outside the bucket |
| Component validation | Rejects empty path components and reserved names |
| Length limits | Enforces maximum path and filename length limits |

## Permissions (`hsync_common.permissions`)

Octal permission SSOT and remote permission sanitisation. Permissions travel on
the wire as an octal POSIX mode string (e.g. `"644"`, `"755"`), the same model
used by rsync and Syncthing.

**Special bits policy (setuid/setgid/sticky):** these bits are read and
transmitted (a local `setuid` file is reported as `"4755"`), but they are
**never applied** from a remote peer: `"4755"` received on the wire is applied as
`"755"`. This guarantees a synced file can never become a setuid/setgid
executable on a receiving host. For directories, the receiving engine always
keeps owner read/write/execute access (`0o700` floor), so a peer-supplied mode
like `000` cannot lock a device out of its own bucket. See
[ADR-0026](internal/adr/0026-permission-special-bits-policy.md) for the full
rationale and consequences.

## SSL utilities (`hsync_common.ssl_utils`)

Self-signed certificate generation and fingerprint helpers. Used by p2p mode
for persistent master identity. The certificate-free client contexts
(`unverified_ssl_context`, `disable_certificate_verification`) live in the
stdlib-only `hsync_common.tls_context`, so a startup fast path (the CLI) can
skip verification without importing `cryptography`.

## Logger (`hsync_common.logger`)

Shared loguru configuration with `BaseInterceptHandler` and log rotation
helpers.

## Clock synchronisation (`hsync_common.clock`)

Clock-offset measurement and correction used to compare file modification times
across devices. The anchors are ranked (`ClockSource`), weakest to strongest:
`rendezvous` < `ntp` < `master` < `server`.

| Function / symbol | Description |
|----------|-------------|
| `ClockSource` | Provenance of the anchor in force, with `rank`: `SERVER` (the sync server is the reference), `MASTER` (the elected p2p peer), `NTP` (explicit SNTP), `RENDEZVOUS` (the rendezvous echo), `LOCAL` (the serving node's own clock basis when no external anchor exists). `MASTER` is never a wire value; `LOCAL` is |
| `ClockOffsetStore.record_measured` | Records a trusted measurement unless the anchor in force outranks it; the uncertainty is the root distance of the chain (half the hop's round trip plus the reference's own error) |
| `ClockOffsetStore.record_local_basis` | Installs the serving node's own clock as the group basis (offset 0, source `LOCAL`); it does not expire, and a clock step still revokes it |
| `ClockOffsetStore.record_untrusted` | Records that no reference answered: offset 0 and nothing treats the host as a reference |
| `ClockOffsetStore.revoke` | Drops the trust a given source established — and only that one, so a better anchor survives a failing peer |
| `compute_clock_offset` | NTP-like offset and round-trip time of one timed exchange (the client's `/api/v1/time` probe, SNTP) |
| `measure_clock_offset_ntp_multi` | UDP SNTP probe (RFC 4330) against an explicit host list, tried in order until one answers; the offset is the median of several round-trips |
| `parse_ntp_hosts` / `parse_ntp_targets` | Parse the explicit `HSYNC_NTP_HOSTS` comma-separated host list into raw entries and validated `(host, port)` targets (`host`, `host:port`, `[IPv6]`, `[IPv6]:port`); malformed entries are dropped. No public host is probed when the variable is unset |
| `correct_mtime` | Applies the measured offset to a local modification time (`corrected_mtime = mtime + offset`) |
| `clamp_wire_corrected_mtime` | Clamps a peer-supplied far-future corrected time so no device can win every tie-break |

**Degraded temporal mode**: when no basis is reachable the host records offset 0
(raw local time), publishes no corrected mtime, logs `[CLOCK DEGRADED]` and
synchronisation proceeds normally — conflicts then resolve by content identity.

The corrected time is carried as `corrected_mtime` inside the version metadata
attached to every file on the wire. When two devices change the same file
concurrently, the most recent corrected time wins the original path and the
other content is preserved as a `_conflicted_copy_` file; if either side lacks
the field the comparison falls back to a deterministic hash tie-break. See the
[Models guide](models.md) and the [conflict model ADR](internal/adr/0023-corrected-mtime-tie-break.md).

## Format (`hsync_common.format`)

Human-readable bytes/duration formatting helpers.

## Env (`hsync_common.env`)

Environment-file loading helpers (`load_env_file`).

## Endpoint (`hsync_common.endpoint`)

Shared `HOST[:PORT]` grammar for every `hsync*` component (`hsync`,
`hsync-rendezvous`, `hsync-server`, the desktop GUI and the `HSYNC_*`
environment). `parse_host_port` returns a `HostPort(host, port)`; IPv6 literals
are bracketed in the combined form (`[::1]:443`), and `HostPort.authority`
brackets a bare IPv6 host for URLs/display.

Accepted forms (single source of truth): `host`, `IPv4`, `host:port`,
`IPv4:port`, `[IPv6]`, `[IPv6]:port`; a bare IPv6 literal is a host with no
port. Helpers: `build_https_url`, `parse_https_url`, `build_url` and
`format_authority` produce the canonical HTTPS URL, validate an explicit
`https://…[/path]` URL, and build/bracket `scheme://host:port` composites.

`parse_port_list` parses a comma-separated port list (order preserved,
`1–65535`); it raises on an invalid or duplicate entry in strict mode (the
rendezvous's `run --listen-ports`) and silently drops them in lenient mode (the
client's `HSYNC_RENDEZVOUS_SERVER_EXTRA_PORTS` dial fallback).

`parse_endpoint_list` parses the ordered comma-separated **list** of scheme-less
endpoints that names the discovery servers (`HSYNC_RENDEZVOUS_SERVER_ENDPOINTS`,
lenient) or the repeatable `--rendezvous-server` option (strict). Duplicates
collapse case-insensitively, and `default_port` fills the entries that carry no
port so `a` and `a:443` are one destination instead of two leases.
`normalize_endpoint_list` returns the same list as the canonical operator-facing
string (`,` with no spaces, an omitted port stays omitted) — the form a GUI
writes back into its field.

`is_valid_endpoint_host` is the dialable-host grammar used on the wire: an
IPv4/IPv6 literal (bracketed or bare) or an LDH hostname, and nothing else —
control characters, path separators, empty labels, over-long labels and
IPv4-shaped values that are not real addresses are rejected. Non-routable IP
literals (unspecified, loopback, link-local, multicast, reserved) are rejected
too, so an advertised endpoint can never point another peer at its own loopback
or at link-local metadata; private LAN ranges stay valid. It is what the
`rdv/1` `endpoints[].host` field accepts, in the daemon and in the mirror.

`normalize_server_url(raw, default_port=…)` is the `HSYNC_SERVER_URL` grammar:
a full `https://…` URL, or a bare `host` / `host:port` / `[IPv6]` /
`[IPv6]:port` value that gets the `https://` scheme and *default_port*. Empty
input yields `None`; a non-HTTPS scheme raises `ValueError`. Consumers: the
client's config validator and the desktop Settings/wizard server field — one
definition so the two interpret the field identically.

## Runtime (`hsync_common.runtime`)

Runtime environment detection shared across HSYNC projects:

| Function | Description |
|----------|-------------|
| `detect_container` | Detect whether the process runs inside a container (Docker, Podman, Kubernetes, containerd) |
| `is_tty_interactive` | True when both stdin and stdout are attached to a terminal |
| `color_output_enabled` | Whether colored log output should be emitted (`ColorMode`: `auto` respects the terminal and `NO_COLOR`, `always` forces, `never` disables) |
| `get_memory_limit_bytes` | Effective RAM limit for this process in bytes (cgroup v2 then v1) |
| `get_cpu_quota_cores` | Effective CPU quota in cores (cgroup v2 then v1) |
| `effective_cpu_count` | Host CPU count bounded by the cgroup quota (fractional quota rounds up) |
| `runtime_summary` | One-line human-readable summary of the runtime environment for startup logs |
| `platform_tag` | `<os>-<arch>` release-artifact tag (e.g. `linux-amd64`), matching the directory the `compile.sh` scripts emit under `dist/` |

## Files and hashing

| Function | Description |
|----------|-------------|
| `digest_of_descriptor` | SHA-256 of an open descriptor, optionally bounded and rewound |
| `move_with_cross_device_fallback` | Atomic move with a written-through copy fallback across filesystems |
| `nearest_existing_dir` | Closest existing ancestor: the keep-root before parents are created |
| `prune_empty_ancestors` | Remove the empty directory chain up to a keep-root |
| `mbps_to_bps` / `bps_to_mbps` | Shared MB/s ↔ B/s conversion with bandwidth bounds |
| `format_local_minutes` | Local `YYYY-MM-DD HH:MM` display format for epoch timestamps |

## Text (`hsync_common.text`)

Text utilities (e.g. `escape_loguru_braces`).

## Exceptions (`hsync_common.exceptions`)

Shared exception base types (`HSyncError`).

## UPnP-IGD (`hsync_common.upnp`)

Shared, dependency-free SSDP + SOAP client to map a port on the LAN's Internet
Gateway Device. SSRF-hardened because an SSDP reply is unauthenticated data: only
a private LAN source may answer, the `LOCATION` URL must be an `http(s)://`
private IP **literal equal to the reply source**, redirects are refused, and a
`controlURL` cannot change host. Every XML body it parses is read under a byte
bound and refused when it carries a document type declaration, so a device
cannot expand entities into memory. A mapping targets the local address routed
toward the router that answered. Every failure degrades to "no UPnP" (`None`
or `UpnpError`). `discover_igd`, `add_port_mapping`/`delete_port_mapping`,
`build_add_mapping_soap`/`build_delete_mapping_soap`, `parse_soap_error`.
Consumers: `hsync-client` (`UpnpMapper`) and `hsync-rendezvous/python`
(`UpnpManager`).

## Rate limiting (`hsync_common.ratelimit`)

`KeyedCounter` — the slots each key holds right now: `acquire(key, limit)`,
`release(key)`, `count(key)`, `len()` for the active keys. A key that holds none is
not stored. The caller owns the lock and any global limit. Consumers:
`hsync-client` (P2P in-flight requests, peer read slots), `hsync-server` (WebSocket
and transfer slots) and `hsync-rendezvous/python` (relay sessions).

`TokenBucketLimiter` — a per-key in-memory token bucket (`capacity` burst,
`refill`/`window` sustained rate, optional `max_keys` LRU ceiling), using a
monotonic clock and never persisting state. `allow`, `has_tokens`, `retry_after`,
`evict_stale`. Consumers: `hsync-client` (P2P listener new-request admission) and
`hsync-rendezvous/python` (admission/query/register limits).

`TokenBucket` — the single-bucket sibling for one fixed policy: `charge(size)`
returns `None` when it fits or the seconds to wait, `acquire()` is the one-token
sugar, and a zero capacity/refill yields a bucket that never admits work.
Consumers: `hsync-server` (WebSocket message budget) and `hsync-rendezvous/python`
(relay byte-rate shaper).

## Identifiers (`hsync_common.ids`)

Stdlib-only SSOT for the alphanumeric identifiers: `CID_ALPHABET`,
`CID_LENGTH` (21), `CID_PATTERN`, `is_valid_cid`, `mint_cid` (unbiased
`secrets.choice`) and `short_cid` (the first 8 characters, for display only). Deliberately separate from the model layer so the CLI startup
path and the server account ids can mint/validate a CID without importing
`cryptography`.

## Device names (`hsync_common.device_name`)

The human-readable name shown next to a CID, never an identity.

| Function | Purpose |
|---|---|
| `is_valid_device_name` | Strict check for a name received from a peer |
| `normalize_device_name` | Canonical form of a name a person typed; raises `ValueError` when it is unusable |
| `sanitize_device_name` | Best valid name for text from the system, or `None` |
| `default_device_name` | The host name without its domain, `hsync` when it is unusable |
| `device_display_name` | Name for display, with the short CID when the name is ambiguous |

The grammar is in [Authentication → Device name](authentication.md#device-name).

## Durable writes (`hsync_common.fs`)

`atomic_write_bytes` / `atomic_write_text` — write a small state file through a
temp file in the destination directory, `fsync`, then `os.replace`, owner-only
(`0o600`) by default. `fsync_dir=True` also fsyncs the parent for crash
durability; a unique temp name avoids a stale-``SIGKILL`` leftover blocking a
later write, while `unique_temp=False` + `nofollow=True` is the fixed-temp /
`O_NOFOLLOW` form. Consumers: the client ready file and trust stores, the
rendezvous node identity and stats file.

## Other shared helpers

| Helper | Description |
|--------|-------------|
| `hsync_common.listing.folder_has_user_content` | True when a folder holds user data a deletion could remove (hidden files, engine artefacts and the `.hsynckeep` sentinel do not count; an unreadable folder reports no content) — shared by the client deletion-risk guard and the desktop pre-flight window |
| `hsync_common.models.version.decode_wire_vclock` | Decode a wire/stored `vclock` value (JSON string, dict or `None`) before `parse_vclock` / `decide_arbitration` |
| `hsync_common.protocol.rest.PROMETHEUS_CONTENT_TYPE` | Prometheus text-exposition content type shared by the server and rendezvous `/metrics` surfaces |

## See also

- [Models guide](models.md) — data models reference.
- [Protocol guide](protocol.md) — versioned wire protocol.
- [Internal architecture](internal/architecture.md) — detailed utility reference.
