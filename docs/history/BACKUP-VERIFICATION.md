# Backup and restore verification

The Backups panel provides automatic backups, a directory and interval preference, manual creation, failure/retry history, portable download and archive upload/restore. The default interval is 60 minutes after changes. Backups are written outside the live library, with no automatic deletion of older copies. Opening a restored library currently uses the normal `kanava --library` argument.

## Automatic restore points

The first automatic backup writes a baseline to `automatic.kanava-store`. Later backups reuse identical 64 KiB blocks and sections of the block index. Each restore point lists everything it needs. Recovering a point does not require replaying earlier changes. The displayed size added counts new compressed data and the index, excluding SQLite overhead. The worker still reads the full library and uses a temporary SQLite snapshot for consistency and validation. Allow space for that snapshot. Manual backups, earlier portable archives and downloads remain standalone `.kanava` files.

Keep an independent copy of the store. Shared blocks can affect several restore points if lost. Copy it while the worker is stopped or use SQLite's online backup command for a consistent copy. If the original library is unavailable, use the installed Kanava package to list restore points and export one to a new file.

```sh
python -m kanava.incremental_backups /backup/automatic.kanava-store
python -m kanava.incremental_backups /backup/automatic.kanava-store --point POINT_ID --output recovered.kanava
```

Open Backups and restore the exported archive into a new directory. Export checks the point, blocks and file hashes before publishing the archive. Restore performs the normal database and dependency checks. An interrupted automatic write commits neither a partial point nor its new blocks.

The separate hosted Git export now audits and reads the same SQLite transaction. It writes changed files without making another full temporary database. A long export can retain WAL pages until the read transaction closes.

## Portable archives

The logical checkpoint is SQLite's online backup, so ongoing editing does not pause for archive compression. The archive contains the full database, every retained dictionary data/index version, pending local dictionary imports, pinned fonts and licenses, and available partial logs for unfinished CLI attempts. KVP and lookup implementations/profiles are already immutable database artifacts. The package is published atomically without replacing an existing file. Shutdown leaves incomplete work resumable; a crash after publication reconciles the existing archive.

Restore verifies the declared schema and file list, SHA-256 hashes, sizes, SQLite integrity/relations, supported SQL schema, immutable record references, source reconstruction, token ownership, accepted alignment, query projections and dictionary/font dependencies before publication. Unsafe paths, duplicate/encrypted/symlink entries and undeclared files are rejected. Inputs are bounded to 64 GiB compressed/256 GiB expanded. A restored directory is published atomically with no-replace semantics; an existing directory, including an empty one created during validation, is preserved.

Restoration creates a new library identity and keeps every immutable original record. Copied processing is paused; resource/backup tasks are cancelled in new audited projections. Partial model logs can be recovered without copying active process identities. Restored fonts are served from the library and retained by subsequent backups. Restoring never replaces or changes the original library.

Seventeen backend tests cover draft/history preservation, dictionary dependencies and offline lookup, malformed/tampered archives, missing dependencies despite a consistent archive manifest, unsupported SQL triggers, concurrent editing, automatic scheduling, preference conflicts, worker ownership, interruption, archive and restore publication checkpoints, active-attempt log recovery, and normal HTTP download/upload/restore. Two browser tests cover the portable GUI round trip and protection against stale preference saves during status polling.

Real verification on this arm64 Mac used both the complete installed Padma catalog and the active Lotsawa reference library. The dictionary archive was 374,879,610 bytes and restored in 3.826 seconds; all 40 distinct raw/index objects and all-source lookup counts survived. The reference archive restored 36 accepted translations, 146 segments, zero Ready marks and one unfinished attempt. See the machine-readable evidence for checkpoint timing and counts. Later validator strengthening was separately checked against both retained archives.

The live reference pipeline also passed a controlled pause/restart/resume: 32 accepted heads, manifests, Ready projections and completed execution records stayed identical; completed stages were reused and the interrupted stage continued. That evidence is a progress checkpoint, not certification of all 146 passages or the full application.
