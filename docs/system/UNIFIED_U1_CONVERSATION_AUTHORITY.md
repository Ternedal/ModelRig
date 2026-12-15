# Unified U1 — the rig as conversation authority

**Status:** slice 1 implemented on a branch, default off; rev. 2 closes ChatGPT review 6346586328 (NO ACCEPT at `49464abf`, P1.1–P1.4 and §4); rev. 3 closes review 6347045898 (NO ACCEPT at `72ed1055`, P1.5–P1.6); rev. 4 closes review 6347780969 (NO ACCEPT at `60a3cc51`, rest of P1.5). Not merged, not activated, not physically verified.
**Tracking:** #2264 (Unified, priority 2), #2541 (G20-S1, journey J1), coordination #2275.
**Owner:** Claude (Unified Lead). Independent review: ChatGPT. Activation, physical acceptance and merge: Anders.

## 1. Problem (verified in code, #2541 G20 matrix)

Every client owns its conversations locally: Android `ChatDb`, desktop `DesktopChatDb`, VR `KalivConversation`. The rig has no conversation store; each turn is stateless and the client sends the history along. A conversation started on Windows therefore does not exist on Android. J1 ("the same conversation continues across devices") is impossible today, and J3/J6 depend on it.

## 2. Decision basis

Anders' Unified Lead brief of 15/12-2026 ("Etablér én serverautoritet for samtaler") answers #2541 decision D (G20-S1) with yes. This document does not decide anything beyond that. The open decisions in §7 are Anders'.

## 3. What slice 1 is

A backend-owned conversation store and API in Go (`backend/internal/conversations`, `backend/internal/httpapi/conversations.go`).

