# ADR 0036 — TLS trust: one SSH-style policy for every pinned transport

- **Status:** Accepted
- **Date:** 2026-09-30

## Context

Three transports authenticate with a certificate whose fingerprint can be
pinned:

- the **P2P master** (self-signed, fingerprint advertised by discovery);
- the **`rdv/1` rendezvous** (self-signed by contract, ADR-0034);
- the **sync server** (its built-in self-signed TLS, or a reverse proxy with a
  **public-CA** certificate).

A self-signed endpoint offers no chain to validate, so on first contact the
client either knows the fingerprint out of band or is told to accept it. The
familiar model is OpenSSH: connect, be shown the fingerprint, answer `yes`, and
the decision is remembered in `known_hosts`. Three constraints shape it:

- **Determinism for automation.** A service or container run has no terminal
  and must never accept anything silently: it stays fail-closed and explicit.
- **One rule, several front-ends.** The CLI prompts on a terminal, the desktop
  and Android confirm in a dialog; they must not drift.
- **A public-CA server is normal.** For the sync server "pin on first sight" is
  not a sensible default, although a self-signed deployment benefits from the
  same store, commands, prompts and events.

A user of a graphical front-end should also not have to know which case applies
to their server in order to pick a policy.

## Decision

### One rule

The trust policy and its evaluation live in
`hsync_common/protocol/tls_trust.py`, shared by all three transports:

- `TrustPolicy`: `chain` (standard CA validation, no pin), `ask` (prompt for an
  unknown host, pin on acceptance), `accept-new` (pin the first sighting),
  `strict` (an explicit pin is required), `none` (no verification; loopback and
  tests), plus the meta-policy `auto`.
- The pure `evaluate_tls_trust(policy, stored, observed) -> TrustAction`
  (`proceed | pin-and-proceed | prompt | refuse`). `chain` and `none` proceed
  and never pin (the caller applies or skips chain validation). Otherwise a
  missing or malformed observed fingerprint and a **changed** one are refused.
  A stored pin is never replaced silently: only an explicit re-pin does it.
- `resolve_auto_policy(policy, stored_fp, chain_trusted=…)` turns `auto` into a
  concrete policy before the rule runs, in this order: a stored pin (even a
  malformed one) → `strict`; else a CA-valid certificate → `chain`; else
  `accept-new`. `evaluate_tls_trust` refuses an unresolved `auto` (fail closed).
  The self-signed transports pass `chain_trusted=False`. For the sync server
  `chain_trusted` comes from a **verified** handshake against the system CA or
  `--ca-cert`, with the SNI hostname of the real request, which also supplies
  the fingerprint; only a certificate verification failure falls back to an
  unverified probe that feeds the pin.

### Resolution order and defaults

`resolve_trust_policy` gives one precedence: `--insecure` (`none`) > an explicit
`--…-fingerprint` (`strict`) > `--…-tofu` (`accept-new`) > the `--…-trust` flag
> the `HSYNC_…_TRUST` variable > the transport default.

| Transport | CLI default | Options and variables |
| --- | --- | --- |
| sync server | `chain` | `--server-trust`, `--server-fingerprint`, `--server-tofu`, `HSYNC_SERVER_TRUST` |
| rendezvous | `ask` | `--rendezvous-server-trust`, `--rendezvous-server-fingerprint`, `--rendezvous-server-tofu`, `HSYNC_RENDEZVOUS_SERVER_TRUST` |
| P2P master | `ask` | `--p2p-trust`, `HSYNC_P2P_TRUST` (ADR-0040) |

At most two explicit fingerprints are accepted per endpoint (the rotation
window); with several rendezvous servers each pin names its endpoint.
`--insecure` cannot be combined with a pin or TOFU option. `--ca-cert` is the
anchor of the server's chain validation and is refused for the rendezvous.

The **Desktop** defaults to `auto` for all three identity checks and passes the
value to the client explicitly; its menus offer `auto`, `ask`, `strict` and
`none` (no `none` for the P2P master), while `chain` and `accept-new` stay
CLI-only. Android defaults to `auto` too.

### Prompts and refusals

- Only `ask` prompts, and only with a confirmation channel: a terminal for the
  CLI. A non-interactive run does not prompt and fails closed, like SSH
  `BatchMode`; `accept-new` and `strict` cover automation.
- A refusal (declined, unpinned with no way to prompt, or changed) is final for
  the run. A refused sync server stops it; a refused rendezvous disables that
  source only (ADR-0045), and its lease loop never re-prompts. A changed pin is
  reported with the store path and the recovery command.
- Front-ends receive `pairing_needed` / `fingerprint_changed` events carrying
  the `scope` (`master`, `rendezvous`, `server`). A first-sighting acceptance
  keeps the durable pin and emits a non-blocking warning with the fingerprint.
- The desktop runs a start pre-flight when the policy is `ask`: it reads the
  fingerprint of an unpinned server with `hsync trust … fingerprint`, shows it
  and pins it on confirmation.

### Stores and commands

- The rendezvous and server stores are `host:port` known-hosts maps with records
  `current`, `updated_at`, `first_seen` and `source`
  (`prompt | tofu | flag | cli`), sharing the `KnownHostsStore` base: `0600`
  files in a `0700` directory. On the Python client they are
  `rendezvous_server_known_hosts.json` (`HSYNC_RENDEZVOUS_SERVER_TRUST_FILE`)
  and `server_known_hosts.json` (`HSYNC_SERVER_TRUST_FILE`). On Android they are
  `rendezvous_known_hosts.json` and `server_known_hosts.json`.
- The P2P master store is keyed by device ID and bucket (`PinStore`, not a
  `KnownHostsStore`).
- Because `hsync server` and `hsync p2p` are actions, not groups, trust
  management has its own namespace: `hsync trust rendezvous-server|server
  {list,show,add,remove,fingerprint}` and `hsync trust peer {list,add,remove}`.
  `fingerprint` reads a certificate without trusting it (like `ssh-keyscan`),
  `remove` forgets a pin (like `ssh-keygen -R`).
- The server prints its own fingerprint with
  `hsync-server admin tls fingerprint` for the out-of-band step, and rotates its
  certificate with `hsync-server admin tls rotate`.

## Consequences

- All clients share one rule set, kept equal by the shared
  `p2p-rendezvous-trust-scenarios` fixture (including `chain` and `auto`).
- A self-signed LAN server is pinned like a rendezvous; a public-CA server works
  with the CLI default `chain` without a prompt.
- With `auto` there is no prompt: a CA-valid server is validated and a
  self-signed endpoint is pinned on first use with a visible notice. The accepted
  cost is that this first connection is trusted (TOFU); the trusted-keys list is
  where to verify it, and a later change is always refused.
- `hsync trust` is the single trust surface across the three transports.
