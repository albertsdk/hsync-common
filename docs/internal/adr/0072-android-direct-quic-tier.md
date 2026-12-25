# ADR 0072 — Android serves and dials the punched QUIC tier through quiche

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

[ADR-0069](0069-android-rendezvous-transport.md) left the direct data plane
(punched QUIC, ALPN `hsync-p2p/1`, [p2p-protocol](../../p2p-protocol.md#direct-data-plane-punched-quic))
out of the Android app until a QUIC stack was chosen. Without it, every session
between an Android device and a peer on another network that has no forwarded
TCP port goes through the node's relay: it counts against the node's byte-rate
limit and doubles the path, even when both NATs would accept a punched path.

The tier needs a QUIC stack that runs on Android with both roles, a custom ALPN,
access to the peer's leaf certificate, and a UDP socket the application owns, so
the socket the node observed through STUN is the one QUIC runs on. Cronet offers
HTTP/3 only, Netty's QUIC codec has no Android build, and kwik is LGPL-3.0, whose
relinking terms need their own review for an APK.

quiche (Cloudflare, BSD-2-Clause) is sans-IO: the caller owns the socket, the
event loop and the timers, which is exactly the socket sharing the tier needs. It
builds for Android with the NDK and ships in Android's own DNS resolver.

## Decision

1. The Android app implements the direct tier on **quiche behind a small Rust
   JNI bridge** (`hsync-android/native/quic`), cross-compiled per ABI with
   cargo-ndk and packaged as `libhsyncquic.so`. BoringSSL comes with quiche's
   default feature; the device certificate is loaded from memory through its
   context builder.
2. Kotlin owns the data socket (one per process, as in `hsync-client`), the STUN
   probe against the node's UDP port, the punch burst and one event-loop thread
   per QUIC endpoint. A QUIC stream is exposed as the relay tunnel's link, so the
   `p2p-relay-substream` framing, the loopback endpoint and the bridge to the
   local listener are the ones the relay already uses.
3. An Android peer that serves publishes a `udp` candidate in the
   `hsync_client.net.nat.candidate_endpoints` order, answers STUN on its data
   socket and bursts punch probes at the verified udp candidates it knows. As a
   slave it tries, in order, the master's TCP candidates, the punched path and
   the relay.
4. The STUN binding codec becomes a fixture-backed contract
   (`p2p-stun-binding`), replayed by the Kotlin mirror, like the substream
   framing.
5. When the library cannot be loaded the tier is off and the device publishes
   only `tcp` candidates, as under ADR-0069.

## Consequences

- Two devices behind ordinary NATs reach each other without the relay and
  without an inbound TCP port; carrier-grade NAT still needs the relay.
- Android talks to the Python client (aioquic) in both roles; an interop test
  replays both directions against `hsync_client.p2p.transport.direct`.
- The release build needs Rust, cargo-ndk, the NDK and CMake; unit tests and
  lint do not, because the native build runs only when JNI libraries are
  packaged. The APK grows by about 1.5 MB per ABI.
- quiche and BoringSSL become part of the app's supply chain: their versions are
  pinned in `native/quic/Cargo.lock` and updated like any other dependency.
- STUN is now a shared wire contract: changing `hsync_common.stun` updates the
  fixture and the Kotlin mirror in the same task.
