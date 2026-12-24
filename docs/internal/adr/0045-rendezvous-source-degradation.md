# ADR 0045 — A rendezvous source failure degrades rendezvous, it never fails the run

- **Status:** Accepted
- **Date:** 2026-10-29

## Context

Peer discovery runs independent sources over one shared peer state
([ADR-0039](0039-combined-rendezvous.md)): mDNS on the local network (unless
`MDNS_ENABLED` is off), and one `rdv/1` source for each configured rendezvous
server. All of them produce *hints*: the identity of a peer is established by
certificate pinning on the data plane
([ADR-0040](0040-p2p-master-trust-policy.md)), never by the discovery layer.

A rendezvous is an *optional* helper for devices that cannot see each other
locally. Its unavailability (a node that is down, or one whose identity cannot be
confirmed) says nothing about the local network, which keeps working and keeps
authenticating its peers on its own. Treating the sources as one unit would end a
run that has live local peers because one node is untrusted, and a start
pre-flight that required every rendezvous would keep a device with a stale server
from syncing on any network.

## Decision

1. A rendezvous source that stops delivering peers is **disabled on its own**.
   The rendezvous source stops its lease loop when the node is untrusted
   (policy `ask` without a terminal, `strict` without a pin, a changed pin) and
   reports a structured warning (`source: "rendezvous"`,
   `reason: "rendezvous_untrusted"`);
   it never contacts that node again, not even for the departure frame. The
   remaining sources keep feeding the shared peer state and the sync proceeds.
2. There is **no fatal rendezvous error**. The plan surface cannot fail the run
   for a source, so the sync core has no fatal branch to classify: it waits,
   elects and syncs as long as *some* source can deliver peers, and a
   single-source deployment (mDNS only) is unchanged.
3. An unreachable node is not a stopped source: the lease loop keeps retrying with
   a jittered exponential backoff and reports a transient warning. Only a trust
   refusal is permanent for the process lifetime.
4. **Readiness follows the sources that can still carry traffic**: an endpoint
   publication from a disabled source is no longer required, because it can
   never arrive — a source that carries no traffic must not delay mastership.
5. The **desktop pre-flight** (policy `ask`,
   [ADR-0036](0036-server-tls-trust-unification.md)) degrades with the same rule:
   a rendezvous whose fingerprint cannot be read produces a warning and the run
   continues, while a sync server whose fingerprint cannot be read (or is
   refused) cancels the start, because server mode has no alternative transport.
6. Pinning remains the remediation path: the client keeps emitting
   `pairing_needed`/`fingerprint_changed` with `scope: "rendezvous"`, and the
   desktop pins on confirmation and offers to restart the run.

Alternatives rejected: a fatal abort with a documented workaround (an optional
source must not decide whether a device syncs at all); silently continuing with no
signal (the operator could not tell why cross-network peers stopped appearing);
contacting the untrusted node again to test it (a node of unknown identity must
receive no frame).

## Consequences

- A device with an unreachable or unpinned discovery server syncs on its local
  network from the first run, and joins the group across networks once the node
  is reachable and trusted.
- Degrading never weakens authentication: a refused node is never contacted, and
  every peer is still pinned on the data plane.
- The failure is observable on the structured channel and in the log (source +
  reason), so a front-end can surface it without scraping prose.
