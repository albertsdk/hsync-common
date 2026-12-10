# ADR 0039 — Combined mDNS and rendezvous discovery

- **Status:** Accepted
- **Date:** 2026-10-01

## Context

A p2p group needs two rendezvous scopes at once: devices on the local network must
find each other with no external dependency, and devices on different networks
must find each other through the `rdv/1` rendezvous node
([ADR-0032](0032-rdv-protocol.md)). A client is frequently in both
situations at the same time — for example a laptop on the home LAN that also
needs to reach a peer elsewhere. Rendezvous was selected as one of two
**mutually exclusive** plans: with a rendezvous configured the mDNS plan did not
run, so a node on the local network was invisible to a rendezvous-configured peer
on the same network unless both were registered with the node and the NAT offered
a hairpin route, and every local sync paid a round trip through the rendezvous.

The two sources already agree on the contract: mDNS TXT and the `rdv/1`
`register` carry the same election advertisement (the same fields are relayed
verbatim by the node), and both are unauthenticated hints with the identity
established by certificate pinning. Nothing in the election or the data plane
requires the sources to be exclusive; only the plan selector did.

## Decision

We will run both sources together when a rendezvous is configured, over **one
shared** peer state:

1. `build_rendezvous_plan` returns `MdnsRendezvous` when no rendezvous is set, and a
   new `HybridRendezvous` (mDNS + `RdvRendezvous`) when one is — the single
   decision point, unchanged in shape for the sync core, which still sees only
   the `RendezvousPlan` surface.
2. Both plans run over **one** `PeerManager`: `RendezvousPlanState.create_peer_manager`
   is the single construction point, `start(peer_manager=...)` lets a plan adopt
   a shared instance, and the hybrid builds the manager once and injects it into
   both. A peer seen through both sources is one candidate, so the election sees
   one set; the authoritative device roster is produced separately by the serving
   master (`GroupPresence`), never by summing discovery sources.
3. `wait_for_rendezvous` blocks on the shared condition once. The mDNS child owns
   the diagnostic peer count, the rendezvous child owns the rendezvous log, and
   neither is a p2p presence contract; the master publishes the roster over the
   authenticated presence channel.
   A source that stops for good — the rendezvous refusing trust — is disabled on
   its own ([ADR-0045](0045-rendezvous-source-degradation.md)): the remaining
   sources keep the group discoverable, so a failure in one source is never a
   failure of the plan.
4. `endpoint_published()` is the **AND** of the sources that can still carry
   traffic: with a rendezvous the node is "ready" only once its endpoint is
   registered with the node (mDNS has no separate step), preserving the bounded
   readiness wait; a disabled source, which can never publish, is not waited on.
5. Merging a peer seen through both sources prefers the information each source
   actually has: the non-empty candidate list wins (`RdvPeer.endpoints` is the
   full list; mDNS supplies one address), and `Peer.capabilities_known` stops the
   rendezvous relay — which carries no capability flags — from clearing the TXT
   capabilities (`compression`, `delta`, `peer_download`) that mDNS advertised.
6. The `rendezvous` UI event reports `plan: "mdns+rendezvous"` when a rendezvous is
   configured (`"mdns"` otherwise) and the rendezvous host; the field stays a flat
   optional string, so no events-schema bump.

Alternatives rejected: keeping the plans exclusive and documenting the limit
(the mixed-configuration case is a normal usage, not an error); relaying mDNS
through the rendezvous (the node is a registry, not a relay).

## Consequences

- A rendezvous-configured client is discoverable and discoverable-to both on the
  local network and across networks; a same-network peer is reached directly
  (and, behind the same NAT, over the local candidate per
  [ADR-0038](0038-rendezvous-endpoint-candidate-list.md)) instead of by a hairpin
  route through the node.
- Discovery is merged once and the election is single, because peer state is
  shared rather than duplicated; presence is the serving master's roster.
- The rendezvous lease cadence (spec `rdv-1.md`: refresh every 30 s) is
  unchanged; mDNS adds only local broadcast, which does not consume the node's
  rate budget.
- Obligations: the single `PeerManager` construction and injection, the presence
  and readiness composition, the source-aware peer merge, the
  `rendezvous`-event value, the per-source failure isolation
  ([ADR-0045](0045-rendezvous-source-degradation.md)), and their tests and
  documentation.
- The local source is best-effort like any mDNS deployment: where mDNS is blocked
  (AP isolation) the local path is simply absent and the rendezvous path carries
  the group, as before.
