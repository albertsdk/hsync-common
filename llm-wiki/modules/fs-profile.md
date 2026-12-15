# Filesystem profiles & change identities

`hsync_common/fs_profile.py` + `hsync_common/fs_identity.py`: how the library
decides which `stat` fields describe a file's change identity, per filesystem.

## Why

A cached SHA-256 (or any derived value) is reused only while the file looks
unchanged. Which fields signal "changed" depends on the filesystem: POSIX
`ctime` changes on every write, but on Windows `ctime` is the creation time and
on FAT there is no on-disk change time and the inode is unstable. The profile
makes that choice automatically — no user option.

## Profiles (`fs_profile.py::FsKind`)

| Kind | Filesystems | Identity fields | Real-time complete |
| --- | --- | --- | --- |
| `LOCAL` | ext2/3/4, xfs, btrfs, zfs, f2fs, tmpfs, overlay, ecryptfs, ntfs3, fuseblk, apfs, hfs+ … | size, mtime_ns, ctime_ns | yes |
| `WINDOWS_NTFS` | Windows NTFS, ReFS | size, mtime_ns, ino (file ID) | yes |
| `FAT` | vfat, msdos, exfat | size, mtime_ns | yes |
| `NETWORK` | nfs/nfs4, cifs/smb, 9p, ceph, `fuse.*` (sshfs, rclone), macOS smbfs/afpfs | size, mtime_ns, ctime_ns | no |
| `UNKNOWN` | anything else / probe failure | size, mtime_ns, ctime_ns | yes |

`realtime_complete` is `False` for network/FUSE mounts because a native watcher
there observes only this host's writes (details deferred to the watcher
workstream). `UNKNOWN` reproduces the identity used before profiles existed, so
an unrecognised filesystem is never worse than before.

`fs_profile.py::classify_fstype` maps a raw name to a kind (pure, testable);
`fs_profile.py::profile_from_fstype` builds the `FsProfile`
(`fs_profile.py::FsProfile`).

## Detection (`fs_profile.py::profile_for`)

Cached by `st_dev` (the volume anchor when `st_dev` is 0). Probe per platform:

- **Linux** — `fs_profile.py::parse_mountinfo` reads `/proc/self/mountinfo`
  (path SSOT `fs_profile.py::_MOUNTINFO`), matched by `major:minor`, then by the
  longest mount-point prefix for btrfs subvolumes and bind mounts. The shared
  parser is reused by `hsync_client/net/autotune.py` (`_mountinfo_source_from_text`,
  `mountinfo_source_from_text`).
- **Windows** — `GetVolumePathNameW` + `GetDriveTypeW`/`GetVolumeInformationW`;
  a UNC root or `DRIVE_REMOTE` is `cifs` (`NETWORK`).
- **macOS** — `statfs` returning `f_fstypename`; the modern 64-bit-inode
  symbol is `statfs$INODE64` where it exists (x86_64 keeps the legacy struct
  under the plain name), and plain `statfs` on arm64.

A probe error yields `UNKNOWN` (logged at DEBUG); each newly seen device is
logged once at INFO. Identity tuples are always built from an
`os.stat`/`os.fstat` result — never `DirEntry.stat()`, which reports
`st_dev`/`st_ino` as 0.

## Identities (`fs_identity.py`)

- `content_identity(st, path)` → the profile's fields in order, read by
  `fs_profile.py::FsProfile.content_reader` (one direct reader per identity
  shape, so the per-file hot path pays no per-field dispatch); variable arity
  (2 or 3 ints). Consumer: the SHA-256 caches — `models/file.py` (client) and
  `hsync_server/hashes.py` (server), stored flat as `(sha256sum, *identity)`.
- `open_file_identity(st)` → `(st_dev, st_ino, st_size, st_mtime_ns,
  st_ctime_ns)`. Consumer: `hsync_client/p2p/server.py` (`_same_open_file` and
  the served-checksum cache), which need the device/inode because the cache is
  keyed by identity alone (no path) and the open descriptor pins the inode.

## Consumers

| Symbol | Consumer |
| --- | --- |
| `fs_profile.py::profile_for` | `hsync_common/models/file.py`, `hsync_server/hashes.py` (via `fs_identity`), `hsync_client/net/autotune.py` (mountinfo parser) |
| `fs_identity.py::content_identity` | `hsync_common/models/file.py::File.get`, `hsync_server/hashes.py` |
| `fs_identity.py::open_file_identity` | `hsync_client/p2p/server.py` |
