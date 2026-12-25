# ADR 0069 — Android reaches the rendezvous over TLS/TCP and relays without QUIC

- **Status:** Accepted; decision 3 superseded by [ADR-0072](0072-android-direct-quic-tier.md)
- **Date:** 2026-12-24

## Context

The Android app finds peers through mDNS only, so it cannot join a group whose
devices are on different networks ("Sync devices from anywhere" on the desktop).
The `rdv/1` channel ([ADR-0033](0033-rdv-frame-models-in-hsync-common.md)) runs over QUIC/UDP *and*
TLS/TCP with the same ALPN (`hsync-rdv/1`) and the same frames; the relayed data
plane ([ADR-0047](0047-p2p-relay-through-rendezvous.md)) works over either. Only
the direct tier (punched QUIC, `hsync-p2p/1`) needs QUIC itself, with a server
role, a custom ALPN, raw certificate access and a UDP socket shared with STUN.

On Android no QUIC stack meets those needs cleanly: Cronet exposes HTTP/3 only,
Netty's QUIC codec ships no Android builds, and the pure-Java stacks are either
client-only or carry licence terms that need their own review for an APK. Mobile
devices also sit behind carrier-grade NAT far more often than desktops, where a
punched path rarely opens and the relay is what makes a peer reachable.

The relay multiplexes many connections over one paired stream with a framing that
lived only in `hsync-client`, so a second peer implementation would have had to
copy it from code.

## Decision

1. The Android app speaks `rdv/1` over **TLS/TCP only** (`SSLSocket`, TLS 1.3,
   ALPN `hsync-rdv/1`). It implements register/refresh/leave/query, bucket tokens
   on demand, `adv_mac`, the rendezvous trust policy
   ([ADR-0036](0036-server-tls-trust-unification.md)) and the relayed data plane as
   both requester and listener. Its settings offer no transport choice.
2. Discovery combines mDNS and the rendezvous over one peer state, with the merge
   and degradation rules of [ADR-0039](0039-combined-rendezvous.md) and
   [ADR-0045](0045-rendezvous-source-degradation.md).
3. The direct punched-QUIC tier is **not** implemented on Android for now. An
   Android peer advertises only `tcp` candidates; a desktop peer that cannot reach
   it over them falls back to the relay, as it already does for any peer without
   a `udp` candidate.
4. The substream framing moves to `hsync_common.protocol.relay_tunnel` with the
   `p2p-relay-substream` fixture; `hsync-client` imports it and the Android mirror
   replays the fixture.

## Consequences

- Android joins cross-network groups with no new native dependency; every byte
  between two Android peers on CGNAT goes through the node and counts against its
  byte-rate limit and the device's mobile data.
- A node reachable only over QUIC/UDP is unusable from Android; the node serves
  both listeners by default, so this needs a deliberate operator choice.
- The direct tier on Android is a later decision, tied to choosing a QUIC stack
  (licence, server role, socket sharing). It changes no wire contract.
- The framing is now a shared contract: changing it updates the fixture, the
  client and the Kotlin mirror in one task.
