# ADR 0033 — The rdv/1 protocol, with frame models in hsync-common

- **Status:** Accepted
- **Date:** 2026-09-23

## Context

The peer data plane (`p2p/2`, ADR-0002/0020) discovers peers over mDNS, which
only works when the nodes share a local network. Reaching peers across networks
(NAT, distinct sites) needs a rendezvous point that both nodes can reach: a
lightweight, no-log node that relays a random sample of the peers of a bucket.
That channel is a wire contract with its own lifecycle, so it needs its own
version and specification.

Both ends of the wire are Python — the `hsync-client` and the rendezvous node —
and the node is meant to be ported to C. Every frame must therefore be accepted
or rejected identically by every implementation: a field one side tolerates and
the other refuses (a coerced `"5"`, an explicit `null`, an unknown key) is a
silent interoperability bug that only shows up in the field.

The node also needs utilities `hsync-common` already owns: the TLS service
identity, the CID shape and the canonical bucket-name rule.

## Decision

We will carry cross-network rendezvous on the `rdv/1` protocol, advertised as
`protocol_version.rdv` in `--capabilities-json`, and define its frames once, as
strict pydantic models in `hsync_common/protocol/rendezvous.py`, which both the
client and the node import:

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

Two peer fields have a meaning every implementation shares:

- **`capacity`** is an **advisory service-capacity hint** (`0..32`, `0` = not a
  peer-download seeder), copied from `register` onto the peer record and relayed
  in every `query` peer. It is **not authenticated and not authoritative**: the
  requester may use it only to pre-size concurrency and to skip `capacity=0`
  peers, never to exclude a live seeder. The authoritative value is
  `serve_slots` on the authenticated data-plane handshake (ADR-0030). The node
  never orders the sample by it, so a self-declared value buys no priority.
- **`reachable`** is derived from `bool(endpoints)` at `register` time: a peer is
  advertised as reachable only if it published at least one listen endpoint. A
  register with no endpoint (the first STUN register) is advertised with
  `reachable=false` and an empty `endpoints` list: the node knows only that
  peer's source port, which is not a listen port a third party could dial.
  `refresh` never changes it.

The rendezvous is optional: an mDNS-only deployment is complete on its own.

## Consequences

- One definition of every frame: the client and the node cannot drift, and the
  conformance vectors make the acceptance rules executable for any language.
- The rendezvous hint is deliberately non-authoritative, so a stale or spoofed
  `capacity` can at worst cause a failed attempt followed by the mandatory
  master fallback — it can never exclude a live seeder.
- `hsync-common` depends on pydantic.
- The node depends on `hsync-common` for its wire contract as well as for the TLS
  identity and the shared grammars. The C port depends only on the mirrored
  schema and vectors plus the prose spec.
- A change to a frame is made in `hsync-common`, regenerated, and mirrored in the
  same change set as the consumers that use it.
