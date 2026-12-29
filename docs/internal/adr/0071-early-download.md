# ADR 0071 — Early download: devices read a transfer before it is committed

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

[ADR-0070](0070-early-transfer.md) lets a sender upload a file while it is still
being written. The bytes reach the p2p master or the server early, but every
other device waits for the commit before it starts to download. Two cases are not
helped at all:

- a file that grows on the **p2p master** has no upload to anticipate, and any
  device can be elected master;
- a file that is **already complete** on a slave reaches the others only after the
  master has received all of it.

Reading before the commit raises one hard problem: a block can be corrected after
a device has read it, for example when an MP4 header is patched at the end. A
reader must end up with the committed bytes however many blocks changed, and must
not publish anything until then.

## Decision

We will let devices copy a session's blocks into local staging while the session
is open, and **repair the copy once, after the commit**, against a list of block
digests. The device that serves the session is the **source**: the p2p master or
the central server.

The invariants of ADR-0070 also hold for readers:

- Nothing appears under the final name before the complete file matches the
  committed SHA-256.
- Early reading is an optimization. The ordinary event and the periodic sync
  still decide *whether* a file is downloaded; staging only reduces *how much* of
  it is left to fetch. Losing any early message costs time, never correctness.

### 1. Option and capability

The single option of ADR-0070 also enables early reading on the device where it
is set. A device with the option off neither sends nor reads early, so it never
spends traffic or disk space on files that may not be committed. Hosting sessions
for others does not depend on the option.

The option must therefore be enabled on every device that should take part.
Front-ends, CLI help and documentation must say so, with the text and placement
defined in ADR-0070 (*What the user is told*).

A device that reads early advertises a second token, `early_download`
([ADR-0024](0024-capability-negotiation.md)). The source sends session frames only
to connections that advertise it.

### 2. Session frames

The source sends three frames on the existing WebSocket. They are not file
events: they never touch versions, inventories or the user's activity history.

| Frame | Content | Sent |
|---|---|---|
| `stream_open` | `read_id`, path, block size, available length; size and SHA-256 if already known | At open, and again to a reader that reconnects |
| `stream_progress` | `read_id`, available length | At most once per second per session |
| `stream_closed` | `read_id`, outcome; if committed, also path, size and SHA-256 | At commit or discard |

`read_id` is a second random identifier, accepted only by the read endpoints below.
The `stream_id` of ADR-0070 is never announced: in p2p all devices share one key,
so whoever knew it could write to the session or commit it.

For a commit, `stream_closed` precedes the ordinary file event on the same
connection. The device that opened the session receives none of these frames.

### 3. Endpoints

They are read-only, separate from those of ADR-0070, and require the same authorization as a
download:

| Request | Purpose |
|---|---|
| `GET /files/stream-reads/{read_id}/blocks?offset=N` | Return available whole blocks from `N`, up to a bounded size |
| `GET /files/stream-reads/{read_id}/manifest` | After the commit: path, size, SHA-256, block size and the SHA-256 of every block |

The source computes the block digests in the pass that already verifies the whole
file. It keeps the manifest for a limited time after the commit. A request for an
unknown session or an expired manifest answers `404`.

### 4. Reader

**While the session is open**, a device reads when all of these are true:

- its sync direction allows downloads and its own ignore rules accept the path;
- nothing exists locally at that path;
- the free-space reserve and the inbound size ceiling allow the next block.

While the session is announced, the device postpones an ordinary download of the
same path. Otherwise a listing taken while the file grows on the master would
start a second transfer of the same bytes.

It writes the blocks to its own staging file, placed and named as in ADR-0070 (in
the bucket root, creating no directories), and keeps the
digest of each block it received. A block may be corrected while it is being
read; no lock or revision number is needed, because the manifest comparison
catches a stale or mixed block.

**After the commit**, the ordinary download starts as it does today. If staging
exists for the same path and SHA-256, the device:

1. fetches the manifest and compares it with its own digests;
2. fetches missing and different blocks, adjacent ones together, with ordinary
   `Range` downloads, each of which must name the committed SHA-256;
3. truncates to the final size and verifies the SHA-256 of the whole file;
4. commits through the ordinary path, with its conflict and deletion checks.

A reader slower than the sender needs no special case: whatever it lacks at the
commit is fetched in step 2.

The device deletes its staging and downloads normally when more than half of the
blocks it holds differ, the manifest is unavailable, or the final digest does not
match. It deletes staging without downloading when the session is discarded, or
when the source no longer announces it and no commit follows within the lease.

### 5. Files that grow on the master

The master applies the eligibility rules of ADR-0070 to its own files and opens a
**local session**. It has no staging copy: readers are served from the file
itself, whole blocks only and at least one block behind its end. The file is
opened for each read rather than held open, so that the writer can still rename
or delete it on Windows.

When the writer is done, the master waits for the ordinary stability check, hashes
the file once for both the full digest and the manifest, sends `stream_closed`,
and publishes the ordinary event.

### 6. Files that are already complete

A **new, complete** file is sent with the ordinary upload, and the source lets
the other devices read it **while it arrives**. This is the most common case, and
the safest one: the size and SHA-256 are known at the start and no block is ever
corrected. Dropbox applies the same idea to large new files
([streaming file synchronization][dropbox]).

The sender takes no part in it. It needs neither the option nor a new request, and
[ADR-0011](0011-resumable-upload.md) keeps deciding how an upload resumes. The
source announces an upload when all of these are true:

- its bytes land uncompressed and in order in a file of the source;
- its size, at least 64 MiB, and its SHA-256 are declared;
- nothing exists at the destination, and the sender may write there;
- another connected device reads early. Otherwise the upload costs nothing more
  than usual, but a device that connects later is not told about it.

