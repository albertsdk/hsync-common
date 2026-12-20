# ADR 0033 — The rdv/1 frame models live in hsync-common

- **Status:** Accepted
- **Date:** 2026-09-23

## Context

[ADR-0032](0032-rdv-protocol.md) defines the `rdv/1` rendezvous protocol. Both
ends of the wire are Python today — the `hsync-client` and the rendezvous node —
and the node is meant to be ported to C. Every frame must therefore be accepted
or rejected identically by every implementation: a field one side tolerates and
the other refuses (a coerced `"5"`, an explicit `null`, an unknown key) is a
silent interoperability bug that only shows up in the field.

The node also needs utilities `hsync-common` already owns: the TLS service
identity, the CID shape and the canonical bucket-name rule.

## Decision

We will define the `rdv/1` frames once, as strict pydantic models in
`hsync_common/protocol/rendezvous.py`, and both the client and the node import
them:

- **Strict typing.** `strict=True` (no coercion), `extra="forbid"` (no undeclared
  field), `frozen=True`. `null` is accepted only by a field declared nullable,
  where it means absent; clients omit absent values and the node writes them as
  `null`. Field types reuse the shared grammars (`hsync_common.ids.CID_PATTERN`,
  `hsync_common.path_validation`, `hsync_common.endpoint.is_valid_endpoint_host`,
  `hsync_common.protocol.pairing.parse_fingerprint`).
- **Generated, language-neutral artifacts.** `build_rdv_schema` produces the
  JSON Schema (`RDV_SCHEMA_PATH`) and `hsync_common/protocol/rdv_fixtures.py`
  produces the golden fixtures: one valid frame per type and the
  `rendezvous-invalid-frames` vectors (each a valid frame with one mutation the
  models must reject). Both are committed and drift-tested.
- **Mirrors for the node repository.** `scripts/sync_protocol_mirrors.py` copies
  the `rendezvous-*` fixtures into `hsync-rendezvous/fixtures/` and the schema to
  `hsync-rendezvous/protocol-spec/rdv-1.schema.json`. The node's language-neutral
  black-box suite replays them: every implementation, the C node included, must
  answer the valid request vectors and silently drop the invalid ones.
- **Semantics stay with the node.** `hsync-rendezvous/protocol-spec/rdv-1.md`
  specifies sessions, authorization, rate limits and the relay; it refers to the
  models and the schema for frame shapes instead of restating them.
- The node's local policy (egress bounds such as the relayed-endpoint cap and the
  response byte budget, rate limits) stays in `hsync-rendezvous`.

## Consequences

- One definition of every frame: the client and the node cannot drift, and the
  conformance vectors make the acceptance rules executable for any language.
- `hsync-common` depends on pydantic; the node already did.
- The node depends on `hsync-common` for its wire contract as well as for the TLS
  identity and the shared grammars. The C port depends only on the mirrored
  schema and vectors plus the prose spec.
- A change to a frame is made in `hsync-common`, regenerated, and mirrored in the
  same change set as the consumers that use it.
