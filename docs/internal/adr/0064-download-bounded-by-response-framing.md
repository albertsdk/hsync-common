# ADR 0064 — A download is bounded by the response framing and identified by its digest

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

A downloader bounded the body it accepted by the size the listing declared. That
conflated two different things: *how many bytes may be written* (a transfer
bound, whose real ceiling is the policy limit `MAX_INBOUND_SIZE`) and *which
version the bytes are* (the content digest). A listing whose size no longer
matched the stored version — one taken before the last write, or a torn entry —
therefore failed every transfer mid-body, and a file being appended re-fired the
same failure on every `modified` event.

The response knows better than the listing what it is sending: an identity body
is framed by `Content-Length`, and a chunked zstd body has no length at all
unless the sender states its decoded size. The listing's size is metadata about
whatever version the producer last observed.

## Decision

1. The bound on the bytes a download writes comes from the **response framing**:
   `Content-Length` for an identity body, `X-Uncompressed-Size`
   (`hsync_common/constants.py::HEADER_UNCOMPRESSED_SIZE`) for a zstd one, and a
   resumed `206` adds the prefix it was asked for. The listing size is only the
   fallback for a response that frames nothing.
2. `MAX_INBOUND_SIZE` remains the **policy ceiling** over the framed length: a
   framing header is remote input and can never raise the bound it describes.
   A listed size over the ceiling is still refused before a connection is opened.
3. **Identity is decided by the digest, not by the length.** A body whose SHA-256
   matches the listing is accepted even when its length disagrees with a stale
   `size`, and `file.size` is reconciled to the bytes actually received. A body
   that contradicts its own framing is a malformed source, and a canonical-server
   response whose `X-Checksum-SHA256` already names another version is refused
   before the body is read (`hsync_client/transfer/download.py::_validate_download_headers`).
4. Both conditions raise `RemoteVersionChangedError` and are **deferred with a
   scheduled retry**: a per-path doubling, capped window
   (`hsync_client/sync/failures.py::_defer_download`) that is coalesced while it lasts and
   cleared by a successful download. The path never enters the per-cycle
   skip-set, and the retry is no longer driven by event arrival. The deferral is
   its own outcome on the wire (`UiEventName.transfer_deferred`, published with
   the streak and the window by
   `hsync_client/sync/failures.py::_record_download_deferral`): the row closes as a wait,
   never as a failure. Only a streak whose window can no longer grow — the whole
   retry budget spent — escalates to `transfer_failed` and enters the skip-set
   for the rest of the cycle.

Rejected alternatives: keeping the declared size as the bound (the defect being
fixed); trusting the framed length without the ceiling (a hostile header could
raise the anti-bomb bound); retrying on every `modified` event (amplification —
one failed attempt per append); skipping the path for the cycle (hides a file
that is converging); reporting the deferral as a failure (a condition the client
repairs by itself is not something an operator can act on).

## Consequences

- A stale or torn listing no longer fails a transfer whose digest proves the
  version, and a growing file costs at most one attempt per deferral window
  instead of one per write.
- The deferral reaches the Desktop as `transfer_deferred`: a `WARNING` log line
  and a *waiting* row, with no problem in the badge and no system notification.
  Verbosity is unchanged without hiding a real defect — a path that never settles
  escalates to `transfer_failed`, which is the only outcome carrying an operator
  action.
- `MAX_INBOUND_SIZE` stays the only denial-of-service bound, and a test pins that
  a hostile framing header cannot raise it.
- `X-Uncompressed-Size` is additive on the wire: a sender that omits it falls back
  to the listing size, so mixed peers keep working; the Android client reads it
  (`hsync-android/app/src/main/java/com/hsync/android/data/api/Protocol.kt::Protocol.HEADER_UNCOMPRESSED_SIZE`)
  and bounds its own writes the same way
  (`hsync-android/app/src/main/java/com/hsync/android/p2p/StagedDownloadPipeline.kt::StagedDownloadPipeline.writeResponse`).
- Progress totals follow the framed length, so a stale listing can no longer make
  a transfer report more than 100%.
