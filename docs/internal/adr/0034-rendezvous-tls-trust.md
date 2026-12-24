# ADR 0034 — Rendezvous TLS trust: fingerprint pinning and opt-in TOFU

- **Status:** Accepted
- **Date:** 2026-09-23

## Context

The `rdv/1` rendezvous node (ADR-0033) serves QUIC and TLS over TCP, both TLS 1.3
(ALPN `hsync-rdv/1`), with a self-signed certificate. The client
(`hsync-client/hsync_client/p2p/rendezvous/rdv_client.py`) cannot authenticate
the node through WebPKI: the rendezvous's SAN is a fixed `hsync-rendezvous` DNS
name (or the bind IP) and its cert is not in any trust store, so the client
authenticates the node by pinning the certificate fingerprint (ADR-0036);
`--ca-cert` cannot work (a self-signed leaf is not a CA, and its fixed SAN does
not match a dialed hostname).

The trust gap is security-relevant, not cosmetic: `register` and `query` frames
carry this device's advertisement and the `bucket_token` (an HMAC under
`HSYNC_P2P_KEY` of the node's certificate fingerprint and the bucket, see
`docs/rdv-protocol.md`). A MITM or DNS-spoofed rendezvous would learn them,
could answer with a forged peer list and would hold material to brute-force a
weak key offline. Trust must therefore be established **before any frame is
written**.

Two design constraints shape the solution:

- **No-log invariant.** The rendezvous never writes peer data (IPs, CIDs,
  timestamps) to disk; its only on-disk artifact is its own long-lived TLS
  key+cert (`hsync-rendezvous/AGENTS.md`) — the same posture
  as an SSH host key. Peer-facing state (the routing table) stays in RAM.
- **Identity key type.** The identity follows the shared service-identity model
  (ADR-0037).

## Decision

The `rdv/1` channel has a self-hosted trust tier, with a single fingerprint
domain shared with the `cert_fp` carried in frames.

1. **Fingerprint = SHA-256 of the leaf certificate DER**, lowercase hex, canonical
   form `sha256:<hex>`. The fingerprint is published out of band (`identity show`,
   the startup banner, the service units); the node never sends it in a frame.
2. **Client trust matrix, in precedence order:**
   - `--insecure` — tests/loopback only; mutually exclusive with pin/TOFU (hard
     error) and logged with a loud warning (not hard-blocked by host, since
     DNS-based loopback detection is unreliable);
   - explicit pin `--rendezvous-server-fingerprint` (repeatable, per endpoint, up
     to two for rotation);
   - opt-in TOFU `--rendezvous-server-tofu` (dedicated store, hard refusal on
     mismatch);
   - default policy **`ask`** (ADR-0036): prompt on an unknown node, pin on
     acceptance; a non-interactive caller fails closed. The certificate is
     verified against the pinned fingerprint with `verify_mode=CERT_NONE` (the pin
     is the trust anchor), not against the system CA store.
3. **The check runs after the handshake and before any frame is written**, so a
   mismatch closes the connection with zero application bytes sent. In pin/TOFU
   modes `verify_mode = CERT_NONE` (trust comes from the pin). On QUIC the peer
   certificate is read from aioquic's private `tls._peer_certificate`, isolated in
   one helper; on TCP from `ssl`'s `getpeercert(binary_form=True)`.
4. **The node identity persists by default.** The node keeps its self-signed
   identity at a state path, created on first start and reused afterwards, so the
   fingerprint is stable across restarts and can be pinned; `identity rotate`
   regenerates it. `--ephemeral` opts out into a per-process in-memory identity
   for read-only filesystems or throwaway nodes. Key type, key-at-rest and
   validity are the shared model of ADR-0037.
5. **`--ca-cert`/`HSYNC_CA_CERT` do not affect the rendezvous path** and are
   refused in `hsync p2p` (they keep their server-mode meaning). An external-CA /
   WebPKI tier is out of scope.
6. **Rotation uses a single stored pin**: the TOFU store keeps only `current`;
   the transition is a documented window in which the client runs with two
   `--rendezvous-server-fingerprint` values, and the store records whichever
   matched.

The pure trust primitives (`parse_fingerprint`, `fingerprint_matches`,
`FingerprintMismatch`) live in `hsync_common.protocol.pairing`, the existing
pin-decision single source of truth, so the Python client and future C/Android
ports share one fingerprint contract instead of each re-implementing it.

## Consequences

- A rendezvous is authenticated before any `register`/`query` frame is sent. A
  fingerprint mismatch disables that rendezvous source and is not retried by the
  client lease loop (ADR-0045).
- The client authenticates the node with the SSH-like `ask` policy by default
  (ADR-0036): it confirms an unknown fingerprint at a terminal prompt and fails
  closed without one, so an operator always has an explicit, documented way to
  pin. Because the node identity persists by default, that pin stays valid across
  restarts.
- The no-log invariant holds: the daemon writes no peer data to disk; its only
  on-disk artifact is its own key+cert, replaced with an in-memory identity under
  `--ephemeral`.
- The golden fingerprint scenarios
  (`hsync-rendezvous/fixtures/rendezvous-fingerprint.json`) pin one fingerprint
  format for every implementation.
