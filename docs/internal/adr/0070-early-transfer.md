# ADR 0070 — Early transfer: large files are sent while they are still being written

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

A sender waits for the writer to finish before it transfers a file: on Linux the
trigger is `IN_CLOSE_WRITE`, elsewhere a size and mtime that stop changing. It
then hashes the whole file and uploads it. This guarantees that a half-written
file is never published, but for a file that takes long to write (a recording, a
video export, a backup archive) the total delay is the write time **plus** the
transfer time. With an overlapping transfer it approaches the **longer** of the two.

The upload contract ([ADR-0011](0011-resumable-upload.md)) cannot express this.
It requires the final SHA-256 and size with the first byte, and ties a `.part`
to that digest. Neither value exists while the file is growing.

Growth does not prove that the bytes already written are final, either:

| Writer | Bytes already sent |
|---|---|
| TAR (also compressed), MPEG-TS | Normally stay valid: append-only |
| ZIP, 7z, MKV, MP4 | Mostly valid; a header or index is often patched at the end |
| MP4 "faststart" | Mostly invalid: the index moves to the front and the data shifts |
| Databases, VM images | Unpredictable: rewritten at random offsets |

## Decision

We will add **early transfer**: an opt-in, best-effort mode in which the sender
uploads the finished part of a growing file into a staging session, corrects it
when the writer is done, and commits it with the final digest. A file that does
not qualify, or a session that fails, uses the ordinary upload.

These invariants hold throughout:

- No peer sees the file under its final name before the commit.
- The commit requires the SHA-256 of the complete file. Block digests only
  decide what to resend; they never replace the final check.
- Events, version clocks and inventories change at commit only, as for any upload.
- A session only creates a file. It never replaces one: every conflict is left to
  the ordinary upload and its arbitration.

This ADR covers sender → master and sender → server. Reading a session from other
devices before its commit is decided in [ADR-0071](0071-early-download.md).

### 1. Option and eligibility

The option is off by default and means "when possible":

| Setting | Initial default |
|---|---|
| `--early-transfer` / `HSYNC_EARLY_TRANSFER` | off |
| `--early-transfer-min-size` / `HSYNC_EARLY_TRANSFER_MIN_SIZE` | 64 MiB, to be tuned by benchmark |

On each device the option controls early sending and, with ADR-0071, early
reading. A master or server that implements the endpoints always advertises the
capability. A file qualifies when all of these are true:

1. It is a regular file that the ignore rules and the sync direction allow to upload.
2. It has reached the minimum size and grew between two observations.
3. It has no recorded merge base. A new version of a known file, a full re-export included, waits for the
   close, where delta transfer ([ADR-0016](0016-delta-transfer.md)) can reuse the old one.
4. It does not match the built-in list of randomly rewritten formats (databases,
   VM disk images).
5. The receiver advertises the capability and accepts the session.
6. In p2p mode, the group has a key. Without one the handshake does not
   authenticate capabilities, and any device could fill another one's disk.

Selection uses size and observed growth, not a list of "large" types: a video
can be small and an SQL dump can be many gigabytes. A preallocated file has its
final size from the start, does not grow, and therefore does not qualify.

When a file above the minimum size is not sent early, the sender logs the reason
once per file.

**What the user is told.** Enabling the option on one device only is not an error:
the others receive the file after the close, as without it. The user would see no
sign of why, so every place that offers the option must state that it has to be
enabled on each device that should send or receive early. Reference text:

> **Early transfer of large files**
> When possible, starts transferring large files while they are still being
> written. They appear on other devices only when complete.
> **Enable it on every device that should send or receive files early.** The
> others still receive them once writing has finished.

- Desktop, Android and the WD web UI show this text, translated, next to the
  option: always visible, not in a tooltip, and without a confirmation dialog.
- The `--early-transfer` help and the man page carry a one-line version.
- The user documentation adds an example and the master case: a master that only
  forwards files does not need the option, one that writes them does. Since the
  master can change, it recommends enabling the option on every device.

When the option is on but the connected master or server does not advertise the
capability, the client logs it once per connection. Reporting which other devices
have the option off is out of scope: a slave does not know their settings, and
leaving it off can be deliberate.

### 2. Session protocol

