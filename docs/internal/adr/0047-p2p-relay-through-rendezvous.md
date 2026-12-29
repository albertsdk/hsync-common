# ADR 0047 — Data-plane tiers: TCP, punched QUIC, then relay

- **Status:** Accepted
- **Date:** 2026-10-29

## Context

`rdv/1` rendezvous ([ADR-0033](0033-rdv-frame-models-in-hsync-common.md)) plus
the candidate list ([ADR-0038](0038-rendezvous-endpoint-candidate-list.md)) gets
two peers together **as long as one of them accepts an inbound TCP connection**.
Behind carrier-grade NAT — a phone hotspot, a router with a data SIM — neither
peer has a dialable TCP endpoint: the carrier's NAT holds the only public
address, forwards nothing, and UPnP can only configure the subscriber's own
router, not the carrier's. That leaves a whole class of real deployments without
sync: two home users on mobile links, a laptop tethered to a phone, a remote site
on LTE.

NATs with port-preserving or endpoint-independent mappings can still be crossed
with UDP hole punching. Symmetric NATs cannot, and TCP hole punching does not
solve it (it needs simultaneous open). The one element that is always publicly
reachable — and already authenticated, authorized and rate-limited — is the
rendezvous.

## Decision

The client reaches the master through three tiers, in this order:

1. **TCP candidates**, in the host/LAN-first order of ADR-0038.
2. **Punched QUIC**, when every TCP candidate failed and the master advertises a
   `udp` candidate (`hsync_client/p2p/transport/direct.py`). Both sides send
   punch datagrams from the data socket whose STUN-observed address they
   advertise, then run QUIC (`DIRECT_ALPN`) on it; the dialer verifies the
   master's certificate fingerprint after the handshake and before any
   application byte. It is on by default (`--no-p2p-quic` disables it).
3. **Relay through the rendezvous**, as the last resort, with the peers' bytes
   carried **verbatim**. A node relays its token-gated buckets; `--relay-open-buckets` adds open
   ones and `--no-relay` disables relaying.

Both tunnels expose a loopback endpoint on the dialer and bridge sessions to the
master's `listen_port`, so neither the transfer core nor the UI learns that the
path is tunnelled (the displayed master address stays the real one). The HTTPS/WSS
session inside remains the security boundary.

The relay:

1. **Frames.** `relay_listen`, `relay_ping`, `relay_connect`, `relay_attach` and
   their replies (`relay_listening`, `relay_incoming`, `relay_ok`,
   `relay_error`), part of `rdv/1`. The listener (master) holds a control stream;
   a requester pairs with `relay_connect`; the listener attaches one fresh stream
   per announced session; the node bridges the two streams with a fixed 64 KiB
   buffer and `drain()` on both sides.
2. **Opaque.** The node never terminates or inspects the payload: content, names
   and credentials stay invisible, and the peers keep authenticating each other by
   certificate pinning. The node does observe the pairing (`cid` ↔ `cid`) and the
   byte volume, which the operator documentation states plainly. Within the paired
   stream the two peers multiplex their several loopback connections (REST + WSS)
   over the **one** session with a private per-stream framing layer the node never
   parses, so one `relay_connect` serves a whole sync cycle.
3. **Ownership and authorization reuse.** `relay_listen` is accepted only from the
   current owner of the `(cid, bucket, group)` record; `relay_attach` must match
   `relay_id`, listener `cid`/`bucket` and the listener's source IP;
   `relay_listen`, `relay_connect` and `relay_attach` carry the optional
   `bucket_token`, so a protected/private node refuses uniformly
   (`token_required`).
4. **Bounded by construction.** Session ceilings are host-derived (globally, per
   source IP and per bucket), the aggregate byte rate (capped by default) and the
   per-session byte ceiling are operator flags, an unattached session expires, an
   idle session is closed, and the relay keeps aggregate counters only (the no-log
   invariant holds: nothing peer-identifying reaches disk).

Rejected alternative for the relay: a relay that terminates the peers' TLS (the
node would see content and credentials).

## Consequences

- Peers that no inbound NAT mapping reaches sync over a punched path when their
  NATs allow it, and through the node otherwise, at the cost of two network legs
  and the node's uplink.
- The node is not purely a rendezvous point. Its threat model includes a
  bandwidth/DoS surface, answered with quotas, a byte-rate cap and an off switch,
  and the metadata it necessarily sees (pairing, volume), answered with
  documentation and by keeping the payload opaque.
- A group whose **master** is reachable only through a tunnel still serves every
  slave; peer-assisted download keeps using direct seeder endpoints and falls back
  to the master, so no file transfer depends on the tunnels being extended to
  seeders.
