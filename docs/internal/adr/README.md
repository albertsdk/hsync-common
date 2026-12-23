# Architecture Decision Records (ADR)

This directory records the **stable architectural decisions** of the HSYNC
ecosystem so they cannot drift silently across the separate repositories
(`hsync-common`, `hsync-server`, `hsync-client`, `hsync-desktop`,
`hsync-android`). The records live in `hsync-common` because that is the shared
single source of truth every other project depends on.

An ADR captures *why* a decision was made, not just *what* the code does: the
context that forced it, the option chosen over the alternatives, and the
consequences accepted. Code answers "how"; these records answer "why".

## Conventions

- One decision per file, named `NNNN-kebab-title.md` (zero-padded, monotonic).
- Use [`template.md`](template.md): **Context / Decision / Consequences** plus a
  status header.
- While the ecosystem is pre-release, ADRs describe the **current design** as if
  it had always been this way: they carry no superseded clauses, no
  "previously / renamed / removed" history, and no references to retired options
  or module names. Once the ecosystem is published, the records become
  **append-only**: a changed decision is then recorded as a new ADR that marks
  the old one *Superseded by* it.
- Status values: `Proposed`, `Accepted`, `Superseded`.

## Index

| ADR | Title | Status |
|---|---|---|
| [0001](0001-server-vs-p2p-modes.md) | Two sync modes: central server vs p2p | Accepted |
| [0002](0002-p2p-master-election.md) | Deterministic p2p master election | Accepted |
| [0003](0003-tombstone-gossip.md) | Causal tombstone gossip for deletions | Accepted |
| [0004](0004-desktop-subprocess-contract.md) | Desktop ↔ client subprocess contract | Accepted |
| [0005](0005-protocol-versioning.md) | Protocol versioning & capability negotiation | Accepted |
| [0007](0007-content-addressed-storage.md) | SHA-256 integrity verification and idempotent upload | Accepted |
| [0008](0008-client-accounts.md) | Client accounts, roles and bucket membership | Accepted |
| [0009](0009-rest-websocket-transport.md) | REST for data, WebSocket for events | Accepted |
| [0010](0010-zstandard-compression.md) | Zstandard compression with adaptive thresholds | Accepted |
| [0011](0011-resumable-upload.md) | Resumable uploads with atomic commit | Accepted |
| [0012](0012-rate-limiting.md) | Tiered per-IP rate limiting | Accepted |
| [0013](0013-hsyncignore-gitignore-syntax.md) | `.hsyncignore` using gitignore syntax | Accepted |
| [0014](0014-multi-repo-strategy.md) | Multi-repository architecture | Accepted |
| [0015](0015-mass-deletion-guard.md) | Mass-deletion safety guard | Accepted |
| [0016](0016-delta-transfer.md) | Delta transfer (rsync-style block sync) | Accepted |
| [0017](0017-p2p-slave-outbound-event-reliability.md) | p2p slave outbound event reliability (defer-to-close uploads, echo-pair rename caching) | Accepted |
| [0018](0018-origin-based-log-labels.md) | Origin-based log labels (`LOCAL ` / `REMOTE `) with unified verbs | Accepted |
| [0020](0020-p2p-security-model.md) | p2p security model: TOFU pinning, p2p key, and strict pairing | Accepted |
| [0022](0022-causal-vector-clock-conflict-model.md) | Causal vector-clock conflict model | Accepted |
| [0023](0023-corrected-mtime-tie-break.md) | Corrected-mtime chronological tie-break | Accepted |
| [0024](0024-capability-negotiation.md) | Capability negotiation (registry, channels, intersection) | Accepted |
| [0025](0025-sqlite-external-state-store.md) | SQLite external state store (folder UUID, per-folder / per-bucket DBs) | Accepted |
| [0026](0026-permission-special-bits-policy.md) | Special permission bits (setuid/setgid/sticky) policy | Accepted |
| [0027](0027-p2p-leadership-lease.md) | p2p leadership lease: bounded incumbency and immediate yield | Accepted |
| [0028](0028-p2p-peer-assisted-download.md) | p2p peer-assisted download | Accepted |
| [0029](0029-explicit-opt-in-unauthenticated-p2p-writes.md) | Explicit opt-in for unauthenticated p2p writes | Accepted |
| [0030](0030-p2p-seeder-capacity-advertisement.md) | p2p seeder capacity advertisement and requester admission | Accepted |
| [0031](0031-p2p-peer-offload-lane-cost.md) | p2p peer-offload lane cost: attribution and accepted trade-off | Accepted |
| [0032](0032-rdv-protocol.md) | The rdv/1 rendezvous protocol and the hsync-common mirror | Accepted |
| [0033](0033-rdv-frame-models-in-hsync-common.md) | The rdv/1 frame models live in hsync-common | Accepted |
| [0034](0034-rendezvous-tls-trust.md) | Rendezvous TLS trust: fingerprint pinning and opt-in TOFU | Accepted |
| [0035](0035-rendezvous-trust-policy.md) | Rendezvous trust policy: SSH-like `ask` and `known_hosts` | Accepted |
| [0036](0036-server-tls-trust-unification.md) | Unified SSH-style TLS trust for the sync server (`chain`, `hsync trust`) | Accepted |
| [0037](0037-shared-service-identity-model.md) | Shared self-signed service identity model (ECDSA, unencrypted key, 20-year validity) | Accepted |
| [0038](0038-rendezvous-endpoint-candidate-list.md) | Rendezvous relays the full endpoint candidate list | Accepted |
| [0039](0039-combined-rendezvous.md) | Combined mDNS and rendezvous discovery | Accepted |
| [0040](0040-p2p-master-trust-policy.md) | P2P master trust policy: `ask` by default | Accepted |
| [0041](0041-serving-side-status-pass-events.md) | Serving-side status-pass events: two comparison marker pairs | Accepted |
| [0042](0042-per-device-serving-status.md) | The serving-side sync status is per device | Accepted |
| [0043](0043-preview-confirmation-contract.md) | The preview confirmation reports the plan | Accepted |
| [0044](0044-rename-propagates-as-a-move.md) | A rename propagates as a move, never as a re-upload | Accepted |
| [0045](0045-rendezvous-source-degradation.md) | A rendezvous source failure degrades rendezvous, it never fails the run | Accepted |
| [0046](0046-one-log-line-grammar.md) | One log-line grammar for every HSYNC producer | Accepted |
| [0047](0047-p2p-relay-through-rendezvous.md) | Data plane relay through the rendezvous (`--relay`, opaque relay) | Accepted |
| [0048](0048-desktop-update-check.md) | The desktop release check is opt-in and never self-installs | Accepted |
| [0049](0049-empty-directory-status.md) | An empty directory reports its own sync status | Accepted |
| [0050](0050-one-fact-per-event.md) | One fact per event: link state and data movement | Accepted |
| [0051](0051-auto-trust-policy.md) | Automatic TLS trust policy: prefer CA, then pin, then TOFU (`auto`) | Accepted |
| [0052](0052-peer-mesh-capabilities.md) | The peer mesh has three capabilities (serve, fetch, publish), each with its own key | Accepted |
| [0053](0053-streamed-compressed-serve.md) | A compressed p2p serve is streamed into a chunked body, for a file of any size | Accepted |
| [0054](0054-clock-free-election.md) | The election never reads a clock; chronology needs a measured one | Accepted |
| [0055](0055-leadership-terms-and-clock-uncertainty.md) | Leadership is a term on the wire; a tie-break knows its own error | Accepted |
| [0056](0056-sync-trash-causal-restore.md) | A deletion moves the bytes into a device-local trash; a restore is a causal re-create | Accepted |
| [0057](0057-server-history-store.md) | The server keeps the bytes a write replaces or a delete removes, per bucket, for a window | Accepted |
| [0058](0058-exclusion-reporting.md) | Exclusion reporting: the matcher names the rule, the GUI shows it | Accepted |
| [0059](0059-periodic-full-check.md) | Periodic full check: on by default, `0` to switch it off, watchdog at two intervals | Accepted |
| [0060](0060-last-sync-is-engine-state.md) | "Last synced" is the engine's state, and an attempt is not a success | Accepted |
| [0061](0061-applied-sync-plan-events.md) | Applied-sync plan events: the transfer queue is announced at plan time | Accepted |
| [0062](0062-role-transition-drain.md) | Role transitions drain the serving classification; overlapped plans fail closed | Accepted |
| [0063](0063-coherent-file-metadata-snapshot.md) | File metadata is published as a coherent snapshot | Accepted |
| [0064](0064-download-bounded-by-response-framing.md) | A download is bounded by the response framing and identified by its digest | Accepted |
| [0065](0065-p2p-group-presence.md) | P2P group presence, comparison epochs, and live activity | Accepted |
| [0066](0066-rendezvous-advertisement-mac.md) | Rendezvous election advertisements are MAC-signed with the group key | Accepted |
| [0067](0067-server-web-admin-console.md) | Server web admin console: same-origin SPA with a cookie session | Accepted |
| [0068](0068-server-release-check.md) | Server release check: discovery only, automatic check opt-in | Accepted |

## Related documents

- [HSYNC Common Architecture](../architecture.md)
- [p2p Rendezvous & Master Election](../../p2p-protocol.md)