A new capability token, `early_transfer`, follows
[ADR-0024](0024-capability-negotiation.md). The p2p master and the central server
expose the same endpoints under `/api/v1/buckets/{bucket}`:

| Request | Purpose |
|---|---|
| `POST /files/streams` | Open a session for a path; returns `stream_id`, block size and lease; `409` if the path exists |
| `PUT /files/streams/{stream_id}/blocks?offset=N` | Write one or more consecutive blocks |
| `GET /files/streams/{stream_id}` | Return the received length and renew the lease |
| `POST /files/streams/{stream_id}/commit` | Verify and publish |
| `DELETE /files/streams/{stream_id}` | Discard the session |

- **Addressing.** Offsets are multiples of the block size (4 MiB proposed). A
  write may replace blocks already received or continue at the current end; it
  may not leave a gap. Repeating a write is safe. Only the last block of the file
  may be shorter than the block size, and it is sent just before the commit. The
  received length counts complete blocks, so an interrupted write is repeated.
- **Encoding.** A body is raw or one self-contained zstd frame, under the
  existing compression negotiation. Its decoded length is declared and enforced.
- **Commit.** It carries the final path, size, SHA-256 and the metadata and
  version fields of an ordinary upload. The receiver truncates to the final size,
  verifies the SHA-256 of the staging file, checks that the destination is still
  free (section 4), then publishes it with the atomic rename and version recording
  of an upload. A refused commit ends the session. If the answer to a successful
  commit is lost, the ordinary upload finds the file already present.
- **Ownership.** `stream_id` is random, bound to the bucket and to the account or
  device that opened it, and known only to that device and the receiver. The
  secrecy matters in p2p, where all devices of a group share one key. Every request passes the same write
  authorization and path validation as an upload.
- **Load.** `429` or `503` with `Retry-After` defers a write; it does not end the
  session. On the server, session requests have their own rate limit, as delta
  requests do: at 4 MiB per request the upload limit would cap throughput. The
  sender also groups consecutive blocks into one request.

[ADR-0011](0011-resumable-upload.md) rejects chunked uploads with an assembly
step because they add state for no gain. Here the state buys something the
offset upload cannot offer: starting without a digest, and correcting a range
already sent. This ADR defines sessions for growing files. ADR-0071
(section 6) extends them to new, complete files, with their own staging and resume
rules; every other complete file keeps using ADR-0011.

### 3. Sender

1. **Open** the session once the file qualifies.
2. **Stream** only whole blocks, staying at least one block behind the end of the
   file, and keep the SHA-256 of each block as sent.
3. **Finish** on the signals that trigger an upload today, after the same
   stability check. Reread the file once, computing the full digest and the block
   digests together. Resend the blocks that differ and send the tail.
4. **Commit.** If the file changed during step 3, the digest does not match, the
   commit is refused, and the ordinary upload takes over.

While a session is open it **owns the path**. Any other trigger for that file (the
periodic sync, a creation timer, a rename event) is handled by the session instead
of starting a second transfer or sending a rename for a file the receiver does not
have yet.

The final reread is not an added pass: the ordinary upload also hashes the file
after the close.

The sender discards the session and uses the ordinary upload when:

- the file shrinks below what was already sent;
- more than half of the sent blocks differ at step 3;
- the file cannot be opened for reading, for example because of a Windows lock;
- the receiver refuses a write or the commit, or no longer knows the session.

A local delete discards the session without an upload. A local rename keeps it,
because the commit names the final path; if the new name is ignored, the session
is discarded. Falling back does not consume upload retries.

Block digests live in memory. After a sender restart the session is left to
expire and the file is sent normally. Sessions respect the upload bandwidth
limit and run in a separate, bounded lane, so a recording that lasts hours does
not hold a slot needed by other uploads.

### 4. Receiver

- **Staging** is one file per session in the bucket root, with a reserved name that
  ends in `PARTIAL_DOWNLOAD_SUFFIX`, so it is excluded from sync, and that differs
  from the `.part` of an ordinary upload. The parent directories of the final path
  are created at commit: creating them earlier would propagate an empty directory
  for a file that may never exist. If the destination is on another filesystem and
  the rename fails, the ordinary upload takes over. The client's leftover sweep
  must treat the staging file as in flight while the session is live.
