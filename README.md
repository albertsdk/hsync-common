<p align="center">
  <img src="docs/assets/hsync-common-social-preview.png" alt="HSYNC Common — The shared library and wire protocol. Models, protocol, delta transfer, hashing, and ignore rules for every HSYNC app. Python 3.12+, PyPI, BSD-3-Clause. Example: install from PyPI, match a .hsyncignore rule, decide whether a file is worth compressing.">
</p>

<p align="center">
  <a href="docs/usage.md">Use the library</a> ·
  <a href="docs/protocol.md">Protocol</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="https://github.com/albertsdk/hsync">HSYNC ecosystem</a>
</p>

<p align="center">
  <a href="https://github.com/albertsdk/hsync-common/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/albertsdk/hsync-common/ci.yml?branch=main&amp;label=CI&amp;logo=github" alt="CI build status"></a>
  <a href="https://codecov.io/gh/albertsdk/hsync-common"><img src="https://codecov.io/gh/albertsdk/hsync-common/graph/badge.svg?branch=main" alt="Test coverage"></a>
  <a href="https://github.com/albertsdk/hsync-common/releases/latest"><img src="https://img.shields.io/github/v/release/albertsdk/hsync-common?sort=semver&amp;label=release" alt="Latest release"></a>
  <a href="https://pypi.org/project/hsync-common/"><img src="https://img.shields.io/pypi/v/hsync-common?label=PyPI" alt="PyPI package version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/albertsdk/hsync-common?label=license" alt="License: BSD-3-Clause"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/stack-Python_3-3776AB?logo=python&amp;logoColor=white" alt="Technology stack: Python 3"></a>
</p>

---

**hsync-common is the shared foundation every HSYNC project builds on**: data
models, the versioned wire protocol, delta transfer, hashing, compression,
`.hsyncignore` rules, and security utilities. It is a library, not an
application: the client, server, desktop app, and rendezvous node consume it,
and integrators can install it from PyPI. It sends no telemetry or analytics.

