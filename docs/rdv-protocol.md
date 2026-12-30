# Rdv/1 rendezvous protocol

Reference for the `rdv/1` channel the `hsync p2p` client uses to discover peers
across networks through a rendezvous node.

The frame shapes are defined once, in `hsync-common`, and both ends of the wire
use them: the client builds its requests and parses the node's replies with
them, and the rendezvous node parses requests and serializes replies with them.
The behaviour of the node (sessions, authorization, rate limits, relay) is
specified in
[`hsync-rendezvous/protocol-spec/rdv-1.md`](https://github.com/albertsdk/hsync-rendezvous/blob/main/protocol-spec/rdv-1.md).

## Where the contract lives

| Artifact | Path |
| -------- | ---- |
| Frame models | `hsync_common/protocol/rendezvous.py` |
| JSON Schema (generated) | `hsync_common/protocol/rdv/rdv-schema.json` |
| Golden fixtures (generated): one valid frame per type, the invalid-frame vectors, the fingerprint scenarios | `hsync_common/protocol/fixtures/rendezvous-*.json` |
| Tests | `tests/test_protocol_rendezvous.py` |
| Consumers | `hsync-client` (`hsync p2p`, rdv rendezvous plan), `hsync-rendezvous` (the node) |

The schema and the fixtures are generated from the models and copied verbatim
into `hsync-rendezvous` (`fixtures/`, `protocol-spec/rdv-1.schema.json`), where
the node's language-neutral black-box suite replays them: an implementation in
any language conforms when it answers every valid request vector and silently
drops every invalid one.

## Transport

- **QUIC/UDP** and **TLS/TCP**, both with TLS 1.3 and ALPN **`hsync-rdv/1`**
  (`RDV_ALPN`).
- Both listeners present a **self-signed** certificate: the client
  authenticates its SHA-256 DER fingerprint against an explicit pin, the opt-in
  TOFU store or an SSH-style confirmation prompt (the default), and never sends a
  frame to a node it has not authenticated. The full rule lives in the canonical
  spec's *Trust & identity* section; the operator procedure is
  [`hsync-client` — Sync across networks](https://github.com/albertsdk/hsync-client/blob/main/docs/p2p-rendezvous.md).
- QUIC: one bidirectional stream per request; TLS/TCP: one connection per session
  (frames may be pipelined). Frames are **newline-terminated JSON** (NDJSON).
- A refusal is a uniform `response` with `error` — `token_required`
  (authorization), `rate_limited` (per-source limit; `retry_after` = limiter
  refill) or `overloaded` (node capacity backpressure; `retry_after` advisory);
  malformed or unknown frames are **silently dropped**.

## Frames

| Frame | Direction | Fields |
| ----- | --------- | ------ |
| `register` | client → server | `cid`, `bucket`, `group?`, `bucket_token?`, `cert_fp`, `version`, `capacity`, `endpoints[{proto,host,port}]`, `connected?`, `server_ready?`, `prefer_master?`, `never_master?`, `inbound?`, `epoch?`, `sync_direction?`, `adv_mac?` |
| `refresh` | client → server | `cid`, `bucket`, `group?`, `bucket_token?`, `connected?` |
| `leave` | client → server | `cid`, `bucket`, `bucket_token?` (no response frame) |
| `query` | client → server | `bucket`, `group?`, `bucket_token?`, `limit?` (1–50, default 20) |
| `relay_listen` | client → server | `cid`, `bucket`, `group?`, `bucket_token?` (listener control stream) |
| `relay_ping` | client → server | `cid`, `bucket` (keepalive on that control stream, no reply) |
| `relay_connect` | client → server | `cid`, `bucket`, `target_cid`, `group?`, `bucket_token?` |
| `relay_attach` | client → server | `cid`, `bucket`, `relay_id`, `bucket_token?` |
| `ack` | server → client | `observed_endpoint{proto,ip,port}`, `ttl`, `server_time`, `retry_after?` |
| `response` | server → client | `peers[{cid, endpoints[{proto,host,port}], cert_fp, bucket, group?, version, capacity, connected, reachable, server_ready, prefer_master, never_master, inbound, epoch, sync_direction, adv_mac?}]`, `count`, `ttl`, `error?` (`token_required`/`rate_limited`/`overloaded`), `retry_after?` |
| `relay_listening` | server → client | `ttl` |
| `relay_incoming` | server → client | `relay_id`, `cid`, `expires_in` |
| `relay_ok` | server → client | `relay_id` |
| `relay_error` | server → client | `error` (`token_required`/`rate_limited`/`overloaded`/`relay_unavailable`), `retry_after?` |

`?` marks an optional field. Every frame carries `protocol_version` (`rdv/1`) and
a `type` discriminator, and a frame either validates whole or is rejected whole:

- **No coercion.** JSON types are never converted: `1` is not `true` and `"5"` is
  not `5`.
- **No undeclared field.** An unknown field makes the frame invalid.
- **`null` means absent, and only where a field is optional.** A client omits an
  absent optional value; the node writes it as `null`. `null` for a required
  field, or for an optional field with a default (`capacity`, `endpoints`, the
  election advertisement, `limit`), is invalid.
- **Every relayed peer is complete.** A `response` peer carries every field
  except `group` and `adv_mac`, which are `null` when the peer sent none; `count`
  equals the number of `peers`.
- `group` is 1 to 128 characters.

## Register, then register again

The first `register` cannot publish a public endpoint (the client does not know
its own address yet). The `ack` carries the **observed endpoint** (the
STUN-equivalent echo of the source address). Once the data-plane endpoint is
ready, the client sends a **second `register`** that publishes `endpoints[]`
(the full candidate list):

- `host` is the observed public IP and/or the local/LAN address;
- `port` is the master's **TCP** listen port (`--listen-port` /
  `HSYNC_P2P_LISTEN_PORT`) — never the observed source port (QUIC/UDP or TLS/TCP);
- `proto` is `tcp`.

`refresh` renews the TTL and the `connected` count only: it never carries
`endpoints` and never mutates other record fields.

## Advisory fields

- **`capacity`** (`0..32`, default `0`; `0` = not a peer-download seeder) is the
  peer's declared service-capacity hint, relayed to querying peers. It is **not
  authenticated and not authoritative**: the authoritative value is `serve_slots`
  on the authenticated data-plane session (ADR-0030). Use it to pre-size
  concurrency, never to exclude a peer; the rendezvous never orders its sample by
  it.
- **`reachable`** is derived from `bool(endpoints)` at register time: only a peer
  that published a listen endpoint is advertised as a data-plane master.
- **`inbound`** is the peer's own claim that it has a **confirmed externally
  dialable** endpoint (e.g. a successful UPnP mapping), distinct from `reachable`
  (which only says it advertised an endpoint, even a speculative one). It is part
  of the election advertisement and is relayed verbatim.
- **`endpoints`** is the peer's candidate list, relayed in order and capped at
  **four** entries per peer (empty when the peer advertised none, with
  `reachable=false`); each `host` must be a dialable IP literal or DNS name, so
  a peer cannot hand other peers an undialable or internal-looking target. Try the
  candidates host/LAN-first and fall back to the next, so two peers behind the
  same NAT connect over the local path even when the public endpoint has no
  hairpin route ([ADR-0038](internal/adr/0038-rendezvous-endpoint-candidate-list.md)).
- **`cert_fp`** is a SHA-256 certificate fingerprint (`sha256:<hex>`, bare hex, or
  colon-separated hex): the value the data-plane pin compares, so anything that is
  not a full digest is an invalid frame.

## Data relay

The relay gets two peers that no inbound NAT mapping reaches (carrier-grade NAT,
a hotspot behind a carrier) onto the `p2p/3` data plane. The node pairs them and
forwards their bytes, which stay **opaque**: it never terminates or inspects the
payload, so it sees no content, file name or credential, and the peers keep
authenticating each other by certificate pinning. Inside the paired stream the
two peers multiplex their several loopback connections (REST + WSS) over the one
session with a private per-stream framing layer the node never parses, so a whole
sync cycle costs one `relay_connect` rather than one per connection. The pairing
(`cid` ↔ `cid`) and the volume are visible to the node. A node relays its
token-gated buckets (every bucket of a private node); `--relay-open-buckets` opens
the relay to open buckets, and `--no-relay` disables it. Relaying is bounded by
host-derived session caps, an operator-set byte rate, and per-session byte and
duration limits (4 GiB and 3600 s by default): at a limit the node closes the
session and the requester pairs a new one.

- The serving peer (the master) holds a **control** stream: `relay_listen` →
  `relay_listening`, then one `relay_incoming` per requester and a `relay_ping`
  keepalive (no reply) while idle.
- A requester opens a fresh stream with `relay_connect` and gets `relay_ok` (the
  rest of the stream is opaque) or `relay_error` and a close.
- For each `relay_incoming` the listener opens a fresh stream whose single framed
  line is `relay_attach`; the node then bridges the two streams with a fixed
  64 KiB buffer and `drain()` on both sides.
- `relay_listen` is accepted only from the current owner of a live `(cid, bucket,
  group)` record (no record → silently dropped), a `relay_connect` reaches only the
  listener of the same `(target_cid, bucket, group)`, `relay_attach` must match `relay_id` + listener `cid`/`bucket` +
  the listener's source IP, and every relay frame carries the optional
  `bucket_token` (uniform `token_required` on protected/private buckets).
- `relay_unavailable` means "no relay here": disabled on the node, an open bucket on
  a node without `--relay-open-buckets`, no listener for that `target_cid` in that
  `(bucket, group)`, or the listener did not attach within `expires_in`.

## Bucket tokens

Protected buckets derive the token as
`HMAC-SHA256(key, "rdv/1-token" || node_fp || bucket)` hex (64 chars), where
`node_fp` is the 32-byte SHA-256 of the certificate the node presents: a token
is valid on one node only and cannot be replayed on another node that shares the
group key. `hsync_common.protocol.rdv_tokens` exposes `derive_bucket_token`,
`is_valid_bucket_token` and `constant_time_equals`, which the node uses to
compare in constant time. Refusals are uniform and never reveal whether a bucket
exists.

The client sends a token only to a node that asks for one: it sends its frames
without a token and, on a `token_required` refusal, repeats the exchange once
with the token derived from the certificate it verified on that connection,
then keeps sending it to that node. An open node therefore never receives
anything derived from the group key.

The group key is the token's only entropy, so the node's key source enforces
`MIN_GROUP_KEY_CHARS` (`hsync_common/protocol/rdv_tokens.py::MIN_GROUP_KEY_CHARS`,
32 characters): a shorter node key is a configuration error, never a weaker
deployment. Clients may instead supply a user-typed `HSYNC_P2P_PASSPHRASE` (at
least 12 characters), which the client expands with scrypt to the same 64-hex
key; the node always consumes the derived key (use
`hsync derive-group-key --bucket NAME` to produce it: the key is specific to the
bucket).

## See also

- [p2p Protocol spec](p2p-protocol.md) — the data plane (`p2p/3`).
- [`hsync-client` — Sync across networks (rendezvous)](https://github.com/albertsdk/hsync-client/blob/main/docs/p2p-rendezvous.md) — the operator how-to.
- [`hsync-rendezvous` — Usage: Group keys](https://github.com/albertsdk/hsync-rendezvous/blob/main/docs/usage.md#group-keys---keys-fd----keys-file) — the node-side keys file (one `bucket=<hex-key>` line per bucket) and the `--protected-bucket`/`--private` flags.
- [Protocol guide](protocol.md) — the versioned channels at a glance.
