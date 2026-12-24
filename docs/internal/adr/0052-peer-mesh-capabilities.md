# ADR 0052 — The peer mesh has three capabilities, not one

- **Status:** Accepted
- **Date:** 2026-11-22

## Context

A device participates in the p2p mesh in three independent ways: it can **serve**
file blocks to other devices (egress), **fetch** them from other devices
(ingress), and **publish** the read-only inventory the serving device classifies
the share against (metadata egress). Each answers a different operator question —
upload cost, download path, and privacy — and each is observable on the wire:
`Capability.peer_download` and the mDNS TXT `peer_download` for serving, the
per-session `serve_slots` capacity for serving now, and
`Capability.publishes_index` for publishing.

A single "peer downloading" switch cannot express the three: it makes "I will
not upload" and "I will not download from peers" inseparable, so a device cannot
be a pure consumer without also losing its sources, and the capability
advertisement ("speaks the inventory protocol" against "publishes an
inventory") cannot be derived from what the device actually does.

## Decision

One key per capability, all defaulting to on, each advertised on its own surface
(`hsync-client/hsync_client/p2p/peer_roles.py` is the single reader):

- `P2P_SERVE_BLOCKS` / `--no-serve-peer-blocks` — the seeder role, its endpoint
  readiness, the `serve_slots` capacity, the TXT flag and the `peer_download`
  capability.
- `P2P_FETCH_FROM_PEERS` / `--no-fetch-from-peers` — the source resolver. Local
  policy: no peer learns it.
- `P2P_PUBLISH_INVENTORY` / `--no-publish-inventory` — the inventory publisher
  and `Capability.publishes_index`. A device that does not publish is admitted
  without an inventory session, and still advertises `index`: that token states
  protocol support, not participation.

On the CLI, `--peer-role full|leech|seed|off` bundles the three; the Desktop and
the NAS web UI expose the three switches and pass the `--no-*` flags. An explicit
`--no-*` flag always wins over a preset because the flags can only turn a
capability off.

## Consequences

- Every gate derives from one of three functions, so a new call site cannot
  invent a fourth meaning; the wire keeps one token per observable behaviour and
  the master validates the `serve_slots`/`peer_download` pair it receives.
- `hsync-common` declares `publishes_index`, the committed schemas/fixtures carry
  it, and Android mirrors the token and the three settings (`Protocol.kt`,
  `hsync-android` settings screen).
- Turning the peer mesh off takes all three keys; on the CLI `--peer-role off`
  does it in one.
- A device that publishes no inventory is reported by the serving device without
  its rows: that consequence is a documented trade-off of the privacy switch, not
  a defect.