It then behaves like any other session:

- **Announcement.** `stream_open` also carries the size and the SHA-256, so a reader
  can show a percentage and refuse a file that is too large at once.
- **Commit.** The source computes the block digests with the checksum it verifies
  anyway, and serves the same manifest. The reader needs no second procedure: it
  finds only the last blocks missing.
- **Interruption.** The `read_id` stays valid for one lease. If the same device sends
  the same version again, the upload continues under it, from whatever offset, and
  the readers keep what they hold. A refused upload discards the session.

On the p2p master the file is the `.hsync-part` of the destination. On the central server
it is the staging file the request body is received into
([ADR-0011](0011-resumable-upload.md)), announced by the code that receives it. A compressed
upload is announced by the p2p master, which expands it as it arrives, but not by
the server, which expands it at the end.

An Android master does not announce uploads. Android
devices read them like the others.

A new version of a known file keeps using delta transfer or the ordinary upload.
This case follows the option like the rest, on the reading device only. It could be
on by default, because the option's purpose is to accept traffic for files that may
never be committed; that is a separate decision.

[dropbox]: https://dropbox.tech/infrastructure/streaming-file-synchronization

### 7. Limits and security

- Early reads have their own concurrency limit on the source and yield to
  ordinary transfers. At the limit the source answers `503` with `Retry-After`.
- Reads respect the bandwidth limits of both sides.
- Only the source serves uncommitted blocks. Peers
  ([ADR-0028](0028-p2p-peer-assisted-download.md)) serve only complete files that
  match a final digest.
- In p2p mode, early reading requires a group key, like early sending. Without one
  the source cannot trust the advertised capability, and an unauthenticated device
  could make every other one store data that is never committed.
- Aborted writes do reach the staging area of other devices. They are never
  published there, and are deleted with the session.

### 8. Delivery order

1. **ADR-0070**: sessions, corrections and commit.
2. **Early reading of growing files**, from slaves and from the master.
3. **Complete files** (section 6).

The option is offered to users only when step 2 is complete. Before that it would
promise replication to every device and deliver it to one.

### Alternatives rejected

- **Announce every corrected block while the session is open.** It needs block
  revisions and reliable, ordered delivery to each reader. One comparison at the
  end gives the same result with no state per reader.
- **Repair with delta transfer.** The source would search for matches at every
  offset although the blocks are already aligned, and it refuses when too much is
  missing, which is normal for a slow reader.
- **Long polling for new blocks.** It holds a connection, and on the p2p master a
  thread, for each reader of a slow recording.
- **Send blocks over the WebSocket.** It would delay events and contradict
  [ADR-0009](0009-rest-websocket-transport.md).

- **Send complete files through a session of ADR-0070.** It would need a second way
  to resume, a staging file shared by two protocols, and a sender that asks whether
  anybody reads. Announcing the ordinary upload gives the readers the same bytes at
  the same moment.

## Consequences

- With both ADRs, a growing file is copied to every participating device as it is
  written. After the close, only the tail, the corrections and the final checks
  remain.
- To benefit fully, the option must be on both where the file is written and where
  it is received. When the master writes the file, it must be on there too.
- The source sends every early copy itself. In a large p2p group this uses more of
  its bandwidth than peer-assisted downloads after the commit would.
- A reader rereads its staging file once for the final digest. An ordinary
  download computes it while receiving.
- Aborted or fully rewritten files waste traffic once per reader, not only once.
- The write protocols need no change: corrections are invisible to readers until the
  manifest, and a complete file uses the ordinary upload.
- Checking a very large file takes longer than the lease. The source keeps announcing
  the session until the commit.
- A large complete file reaches the other devices while it is still being uploaded.
  The gain is bounded: at best the upload and the download overlap fully.

### Work required

- `hsync-common`: capability token, frames, paths, manifest model, schemas and
  fixtures, protocol documentation.
- `hsync-client`: reader, staging lookup in the download path, source endpoints,
  local sessions on the master, uploads announced by the master, limits.
- `hsync-server`: frames per connection, read endpoints, manifest retention, uploads
  announced while the body is received.
- `hsync-android`: protocol mirror, source endpoints for the master role, reader.
- `hsync-desktop` and `hsync-wd-os5`: rows without a total on receiving devices,
  and the option of ADR-0070 with its explanatory text, released with this step.

Tests must cover a block corrected before, during and after it is read, a slow
reader, a reader that joins late or reconnects, a lost frame, an expired
manifest, a discarded session, a master change, a file created locally at the
same path, a full disk on one reader, a `read_id` used on a write endpoint, a
periodic sync during a session, and a rename or delete during a local session. For
complete files they must cover blocks read before the upload ends, an interrupted and
resumed upload, a refused one, and uploads that must not be announced. A benchmark
must compare the time until the last device has the file with and without early
reading, for two devices and for a larger group.

### Values to tune

The benchmark sets the manifest retention, the number of concurrent early reads and
the minimum size for complete files. Metered and mobile
connections need no rule for growing files, because the option is per device and off
by default. If complete files become on by default, that decision must cover them.

## See also

- [ADR-0070](0070-early-transfer.md) — early transfer: sessions and commit
- [ADR-0009](0009-rest-websocket-transport.md) — REST for data, WebSocket for events
- [ADR-0011](0011-resumable-upload.md) — resumable upload
- [ADR-0024](0024-capability-negotiation.md) — capability negotiation
- [ADR-0028](0028-p2p-peer-assisted-download.md) — peer-assisted download
- [ADR-0029](0029-explicit-opt-in-unauthenticated-p2p-writes.md) — groups without a key
- [ADR-0064](0064-download-bounded-by-response-framing.md) — download bounds and identity
