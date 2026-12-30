# Filesystem profiles & change identities

`hsync_common/fs_profile.py` + `hsync_common/fs_identity.py`: which `stat` fields
describe a file's change identity on a given filesystem. No user option.

## Why

A cached SHA-256 is reused only while the file looks unchanged. POSIX `ctime`
changes on every write, but on Windows `ctime` is the creation time and on FAT
there is no on-disk change time and the inode is unstable — so the identity
fields depend on the filesystem.

## Map

| Component | Entry point | Role |
| --- | --- | --- |
| kinds | `hsync_common/fs_profile.py::FsKind`, `::classify_fstype` | pure fstype → kind mapping (`LOCAL`/`WINDOWS_NTFS`/`FAT`/`NETWORK`/`UNKNOWN`) |
| profile | `hsync_common/fs_profile.py::FsProfile`, `::profile_from_fstype` | identity fields + `realtime_complete` |
| detection | `hsync_common/fs_profile.py::profile_for` | per-device cached probe (Linux mountinfo, Windows volume APIs, macOS `statfs`) |
| mountinfo | `hsync_common/fs_profile.py::parse_mountinfo`, `::mount_source` | parsed table cached for a short window; `mount_source` is used by `hsync-client/hsync_client/net/autotune.py` |
| identities | `hsync_common/fs_identity.py::content_identity`, `::open_file_identity` | tuples built from a stat result |

## Invariants & gotchas

- `UNKNOWN` (and any probe failure) reproduces the pre-profile identity
  `(size, mtime_ns, ctime_ns)`: an unrecognised filesystem is never worse than before.
- `realtime_complete` is `False` for network/FUSE mounts: a native watcher there
  sees only this host's writes.
- Profile cache is keyed by `st_dev` (volume anchor when `st_dev` is 0). Linux
  matches `major:minor`, then the longest mount-point prefix (btrfs subvolumes,
  bind mounts).
- Identity tuples must come from `os.stat`/`os.fstat`, **never** `DirEntry.stat()`
  (it reports `st_dev`/`st_ino` as 0).
- `content_identity` has variable arity (2 or 3 ints); caches store it flat as
  `(sha256sum, *identity)`, so arity is stable per filesystem.
- `open_file_identity` adds `st_dev`/`st_ino` because the served-checksum cache
  is keyed by identity alone and the open descriptor pins the inode.

## Cross-repo contracts

Consumers: `hsync_common/models/file.py::File.get` and `hsync-server/hsync_server/hashes.py`
(`content_identity`); `hsync-client/hsync_client/p2p/endpoints/download.py` (served checksum cache,
`open_file_identity`) — see [data-models](../data-models.md).

## See also

[data-models.md](../data-models.md) (hash cache, coherent snapshot).