- **Switch:** `KALIV_CONVERSATIONS_API=1` exactly. Off, no route is mounted and the store directory is not created: the appliance is unchanged on disk and on the wire.
- **Location:** `MODELRIG_CONVERSATIONS_DIR`, default `conversations/` next to the device store.
- **Why the backend, not the worker:** the backend is the authenticated boundary and already knows the paired device. The worker is loopback-only and unauthenticated, so a store there would be readable by any local process and would need actor binding (#2265, still `legacy`) to know who wrote. No new cross-process trust is introduced.
- **Why no database:** the backend is dependency-free (no cgo, no module downloads). One append-only JSONL log per conversation matches the device store's trade-off and is inspectable.

### Identity, order and revisions
- Conversation id = the canonical lowercase UUID the clients already mint per conversation (#2475 `conversation.ref`), which the worker also accepts as `conversation_ref` for media jobs. Existing local conversations can therefore be uploaded without remapping ids.
- Every event has a contiguous `revision`; every message a contiguous `seq` assigned by the rig. Clients sync with `after_seq`. Order is the rig's, not a client clock's.
- Each message records the writing device (`device_id`) and time: provenance for later memory work (U2).

### Idempotency and conflicts
- `PUT /conversations/{id}` creates or returns the existing conversation (201/200).
- `POST /conversations/{id}/messages` carries a client-minted `client_message_id` (UUID). The same id with the same content returns the stored message (`200`, `replayed: true`) and writes nothing. The same id with different content is `409`. A retry after a lost reply can therefore never duplicate or silently change a message.
- Title changes require `base_revision`; a stale base is `409` with the current state.

### Durability (exact guarantee)
- **Process crash, every platform:** an acknowledged event is on disk in full. It is written in one call and the file is fsynced before the reply. A failed write is truncated back and the truncation fsynced; if either fails, the log is poisoned and never written again until the store is reopened.
- **Power loss, Linux:** as above, and the directory is fsynced after a log or the tombstone list is created and after a log is removed. On every start the store directory is created if missing and the whole ancestor chain, from the store directory up to the file-system root, is fsynced deepest first: whether an existing ancestor's entry is already durable cannot be known after an interrupted earlier start, and the root is the only boundary durable by construction. A failed sync fails start (Codex 4928730802, ChatGPT 6351965835 and 6352733992). A failed directory fsync fails the create or delete (a create is undone; a delete reports `purged: false`).
- **Power loss, Windows: not qualified.** Go cannot fsync a directory handle on Windows, so whether a newly created or removed file's directory entry survives a power cut rests on NTFS metadata journaling. No test here shows it. It is an open item for the physical rig, not a claim.
- `fileSync` and `dirSync` are the package's only fsync paths; tests observe them for every acknowledged step and pin that their defaults are the real `(*os.File).Sync` and directory sync.

### Recovery (never guesses)
- A log is read and every complete line validated **before** anything is changed.
- Only a torn tail behind a fully valid prefix is cut: bytes that are a strict prefix of a JSON value (`io.ErrUnexpectedEOF`). That shows the last event is incomplete, **not** that it was never acknowledged; it is the recovery rule of a non-activated prototype, not evidence of power-loss durability. The cut is fsynced.
- A whole event without its newline, garbage at the end, or any invalid complete line marks the conversation **unavailable**: listed, deletable, never written, id never reused, every byte left as it is.
- **Residual, stated:** if power loss destroys the end of the last, already acknowledged event, that one event is lost on the rig (its bytes are gone either way); the writing client still has it and can append it again.
- **Deletes are never undone by recovery.** A tombstone written before the log is removed. A damaged last tombstone line is honoured if it still names a conversation (the id is encoded first) and the list is rewritten atomically (temp file, fsync, rename, directory fsync). If it names none, the store refuses to open, because any id could be the deleted one. An interrupted delete is finished on next start and on every repeated DELETE; `purged` is true only when the log is gone and the directory synced.

### Budgets
| Budget | Default | Effect |
|---|---|---|
| one log | 64 MiB | further writes `507`; a larger log at start is not read (unavailable) |
| all logs | 1 GiB | further writes `507`; also bounds what start loads into memory |
| message page | 8 MiB content (always ≥ 1 message) and ≤ 500 messages | `has_more` |
| conversation list | ≤ 500 per page, cursor `next_cursor` | every conversation reachable |
| ids ever created (live + deleted) | 200 000 | creating `507`; deleting always works. Bounds the delete list (≈ 120 bytes per id on disk and a map entry in memory), since a deleted id is remembered forever and never reused. Lifting it needs a new representation of deleted ids. At start, a delete list larger than 512 bytes per allowed id is not read (the store refuses to open); duplicate lines delete nothing new |

When a failed write's undo also fails, or a log's size cannot be read, the budget is marked untrusted: every following write first recounts all logs (live, unavailable, deleted-but-not-removed) from disk and is refused (`503`) while any size cannot be read. A deleted log whose removal has not succeeded keeps its bytes in the store budget, also across a restart, until the removal is durable; every refused write first retries pending removals. Worst case in memory is therefore about 1 GiB of conversation data plus the bounded delete list, not the 47.7 TiB the count limits alone allowed. A conversation updated while a client pages moves to the front; the client finds it on its next pass from the start.

### Access
- Every route requires a paired, unrevoked device (`authMW`). Revocation takes effect on the next request.
- **Access scope is the installation:** every paired device of this rig sees every conversation. This is today's trust model (any paired device can already revoke any other). Responses state it as `"access_scope": "installation"`. A narrower policy is an open decision (§7).
- Roles accepted from clients: `user`, `assistant`. A client cannot store a `system` message.

### What it does not touch
- No route talks to the worker, Ollama or the cloud (tested: zero upstream hits). The #2248 rule (only the current message may go to the cloud) is unchanged.
- Chat turns, the clients and the worker are unchanged. Nothing calls the API yet.

## 4. API (schema `kaliv-conversation/v1`)

| Method | Path | Result |
|---|---|---|
| GET | `/api/v1/conversations?limit=&cursor=` | most recently updated first; `unavailable` marked; `next_cursor`, `has_more` |
| PUT | `/api/v1/conversations/{id}` | `{title, source, model}` → 201 created / 200 existing |
| GET | `/api/v1/conversations/{id}` | metadata |
| PATCH | `/api/v1/conversations/{id}` | `{title, base_revision}` → 200 / 409 + current |
| DELETE | `/api/v1/conversations/{id}` | 200 `{deleted, purged, already_deleted}` |
| GET | `/api/v1/conversations/{id}/messages?after_seq=&limit=` | `{messages, next_after_seq, has_more}` |
| POST | `/api/v1/conversations/{id}/messages` | `{client_message_id, role, content, media_jobs[]}` → 201 / 200 replay / 409 |

Errors: 400 invalid, 401 no device, 404 unknown, 409 conflict, 410 deleted, 413 too large, 503 unavailable or store not open, 507 limit.
Limits: content 256 KiB, title 200 characters, 32 media jobs, 20 000 messages per conversation, 10 000 conversations, page 500.

## 5. Evidence for slice 1 (rev. 2)

| Claim | Evidence | Kind |
|---|---|---|
| Windows→Android→Windows at the API, restart, revocation, no upstream traffic | `TestConversationJourneyWindowsToAndroid` | automated, simulated devices |
| Off unless exactly `1`; no directory created | `TestConversationRoutesAreOffUnlessTheSwitchIsExactlyOne` | automated |
| Unpaired and revoked devices refused on every route | `TestConversationRoutesRequireAPairedDevice`, journey step 8 | automated |
| Idempotent create/append, conflict refused, nothing written on replay | store + HTTP tests | automated |
| P1.1 repeated DELETE reports the real purge state | `TestRepeatedDeleteReportsTheRealPurgeState`, `TestDeleteIsNotPurgedUntilTheDirectoryIsSynced`, `TestConversationRepeatedDeleteOverHTTPIsHonest` | automated, fault injection |
| P1.2 prefix validated before any cut; ambiguous tails untouched; cut fsynced | `TestCorruptPrefixWithTornTailIsLeftUntouched`, `TestCompleteEventWithoutNewlineIsNotCut`, `TestCuttingATornTailIsSynced`, 9 corrupt-log forms | automated |
| P1.3 damaged tombstone never undoes a delete; unattributable one refuses to open | `TestDamagedTombstoneNeverUndoesADelete` (3 forms × 2 starts), `TestTombstoneThatNamesNoConversationRefusesToOpen` | automated |
| P1.4 every acknowledged step fsynced; rollback fsynced; dir-sync failures fail the operation | `TestEveryAcknowledgedWriteIsSynced`, `TestFailedWrite…`, `TestFailedCreate…`, `TestDefaultSyncSeamsAreTheRealOnes` | automated, fault injection |
| P1.5 unremoved deleted logs stay in the budget, across restart, freed only when removed | `TestFailedPurgesStayInTheBudget` | automated, fault injection |
| P1.5 rest: bytes left by a failed undo (append and create) plus a failed purge are counted before the next write; unknown sizes refuse writes until recounted | `TestBytesLeftByFailedUndoAreCountedBeforeTheNextWrite`, `TestUnknownSizeRefusesWritesUntilRecounted` | automated, fault injection |
| Store directory chain durable up to the root, also after an interrupted start | `TestOpenMakesTheStoreDirectoryChainDurable`, `TestInterruptedInitializationIsMadeDurableOnRetry` | automated, observed fsyncs |
| P1.6 ids bounded, delete list bounded, deletes always work, ids never reused across restart | `TestDeletedIDsAreBoundedAndNeverReused` | automated |
| Budgets and paging | `TestByteBudgets`, `TestMessagePageIsBoundedByBytes`, `TestListPagesThroughEveryConversation`, `TestConversationListPagesOverHTTP` | automated |
| Concurrent appends from two devices get unique contiguous seq | under `-race` | automated |
| File semantics on Windows | `test-windows-appliance` runs `./internal/conversations/` | CI on windows-latest, not the rig |

Mutation check: 59 deliberate faults (rev. 1's 21, the review findings re-introduced in 28 forms, sync defaults made no-ops, budgets and cursor removed); every one is caught.

**Not shown:** any physical device, real client, real power loss, or Windows power-loss durability.

## 6. The first complete Windows–Android journey (U5) and the slices to it

| Slice | Content | Depends on |
|---|---|---|
| **U1-S1** (this) | rig store + API, default off | — |
| U1-S2 | turns write to the authority: the backend appends the user message and the assistant reply under the turn's `conversation_id`, so no client has to post the reply | S1; owner decision O2 |
| U1-S3 | Android client: sync list/messages, offline queue with `client_message_id`, opt-in upload of local conversations | S1 |
| U1-S4 | desktop (Windows) client: same | S1 |
| U1-S5 | physical journey on the rig: steps 1–8 of the brief on Windows + Pixel, with disconnect/restart and a revoked device | S2–S4; Anders |

## 7. Open decisions for Anders

- **O1 — access scope.** Installation-wide (every paired device sees every conversation), an explicit per-device `conversations` grant (default deny, like `agent4:read`), or person-bound ownership. ChatGPT's review (6346586328) accepts installation scope only as a controlled pilot while the feature is off, and recommends the per-device grant before ordinary activation and person-bound authorization as the long-term goal. Claude agrees with that sequence: installation scope for the first physical journey, grant before activation.
- **O2 — where the assistant reply is recorded.** Recommendation: the backend records it at turn time (U1-S2), not the client, so a reply that reaches no client is still in the history.
- **O3 — migration of existing local conversations.** Recommendation: opt-in upload per device, never automatic, keeping the local ids.
- **O4 — retention and backup.** Deleting removes the log; backups of the data directory are outside this store. To be decided with U2 (person memory, G18).
