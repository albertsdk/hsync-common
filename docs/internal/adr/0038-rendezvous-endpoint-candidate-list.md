# ADR 0038 — Rendezvous relays the endpoint candidate list

- **Status:** Accepted
- **Date:** 2026-10-01

## Context

`rdv/1` rendezvous ([ADR-0033](0033-rdv-frame-models-in-hsync-common.md)) exists
for peers that are not on the same LAN: the client registers its data-plane listen
endpoint(s), the node relays a peer sample, and the requester dials an address to
reach the elected master. A peer's addresses are not interchangeable. The client
knows several for its data plane (`candidate_endpoints`: the observed STUN
address, the UPnP-mapped public endpoint and the local addresses, over TCP and,
for the direct tier, UDP), and the externally observed one is unreachable from
inside the same NAT because most home routers do not implement NAT loopback
(hairpinning). A peer model built around a single relayed address therefore
cannot connect two peers that share a NAT — including two clients on one host —
even though a directly reachable LAN address exists: the slave keeps timing out
while the master serves normally on its LAN address.

This is the case WebRTC/ICE solves with a candidate set (host, server-reflexive,
relay) plus connectivity checks and priority ordering; the same idea is the
market norm (Syncthing discovers local + global and dials multiple addresses,
libp2p advertises multiaddrs, Tailscale falls back to a relay).

## Decision

We will relay the peer's **candidate list** instead of a single endpoint:

1. `RdvPeer` carries `endpoints: list[Endpoint]` (`proto`/`host`/`port`) as its
   only endpoint representation: no separate single-address field. The client
   advertises at most `MAX_ADVERTISED_ENDPOINTS` candidates, most useful first,
   and the node relays the first `MAX_RELAY_ENDPOINTS` of `register.endpoints[]`
   **verbatim and in order**, without interpreting them. Only a register that
   carried no endpoint at all (the first STUN register) is relayed with an empty
   list and `reachable=false`, because the node only knows that peer's source
   port — not a listen port a third party could dial.
2. The requester keeps the whole list on the peer and **orders it host/LAN-first**
   at dial time (`dial_candidates`): loopback and same-subnet candidates (IPv4
   `/24`, IPv6 `/64`) before the externally advertised ones, which keep their
   advertised order. The advertised order is the peer's external-reachability
   preference; the requester's own-network priority is a client-side policy.
3. The TCP candidates are probed **in parallel** with a fingerprint-pinned TLS
   handshake, in a short round (`MASTER_PROBE_FAST_TIMEOUT_S`) and then a full
   one (`MASTER_CANDIDATE_PROBE_TIMEOUT_S`); the first reachable candidate in
   preference order is used for the sync and WebSocket connection. UDP candidates
   are punch targets of the direct tier, never probe targets. A peer with no
   advertised list (mDNS) skips the probe: its data-plane connection is its own
   reachability check. When no candidate answers, the slave tries the direct and
   relay tiers ([ADR-0047](0047-p2p-relay-through-rendezvous.md)) and then
   returns to the rendezvous loop instead of failing the run; after
   `MASTER_UNREACHABLE_ROUNDS` rounds in which no transport reached it, the peer
   is removed so the election can pick a live device.
4. The candidate list is **advisory and unauthenticated**, exactly like the other
   relayed peer fields: the data plane authenticates identity by certificate
   pinning before any file is exchanged. Choosing the locally reachable candidate
   is a proximity preference, never proof of identity or authority.
5. The Android mirror (`RdvPeer.endpoints`) and the byte-identical fixtures move
   with the contract; the drift/parity tests pin them.

Alternatives rejected: keeping the single `ip`/`port` and special-casing
same-public-IP peers at the node (the node would have to interpret
topology-dependent, unauthenticated data, and it cannot know the requester's LAN
address); running mDNS alongside the rendezvous as the only remedy (it does not
help on an mDNS-blocked network and leaves stale public endpoints
unrecoverable).

## Consequences

- Two peers behind the same NAT — on one host or one LAN — connect over the local
  candidate instead of timing out on the hairpin-less public endpoint; a remote
  requester keeps the public candidate, and a stale public endpoint can fall back
  to another candidate.
- Peers with no dialable TCP candidate (symmetric or carrier-grade NAT, no UPnP)
  are left to the [direct and relay tiers](0047-p2p-relay-through-rendezvous.md).
- Probing adds a TLS handshake per candidate; the parallel rounds cost one
  timeout, not the sum of them.
