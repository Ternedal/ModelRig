# Unified U2: personal memory

Milestone U2-M1 (#2655) under #2264; execution annex #2541 (G18, journey J3). It reuses Memory 4
([closure](../memory/MEMORY_4_CLOSURE.md)) and adds no second store. Every memory flag is off by
default, and nothing here changes that. All data in tests is synthetic.

## 1. Audit (M1a), on `main` `c9c3eaa7`

| Question | Answer in the code |
|---|---|
| Is there a durable store with provenance and versions? | Yes: `worker/app/agent3/memory.py`, and an encrypted variant. Correction makes a new version and supersedes the old one. |
| Does chat read and write it? | Yes, behind four flags, all off: `memory4_chat.go`, `memory4_chat_write.go`, `context_mount.py`, `write_mount.py`. |
| Which turns? | Only `POST /api/v1/chat`. Tool, document and voice turns neither read nor write memory. |
| Who does a memory belong to? | **Nobody.** A record has a subject, not an owner. `person_id` in this repository is Kaliv's persona, never the user. |
| Who could use it? | Before section 2: with the flags on, **every paired device**. |
| Does the cloud get it? | No. Every record from chat is `private`, and a cloud target excludes those. |
| Can the user correct and forget? | Only through Agent 3's administration routes, which need Agent 3 switched on. |

## 2. Slice M1b-1: the per-device grant

The same model as the conversations grant (O1, #2541): one installation, one owner, and an explicit
grant per device, default deny. Person-bound records stay the long-term goal.

- **The grant** is the fixed name `personal_memory` (`store.SetPersonalMemoryGrant`). No device has it,
  and no other grant implies it.
- **Enforcement** (`memory4Allowed`): the device comes from the bearer token; the grant is read from the
  device store at the moment of use: before the turn, again before a fetched context is attached, and
  again before a finished turn is stored. A revoked grant, an unpaired device or a rotated token stops
  a turn that is under way.
- **Without it** the device gets the ordinary chat, with the exact request it sent. Nothing is read,
  nothing is stored, and the answer does not mention memory.
- **Not here:** a route to give the grant. It needs its own DC-L16 transition, as the conversations
  grant did. Until then no device can use personal memory, also with the flags on.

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
  plain and the encrypted store. Erasing an old version alone leaves the current one.
- **The files.** Both stores ask SQLite to overwrite erased text, and empty the write-ahead log after
  the erasure. An open reader can delay that last part, never the forget itself.
- **Said again.** The same statement in a later turn is remembered again. That is a new statement: each
  completed turn gets its own random `source_ref` and is sent once.
- **Not covered:** backups made before the forget (O4), the conversation itself (deleted on its own), and
  copies outside SQLite's files (the disk, the file system).

## 4. Open

- M1b-2: the grant's administration, with its DC-L16 record.
- M1c-2: inspect, correct and forget without Agent 3.
- M1d: Windows and Android on the same rig, then the physical run.
- **Owner decisions:** retention and backup (O4), and migration of anything real. Backups made before a
  forget still hold the text; what should happen to them is O4.

## 5. Evidence

Go: the real route table with a granted device, ungranted devices (no grant, other grants, near-miss
names), and a grant revoked, a device unpaired and a token rotated, each both while the context is
fetched and while the model answers. Mutants: 7 of 7 caught.

Forget: `tests/worker_memory_forget_chain.py`, both stores: a chain of three, a version that cannot be
erased (nothing is forgotten), a neighbour with its own history, an old version alone, an open reader.
Mutants: 6 of 6 caught. Not physical; nothing is activated.
