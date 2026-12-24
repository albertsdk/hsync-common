# ADR 0067 — Server web admin console: same-origin SPA with a cookie session

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

`hsync-server` is administered through the `admin` CLI and the admin REST API.
An operator who runs the server as a container or an appliance also needs to see
and change its state from a browser, without a shell on the host and without a
hand-written API client.

A browser console has its own threat model. The admin token reaches every bucket
and the account API: in browser storage (`localStorage`, `sessionStorage`) it is
exposed to any script that runs in the page, and a credential the browser
attaches automatically (a cookie) exposes the API to cross-site request forgery.
A page is also loadable by any browser that can reach the listener, so the
console needs a network boundary of its own.

## Decision

The server serves a **single-page application** under `WEBUI_PATH_PREFIX`, on the
same origin as the API. Its sources live in `hsync-server/webui/` (React,
TypeScript, Vite) and its static assets ship in every distribution (wheel,
PyInstaller builds, image, `.deb`, `.rpm`).

The console authenticates with a **server-side session that keeps the token out
of the page**:

- **Login exchanges an admin token for a session** (`REST_ADMIN_SESSION_PATH`).
  The token is verified exactly like a Bearer token (same failed-attempt budget),
  must belong to an `admin` account, must be its active key (a rotated-out key
  still in its grace window is refused) and is never stored. The answer sets the
  opaque `ADMIN_SESSION_COOKIE`: `HttpOnly`, `Secure`, `SameSite=Strict`,
  `Path=/`. The server keeps only the SHA-256 of the session id, in memory: one
  process serves a state directory (instance lock), and a restart asks the
  operator to log in again.
- **Every session request re-checks the account**: status, key generation,
  expiry and role, so disabling an account or rotating its key ends its sessions
  at the next request, as it does for tokens. Sessions have an idle and an
  absolute lifetime and a bounded count.
- **Idle means the operator is away**, not that the page is quiet: the console
  refreshes its views on its own, and those refreshes, sent while nobody has
  touched the page for a minute, carry `HEADER_ADMIN_BACKGROUND` and do not
  extend the idle lifetime. The page also ends the session itself once the
  operator has been away for the idle lifetime, so an unattended screen does not
  stay signed in.
- **CSRF**: besides `SameSite=Strict`, a state-changing request authenticated by
  the cookie carries the session's CSRF token in `HEADER_ADMIN_CSRF`. A custom
  header cannot be sent cross-origin without a CORS preflight, which the server
  never grants with credentials.
- **Network gate**: the console (static assets, login and every
  cookie-authenticated request) answers only to `HSYNC_ADMIN_ALLOWED_NETWORKS`,
  and **to loopback only when that list is empty**.
- **Response hardening** on console pages: a strict `Content-Security-Policy`
  (`'self'` only, plus `data:` images; no inline script;
  `frame-ancestors 'none'`),
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`; every asset
  is self-hosted.
- **On by default** (`HSYNC_WEBUI_ENABLED`): the network gate limits it to
  loopback unless the operator lists admin networks.
- **Settings the console changes live below the environment**: the console
  writes them to `<state_dir>/settings.json` (owner-only, replaced atomically),
  a source the server reads after the environment and the env-file and before
  the defaults. A variable set in the environment therefore always wins and is
  shown locked. The critical settings (the admin key and networks, the admin
  and failed-sign-in rate limits, trusted proxies, bind address and port, cleartext opt-in, storage and certificate
  paths, TLS, the console switch, log file, reload) are never read from that
  file, so a console session cannot lock the operator out or move the data.
  Each setting declares whether a change applies at once or at the next start;
  the console names the ones waiting for a restart and never restarts the
  server itself.
- **Audit trail**: every state-changing admin request, whether authenticated by
  a token or a session and whatever its outcome (refused logins included), and
  every bucket or membership change made by an admin, is recorded with actor,
  channel, method, path, status and address in the auth DB. Bodies are never
  recorded: the handler names what the body asked (a dry run or a deletion,
  the settings changed, the target account) without secrets; the trail is bounded to the most recent entries and outlives the
  accounts it names. The `admin` CLI acts on the files directly and is outside
  it.

## Consequences

- An operator administers the server from a browser without a shell and without
  pasting the token into anything that persists it.
- The console needs HTTPS (built-in TLS or a TLS-terminating proxy) or a loopback
  address, because the cookie is `Secure`; browsers treat `http://localhost` as a
  secure context. In a container the browser reaches the server from the bridge
  network, so the operator lists that network in `HSYNC_ADMIN_ALLOWED_NETWORKS`.
- Sessions do not survive a restart.
- Where a setting comes from is visible: the environment, the console or the
  default. To change a locked one, the operator edits the env-file or the
  environment and restarts.
- The admin REST API is the console's only backend: every operation the console
  shows exists there, in the `hsync_common.protocol.rest` SSOT, and the console's
  TypeScript types are generated from the committed OpenAPI snapshot.
- The server build runs a Node toolchain step for the console assets; a build
  without them serves the API only and logs that the console is unavailable.
