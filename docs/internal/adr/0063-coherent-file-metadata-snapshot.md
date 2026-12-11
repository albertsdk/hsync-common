# ADR 0063 — File metadata is published as a coherent snapshot

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Every producer — the client's watcher broadcast, the bucket listing, the server
listing — publishes a `(size, sha256sum)` pair for each file, and every consumer
treats the declared size as the number of bytes it may accept for that entry.
Computing the two fields with two independent reads of the path
(`os.stat` then hashing the path) makes the pair *torn* as soon as a writer
appends in place between them: the published `size` then describes an older
version than the digest.

The failure surfaces far from the defect. A downloader cannot prove that the
body it receives is the listed version, so the entry's content is rejected with
`RemoteVersionChangedError`, the download is deferred, and the next event
re-produces the same pair for as long as the writer keeps appending. Nothing in
the reporting points at the metadata producer.

## Decision

We will publish file metadata only as a *coherent snapshot*:

1. `File.get` (`hsync_common/models/file.py::File.get`) opens the file once,
   `fstat`s that descriptor, computes the digest **from the descriptor**
   (`hsync_common/hashing.py::compute_sha256_stream`), and `fstat`s it again.
   `size`, `mtime`, `ctime`, `permissions` and the digest are taken from that
   single descriptor, and the pair is published only while
   `hsync_common/fs_identity.py::content_identity` is unchanged between the two
   `fstat`s.
2. The digest is cached under the **verified** identity, never under an identity
   observed before the content was read.
3. A cache hit is served after a single `stat`: the entry is keyed by the
   identity the digest was verified for, so a hit proves the path still carries
   that content version. The listing's hot path therefore keeps its one-`stat`
   cost; only a miss pays the descriptor round trip.
4. A file that is still changing under the read is retried once and then
   reported as unavailable (`None`) — the same contract a vanished/unreadable
   file already had. The next scan or watcher event picks the file up once the
   writer settles.
5. An atomic replace is not an incoherence: the descriptor pins the inode, so
   the published pair describes the previous, complete version — slightly older
   but truthful, which is what a snapshot must be.

Rejected alternatives: leaving the producer as-is and tolerating the mismatch in
the receiver (masks the defect, and every future consumer repeats the mistake);
polling the file until it is stable inside the metadata reader (unbounded
latency in the scan path, and it cannot terminate for a log that is continuously
appended); publishing without a digest so no pair can disagree (removes the
content address the whole protocol relies on).

## Consequences

- A consumer can trust `size` and `sha256sum` to describe one content version, so
  a transfer bound by the declared size can only fail for a genuine change
  between the listing and the download.
- A file that is being written in place is absent from one listing or event
  instead of being announced with contradictory metadata; it converges on the
  next scan. No stale pair is ever cached or broadcast.
- Cost: one extra `fstat` per metadata read on a cache miss, and at most one
  extra full read for a file that changed under the hash; a cache hit is
  unchanged (one `stat`).
- The receiver-side semantics of the declared size are defined by
  [ADR-0064](0064-download-bounded-by-response-framing.md): the response framing
  bounds the body and the digest decides identity. This ADR only guarantees what
  a producer may publish.
- The Android producer mirrors the rule:
  `hsync-android/app/src/main/java/com/hsync/android/util/FileHashUtils.kt::FileHashUtils.snapshot`
  samples the descriptor's attributes before and after the hash, retries once and
  withholds the file while it keeps changing; announcements and listings derive
  size, digest and mtime from that snapshot.
- The download endpoint attributes a digest to a descriptor rather than to a
  path: it hashes exactly the `fstat` length and serves that same descriptor
  (`hsync-server/hsync_server/api/files/download.py::_open_serving_file`), and the
  cache is read/written through the identity of that descriptor
  (`hsync-server/hsync_server/hashes.py::get_sha256_hash_for_stat`), never through
  a later stat of the path.
