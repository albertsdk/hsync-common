# HSYNC Common Library — Architecture (agent view)

Shared, dependency-light library. No process of its own; imported by the Python
projects and re-implemented (by mirroring) in Kotlin for Android.

## Layering

```
constants / format / text / env / clock          (leaf utilities)
        │
hashing / compression / permissions / path_validation / ignore / ssl_utils / logger / labels
        │
models/    (File, Dir, Symlink, Event, SyncAction, Tombstone, Version, stores)
        │
protocol/  (handshake, capabilities, events, p2p, pairing, peer_download, rendezvous, rest, tls_trust, schemas, fixtures)
```

Higher layers import lower ones, never the reverse. `protocol/` derives its JSON
Schemas and fixtures from `models/` + `handshake`, so the wire contract is
mechanically tied to the in-code types.

## Map

| Path | Role | Wiki |
| --- | --- | --- |
| `hsync_common/constants.py::HSYNC_VERSION` | version, wire header names, content types, sentinel filenames, chunk tiers | [utilities](modules/utilities.md) |
| `hsync_common/models/` | canonical sync types, per-folder state DB and stores | [data-models](data-models.md) |
| `hsync_common/protocol/` | versioned wire protocol + contract artifacts | [protocol](modules/protocol.md) |
| `hsync_common/deletions.py::begin_tree_delete` | in-flight recursive-delete windows (TTL'd, bounded, per process): while a tree is being removed, no concurrent write may re-materialise it. Used by client (p2p master delete, write endpoints, `event_dispatch`) and server (WS delete, REST writes) | [utilities](modules/utilities.md) |
| `hsync_common/*.py`, `hsync_common/delta/` | cross-cutting helpers | [utilities](modules/utilities.md) |

## Protocol SSOT → consumers

Consumers must not redefine these.

| SSOT | Consumed by |
| --- | --- |
| `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST`, `::Capability` | server middleware, client REST/WS, android `Protocol.kt` |
| `hsync_common/protocol/handshake.py::build_ws_auth_request` | client/android WS auth, server `events.py` |
| `hsync_common/protocol/events.py::UiEventName`, `::WarningSource`, `::WarningReason` | client emits; desktop/android parse (`build_event` rejects a `warning` outside the vocabulary) |
| `hsync_common/protocol/p2p.py::elect_master` | client `p2p/peers.py`, android `Election.kt` |
| `hsync_common/protocol/pairing.py::evaluate_pin`, `::p2p_write_requires_key` | client `pinning.py`, android `Pairing.kt` |
| `hsync_common/protocol/peer_download.py::validate_p2p_sources_request` | client master/seeder/source resolver, Android mirror |

## Causal conflict model (ADR-0022)

- `hsync_common/models/version.py` owns per-file causal versions
  (`FileVersion` private/persisted, `VersionInfo` wire form, vclock ops,
  `resolve_three_way`); the SQLite-backed `SyncStateStore` is in
  `hsync_common/models/version_store.py`.
- **No node is authoritative**: server and elected p2p master arbitrate uploads
  causally against their stored version, never by role.
- Wire surface: `FileDict.version`, upload fields `vclock`/`version_id`,
  delta-apply metadata, capability `vector_clocks`.
- Python and Kotlin are pinned to one decision matrix by generated fixtures
  (`causal-resolution-scenarios.json`, `conflict-copy-name-scenarios.json`).
- See [ADR-0022](../docs/internal/adr/0022-causal-vector-clock-conflict-model.md) and [decisions.md](decisions.md).

## Contract artifacts (generated, committed, drift-tested)

Builders and path constants are in `hsync_common/protocol/` (`schemas.py`,
`rendezvous.py`, `fixtures.py`, path constants such as
`hsync_common/protocol/__init__.py::FIXTURES_DIR`; see [protocol](modules/protocol.md)).
The REST OpenAPI is dumped from the server app, not built here.

- Regenerate: `scripts/sync_protocol_mirrors.py` (runs
  `scripts/export_protocol_schemas.py`, then copies fixtures into the sibling
  mirrors; `--check` verifies only) and `hsync-server/scripts/export_openapi.py`.
- Drift is enforced by `tests/test_protocol_schemas.py`,
  `tests/test_protocol_fixtures.py`, `tests/test_protocol_rendezvous.py`
  (rebuild must equal the committed snapshot).
- Mirrors are verbatim copies: every fixture goes to
  `hsync_common/protocol/__init__.py::ANDROID_FIXTURES_DIR`; `rendezvous-*`
  fixtures + the rdv schema go to `hsync_common/protocol/__init__.py::RENDEZVOUS_FIXTURES_DIR` /
  `::RENDEZVOUS_SCHEMA_MIRROR_PATH` for the node's black-box suite. Each is
  byte-checked when its sibling checkout is present.

## Consumer contract

- Path dependency with `develop = true`: edits are live in client/server/desktop.
- **No compatibility shims** (*Zero Backward Compatibility*, `AGENTS.md`):
  consumers import from `hsync_common.*` directly.
- `hsync_common/py.typed` ships, so consumer mypy checks these annotations: a
  public signature is a typed contract (`TypedDict`, `Literal`, `Mapping` for
  read-only parameters, never a bare `dict`).
- Android does not import Python; it mirrors the SSOT and the shared fixtures
  pin both languages to identical behaviour.

Human overview: `../docs/internal/architecture.md`. Rationale: [decisions.md](decisions.md).
