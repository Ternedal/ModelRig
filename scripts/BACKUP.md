# Kaliv backup, restore and rig migration

Bundles persistent rig state that cannot be rebuilt from GitHub into one
sha256-verified archive. The same archive format is used for ordinary backup and
for the old-rig -> new-rig migration, with stricter operator checks around a
cross-machine move.

## What is backed up

The current inventory covers:

- RAG index (`modelrig-rag.db`);
- backend pairing/device-token state (`modelrig-data.json`);
- tool audit + persisted kill-switch state;
- async jobs and scheduler state;
- Agent 3 run, read-review, replan, replan-preview, memory, memory-grant, plan,
  task-plan and approval-use databases;
- home-rig pilot grant/audit/data-sharing stores;
- the persons, and which one is chosen (`persons-registry.json`; if an older version's is found in the folder it was started from and none in the data root, the backup says that it is left out and is not called whole. An archive with it can only be restored by a version that knows it);
- the notes directory used by `note_append`;
- the conversations on the rig (below).

Every per-store environment override is honoured. Relative overrides in
`modelrig.env` are evaluated from the appliance runtime working directory, just
as they are when the real supervisor starts the server/worker. Other relative
defaults resolve through the worker's stable `KALIV_DATA_DIR` logic.

Not backed up: Ollama model weights, Piper voices, repository files,
`modelrig.env`, API keys, approval secrets, passwords or other credentials.
Secrets must be configured separately on the new machine; they are never copied
into a migration archive or printed by the migration operator.

### Protected Agent 3 memory is not yet cross-machine portable

`KALIV_AGENT3_MEMORY_STORE=protected` uses Windows DPAPI current-user protection.
The dedicated T-033 backup path proves ciphertext-only backup and same-user key
open on Windows, but the repository does **not** yet have a physical proof that a
protected memory store can be moved to a different Windows installation/profile
and reopened safely.

Therefore `migrate-new-rig-state.ps1 -Action Export` fails closed when protected
mode is configured and a protected memory database exists. It does not silently
copy that database and call the result portable. Complete the dedicated T-033
physical migration/restore proof before moving protected memory state between
machines.

This restriction is specific to the cross-machine migration operator. The
ordinary archive inventory still knows the memory store so existing same-machine
backup/restore behavior remains visible and testable.

## Old rig -> new rig (Windows)

Use `migrate-new-rig-state.ps1` for a cross-machine move. It stops the registered
ModelRig tasks, waits for every `modelrig-*` process to exit, runs the backup,
verifies it, and starts the old appliance again if it was running before export.

On the **old** rig, from a current ModelRig checkout:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\migrate-new-rig-state.ps1 `
  -Action Export `
  -RuntimeRoot C:\Rig\ModelRig `
  -OutDir D:\ModelRigMigration
```

If the runtime is somewhere else, pass that path. When the registered
`KalivSupervisor` task exists, the script can infer its working directory if the
requested default root does not exist.

The export produces:

```text
kaliv-backup-YYYYMMDD-HHMMSS.tar.gz
kaliv-backup-YYYYMMDD-HHMMSS.tar.gz.migration.json
```

The sidecar binds the archive filename and SHA-256 to source
computer/runtime/repo identity and GPU inventory. It exports values only for an
explicit allowlist of known non-secret settings. Secret-looking keys and unknown
future settings are listed by name only and their values are not exported.

Copy **both** files to the new rig. Import requires the migration sidecar and
verifies its archive SHA-256 before the archive's own per-file verification.
After the bootstrap has installed the new runtime, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\migrate-new-rig-state.ps1 `
  -Action Import `
  -RuntimeRoot C:\Rig\ModelRig `
  -Archive D:\ModelRigMigration\kaliv-backup-YYYYMMDD-HHMMSS.tar.gz `
  -MinimumGpuCount 1
```

Import verifies the sidecar and complete archive before writing anything,
refuses to overwrite existing state by default, starts the new appliance through
`KalivBootstrap` only after restore has completed, and then runs
`bootstrap-new-rig.ps1 -Phase Validate`.

A failed or partial import deliberately leaves the new appliance **stopped** for
diagnosis. It never restarts a runtime whose restore did not complete.

If an intentionally disposable new rig already contains test state, explicit
`-ForceRestore` allows the verified archive to replace it. Do not use that switch
on a machine whose current state you care about.

Archive-only verification never stops services. If a migration sidecar is next
to the archive it is also checked; a plain ordinary backup archive can still be
verified without one:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\migrate-new-rig-state.ps1 `
  -Action Verify `
  -Archive D:\ModelRigMigration\kaliv-backup-YYYYMMDD-HHMMSS.tar.gz
```

## Daily use (Windows)

```text
scripts\kaliv-backup.bat                 REM create -> .\backups
scripts\kaliv-backup.bat verify FILE     REM check an archive
scripts\kaliv-backup.bat restore FILE    REM restore (refuses to overwrite)
scripts\kaliv-backup.bat restore FILE /f REM restore, overwriting live data
```

Schedule a daily 03:00 backup (run once, elevated):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\kaliv-backup-scheduled.ps1
```

For a machine migration, prefer `migrate-new-rig-state.ps1` rather than the
one-click backup because the migration operator establishes a stopped-appliance
boundary first.

## While Kaliv runs

A database is copied through SQLite, not as a file: what was stored when the backup began is in it, also while
Kaliv runs. **Backups made before this (up to and including v2.0.23) copied the files.** If Kaliv ran meanwhile, the
newest content can be missing in them, although `verify` says ok: it checks the archive, not what was left out. Make
a new backup, and keep an old one only if you know that Kaliv was stopped.

**Restoring with v2.0.23 or earlier:** on a machine without data it refuses, because the program makes an audit
file itself before it looks. Use this version or a later one; it reads the old archives.

If somebody has one of Kaliv's databases locked for more than 30 seconds, no backup is made, and it says `NOT MADE`.
If a database is damaged, the backup says `DAMAGED`, ends with an error, and holds the rest. Stop Kaliv before a
**restore**: while the backend runs, or a worker that writes memories, it is refused, also with `--force`. It removes the
log that lies beside a database it replaces. A backup and a restore wait for each other, and so do two of a kind.

**A database that is damaged in the backup is not restored**, whether the backup said so or it shows now: the whole
restore is refused, and nothing is changed. The archive is held open from the check to the last file, and only what was
checked is put back. `restore FILE --skip-damaged` restores the rest and leaves what is there of
the damaged ones. `verify` ends with an error for a backup that holds one (`ok` is about the archive itself,
`restorable` about whether what is in it is whole and has a place on this machine). Neither says what a restore finds
there: files that exist, links, or Kaliv running. Both look into every one of Kaliv's own databases, and into the
registry of persons: one that cannot be read as such is `DAMAGED` in the same way, and never takes the place of one that works.
If a move of the persons from an older version's folder is not done to the end, the backup has what is in the data root, says
`NOT IN THE BACKUP persons-registry.json` and ends with an error: there can be more where they were moved from.

For databases and settings a link is followed: the file it leads to is replaced, and the link stays. A file with a hard
link is refused, and so are two that are set to the same file, and a name that leads back (`..`) out of a folder that is not there. In the notes a folder that is a link is followed if it
stays within the notes; a note that is a link is itself replaced, and what it led to is not touched. A note is not put
where something of Kaliv's is: a store, its log or lock, or a link on the way to one; nor where a folder is to be made for one. A lock that is itself a link, or a folder, is refused, by a restore, by its plan and by the worker.

**A database among the notes is a note.** It is copied as the file it is, and so is what lies beside it, its log too;
nothing in the folder is opened as a database or written to. If a program changes it in that moment, the copy can be of
two moments. `verify` and `restore` do not say whether it is damaged. SQLite plays a
log into the database it lies beside, so a restore replaces all that is there of a database and its logs, or it is
refused before it replaces anything. Nothing of it is moved or deleted for you. A folder with a log's name is in the way too. Whether
names that are there belong together is judged as if case did not count, and which file is replaced is asked of the disk.
A text that is only called as the log of a text is a note like others.

In a backup a log belongs to the database in the same folder and the same letters. If the two are one on the disk but in
other letters, as they can be on Windows, what is called as a log gets the name SQLite looks for in the backup, its ending
too, whatever is in it. Logs without a database agree among themselves. Two names of the same file, by a link, are two notes. If a restore would make one
of two that are not, because two folders are one by a link or because case does not count, it is refused before anything
is replaced. A backup from v2.0.23 or before, made on Windows with a database and its log in other letters, is refused
there too: rename the log in a copy that is unpacked by hand.

**What is only in a log.** If one of Kaliv's databases is missing or empty, and there is a log of it with something in
it, that can be all there is left of it. The backup is made without the two, says `NOT IN THE BACKUP` and ends with an
error, and a restore of it does not touch them. After a restore that was cut off no backup is made until it is seen to.

**A folder that cannot be read ends the backup**, with `NOT MADE` and which one: without it, notes would be missing and
nobody would know. A folder among the notes that is a link is not gone into. The backup is made, says
`NOT IN THE BACKUP` and ends with an error, and a restore says it again.

**Backups from this version (schema 3) cannot be restored by v2.0.23 or earlier.** The other way works.

**What a restore refuses, before it changes anything:** an archive that fails its check, has something twice
or something that is not on its list; a file that is also to be a folder; a file that would land
outside the notes folder, by its name or through a link, or that cannot be called that on this system; a kind of item that does not fit; and, without `--force`,
anything that is there already, also a log (`-wal`, `-shm`, `-journal`) without its database, since that can be all
that is left after a crash. A file that is in use, also a log,
is seen on Windows before the first one is replaced, and a folder where a log would be is seen everywhere. Everything is written beside its place first. If the restore is cut off after that, run
it again with `--force`. If it says that files called `*.before-restore` are here, they are the old database's log,
moved aside: delete them if the restore is to be made anew. Files called `.kaliv-restore-*` are what one that was
killed left, and can be deleted.

## Personal memory: 30 days

A backup that holds personal memory is deleted when it is more than 30 days old (Anders, 29/12), so what has been
forgotten goes from the backups too. It happens when a new backup is made in the same folder, with
`python -m worker.app.backup prune --out FOLDER`, and four times a day by the worker while personal memory is on, also if it is only read, in
every folder a backup has been made in. Backups without personal memory and without conversations stay.

- **It counts wherever it lies in the backup**: a copy of the memory store among the notes is found by what it is, not by
  its name, also if it is damaged, as long as its mark or its tables are there. A log beside a store of memories
  counts too, whatever can be read in it, and so does every other SQLite log among the notes: a log
  need not say whose it is, and the database it lies beside need not be its own. One inside another archive, or in text, is not found.
- **One where it cannot be told is deleted too** (Anders, 29/12): it cannot be read, something in it is missing, is
  twice or is not what its own list says, its memory store was damaged, or it does not say clearly whose the memories are. The
  rest of such a backup is lost too. Backups from v2.0.23 and before stay if they can be read, all in
  them is as their list says, their store is neither damaged nor marked as personal, and there is among the notes no log
  and no store of memories but an empty one or one marked as Agent 3's. An unmarked store in its own place does not count
  in them: there was no personal memory then. That goes by the schema number in the archive, which is a rule and not a proof:
  nothing in a backup is signed.
- **That goes for Kaliv's backups, not for files that are only called so.** An archive must have a manifest like ours,
  also if there is a store of personal memory in it or it lies where one of ours did. That goes for gzip archives
  that can be read to their end, and for what is recognised as ZIP; another kind of file that has been written into the very file one of ours was in, with its old time kept,
  looks like ours damaged. A file that cannot be read must be the very file that was noted
  when it was made (`kaliv-backup-folders.json`): the same one on the disk, not written to since. Others are let be,
  and `LET BE` is said. So a damaged **copy** of a backup is let be too: delete it yourself.
- Keep the folder for backups. Just before it deletes a file, Kaliv looks whether it is still the one it has read, but
  another program that swaps files under these names in that very moment is not kept out.
- One that is out of reach just then (in use, no access) is not guessed at: it is said, and tried again.
- If the list of backup folders (`kaliv-backup-folders.json`) cannot be read, the backup is made, but it says
  `BACKUP FOLDERS NOT KNOWN` and ends with an error: old ones in other folders are not found. The list is not written
  over. Delete it, and a new one begins with the folders backups are made in from then on.
- The worker begins to look when all of it has started, and stops before the rest of it. When it has stopped no deletion
  begins, also not of an archive it was reading. One that has begun is waited for, but not for more than 10 seconds
  each time: a disk that does not answer must not keep the worker from ending.
- It is a cleaning that comes by, not a clock: a backup can be some hours older than 30 days, or more if nothing runs.
- What a backup that was cut off left (`.kaliv-backup-*`) goes after a day, if it is marked as ours, holds only
  files with the names we use there, and no backup is still at work in it. Put nothing of your own in such a folder.
- **It is also deleted if it is the only one.** Make new ones, for instance with the daily task.
- An archive you have moved or copied to another folder is not found. Delete it yourself.
- Memories forgotten since the backup was made come back with a restore. Forget them again.

## The conversations on the rig

They are in the backup from schema 3 on, as the backend keeps them (`conversations/` beside its device list, or
`MODELRIG_CONVERSATIONS_DIR`), also if the backend runs meanwhile. The phone's and the desktop's own copies are not.

- **Such a backup is deleted after 30 days** (Anders, 29/12), as one with personal memory: when a new one is made, by
  `prune`, and by the worker while `KALIV_CONVERSATIONS_API=1`. On a rig with conversations that is every backup.
- **What is deleted stays deleted.** A restore puts the two lists of deleted conversations together, and does not put
  back what is on either. If one of the lists cannot be read, no conversation is put back: a list that is damaged in the
  backup makes it `DAMAGED conversations`, and `--skip-damaged` restores the rest. Only a line as the backend writes it
  can be read; the backend itself takes some more.
- **It can delete here.** A conversation that is here, and deleted in the backup, goes when Kaliv starts. That needs
  `--force`, and it says `DELETED HERE` and which.
- **Newer messages are kept.** If the conversation here has all that is in the backup and goes on, it is left as it is,
  also with `--force`. If it is another than in the backup, or Kaliv cannot read it, only `--force` replaces it, it says
  `REPLACED` and which, and what was only here is gone.
- A conversation that Kaliv could not read where the backup was made is in it as it is. It is put back only where there
  is none, and it is said.
- If those here and those in the backup are together more than Kaliv reads (1 GiB, or 200 000 ids), nothing is restored.
- The restore needs the backend to be stopped, also one with another device list that uses the same folder.
- **Among the notes** a conversation is not taken in as a note: not where the one folder is in the other, and not by a
  link or a hard link to it, which is said as `NOT IN THE BACKUP`. A copy among the notes is taken in, and gives the
  backup 30 days too, if it is a file that begins as a log does. In an archive, or with something before it, it is not seen. If the backend
  takes a conversation away in the moment the backup looks for them, it gets 30 days whatever is in it.

## Guarantees

- **Complete current inventory.** The CI round-trip seeds every current
  persistent store, not only the original V7 RAG/audit files.
- **Correct relative paths.** Cross-machine migration runs the backup module from
  the live appliance runtime, so `./...` means what it means to the appliance.
- **Verify before restore.** Every stored file is SHA-256 checked before restore;
  migration import also checks the archive against its sidecar SHA-256.
- **No silent clobber.** Restore refuses existing destinations unless explicitly
  forced.
- **Atomic writes.** The archive and each restored file use temp + rename.
- **Stopped migration boundary.** Cross-machine export/import refuses to proceed
  if a ModelRig process remains alive after the scheduled tasks are stopped.
- **No restart after failed import.** A restore error leaves the appliance down
  instead of booting potentially partial state.
- **No secret export.** Only explicitly allowlisted non-secret configuration
  values enter the sidecar; sensitive or unclassified values do not.
- **DPAPI fail-closed.** Protected Agent 3 memory is rejected as a generic
  cross-machine payload until its dedicated physical restore is proven.
- **Proven round trip.** `tests/worker_backup.py` performs create -> wipe ->
  restore on every normal test run, also for the two older schemas. It compares what
  every database holds, with its owner mark and version, and the bytes of every other
  file. A database need not have the same bytes: it is copied through SQLite.

## Physical proof still required

CI proves the archive contract and PowerShell syntax, but cannot prove the actual
old and new Windows machines. Keep the old rig untouched until the new rig
passes post-restore validation and a real client can connect.