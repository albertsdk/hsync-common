# HSYNC Common Library — LLM Wiki (Index)

`hsync-common` is the shared Python library and the **wire-protocol single
source of truth** for every HSYNC project: models, protocol constants/frames,
JSON-Schema and fixture generators, and cross-cutting helpers. Android mirrors
it in Kotlin.

This wiki is for agents: a **map** (where things live), the **invariants** and
the **why** — not a mirror of the code. When wiki and code disagree, the code
wins: fix the page. Human docs live in [`../docs/`](../docs/internal/architecture.md); link to
them instead of restating.

**References.** Code refs are backticked `path::Symbol` (methods
`Class.method`), relative to this repo root. Cross-repo refs start with the
sibling directory (`hsync-client/…`, `hsync-server/…`, `hsync-android/…`). No line
numbers.

## Map

| Page | Read it when working on | Code |
| --- | --- | --- |
| [architecture.md](architecture.md) | layering, consumer contract, contract artifacts, SSOT → consumers | `hsync_common/` |
| [data-models.md](data-models.md) | `File`/`Dir`/`Event`/`SyncAction`, causal versions, tombstones, trash/history records, state DB, delta wire models | `hsync_common/models/` |
| [modules/protocol.md](modules/protocol.md) | versions, capabilities, handshakes, UI events, election, pairing/trust, `rdv/1`, schemas, fixtures | `hsync_common/protocol/` |
| [modules/utilities.md](modules/utilities.md) | any shared helper: paths, fs, hashing, compression, ignore, clock, TLS identity, listing, defaults… | `hsync_common/*.py`, `hsync_common/delta/` |
| [modules/fs-profile.md](modules/fs-profile.md) | per-filesystem change identity (hash-cache validity) | `hsync_common/fs_profile.py`, `fs_identity.py` |
| [decisions.md](decisions.md) | which ADR governs which code | `../docs/internal/adr/` |
| [modules/benchmarks.md](modules/benchmarks.md) | **only when measuring performance** | `bench/` |

## Quick facts

- Version SSOT: `hsync_common/constants.py::HSYNC_VERSION`. Protocol versions:
  `hsync_common/protocol/handshake.py::PROTOCOL_VERSION_REST`; `rdv/1` in
  `hsync_common/protocol/rendezvous.py::PROTOCOL_VERSION_RDV`.
- Header names, content types and the client-name validator live in
  `hsync_common/constants.py`; consumers never redefine them.
- Consumed as a Poetry path dependency (`develop = true`) by client, server and
  desktop; mirrored in Kotlin by android.
- Contract artifacts (OpenAPI, WS/p2p/rdv schemas, fixtures) are generated from
  the Python SSOT, committed and drift-tested — see [architecture.md](architecture.md).
