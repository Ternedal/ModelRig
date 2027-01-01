# Unified U2: personal memory

Milestone U2-M1 (#2655) under #2264; execution annex #2541 (G18, journey J3). It reuses Memory 4
([closure](../memory/MEMORY_4_CLOSURE.md)) and adds no second store. Every memory flag is off by
default, and nothing here changes that. All data in tests is synthetic.

**31 December 2026 checkpoint.** [The two-device implementation](https://github.com/Ternedal/ModelRig/pull/2744)
and [store and retention changes](https://github.com/Ternedal/ModelRig/pull/2769) landed after the V1 release.
[Conversation backup](https://github.com/Ternedal/ModelRig/pull/2789) was still separate work.
The [physical trial](../RIGDAG_HUKOMMELSE.md) must use matching builds and synthetic data.
For backup coverage and the limits of the 30-day cleanup see [BACKUP.md](../../scripts/BACKUP.md).

## 1. Audit (M1a), on `main` `c9c3eaa7`

| Question | Answer in the code |
|---|---|
| Is there a durable store with provenance and versions? | Yes: `worker/app/agent3/memory.py`, and an encrypted variant. Correction makes a new version and supersedes the old one. |
| Does chat read and write it? | Yes, behind four flags, all off: `memory4_chat.go`, `memory4_chat_write.go`, `context_mount.py`, `write_mount.py`. |
| Which turns? | Only `POST /api/v1/chat`. Tool, document and voice turns neither read nor write memory. |
| Who does a memory belong to? | **Nobody.** A record has a subject, not an owner. `person_id` in this repository is Kaliv's persona, never the user. |
| Who could use it? | Before section 2: with the flags on, **every paired device**. |
| Does the cloud get it? | No. Every record from chat is `private`, and a cloud target excludes those. |
| Can the user correct and forget? | Before M1c-2: only through Agent 3's administration routes, which need Agent 3 switched on. |

## 2. Slice M1b-1: the per-device grant

The same model as the conversations grant (O1, #2541): one installation, one owner, and an explicit
grant per device, default deny. Person-bound records stay the long-term goal.

- **The grant** is the fixed name `personal_memory` (`store.SetPersonalMemoryGrant`). No device has it,
  and no other grant implies it.
- **Scope: the Memory 4 chat path** (`POST /api/v1/chat`) and the routes in M1c-2, and only those. See the
  activation stops below.
- **Who.** The device comes from the bearer token, never from the request, and the grant is read from the
  device store at the moment of use. An unpaired device or a rotated token counts as no grant.
  So does a grant given again: a turn belongs to the grant it was authenticated under, and a new one covers
  only turns that begin after it.
- **Boundary for reading.** The turn carries its original body through every check that waits for
  something (the worker, the egress lock, the proof that the model is local). Memory is attached after the
  last of them, right before the request is handed to the model's HTTP client, and only if the grant still
  holds. A revocation that has returned by then means no memory is sent. What was already handed over
  cannot be called back, and the answer to it is delivered.
- **Boundary for writing.** The worker first proposes what to remember, which takes a model call and stores
  nothing. The commit is a second, short call made under the grant. **When revoking the grant, unpairing
  the device or rotating its token has succeeded, nothing more from that device's earlier access is stored.**
  - A commit is over only when the worker says so. A timeout or a broken connection proves nothing, so the
    backend then asks `settle-prepared-turn` until it answers. The worker answers when the commit has ended,
    whatever came of it, or drops the proposal if it was not begun, so a late commit finds nothing.
  - Ending the access waits up to 20 seconds for that. If it is still not known, a revocation and an
    unpairing have taken effect, but the answer is an error that says so, not success; a rotation has not
    happened. Asking again waits again. Only the device in question waits.
  - The backend writes the commit's ticket in its device store before it begins, so a restart of the backend
    does not forget it. The ticket is flushed to the disk first (activation stop 5).
  - A restarted worker has no tickets, so its answer is only good if the old one has ended (stop 5).
- **Without the grant** the device gets the ordinary chat with the request it sent; Memory 4 neither
  reads, stores nor changes anything, and the answer does not say so. (Consciousness Core, off by default,
  handles the request separately and may change it.) If access ends while the context is fetched, that is
  also so when the fetch fails.
- **Administration (M1b-2).** `PUT` / `DELETE /api/v1/admin/devices/{id}/grants/personal-memory`, decided by
  Anders on 24/12 (#2541 comment 8027589411) to work like the conversations grant: mounted only on exactly
  `KALIV_PERSONAL_MEMORY_GRANT_ADMIN=1`, loopback callers only, `X-Admin-Key` against `MODELRIG_ADMIN_KEY`,
  never Bearer, every attempt audited. Independent of the memory flags. Recorded in
  [its DC-L16 transition](../devcontrol/dc-l16/personal-memory-grant-admin-route-transition.json).

**Before you give it: an answer that builds on a memory stays in the conversation.** Every device with the
`conversations` grant can read it there, also one without this grant, and also after the memory is forgotten
(accepted by Anders, activation stop 2).

On the rig itself (PowerShell; the backend needs the switch and the key when it starts):

```powershell
$h = @{ 'X-Admin-Key' = $env:MODELRIG_ADMIN_KEY }
Invoke-RestMethod -Method Put -Uri "http://127.0.0.1:8080/api/v1/admin/devices/<device-id>/grants/personal-memory" -Headers $h
```

Revoking is the same with `-Method Delete`. When it has answered with success, nothing more from the
device's earlier access is stored. It can take up to 20 seconds. If a memory write is still not known to have
ended, it answers 503: the grant is gone, but ask again. The route reaches the worker, on this machine, for one
thing only: whether a write left from before a restart of the backend is over.

### Activation stops

Personal memory must not be switched on for real data until each of these is closed:

1. **Other ways into the same store.** Handled in the worker (U2-M1e), not tried on the rig; open until the
   change has landed and been tried there. Agent 3's memory administration, and its planner (`use_memory`),
   reached the store without the grant, and a plan could take private memories from the plain store to the cloud.
   - **A store has one owner**, personal memory or Agent 3, written in the file's header before the store is
     opened, in one step that only one process can win. It is never changed, so nobody who has a store open can
     have it become somebody else's. Personal memory does not start on Agent 3's store, and Agent 3 gets no
     memory from a personal one. The reader alone (`KALIV_MEMORY4_CONTEXT_ENABLED` without the writer) claims
     nothing, so it only starts on a store that is personal already.
   - **It is the same file for all.** A file with more than one hard link is refused, links are followed to the
     one name, and what has been opened is asked for its owner before any route exists. A hard link that is made
     while the worker runs is not noticed. This is promised for a local file; network shares, bind mounts and
     Windows' short names are not tried.
   - **An older store with something in it has no owner written**, also when a backup from before is put back.
     It is closed to Agent 3 until the operator has said that it is Agent 3's
     (`python -m app.memory.ownership agent3 <file>`, from the worker's folder, with the rig stopped; `show` first). Personal memory may take it.
     This is a promise by the operator that nothing personal is in it; the file cannot tell.
   - **Another program's database** is refused by both. Every table and index in a store is as we define it, compared as
     SQLite understands it (columns, types, keys, indexes), or it is not taken for one. The database and its log are not changed; SQLite can leave an `-shm`
     file beside them. A new table, column or index in a store must be added to `ownership.py`.
   - While a switch for personal memory is on, that worker's Agent 3 has no memory at all, whatever the file.
   - The owner follows a consistent snapshot, or a copy of a closed database, not a raw copy of one in use. It
     protects against another way in through the worker, not against somebody who opens the files.
   - None of Agent 3's eight own databases may be the store's file, by name or by link. It is asked at the start,
     before any of them is opened. The worker's other databases (documents, audit, jobs, schedules) are not asked about.
   - What Agent 3 took into plans and runs before this is not taken back.
   - Consciousness Core's bridge (`experience.py`) is not connected to the store anywhere in the worker; whoever
     connects it must close this again.
2. **Answers in the conversation.** An answer built on a memory is stored in the conversation, which has its
   own grant. A device that may read conversations but not memory can read it there. **Accepted** by Anders on 29/12
   (#2541 comment 8182777972), if it is said clearly where the grant is given. **Closed** (U2-M1j): it is said above
   the command that gives it, by the trial script before it gives it, and on the memory screen on both devices.
3. **Retention and backup** (O4). **Decided** by Anders on 29/12 (the same comment): backups that hold memory are
   deleted after 30 days. The memories themselves stay until they are forgotten or expire. **Built** (U2-M1i), not
   tried on the rig: a new backup deletes the old ones beside it, and the worker looks four times a day while memory
   is on, also if it is only read, in every folder a backup has been made in. An archive that was moved elsewhere is not found, and with
   memory off nobody looks but the next backup, so 30 days is when a backup may go, not a promise to the hour. Where it cannot be
   told whether memory is in an old archive, it is deleted too (Anders 29/12, #2541 comment 8186843524),
   if Kaliv made it; a file that is only called as a backup is let be. A restore brings back what was forgotten since, and says so.
   See `scripts/BACKUP.md`.
4. A physical run on Windows and Android.
5. **One writer at a time, and a durable device store.** Handled in the code (U2-M1g), not tried on the rig; open
   until verified on the rig.
   - **One backend.** The backend takes a lock beside the device store (`<file>.lock`) before it reads it, and holds
     it until the process has ended. A second one waits 10 seconds and then does not start.
     A link leads to the same lock, and a store with a hard link is refused.
   - **One writing worker.** A worker that writes takes a lock beside the memory store (`<file>.writer.lock`) before
     it has any route. In the packaged worker the supervisor stops only the outermost process; while the one inside
     it lives, a new worker does not start, and the supervisor tries again. So a worker that answers is the only one
     that can store, and "I do not know that ticket" is true.
   - **The device store** (grants, pairings and tickets) is flushed to the disk before anything is told to be done:
     the file, then its name. If that is not certain, the change is refused, and what was there before is put back.
   - The lock files are never removed. They hold for local files; network shares are not tried. A backend or a worker
     from before this takes no lock, so do not run one beside a new one.
   - **For the rig:** a power cut on Windows right after a revocation, and a restart of the packaged worker.
6. **Stores used before this.** Closed in the code (U2-M1h); nothing is left of it for the rig but the ordinary trial.
   - An earlier version could leave erased text in unused parts of the database file, depending on how SQLite was
     built. The worker that writes builds the file anew once (`VACUUM`), before anything uses it, and writes in its
     header that it has been done (`user_version`). If something reads the store meanwhile, the old pages cannot go,
     and the worker does not start with memory; it tries again at the next start.
   - Public and operational memories in the encrypted store can be forgotten like any other, from a device too. They
     are not corrected there: that would write them anew as plain text, and chat makes none.
   - Not reached: what the disk itself keeps of a file that has become smaller, and an earlier version that writes to
     the store afterwards.

## 3. The journey today

`tests/worker_memory4_personal_journey.py` runs it through the mounted worker routes on the real store,
with a new app on the same file for each restart. It asserts the context the model would get.

| Step | Result |
|---|---|
| Remember, then ask in a request with no history | works, by record id |
| Restart, ask again | works |
| Say it twice | one record |
| Cloud target | gets nothing |
| Correct | only the current version is eligible |
| Forget | the model gets nothing, also after a restart |

### Forget (M1c-1)

- **The whole chain.** Forgetting a memory erases every version it replaced, in one transaction, in the
  plain and the encrypted store: text, source, subject and predicate (a model chooses those, and may put
  the memory itself in them). Erasing an old version alone leaves the current one. What is left is a
  tombstone with ids, times, kind, sensitivity, source type and confidence.
- **The encrypted store's exact-match index** loses the forgotten fingerprints in the same transaction.
  Before, they stayed, and the stale index then refused every later memory until it was repaired.
- **What an earlier version left.** It kept the labels of what was forgotten and the text of the versions a
  forgotten one had replaced. Opening a store for writing erases all of that first. If it cannot, for
  instance because someone else is writing, the store is not opened, and whatever needed it does not start.
  Every forget also covers the whole store. The encrypted store's reader cannot erase, so until it is done
  it refuses to get, list and show history; chat context only ever holds active memories.
- **A write that fails** leaves nothing behind: its transaction is ended before anyone else gets the store. If
  SQLite cannot end it, the store closes itself for good, and memory is refused until the worker has been
  restarted, rather than showing something that was never stored.
- **Mixed sensitivity.** All versions are erased together, whatever their sensitivity. In the encrypted store a
  public or operational one is a plain row, and stays one without its content.
- **Forgotten is not yet gone from the files.** The forget is done when it is committed: the memory is no
  longer given to anyone who asks after that. Both stores ask SQLite to overwrite erased text, but the
  write-ahead log keeps the old pages until it is emptied, and a connection in the middle of a read (which
  also still sees its old snapshot) prevents that. The store then tries again, after 1 second and up to
  every minute, for as long as it is open, and once when it is opened. `erasure_pending` says whether text
  may still be in the log.
- **Said again.** The same statement in a later turn is remembered again. That is a new statement: each
  completed turn gets its own random `source_ref` and is sent once.
- **Not covered:** backups made before the forget: they go when they are more than 30 days old and a cleaning comes by (stop 3), the conversation itself (deleted on its own), and
  copies outside SQLite's files (the disk, the file system).

### See, correct and forget from a device (M1c-2, the rig)

Three Bearer routes for a device that holds `personal_memory` (decided by Anders, #2541 comment 8027589411;
accepted: a lost phone with the grant can see the memories until it is unpaired). They are there only with
`KALIV_PERSONAL_MEMORY_API=1`, exactly, for both the backend and the worker, and the worker's need its memory
write surface (`KALIV_MEMORY4_WRITE_ENABLED=1`). Chat need not read or write memory for them to work. Recorded in
[their DC-L16 transition](../devcontrol/dc-l16/personal-memory-device-routes-transition.json).

| Route | What it does |
|---|---|
| `POST /api/v1/memories/list` | `{"cursor"}`, empty for the first page. Every memory in force, newest first, 50 at a time; `next_cursor` is empty on the last page |
| `POST /api/v1/memories/correct` | `{"id", "version", "value"}`; answers with the memory as it is now |
| `POST /api/v1/memories/forget` | `{"id", "version"}`; forgets it, and every version it replaced |

- **`version` is the memory as the device saw it.** If it has changed since, nothing happens and the answer is
  409 `memory_changed`. Naming a version that has been replaced does nothing either, so nobody forgets the old
  text and believes that the current one is gone. The store decides that in the transaction that changes it.
- **The grant** is checked before the worker is asked and again right before a memory is returned. A change
  is prepared and committed in two steps, with the same tickets as a chat turn, so ending the device's access
  waits for it, and nothing is changed for the device after that has succeeded. An answer that has been
  handed over when the access ends cannot be called back.
- **No answer is not "no".** If the worker's answer to a change is lost, the device is told
  `memory_change_unknown`, and should look again. If its access ends while a change is carried out, it is told
  `memory_changed_access_ended`: the change was made. 404 `memory_gone` means that there is no such memory.
- **What is shown:** also memories that have expired, because they are still stored; they can be forgotten but
  not corrected. Not shown: secret memories, where a memory came from, and the versions a correction has
  replaced. **Those are still stored** until the memory is forgotten, so a correction does not erase the old text.
- **What cannot be corrected:** public and operational memories in the encrypted store (stop 6). They are shown
  with `can_correct` false, and can be forgotten. Chat only makes private ones.
- **A correction** is at most 4,000 characters, as long as a memory from chat can be, keeps the memory's expiry,
  and now also updates the encrypted store's exact-match index, in the same transaction. Before, a correction
  left the index stale, and every later turn was refused until it was repaired.
- **The log** names the device, the action and the result, never the memory or its id. That is why the id is in
  the body: the backend's ordinary request log writes the address of every request.

### Two devices on one rig (M1d)

`tests/backend_personal_memory_journey.py` runs J3 through the backend's binary and the whole worker, on the
same files, restarted between the steps, with a scripted Ollama that writes down what the model was sent. The
components had been tested one by one; this found two faults that only the whole showed:

- **A rig that had never remembered anything did not start.** The worker opened the store to read before the
  writer had made it. The writer is now mounted first. With reading on and writing off there must still be a
  store, and the worker does not start without one.
- **An answer was not over until the rig had remembered.** That takes a whole model call, and the apps read an
  answer to the end of the connection, so it would look unfinished; and an app that left made the rig forget. The
  rig now remembers after the answer is over. The grant decides at the commit, as before, so nothing is stored
  once the access has ended. A backend that stops in between can lose that turn.

Work that goes on after the answer needs rules that a request gave for free:

- **What was forgotten or corrected does not come back by itself.** A turn begun before a memory was corrected or
  forgotten from a device is not stored after it, whatever it says: the backend compares when the proposal is
  there, and the worker when it stores, so there is no moment in between. The cost is that such a turn is lost
  whole, also if it said something else. Said again afterwards, it is a new statement.
- **It cannot pile up.** At most four turns are remembered at once, and a place is given back when nothing more of
  the turn can be stored, also if its commit ends in a panic after it was sent. One more is not remembered. The
  worker has the same bound for itself, because a model call goes on when the backend has stopped waiting. No
  answer waits for either; they still share the model and the machine with the next one.
- **It says what came of it.** One line in the backend's log for each turn that was admitted
  (`audit=personal_memory_turn`) names the device and the result, never what was said. `stored` means that at least
  one memory is new. A backend that stops takes the line with it.

The physical run is planned in [RIGDAG_HUKOMMELSE.md](../RIGDAG_HUKOMMELSE.md). It has not been made.

## 4. Open

- The physical run on Windows and Android, on one SHA with the rig's part and both screens.
- **Owner decision:** migration of anything real. Backups made before a forget still hold the text until they are
  deleted (activation stop 3).

## 5. Evidence

Go, through the real route table: a granted device, ungranted devices (no grant, other grants, near-miss
names), and a grant revoked, a grant revoked and given again, a device unpaired and a token rotated at each of five steps: while the context
is fetched, while it fails, while the model is proved local, while the model answers, and while the turn is
read for memories. A revocation waits for a commit under way, also when the client has gone, and after a
commit without an answer it waits for the worker's word (four ways to lose the answer, seven that are not
its word). The journey test holds the real database's write lock while a commit is asked for: the caller
gives up, nothing says the commit is over, and it is in fact stored once the lock is gone. The Go tests see
that a commit is asked for; that it is durable is shown by the journey test, with a scripted extractor and
no real model. Mutants: 14 of 14 caught before, 17 of 17 for the boundary for writing, 5 of 5 for the grant's generation and the worker's waiting. Not physical; nothing is activated.

Changed after ChatGPT review 6493077622 on `c252a70e` (NO ACCEPT: P2.1a, P2.1b, P2.2) and
6494955288 on `9d65fa21` (NO ACCEPT: P2.1b; N5) and 6495639660 on `50f4115c` (NO ACCEPT: P2.1c).

Forget: `tests/worker_memory_forget_chain.py`, both stores: a chain of three, a version that cannot be
erased (nothing is forgotten), a neighbour with its own history, an old version alone, a store from an earlier
version (also one that is busy when opened, and one only read), a transaction that cannot begin or commit
(other threads go on) or cannot be ended (the store is closed), a store closed while a write is on its way, a migrated chain of mixed sensitivity, a reader that closes
while the store stays open, and a log left by a process that ended. The exact-match index has its own test,
with a rollback of both. Mutants: 29 of 29 caught.

Changed after ChatGPT review 6496452957 on `f1cabceb` (NO ACCEPT: P2.1, P2.2, P2.3) and 6496942619 on
`770f9ebf` (NO ACCEPT: P2.1a, P2.2a) and 6497354383 on `3dc8ab82` (NO ACCEPT: P2.2a, P2.2b).

Administration: `personal_memory_admin_test.go` (seven near-miss switches; grant, use, revoke, no use through the
real routes; six refusals from both states with their audit reason) and the DC-L16 contract; a revocation
after a restart with a write that is not known to have ended. Mutants: 12 of 12.

From a device: `personal_memory_api_test.go` (the switch, the grant, access ended at each step in four ways, a
change under way or without an answer, every outcome) and `tests/worker_memory4_manage.py` through the mounted worker routes,
on the plain store, the encrypted one and the encrypted one with its index. Mutants: 41 of 41. The backend and
the worker's memory routes were also run together once, as two processes, on Linux. Not physical.

Changed after ChatGPT review 6501797281 on `f2d123f8` (NO ACCEPT: P2.1, P2.2; N1-N4).

Two devices: the journey above (54 checks), which follows each turn to its own end and holds the model back for the
orders that matter; `memory4_after_answer_test.go` (access ended in four ways after the answer, a revocation that
waits for a commit, the bound, a panic after the commit was sent, a change since the turn began, what the log says);
`worker_memory4_manage.py` (the worker alone behind a real server: both routes that store a turn, with the proposal
or the body held back while a memory is corrected or forgotten, and the bound when the callers have left).
`scripts/personal_memory_trial.py` starts both the journey and the physical run, the latter from the commit itself,
commit, folders and files each checked against their names in Git, with none of the window's Git, Go, proxy or product settings and on ports
of its own. It asks the backend and the worker nothing unless the system's list of listeners says that its own process
is alone on the port, and looks again a few times a second from when the worker is ready; the backend's own calls to
the worker in between are not checked. `workflow_personal_memory_trial.py` tests what it refuses and one whole run. The journey was only seen not to change the files of a pretended real rig; that they
were not read is not shown. `personal-memory-trial-windows` runs all of it on
Windows in CI, the journey from the commit too. Not physical.

Changed after ChatGPT review 6516735243 on `5324172c` (NO ACCEPT: P2.1-P2.4) and 6516995586 on `1885e53d`
(NO ACCEPT: P2.1a, P2.3a-c, P2.4a) and 6517567408 on `73f11005` (NO ACCEPT: P2.3a.1-3,
P2.3c.1-2) and 6518318905 on `dd654f3a` (NO ACCEPT: P2.3a.1/2, P2.3a.2b, P2.3a.3, P2.3c.1b, P2.3c.2, P2.3d). The two functions of the device routes that changed are registered again in the
DC-L16 record; the sealed `server.go` is as it was.

The way in on Android: `PersonalMemoryJourneyTest` starts the whole app against a rig over HTTP: the chat's menu, the
memories, a correction with the phone turned in the middle, forgetting, and Back; also a rig that refuses, or has it off.

One way in (U2-M1e): `worker_memory4_one_way_in.py` (210 checks) mounts the writer, the reader and Agent 3 as the
worker does. It first shows the planner being told a private memory, and then that it is not: with each switch, after
they are off, for what the real writer stored before there was an owner, when a backup from then is put back by
`backup.py`, between two processes in either order, in the encrypted store, and for names and links that could lead
to another file. A foreign database is byte for byte
the same after each refused start. Not physical.

Changed after ChatGPT review 6521085061 on `a502db08` (NO ACCEPT: P2.1-P2.3) and 6521452012 on `2e624806`
(NO ACCEPT: P2.2a-c, P2.3) and 6521940701 on `29a0bb0b` (NO ACCEPT: P2.3a).