> [!TIP]
> **Looking to sync files?** Start with [HSYNC Desktop](https://github.com/albertsdk/hsync-desktop)
> or [HSYNC Client](https://github.com/albertsdk/hsync-client).

## What makes hsync-common different

| | Feature | What it means for you |
| --- | --- | --- |
| 📜 | **One contract for every app** | The single source of truth for the wire protocol: shared models, JSON-Schema builders, and committed fixtures, so every implementation speaks the same contract. |
| 📱 | **Mirrored beyond Python** | The Android app reimplements the same contracts in Kotlin against the same fixtures; see [Android Mirroring](docs/android-mirroring.md). |
| 🧩 | **The code the apps actually run** | rsync-style delta transfer, SHA-256 hashing, zstd compression, and `.hsyncignore` matching are the same functions the client, server, and desktop app use. |
| 🔐 | **Security primitives** | Path validation against traversal, TLS contexts for trust-on-first-use and pinning, and in-memory rate limiters. |
| 🧭 | **Decisions on record** | Cross-project design choices are explained in the [Architecture Decision Records](docs/internal/adr/README.md). |

## Key modules

| Module | Purpose |
|--------|---------|
| `hsync_common.models` | Unified `File`, `Dir`, `Symlink`, `Event`, `SyncAction`, `TombstoneStore`, delta transfer models |
| `hsync_common.protocol` | Versioned wire protocol: versions, capabilities, WS auth, LAN election, pairing, JSON-Schema builders, fixtures |
| `hsync_common.delta` | Rsync-style delta transfer algorithm: rolling checksum, block matching, decision heuristics |
| `hsync_common.hashing` | SHA-256 computation, adaptive chunk sizing, hex digest validation |
| `hsync_common.compression` | Zstandard helpers, `PRECOMPRESSED_EXTENSIONS`, `should_compress` |
| `hsync_common.permissions` | Octal permission SSOT, remote permission sanitization |
| `hsync_common.ignore` | `.hsyncignore` gitignore-style matcher (`IgnoreMatcher`) |
| `hsync_common.path_validation` | Path safety helpers, remote-path validators |
| `hsync_common.constants` | Shared constants (`HSYNCKEEP_FILENAME`, `HSYNCIGNORE_FILENAME`, `HSYNCFOLDER_FILENAME`, …) |
| `hsync_common.ssl_utils` | Shared SSL primitives, cert fingerprinting |
| `hsync_common.logger` | `BaseInterceptHandler`, log rotation helpers |
| `hsync_common.clock` | NTP-style clock offset computation |
| `hsync_common.format` | Human-readable bytes/duration formatting |
| `hsync_common.env` | Environment-variable parsing helpers |
| `hsync_common.text` | Text utilities (e.g. `escape_loguru_markup`) |
| `hsync_common.labels` | `ActionLabel` enum, log-label colorization, two-level origin rule (`[LOCAL …]` / `[REMOTE …]`) |
| `hsync_common.runtime` | Container runtime detection (Docker, Podman, Kubernetes), TTY detection, cgroup resource limits |
| `hsync_common.pools` | Process-wide lazy-singleton thread pools |
| `hsync_common.exceptions` | `HSyncError` base class |
| `hsync_common.time_utils` | Timestamp formatting/parsing SSOT |
| `hsync_common.listing` | Bucket listing primitives (hidden/ignored filtering, structural symlinks, deterministic path order) shared by the server and the LAN master |
| `hsync_common.deletions` | In-flight recursive-deletion registry that closes a subtree while it is being removed |
| `hsync_common.disk` | Free-space reserve guards shared by every receiver |
| `hsync_common.endpoint` | `HOST[:PORT]` endpoint parsing shared by every `hsync*` CLI |
| `hsync_common.ids` | Canonical alphanumeric identifiers (client CID, server account id) |
| `hsync_common.device_name` | Device-name grammar, default and display form |
| `hsync_common.state_paths` | Installation state-directory resolution (leaf module for the CLI startup path) |
| `hsync_common.fs` | Durable owner-only filesystem writes (temp + `fsync` + atomic replace) |
| `hsync_common.defaults` | User-facing defaults and accepted bounds shared by the CLI and the GUI |
| `hsync_common.tls_context` | Stdlib-only client TLS contexts for the TOFU/pinning model |
| `hsync_common.stun` | STUN (RFC 5389) binding wire codec shared by the rendezvous node and peers |
| `hsync_common.upnp` | Minimal UPnP-IGD (SSDP + SOAP) client shared by client and rendezvous |
| `hsync_common.ratelimit` | In-memory token-bucket rate limiters (RAM only) |

## Benchmarks

Hot-path micro-benchmarks live in [`bench/`](bench/) — L1 only (pure in-process
measurement), because the library has no process or transport of its own. Seven
scripts cover hashing, compression, delta transfer, `.hsyncignore` matching,
model serialization, remote-path validation and state-store persistence; each
accepts `--count N` and `--json-out FILE`.

```bash
cd hsync-common && .venv/bin/python bench/bench_hashing.py --count 2000
```

See [`bench/README.md`](bench/README.md) for the scope of each script, the
shared helpers and the measurement methodology.

## Documentation

The most-used guides are listed below; [`docs/README.md`](docs/README.md) is the
complete documentation index.

| Document | What it covers |
| -------- | -------------- |
| [Usage](docs/usage.md) | How to integrate hsync-common as a dependency |
| [Models](docs/models.md) | Shared data models reference |
| [Utilities](docs/utilities.md) | Cross-cutting utilities guide |
| [Protocol](docs/protocol.md) | Versioned wire protocol reference |
| [p2p Protocol](docs/p2p-protocol.md) | Authoritative p2p rendezvous, master-election, pairing and security specification |
| [Rdv/1 Protocol](docs/rdv-protocol.md) | The `rdv/1` rendezvous channel as mirrored for the client |
| [Authentication](docs/authentication.md) | Shared authentication contracts: CID format, message schema, version negotiation |
| [Ignore file](docs/ignore-file.md) | `.hsyncignore` syntax, `IgnoreMatcher` layers, and API |
| [Android Mirroring](docs/android-mirroring.md) | How Python models are mirrored in Kotlin |
| [Internal Architecture](docs/internal/architecture.md) | Shared models, utilities, and how they fit the HSYNC ecosystem |
| [Architecture Decision Records](docs/internal/adr/README.md) | Why the stable, cross-project decisions were made |
| [Contributing](CONTRIBUTING.md) | Development setup and contribution guidelines |
| [Contributors](CONTRIBUTORS.md) | People who contribute to HSYNC |
| [Report an issue](https://github.com/albertsdk/hsync-common/issues) | Open development and bug tracking |
| [Security Policy](SECURITY.md) | Supported versions and how to report vulnerabilities |

## Associated Ecosystem Components

The other components of the HSYNC ecosystem:

- [HSYNC Main](https://github.com/albertsdk/hsync/blob/main/README.md) — Umbrella repository and project overview.
- [HSYNC Desktop](https://github.com/albertsdk/hsync-desktop/blob/main/README.md) — Desktop GUI front-end.
- [HSYNC Client](https://github.com/albertsdk/hsync-client/blob/main/README.md) — Reference client agent: the `hsync` CLI and its sync engine.
- [HSYNC Server](https://github.com/albertsdk/hsync-server/blob/main/README.md) — Central sync hub: REST API, WebSocket relay, file storage.
- [HSYNC Rendezvous](https://github.com/albertsdk/hsync-rendezvous/blob/main/README.md) — Optional Internet rendezvous node for P2P (`rdv/1`; no peer-data log; RAM-only routing).
- HSYNC Android — Android client app. *(in development; repository not yet public)*

## Security & Vulnerability Reporting

To report a vulnerability, please use GitHub's **Private Vulnerability Reporting**:

👉 **[Report a vulnerability](https://github.com/albertsdk/hsync-common/security/advisories/new)**

## A note from the maintainer

HSYNC started from a personal need: replicating a folder from a PC or an Android
device to a NAS, mainly for backup. None of the tools I tried met all my
requirements, so I built one, and used it to learn the languages, algorithms,
and frameworks involved along the way. What began as a hobby has grown into a
complete ecosystem under continuous development.

HSYNC is developed in spare time. Please keep that in mind when you open an
issue or a pull request: we are all doing our best to build something useful
together.

## License & disclaimer

Distributed under the [BSD 3-Clause License](LICENSE).

> [!WARNING]
> HSYNC can create, overwrite, move, and delete files. Misconfiguration, software
> defects, or unexpected conditions may result in data loss or corruption. Test
> with non-critical data first and always maintain verified, independent backups.

This disclaimer supplements, and does not replace, the warranty disclaimer and
limitation of liability of the [BSD 3-Clause License](LICENSE): the software is
provided "as is", without warranty of any kind.
