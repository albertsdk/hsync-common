# ADR 0032 — The rdv/1 rendezvous protocol

- **Status:** Accepted
- **Date:** 2026-10-09

## Context

The peer data-plane (`p2p/2`, ADR-0002/0020) discovers peers over mDNS, which
only works when the nodes share a local network. Reaching peers across
networks (NAT, distinct sites) needs a rendezvous point that both nodes can
reach: a lightweight, no-log rendezvous node that relays a random sample of
peers for a bucket. The rendezvous channel is a new wire contract with its own
lifecycle, so it needs its own version and specification.

Two implementations speak the channel from day one — the `hsync-client` and the
rendezvous node — and the node is meant to be ported to C, so the contract must
be usable without Python as well.

## Decision

We will introduce the `rdv/1` rendezvous protocol. Its frames are defined once,
as strict models in `hsync_common/protocol/rendezvous.py`, which both the client
and the node import; the JSON Schema and the conformance vectors every other
implementation replays are generated from them, and
`hsync-rendezvous/protocol-spec/rdv-1.md` specifies the node's behaviour
([ADR-0033](0033-rdv-frame-models-in-hsync-common.md) records how the
contract is split between the two repositories).

Two fields are defined as follows:

- **`capacity`** is an **advisory service-capacity hint** (`0..32`, `0` = not a
  peer-download seeder), copied from `register` onto the peer record and
  relayed in every `query` peer. It is **not authenticated and not
  authoritative**: the requester may use it only to pre-size concurrency and to
  skip `capacity=0` peers, never to exclude a live seeder. The authoritative
  value stays `serve_slots` on the authenticated data-plane handshake
  (ADR-0030); the sample is never ordered by it, so a self-declared value buys
  no priority.
- **`reachable`** is derived from `bool(endpoints)` at `register` time: a peer
  is advertised as reachable only if it published at least one listen endpoint.
   A register with no endpoint (the first STUN register) is advertised with
   `reachable=false` and an empty `endpoints` list: the node knows only that
   peer's source port, which is not a listen port a third party could dial.
   `refresh` never changes it.

The rendezvous document is advertised in `--capabilities-json` as
`protocol_version.rdv` (capabilities schema v3), alongside `rest`, `ws` and
`p2p`.

## Consequences

- Cross-network rendezvous is possible with one definition of every frame: the
  client and the node cannot disagree on what a valid frame is, and a non-Python
  implementation conforms through the generated schema and vectors.
- The rendezvous hint is deliberately non-authoritative, so a stale or spoofed
  `capacity` can at worst cause a failed attempt followed by the mandatory
  master fallback — it can never exclude a live seeder.
- `hsync-client` gains a `p2p` mode that uses the rendezvous as an optional
  rendezvous source; the rendezvous remains optional (mDNS-only operation stays
  valid).
