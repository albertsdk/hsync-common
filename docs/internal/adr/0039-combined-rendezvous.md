# ADR 0039 — Combined mDNS and rendezvous discovery

- **Status:** Accepted
- **Date:** 2026-10-01

## Context

A p2p group needs two rendezvous scopes at once: devices on the local network must
find each other with no external dependency, and devices on different networks
must find each other through the `rdv/1` rendezvous node
([ADR-0033](0033-rdv-frame-models-in-hsync-common.md)). A client is frequently in
both situations at the same time — for example a laptop on the home LAN that also
needs to reach a peer elsewhere. Making the two sources **mutually exclusive**
would hide a node on the local network from a rendezvous-configured peer on the
same network unless both were registered with the node and the NAT offered a
hairpin route, and every local sync would pay a round trip through the node.

The two sources agree on the contract: mDNS TXT and the `rdv/1` `register` carry
the same election advertisement (relayed verbatim by the node), and both are
hints, with the identity established by certificate pinning (the relayed election
fields also carry a MAC when a group key is set,
[ADR-0066](0066-rendezvous-advertisement-mac.md)). Nothing in the election or the
data plane requires the sources to be exclusive.

## Decision

We will run both sources together when a rendezvous is configured, over **one
shared** peer state:

1. `build_rendezvous_plan` returns `MdnsRendezvous` when no rendezvous server is
   set. With servers it builds one `RdvRendezvous` per server (combined by
   `MultiRdvRendezvous` when there are several) and wraps it with mDNS in a
   `HybridRendezvous`, unless mDNS is switched off (`MDNS_ENABLED`). It is the
   single decision point: the sync core only sees the `RendezvousPlan` surface.
2. The plans run over **one** `PeerManager`: `RendezvousPlanState.create_peer_manager`
   is the single construction point, `start(peer_manager=...)` lets a plan adopt
   a shared instance, and the combining plan builds the manager once and injects
   it. A peer seen through several sources is one candidate, so the election sees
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
5. Merging a peer seen through several sources keeps what each actually has: each
   source replaces its own candidate list and `endpoints` is their union, and
   `Peer.capabilities_known` stops the rendezvous relay — which carries no
   capability flags — from clearing the TXT capabilities (`compression`,
   `delta`, `peer_download`) that mDNS advertised.
6. The `rendezvous` UI event reports `plan` as `"mdns"`, `"mdns+rendezvous"` or
   `"rendezvous"` (mDNS off) and lists the configured servers in the flat optional
   `rendezvous` string.

Alternatives rejected: keeping the sources exclusive and documenting the limit
(the mixed-configuration case is a normal usage, not an error); forwarding mDNS
announcements through the rendezvous (local discovery would depend on a third
party that it does not need).

## Consequences

- A rendezvous-configured client can discover and be discovered both on the local
  network and across networks; a same-network peer is reached directly (and,
  behind the same NAT, over the local candidate per
  [ADR-0038](0038-rendezvous-endpoint-candidate-list.md)) instead of by a hairpin
  route through the node.
- Discovery is merged once and the election is single, because peer state is
  shared rather than duplicated; presence is the serving master's roster.
- The rendezvous lease cadence follows the spec (`rdv-1.md`: refresh every 30 s);
  mDNS adds only local broadcast, which does not consume the node's rate budget.
- The local source is best-effort like any mDNS deployment: where mDNS is blocked
  (AP isolation) the local path is simply absent and the rendezvous path carries
  the group.
