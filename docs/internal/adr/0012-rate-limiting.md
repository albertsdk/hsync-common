# ADR 0012 — Tiered per-IP rate limiting

- **Status:** Accepted
- **Date:** 2026-07-02

## Context

The server exposes a public HTTP API that is vulnerable to abuse: a malicious or
buggy client could flood uploads, exhaust disk space, saturate bandwidth, or
open thousands of WebSocket connections. Rate limiting is essential for
availability and fair resource allocation.

The server uses per-account tokens ([ADR-0008](0008-client-accounts.md)) but
rate limiting is per-IP: the budgets must also cover unauthenticated traffic and
failed token verifications, which have no account. Different endpoints have
different costs and risk profiles:

- **Uploads** are the most expensive (disk I/O, SHA-256, potential disk
  exhaustion) — should be restricted.
- **Downloads** are cheaper (read-only, kernel-cached) — can be more permissive.
- **General API** (list, delete, bucket ops) — moderate cost.
- **Delta transfer** — signature matching is CPU-bound.
- **Admin and authentication** — account management and token guessing need
  tight budgets.
- **WebSocket connections** — long-lived, consume memory and file descriptors.
- **WebSocket messages** — high-frequency within a connection; a spammy client
  could flood event handlers.

A single global limit would either be too restrictive for downloads or too loose
for uploads.

## Decision

We will use **tiered per-IP rate limiting** (`hsync_server/rate_limiter.py`):

- **HTTP tiers**, enforced with `slowapi` (fixed window; `429` with
  `Retry-After`), configurable via environment variables:
  - `HSYNC_RATE_LIMIT_DEFAULT`: 500/minute — list, delete, bucket operations
    and every route without its own tier.
  - `HSYNC_RATE_LIMIT_UPLOAD`: 200/minute — file uploads.
  - `HSYNC_RATE_LIMIT_DOWNLOAD`: 1000/minute — file downloads (most permissive,
    read-only).
  - `HSYNC_RATE_LIMIT_DELTA`: 100/minute — delta transfer endpoints.
  - `HSYNC_RATE_LIMIT_STREAM`: 1200/minute — early-transfer session endpoints.
  - `HSYNC_RATE_LIMIT_ADMIN`: 20/minute — each admin endpoint.
- **Token-bucket budgets** (`hsync_common.ratelimit`):
  - `HSYNC_RATE_LIMIT_WS_MESSAGES`: 10/second — per-connection WebSocket event
    messages.
  - `HSYNC_RATE_LIMIT_AUTH`: 30/minute — failed token verifications per client
    network; a valid token costs nothing.
  - `HSYNC_RATE_LIMIT_BUCKET_PROBE`: 10/hour — bucket names refused to an
    account because another account holds them.
- **WebSocket admission** is bounded by concurrent connections
  (`HSYNC_WS_MAX_CONNECTIONS`, `HSYNC_WS_MAX_CONNECTIONS_PER_IP`), not by a
  request rate.
- **Client key**: the IPv4 address or the IPv6 /64 network.
- **Reverse proxy handling**: `HSYNC_TRUSTED_PROXIES` defines a list of trusted
  reverse-proxy IPs (loopback by default). `X-Forwarded-For` is honoured
  **only** when the direct peer is in this list; otherwise the header is ignored
  to prevent IP spoofing and rate-limit bypass.

Alternatives rejected:

- **No rate limiting**: leaves the server vulnerable to DoS by a single
  misbehaving client.
- **Single global limit**: fails to account for the asymmetric cost of different
  operations.
- **Per-bucket limiting**: adds complexity with no clear benefit — all buckets
  share the same disk and network, so per-IP is the right granularity.

## Consequences

- **Fairness**: a client uploading large files cannot starve another client
  listing directories or downloading.
- **Per-IP granularity** means clients behind NAT share a limit — acceptable for
  HSYNC's single-user/small-family target, but a limitation if ever deployed in
  multi-user NAT environments.
- **Trusted proxy list must be maintained** — if the reverse proxy IP changes,
  rate limiting silently falls back to the proxy's IP (treating all clients as
  one), which is safe but overly restrictive.
- **WebSocket message limiting** prevents a single rogue client from flooding
  the event bus, protecting all other bucket clients.

## See also

- [ADR-0008](0008-client-accounts.md) — account tokens are opaque, so limiting
  stays per-IP; admin endpoints get a stricter limit.
- [hsync_server/rate_limiter.py](https://github.com/albertsdk/hsync-server/blob/main/hsync_server/rate_limiter.py) —
  implementation.
