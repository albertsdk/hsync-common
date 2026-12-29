# ADR 0016 — Delta Transfer (rsync-style block sync)

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

Transferring a file **in its entirety** on every change means the new version is
uploaded to the server (or p2p master) and downloaded by every other peer. For
small files this is acceptable, but for large files with minor changes (e.g. a
100 MB video with a 1 MB edit, or a multi-GB database dump with a few modified
records) the bandwidth cost is disproportionate to the actual data change.

### Problem statement

- **Bandwidth waste**: transferring 100 MB to update 1 MB of content is
  inefficient, especially on metered connections or slow links.
- **Latency**: large transfers take longer, delaying synchronization and
  increasing the window for conflicts.
- **Cost**: on cloud-hosted servers with egress billing, unnecessary data
  transfer directly increases operational cost.

### Existing alternatives

| Alternative | Rejected because |
|-------------|-----------------|
| **Manual rsync** | Requires users to run a separate tool outside HSYNC; breaks the unified sync model; no real-time event propagation |
| **Content-addressed deduplication** | Deduplicates identical files, but does not help when a single file changes incrementally |
| **Chunked upload with server-side dedup** | Server must store every chunk ever uploaded; complex metadata; doesn't reduce download bandwidth for other peers |
| **Binary diff (bsdiff/xdelta)** | Requires the server to hold both old and new versions; not suitable for streaming; CPU-intensive on the server |
| **rsync-style rolling checksum (chosen)** | Works with the existing file storage, with no chunk or version store of its own; transparent fallback to full transfer |

### Why rsync-style?

