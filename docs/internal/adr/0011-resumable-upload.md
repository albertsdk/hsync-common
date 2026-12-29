# ADR 0011 — Resumable uploads with atomic commit

- **Status:** Accepted
- **Date:** 2026-06-28

## Context

Uploading large files over potentially unstable connections (mobile, Wi-Fi)
requires resilience to interruption. Without resume support, a connection drop
at 95% progress forces a full re-upload — wasting bandwidth and battery.
HSYNC targets mobile clients (Android) and unreliable home networks, so
resumable upload is a hard requirement.

Options:

- **Tus protocol** — an open standard for resumable uploads over HTTP with
  `Upload-Offset` and `PATCH`. Well-designed but adds a separate protocol
  layer and is overkill for a single-server deployment.
- **Offset form field + partial files** — the client asks how many bytes the
  server holds, sends the rest in an ordinary multipart upload, and the server
  atomically renames the completed file.
- **Chunked upload with separate endpoint** — split into chunks, upload each,
  then a final "assemble" call. Adds state management and an assembly step.

## Decision

We will support **resumable uploads by byte offset with atomic file rename**,
implemented in `api/files/upload.py` and `api/files/staged_upload.py`:

- The client probes `GET …/files/upload-status` (name, checksum, size), which
  answers `complete`, `resumable` with the offset, or `new`.
- It then POSTs the multipart upload with the `offset` and `size` form fields,
  sending the bytes from `offset` on.
- The received bytes are kept in a **partial file** (`PARTIAL_DOWNLOAD_SUFFIX`,
  `.hsync-part`) beside the destination, with one writer at a time. The server answers
  `202` while the file is incomplete, or with the true offset when the client's one
  does not match.
- The web framework receives a request body before it calls the endpoint and drops
  it when the connection is lost. The upload route therefore receives bodies of
  1 MiB or more into a staging file of the bucket, which becomes the `.hsync-part` when
  the connection is lost and is renamed into place when the upload is complete.
- On the final chunk, the server verifies the SHA-256 against the
  client-provided checksum and **atomically renames** the file into place via
  `os.replace()`.
- If the checksum doesn't match, the partial file is deleted and the client
  must restart.
- Compressed uploads are not resumable: the full payload is sent in one request.
- The server enforces a maximum upload size (`HSYNC_MAX_UPLOAD_SIZE`,
  default 10 GB) and minimum free disk space (`HSYNC_MIN_FREE_DISK_SPACE`,
  default `500MB`; a size with an explicit unit) before accepting any upload.

Alternatives rejected:

- **Tus protocol**: well-designed but adds a separate protocol with its own
  state machine, extension negotiation, and server-side metadata storage.
  HSYNC's needs are simpler.
- **Chunked upload with assemble step**: adds client state (which chunks are
  done), server state (assembling chunks), and an assembly call. More failure
  modes for no benefit over a single resumable stream.
- **No resume support**: unacceptable for mobile clients and large files.

## Consequences

- **Resume uses the ordinary upload endpoint** — the only addition is the
  read-only status probe.
- **Partial files are cleanup responsibility** — interrupted uploads leave
  orphaned `.hsync-part` files. The server does not garbage-collect them
  automatically (they serve as resume state).
- **Atomic rename guarantees consistency** — clients never see a partially
  written file; it either appears complete or not at all.
- **Checksum verification is the integrity gate** — the server trusts the
  client-provided SHA-256, computes its own, and rejects on mismatch. This
  catches both transmission errors and malicious uploads.

## See also

- [hsync_server/api/files/upload.py](https://github.com/albertsdk/hsync-server/blob/main/hsync_server/api/files/upload.py) —
  implementation.
- [ADR-0007](0007-content-addressed-storage.md) — SHA-256 integrity
  verification.
