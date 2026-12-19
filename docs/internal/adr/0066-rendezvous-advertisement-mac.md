# ADR-0066: Rendezvous election advertisements are MAC-signed with the group key

## Status

Accepted.

## Context

The `rdv/1` rendezvous relays each peer's election advertisement
(`server_ready`, `prefer_master`, `never_master`, `inbound`, `epoch`,
`sync_direction`) so a rendezvous-discovered peer ranks like an mDNS one
(ADR-0055). On an open bucket anyone may `register`, and the advertisement was
an unauthenticated claim. One forged `register` with `server_ready` and the
maximal `epoch` won the election on every client: the real master gave the
role up, and the group stalled behind a pin prompt (or, under `accept-new`,
sent its group key as a Bearer token to the impostor). The rendezvous node
cannot authenticate the advertisement because it never holds the group key.

## Decision

1. A client with a group key adds `adv_mac` to its `register`:
   `HMAC-SHA256(group_key, "rdv/1-adv" || lp(cid) || lp(bucket) || lp(group) ||
   lp(cert_fp) || flags || epoch(u64 BE) || lp(sync_direction))` as 64 lowercase
   hex characters (`lp` = 4-byte big-endian length prefix; an absent group
   is encoded apart from `""`; `cert_fp` is normalized first).
   SSOT: `hsync_common.protocol.rdv_tokens.advertisement_mac`; vectors:
   `p2p-rendezvous-adv-mac.json`.
2. The node shape-checks the field, stores it verbatim and echoes it on every
   `query` peer (`null` when absent). `refresh` never changes it.
3. A keyed client honours a rendezvous peer's advertisement only when the MAC
   verifies. Otherwise the peer stays visible (presence, seeding) but is
   non-electable (`server_ready`/`prefer_master`/`inbound` false,
   `never_master` true, `epoch` 0).
4. The field is optional, so the protocol stays `rdv/1`, as when `epoch` was
   added.
5. Producers clamp the leadership term to `EPOCH_MAX`, so a long-lived term
   never leaves the wire domain.

Rejected alternatives:

- **Node-side verification.** It would put the group key on every rendezvous
  node.
- **Signing with the device certificate key.** It only proves possession of a
  self-signed key, not group membership.

## Consequences

- A stranger on an open bucket can no longer take the master role from keyed
  clients.
- Keyless clients remain exposed. The documentation tells operators of public
  nodes to configure a group key.
- mDNS advertisements are not MAC'd. The LAN trust model is unchanged.
- A captured, signed advertisement can be replayed after the peer leaves. The
  replay carries the original `cert_fp`, so the data-plane pin still fails:
  the impact is a delay, not impersonation.
- The Android protocol mirror carries the field and replays the vectors. It
  has no rendezvous client today, so it has no verification to perform.