- **Expiry.** A session without requests for the lease period is removed with its
  staging file. The sender renews the lease while the writer pauses, up to a
  maximum idle time. Sessions do not survive a receiver restart, which must also
  remove their staging files, but not the resumable `.part` files of ADR-0011. A master change ends them too.
- **Limits.** The final size is unknown at open, so the inbound size ceiling, the
  free-space reserve and any quota are checked on every write and again at
  commit. The server's quota measurement skips `.part` files, so the bytes staged
  by all open sessions are added to it. Open sessions are capped per device and
  per bucket.
- **Concurrent changes.** The destination must not exist, at open or at commit, and
  no deletion of it may have been recorded in between. Otherwise the commit is
  refused with `409`, nothing is overwritten, and the ordinary upload arbitrates.
  The same check covers a file renamed during the session.
- **Receive-only temporary shares** refuse sessions, as they refuse resume.

### 5. Progress

The total is unknown until the commit. Progress events report the bytes sent
without a percentage, and front-ends show the row as "still being written". A
session yields one terminal event; a fallback continues the same row.

### Scope

On its own this ADR shortens only the path from the sender to the master or
server. Other devices still wait for the commit, and a file written on the **p2p
master itself** gains nothing, because there is no upload to anticipate. Any
device can be elected master, so both ADRs are needed for a growing file to reach
every device early.

This ADR is implemented first, because ADR-0071 reads the sessions defined here.
The option, its documentation and its translations are released only with the
early reading of growing files (ADR-0071, *Delivery order*).

### Alternatives rejected

- **Extend the `.part` upload with an unknown digest.** It can only append, so one
  patched header would force a full resend.
- **Upload early, then repair with delta transfer.** Delta needs a published base
  file, so peers would see an incomplete version.
- **Select by file extension.** It misses large files of other types and includes
  small ones.
- **Write to the final name on the receiver.** Applications could open an
  incomplete file, and a failed transfer would leave it behind.

## Consequences

- The delay drops most when writing is slow. For a fast local copy over a slow
  link the gain is at most the short write time.
- Traffic can increase. An aborted recording is sent for nothing, and a
  "faststart" MP4 can cost up to about twice its size, because the rewrite is
  only detected at the end.
- Receivers need disk space for files that may never be committed; leases and
  limits bound it.
- Browser downloads usually do not benefit: names such as `*.crdownload` are
  ignored by default, and the final name appears only when the file is complete.
- Master and server gain a stateful endpoint family, with expiry and cleanup.

### Work required

- `hsync-common`: capability token, REST paths, schemas, fixtures, constants,
  protocol documentation and the ADR-to-code map.
- `hsync-client`: growth detection, sender, master endpoints and sweep; CLI,
  configuration, man page and user documentation follow with ADR-0071.
- `hsync-server`: endpoints, limits, expiry and startup cleanup.
- `hsync-android`: protocol mirror and endpoints for the master role; sending
  early from Android may follow separately, since the feature is negotiated.
- `hsync-desktop` and `hsync-wd-os5`: rows without a total; the option, its
  explanatory text and translations follow with ADR-0071.

Tests must cover append-only growth, a patched header, a full rewrite,
truncation, rename and delete during a session, a pause longer than the lease,
receiver restart, master change, full disk, a concurrent write to the
destination, a wrong final digest, a lost commit answer, a periodic sync during a
session, and an aborted session in a new directory (which must leave nothing). A benchmark must compare the time to
commit with the ordinary upload for slow and fast writers.

### Values to tune

The benchmark, run on NAS hardware too, sets the minimum file size, block size,
lease, maximum idle time, session caps and session rate limit. They are constants
or settings; changing them does not change this decision.

## See also

- [ADR-0007](0007-content-addressed-storage.md) — integrity verification
- [ADR-0011](0011-resumable-upload.md) — resumable upload and atomic commit
- [ADR-0012](0012-rate-limiting.md) — rate limiting
- [ADR-0016](0016-delta-transfer.md) — delta transfer
- [ADR-0017](0017-p2p-slave-outbound-event-reliability.md) — uploads triggered by the close
- [ADR-0022](0022-causal-vector-clock-conflict-model.md) — conflict model
- [ADR-0024](0024-capability-negotiation.md) — capability negotiation
- [ADR-0071](0071-early-download.md) — early download by other devices
