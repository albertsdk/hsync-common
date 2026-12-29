# ADR 0020 — p2p security model: TOFU pinning, p2p key, and strict pairing

- **Status:** Accepted
- **Date:** 2026-10-15

## Context

p2p mode ([ADR-0001](0001-server-vs-p2p-modes.md)) has no central
authentication authority. Peers discover each other over mDNS or a rendezvous
node and talk HTTPS/WSS directly, over a punched path, or through a relay. The
network may be hostile: any host can advertise any `cid`, `bucket` or flag, and
a self-signed certificate alone does not prove who holds it.

## Decision

Discovery data is a hint, never proof of identity. Trust rests on two separate
boundaries; [`p2p-protocol.md`](../../p2p-protocol.md) specifies the mechanisms.

1. **Who the master is** — the master's persistent certificate fingerprint is
   pinned per `(cid, bucket)`, and a changed fingerprint is refused until the
   operator re-pins it. How a first sighting is accepted is the trust policy of
   [ADR-0040](0040-p2p-master-trust-policy.md).
2. **Who holds the group secret** — one group key, shared by the devices. It
   never travels: both ends prove it by challenge-response over the serving
   certificate, before either is trusted or counted in the election, and a
   keyed client refuses a peer that does not ask for it. Reads and writes then
   require the session that proof opened
   ([Peer authentication](../../p2p-protocol.md#peer-authentication)). A PAKE
   would also close offline guessing by an active attacker, but no
   well-established implementation is shared by the Python and Kotlin peers, and
   hand-writing one is not acceptable. Without a key, the
   operator must acknowledge the keyless posture, reads are open, and writes
   need the explicit opt-in of
   [ADR-0029](0029-explicit-opt-in-unauthenticated-p2p-writes.md).

The election ([ADR-0002](0002-p2p-master-election.md)) only decides who serves.
For a client with a group key, only peers that proved it are candidates, and a
rendezvous election advertisement additionally
counts only when its MAC verifies
([ADR-0066](0066-rendezvous-advertisement-mac.md)).

## Consequences

Accepted risks:

- **First connection.** Where the policy accepts a first sighting without
  confirmation, an attacker present at that moment can impersonate the master
  until the pin is removed. `strict` pinning closes the window.
- **One trust domain.** The group key is a shared secret: compromising one
  device compromises the group, and revoking it means rotating it on every peer.
  The server's account tokens ([ADR-0008](0008-client-accounts.md)) are instead
  revocable one by one.
- **Keyless groups.** Peers are not authenticated, reads are open to anyone who
  can reach a node, and rendezvous election advertisements are unverifiable.
- **mDNS stays unauthenticated.** A spoofed record can disturb discovery; it
  cannot take the master role, pass the pin or pass the key.
- **Offline guessing.** The serving peer proves first, so anyone who can connect
  to a listener can test passphrase guesses offline; scrypt and the strength of
  the secret are the bound.

No certificate authority is needed.