The rsync algorithm (Tridgell & Mackerras, 1996) is the industry standard for
efficient delta synchronization. It uses a **rolling checksum** (Adler32) for
fast block matching and a **strong hash** (SHA-256 in HSYNC's case) for
verification. The algorithm is:

1. **Receiver** (the side with the old version) computes block signatures
   (weak + strong hash) of its file and hands them to the sender.
2. **Sender** (the side with the new version) scans its file with a rolling
   window, matching against the signatures. Unmatched regions become literal
   data; matched regions become copy operations (offset + length).
3. **Receiver** applies the delta instructions (copy/data ops) to reconstruct
   the new file from the old base + literal data.

This approach has three properties that make it fit HSYNC:

- **No extra storage**: the server or p2p master needs nothing beyond the
  files; signatures are computed from the current base when needed. It acts as
  receiver for an upload delta and as sender for a download delta.
- **Transparent fallback**: if delta transfer fails at any step (hash mismatch,
  network error, peer doesn't support delta), the client falls back to a full
  transfer. The user never has to choose manually.
- **Optional capability**: delta transfer is negotiated via the capability
  system ([ADR-0005](0005-protocol-versioning.md)); a peer with delta disabled
  uses full transfers.

## Decision

We will implement **rsync-style delta transfer** as an optional optimization for
large files with small changes. The implementation spans all five repositories
(`hsync-common`, `hsync-server`, `hsync-client`, `hsync-android`, `hsync-desktop`)
and integrates transparently into the existing sync engine.

### Core algorithm

The delta engine lives in `hsync_common.delta` and provides:

- **`compute_signatures(filepath, block_size)`**: computes Adler32 (weak) +
  SHA-256 (strong) signatures for every block of the file. Block size is
  adaptive: 4 KB for files < 1 MB, 16 KB for 1–10 MB, 64 KB for 10–100 MB,
  256 KB for > 100 MB.
- **`find_matches(new_data, signatures, block_size)`**: scans the new content
  with a rolling Adler32 window, matching against the signatures. Returns the
  **delta operations** — `copy(offset, length)` for matched blocks, `data` for
  unmatched regions — and the literal bytes.
- **`apply_delta(base_path, ops, literal_data, output_path)`**: reconstructs the
  new file by executing the copy/data operations against the base file + literal
  data.

### Wire protocol

Four REST endpoints under `/api/v1/buckets/{bucket}/files/delta/`:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/delta/signatures` | GET | Upload delta: the client (sender) fetches the block signatures of the server's base file |
| `/delta/signatures` | POST | Download delta: the client (receiver) sends its block signatures; the server matches and returns delta instructions + data URL |
| `/delta/apply` | POST | Upload delta: the client uploads literal data + operations; the server rebuilds the file |
| `/delta/data/{token}` | GET | Download delta: the client downloads the literal payload parked by the server |

The `data_url` is a **single-use, time-limited token**
(`HSYNC_DELTA_TOKEN_TTL`, default `DELTA_TOKEN_TTL`) that points to a temporary
file on the server. This avoids holding large literal payloads in memory and
allows the server to stream the data efficiently.

### Capability negotiation

Delta transfer is advertised as a **capability token** (`delta`,
[ADR-0005](0005-protocol-versioning.md)): in the WebSocket auth exchange in
server mode, and in the handshake frames and the mDNS TXT record key
(`delta=true`) in p2p mode. Peers only attempt delta transfer when **both** sides
support it.

### Size thresholds

Delta transfer is only attempted for files above a minimum size:

- **Server mode**: ≥ 256 KB (`DELTA_MIN_FILE_SIZE`)
- **p2p mode**: ≥ 1 MB (`DELTA_MIN_FILE_SIZE_P2P`)

Below these thresholds, the overhead of computing signatures and matching blocks
outweighs the bandwidth savings. The thresholds are configurable via environment
variables (`HSYNC_DELTA_MIN_FILE_SIZE`, `HSYNC_DELTA_MIN_FILE_SIZE_P2P`).

### Fallback behavior

Delta transfer failures are **transparent**: if any step fails (network error,
hash mismatch, base file changed mid-transfer, peer doesn't support delta), the
client falls back to a full file transfer. Delta failures do not
consume retry attempts.

### Base hash tracking

Delta transfer requires a **recorded base hash** in the per-folder state DB
(ADR-0025). The base hash is recorded after every successful
sync (download or upload) and is used to determine whether delta transfer is
applicable:

- **Upload delta**: local file changed (`local_sha256 != base_hash`)
- **Download delta**: local file is still the base (`local_sha256 == base_hash`)
  and remote file changed (`remote_sha256 != base_hash`)

If no base hash exists (first sync, or the folder UUID has no recorded
version), delta transfer is skipped and a full transfer is performed.

### Concurrency

The server's delta apply endpoint uses a **per-file lock** to serialize
concurrent delta applies on the same file. This prevents race conditions where
multiple clients would write to the same `.delta.hsync-part` file simultaneously.

## Consequences

### Benefits

- **Bandwidth savings**: delta transfer can reduce transfer size by 90%+ for
  files with small changes (e.g. a 100 MB video with a 1 MB edit transfers only
  ~1 MB instead of 100 MB).
- **Faster sync**: smaller transfers complete faster, reducing the window for
  conflicts and improving user experience.
- **Cost reduction**: on cloud-hosted servers with egress billing, delta
  transfer directly reduces operational cost.
- **Transparent**: users never have to choose between delta and full transfer;
  the system automatically selects the optimal strategy based on file size,
  change ratio, and peer capabilities.

### Costs and limits

- **CPU overhead**: computing block signatures and matching blocks adds CPU cost
  on both sides. For most files this is negligible compared to network I/O,
  but for very large files (multi-GB) the CPU cost can become noticeable on
  low-power devices (e.g. Raspberry Pi, NAS).
- **Memory usage**: one weak and one SHA-256 signature per block are held in
  memory during the matching phase; `DELTA_MAX_SIGNATURES` bounds an exchange.
- **Complexity**: delta transfer adds significant complexity to the sync engine,
  the server endpoints, and the Android implementation.
- **First sync always full**: delta transfer requires a recorded base hash, so
  the first sync of a file (or after the recorded base is lost) always performs
  a full transfer. Subsequent syncs can use delta if the file changed
  incrementally.
- **Not suitable for completely different files**: if a file is completely
  rewritten (e.g. a new video replacing an old one), delta transfer provides no
  benefit and may even be slower than a full transfer due to the signature
  computation overhead. The worthwhileness gate (50% change ratio) detects this
  and falls back to full transfer.

### Interaction with integrity verification ([ADR-0007](0007-content-addressed-storage.md))

A file rebuilt by an upload delta is published like a normal upload: the server
verifies the SHA-256 of the reconstructed file, replaces the target via
`os.replace()` and records the hash in the in-memory cache (`FILE_HASHES`).

## References

- [ADR-0005](0005-protocol-versioning.md) — Protocol Versioning & Capability Negotiation
- [ADR-0007](0007-content-addressed-storage.md) — Integrity verification
- [ADR-0009](0009-rest-websocket-transport.md) — REST/WebSocket Transport
- rsync algorithm: Tridgell, A. & Mackerras, P. (1996). "The rsync algorithm."
  *Australian Computer Science Communication*, 18(1), 101-106.
- Implementation: `hsync_common/delta/` in `hsync-common/hsync_common/delta/`
- Server endpoints: `hsync_server/api/files/delta/` in `hsync-server/hsync_server/api/files/delta/`
- Client integration: `hsync-client/hsync_client/transfer/delta.py`
  (p2p: `hsync-client/hsync_client/p2p/delta.py`)
- Android implementation: `com.hsync.android.util.DeltaEngine` in `hsync-android/app/src/main/java/com/hsync/android/util/DeltaEngine.kt`
