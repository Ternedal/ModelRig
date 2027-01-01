# Unified U1 — the rig as conversation authority

**31 December 2026.** The conversation store and client paths below are on
[main at this checkpoint](https://github.com/Ternedal/ModelRig/tree/d28ac93b66c051c6021c324c745e19fb139a95f4).
The API remains off by default. [Physical acceptance](https://github.com/Ternedal/ModelRig/issues/2264#issuecomment-8235593237) still requires
the Windows and Android handover. Conversation access is distinct from
[personal memory](UNIFIED_U2_PERSONAL_MEMORY.md). See sections 25 and 26 for
deletion limits with older apps and new pairings.

**Original slice 1 review history.** Implemented on a branch, default off. Rev. 2 closes ChatGPT review 6346586328 (NO ACCEPT at `49464abf`, P1.1–P1.4 and §4); rev. 3 closes review 6347045898 (NO ACCEPT at `72ed1055`, P1.5–P1.6); rev. 4 closes review 6347780969 (NO ACCEPT at `60a3cc51`, rest of P1.5). This was the pre-merge review.
**Tracking:** #2264 (Unified, priority 2), #2541 (G20-S1, journey J1), coordination #2275.
**Owner:** Claude (Unified Lead). Independent review: ChatGPT. Activation, physical acceptance and merge: Anders.

## 1. Starting point before U1 (#2541 G20 matrix)

Before U1 every client owned its conversations locally. The stores were Android `ChatDb`, desktop `DesktopChatDb`, VR `KalivConversation`. The rig had no conversation store. Clients sent history with each turn. Continuing a Windows conversation on Android (J1) therefore needed a new server path, also required for J3 and J6.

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

### One writer per directory (added in U1-S2, ChatGPT P2.2/P2.3 on #2603)

**Between processes.** `Open` takes an exclusive operating-system lock before anything in the directory is read or changed (`owner.go`): on Unix a non-blocking `flock` on the directory itself (no lock file that could be deleted under a running owner), on Windows `<dir>/.owner.lock` opened with no sharing (it cannot be opened, replaced or deleted while held). Another process on the same directory (for example a second backend with the same `MODELRIG_CONVERSATIONS_DIR` on another port) gets `ErrStoreInUse`; its conversation routes then answer 503. The lock ends with the process however it ends, a hard kill included, so no stale file keeps the store closed. Platforms with neither lock refuse to open the store.

**Within a process.** One open `Store` per directory. A second `Open` of a directory that is open, or still opening, is refused with `ErrStoreInUse` before it reads anything, so no second index, recovery or turn claim can exist beside the first (ChatGPT P2.2a/b on #2603; an earlier automatic takeover was dropped for this). `Close` first refuses new chat turns and waits for the turns in progress (`BeginTurn`, held by every recorded turn from its claim to its reply append) to end, so ownership is never released in the middle of a model call (ChatGPT P2.2b on #2603); then it retires the store (every later call fails with `ErrUnavailable`, nothing is written) and releases the OS lock, so the directory can be opened again or removed (needed on Windows); closing an old store again after a reopen does not touch the new store's lock. A store that fails to open closes itself. The backend opens the store once, in `main`; tests that simulate a restart close the store first, as a process exit would. On Unix, the lock does not stop someone from renaming the whole directory and putting another in its place; that is outside what the store defends against.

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
- **Access scope (O1, implemented in §12):** by default a paired device needs the explicit per-device `conversations` grant (default deny); without it every route and a recorded chat turn answer `403` with reason `conversations_grant_required`. Installation scope (every paired device sees every conversation) is the controlled pilot, only on the exact opt-in `KALIV_CONVERSATIONS_SCOPE=installation`. Responses state the scope in force as `"access_scope": "device_grant"` or `"installation"`.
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
| **U1-S1** | rig store + API, default off. Merged (#2600, `76bce22a`); rig smoke 34/34 on Windows 15/12 (two hard kills) | — |
| **U1-S2** | turns write to the authority on `POST /api/v1/chat` (section 8) | S1; O2 (decided) |
| U1-S2b | the same for `/tools/chat`, `/rag/chat` and `/voice/converse` (worker-forwarded, other stream formats); chosen as the next slice by Anders 17/12 (#2541 comment 7812736026), in three parts: **S2b-1** document chat (section 13), **S2b-2** tools including the confirmation card (section 14), **S2b-3** voice (section 15) | S2 |
| **U1-S3a** | Android writes to the authority: rig turns recorded by the rig, cloud turns written afterwards (section 9) | S2; O5, O6 (decided) |
| **U1-S3b** | Android reads from the authority: conversations and messages another device wrote appear (section 10) | S3a |
| U1-S3c | deletes and renames from the rig; a retry after a restart reusing the saved client id; a conversation list that marks where a conversation lives. **S3c-1** (Android): deletions, as Anders chose 17/12 (#2541 comment 7812736026), section 16 | S3b |
| **U1-S4** | the Windows desktop writes to and reads from the authority, as Android does (section 11) | S2, S3 |
| U1-S3 | Android client: sync list/messages, offline queue with `client_message_id`, opt-in upload of local conversations | S1 |
| U1-S4 | desktop (Windows) client: same | S1 |
| U1-S5 | physical journey on the rig: steps 1–8 of the brief on Windows + Pixel, with disconnect/restart and a revoked device | S2–S4; Anders |

## 7. Owner decisions

- **O1 — access scope: decided** (Anders 15/12, #2541 comment 7750016151). Installation scope only as a controlled pilot while `KALIV_CONVERSATIONS_API` is off by default; an explicit per-device `conversations` grant (default deny, like `agent4:read`) before ordinary activation; person-bound authorization as the long-term goal (with U2). Accepted pilot downside: one compromised paired device sees every conversation.
- **O2 — where the assistant reply is recorded: decided** (same comment). The rig records it at turn time (U1-S2), not the client.
- **O5 — cloud turns: decided** (Anders 16/12, #2541 comment 7765294391). A turn the cloud answered (the explicit cloud route, or the opt-in fallback) is written to the rig's authority by the client afterwards: the user message and the reply, to the rig only. The cloud still gets only the current message (#2248).
- **O6 — activation on the clients: decided** (same comment). A client uses the rig's conversations when the rig answers the conversation API; no app setting. The rig switch is the one gate; O1's per-device grant still comes before ordinary activation.
- **O3 — migration of existing local conversations: open.** Recommendation: opt-in upload per device, never automatic, keeping the local ids.
- **O4 — retention and backup: decided (Anders, 29/12, #2541 comment 8186843524).** The conversations are in the rig's backup, and a backup that holds any is deleted after 30 days. Deleting removes the log; a restore does not bring it back on a rig that knows of the delete, nor if the backup does (`scripts/BACKUP.md`).

## 8. Slice 2: the rig records a chat turn (O2)

**Opt-in per request.** `POST /api/v1/chat` records a turn only when the client sends exactly one `X-Kaliv-Conversation-ID` and one `X-Kaliv-Client-Message-ID` (lowercase UUIDs; the conversation created before with `PUT`). Without both headers the route is the existing chat path, unchanged. A client sends them only after it has seen the conversation API answer (S3/S4).

**Order, and fail-closed before the model.** All of this happens before anything is sent to a model, and a refusal sends nothing:

1. Headers missing one, repeated, or not lowercase UUIDs: 400. No authenticated device: 401. No store (switch off or store failed to open): 503.
2. The body must have one unambiguous final user message: one JSON object, no duplicate keys, no key that differs from `messages`, `role` or `content` only in case (Go's decoder, and so Ollama, folds case), no trailing data, final message `role` `user`, `content` a non-blank string. Otherwise 400 `unrecordable_turn`. What is recorded is exactly the text the model reads.
3. Unknown conversation 404, deleted 410, unavailable log 503, over a budget 507: the store's own answers.
4. A new client id: the user message is appended (fsynced) first. The response carries `X-Kaliv-Conversation-User-Seq`.
5. One attempt per turn at a time: the attempt claims (store, conversation, user client id) before the lookup and holds it through the model call and the reply append, released however it ends. An overlapping attempt of the same turn gets 409 `turn_in_progress` without a model call (Codex P2 / ChatGPT review on #2603). The claim is process-local, which is enough because a second process cannot open the same store (section 3, one writer per directory). Other turns in the same conversation are not held back.
6. A known client id with other text: 409 (idempotency). With the same text and a recorded reply: 409 `turn_already_recorded` with `user_seq` and `assistant_seq`; the model is not called again. With the same text and no reply (the earlier attempt failed): the turn runs again without a second user message.

**The reply.** The response passes through unchanged. It is recorded only if it was 2xx and a complete Ollama chat response (NDJSON frames or one `stream:false` object) ending in exactly one `done:true` frame, with no error frame, only `assistant` messages, nothing after the final frame, and non-blank text up to 256 KiB. It is recorded under a client id derived from the user message's (SHA-256 of a fixed label and that id, as a version-8 UUID), so a retry can never add a second reply, and a client cannot pick it. `device_id` on the reply is the device that ran the turn.

**What it does not change.** The model request: the body is forwarded as received and the two headers are not forwarded (the proxy copies only its fixed header set); tests compare the upstream body byte for byte and check the headers are absent. Nothing is read from the store into any prompt, so the #2248 rule (the cloud gets only the current message) is untouched; a client's explicit cloud route does not pass through the rig and is not recorded by S2.

**Known limits (accepted for S2).**
- A failed, refused or cut-off turn leaves the user message unanswered in the history (the retry fills it). If the client disconnects mid-stream, the proxy stops the model call, so there is no complete reply to record; the rig does not continue a turn on its own.
- If the reply cannot be appended after it reached the client (disk full, budget), it is only logged (without its text); the client sees the gap when it syncs.
- Two devices running turns in the same conversation at the same moment can interleave (user A, user B, reply A, reply B); each reply is still bound to its user message by its derived id.
- Media in the user message (`images`) is not recorded; only the text is.

**Evidence for slice 2 (local and CI, not physical).** `conversation_turn_test.go`: journey with restart and the upstream byte comparison; no stored history reaches a second turn; plain chat unchanged; `stream:false`; retry of a completed turn refused without a model call; a lost reply in eight forms (model error, error status with valid frames, no final frame, error frame after text, not NDJSON, a frame after the final one, wrong role, blank reply) leaves the user message alone and the retry records exactly one reply; seventeen refusals before the model with zero model calls and no history change; repeated header; no store; the derived id. `store_test.go`: `MessageByClientID` reads only. Overlapping attempts of a new turn and of an unanswered turn run the model once and record the reply that was delivered; another turn in the same conversation is not held back; an attempt held right before its lookup, and one held right after its reply append, still blocks an overlapping attempt (test hook `conversationTurnStage` at the claim's first and last step, nil in the product). All deterministic, also under `-race`. `owner_test.go` (the test binary re-run as a second process): a second process is refused and changes nothing; a hard-killed or exited owner frees the store; removing the lock file does not free it; a second `Open` in the process is refused, also while the first is still initialising (held inside its load) and when two race for a fresh directory; a closed store refuses every call and writes nothing; closing an old store again after a reopen keeps the new store's lock; `BeginTurn` is refused after `Close`; `TestCloseWaitsForTheTurnInProgress` (HTTP): `Close` during a model call does not return, a second `Open` is refused and new turns get 503 without a model call until the turn in progress has recorded its reply, then the directory opens again; `Close` frees the directory for another process and for removal; a failed `Open` holds nothing. All store tests close their stores before their directory is removed. Runs on Linux here; on Windows only in CI (appliance job). Mutation check: 21 deliberate faults in `conversation_turn.go` caught, plus: the claim moved after the hook before the lookup (two placements), released before the reply append or before the hook after it; and in the store: `Close` releasing another store's lock or none, not marking closed, not waiting for turns, not refusing new turns while closing, a turn ending before its reply append, each closed-store check, and no release after a failed `Open` — all caught. Removing the in-process refusal is not caught by itself: the OS lock then refuses the second `Open` (a `flock` per open file on Unix, a no-share handle on Windows), so that check is defence in depth.

## 9. Slice 3a: Android writes to the authority (O5, O6)

**When.** Before a plain rig chat turn (not tools, not document chat: those are U1-S2b), the app asks the rig `GET /api/v1/conversations?limit=1`. Only a 200 means the rig keeps conversations (O6). 404 (switch off), 503, 401 or no answer: nothing is recorded and the chat works as before. An image-only turn (no text) and a conversation without a rig id are not recorded either.

**A rig turn** (`ConversationRecording.forRigTurn`). The app makes sure the conversation exists (`PUT`, idempotent; the local `conversation.ref` UUID from #2475 is its id; the title is cleaned to what the rig accepts) and sends the turn with the two U1-S2 headers; the rig records both messages. Once the rig keeps conversations the app fails closed: a conversation deleted on the rig (410) or one the rig will not create stops the turn with the app's own sentence.

**One shared turn (rev. 2 after ChatGPT P2.3/P2.5 on #2610).** Send and retry run the same orchestration (`RecordedRigTurn.run`): binding check, recording decision, rig chat, opt-in fallback. The rig's address and token are read once when the turn starts and used for the probe, the create, the chat and the background write, whatever the settings do meanwhile.

**Bound to one rig.** A conversation is bound to the rig it was first recorded on (`conversation.rig_key`, a hash of the rig token, never the token). A conversation bound to another rig is **not sent to this rig at all**, and not to the cloud: the turn stops with the app's own sentence (`conversation_other_rig`) before any request, whatever this rig's probe would answer. The tools route, which also sends the history, goes through the same pinned rig (`RecordedRigTurn.tools`: its reachability probe and its tools call use the turn's `Target`, never the settings read again) and the same binding check; RAG (only the current question) uses the pinned rig too. An unbound local conversation is unchanged (O6): it binds on its first recorded turn. If this rig keeps conversations but the conversation cannot be bound to it (another rig won the binding meanwhile, or the row is gone), the turn stops with the same sentence: it is never sent unrecorded instead (rev. 3, P2.5a.2). The binding is read again after the preflight, right before the chat, so a binding that changed while the probe ran is caught too. Residual: between that last read and the request leaving, a concurrent sync could still bind the conversation elsewhere; this window holds no network call and is not closed by a lock. No implicit migration between rigs. A cloud turn the user chose explicitly sends only the current message (#2248), as before.

**Stop is sticky for the turn.** The Stop object exists from the moment the turn starts (before the phone has even saved the message). Every call the turn registers after Stop is cancelled before it is sent, including the cloud+tools reachability probe (`quickHealth`), and the gaps between calls (after the probe, during the binding, after the create, before the fallback's cloud call, before and after the tools probe) are checked. No request of the turn goes to the rig or the cloud after Stop. Boundary: the O5 background write of a turn the cloud has **already completed** is a separate persistence step after the answer; Stop does not reach it, and it is not a request of the running turn.

**Refusals are the rig's decision (rev. 2 after P2.4a/b).** With the two headers set, every way a recorded turn can end before the first reply byte is typed and **never answered by the cloud fallback**: 409 (`turn_already_recorded`, `turn_in_progress`, any other or no reason), 400 and 413, 401/403, 404/503 (store unavailable), 507 (budget), any other 4xx, and, as `conversation_uncertain`, every 5xx (no machine-readable signal says a 5xx left the turn unanswered and unrecorded: a failed journal write before the model is a 500 too), a broken connection, an empty or cut 200 stream and an error event. The egress refusal (#2576) keeps its own type. Each is shown as the app's own sentence chosen by reason code (`textFor`); nothing from the rig's body is shown, an unknown code gets the generic sentence. An unrecorded turn keeps its old errors and its fallback. Consequence accepted: while the rig keeps conversations, a rig that answers 5xx on a recorded turn is not covered by the cloud fallback; a rig that is down (the probe fails) still is.

**A cloud turn** (`ConversationRecording.recordCloudTurn`, O5). After the cloud answered (explicit cloud, or the fallback), the app writes the user message and the reply to the rig in the background, the reply under the id the rig itself would give it (`ConversationClient.replyMessageId`, the same SHA-256 derivation as `conversation_turn.go`, pinned by a shared test vector). A user message the rig already recorded in a failed rig attempt is a replay, not a copy. If writing fails, the answer stays on the phone; nothing is retried in S3a.

**Retry (rev. after P2.3).** The user message's client id lives on the message on screen, so retrying a failed turn names the same message and the rig does not record it twice. The retry sends only what came before the retried bubble, ending with its question (`TurnHistory.forRetry`), never a later turn; if the last message is not that question, nothing is sent. The id is saved with the message (`message.client_id`) but **not restored onto the screen when a conversation is reopened**: after a reopen or restart, a retry of an older failed message gets a new id, and the rig records it as a new message (S3c).

**Unchanged.** The model request (headers only; the body byte for byte), what goes to the cloud (#2248), tools and document chat, and the local database, which still keeps every message on the phone.

**Evidence (local JVM tests, not physical).** `ConversationClientTest`: the reply id equals the Go derivation for a shared vector; availability per status; the `PUT`/`POST` shapes; 410 and other failures; a recorded turn carries the two headers and the same body as an unrecorded one; each refusal is typed with the app's text and no server text; an unrecorded turn keeps its old errors; titles and labels are cleaned to what the rig accepts. `ConversationRecordingTest`: a rig without conversations records nothing; image-only and unknown-ref turns are not even probed; a rig turn ensures then names; a conversation that cannot be kept stops the turn; a cloud turn is written user-first with the derived reply id; a cloud turn that cannot be written reports false; a refused recorded turn never reaches the cloud (five refusals, cloud request count 0). The app wiring in `AppUi.kt` is not covered by a unit test.

## 10. Slice 3b: Android reads from the authority

**When.** Each time the conversation list opens, in the background (`ConversationsScreen`), and only while the rig keeps conversations (O6). A failure leaves the list as it is.

**What** (`ConversationSync.pull`). Pull only, into the phone's own database, which stays what the screen shows. For each rig conversation newer than what the phone has taken (`conversation.rig_seq`, added in place like `ref`, no version bump): a conversation the phone does not have is created under the same id (`conversation.ref`); messages after `rig_seq` are added in order, except those whose **client id** the conversation already holds (`message.client_id`, also added in place). The phone saves its own user messages with their client id and its replies with the derived reply id, so nothing it sent comes back twice, and a reply the rig recorded but the phone never received (a cut-off stream; the retry then gets `turn_already_recorded`) does arrive. `rig_seq` moves forward only, in the same transaction as the messages. A conversation deleted between list and read is skipped.

**The rig wins (rev. after P2.1/P2.2).** A reply the phone saved incomplete (stopped, or cut off with an error) is saved `provisional`; the rig's reply under the same id replaces it, and so does the rig's text where the phone's differs (compared after the same display cleaning the chat applies). Each page is applied in one transaction under the database's write lock, re-reading inside it: a message is inserted only if its id is not there, an insert that fails aborts the page and `rig_seq` with it, and unique indexes (`message(conv_id, client_id)`, `conversation(ref)`, partial, made best-effort on an existing file) back it. One pull runs at a time. A media-only message (no text, image/video jobs) is kept with its jobs. One media job is shown once per conversation (#2475), whichever of a restore and a pull wrote first: a restore row (assistant, no text, no client id) that shows the message's job is adopted under the rig's id; a row with its own words and no id (an older app) is never adopted, it keeps its text and the rig's message is added beside it without the job it already shows; a job another row already shows is not added again; the same message with other or more refs gets the rig's added and keeps its local ones, in both orders: a pull first and the phone's own save of the same id later adds the save's new refs to the row and keeps the rig's text and complete state. Only the assistant's text is compared in its displayed (cleaned) form; the user's own words are kept exactly as the rig holds them. A conversation bound to another rig is left untouched and its cursor is not moved.

**The whole list (rev. after Codex P2 on #2613, same as the desktop).** The conversation list is walked to its end on every pull (`ConversationSync.pull`): its cursor is not kept, so the earlier cap of 50 list pages (5 000 conversations at 100 a page) left the rest of a store of up to 10 000 unreachable. `maxPages` now bounds only the message pages per conversation (the rest comes next time from `rig_seq`); a repeated cursor or a 10 000-page guard (`maxListPages`) ends the walk. Tests: 60 list pages taken in one pull; a repeated cursor ends it; a rig handing out new cursors forever is stopped by the guard (`maxListPages = 7` → probe + 7 pages).

**Known limits (S3c).** Nothing local is deleted or renamed from the rig. Messages from another device are added after the phone's own, by arrival, not interleaved by time. A conversation started on this phone before the switch was on, and not yet sent to the rig, stays local. The previous app version (schema 3) still opens and writes the file; it does not know `provisional` or `rig_key` and writes them as their defaults.

**Evidence (local JVM tests; the database test runs in CI only, Robolectric could not be downloaded here).** `ConversationSyncTest` (MockWebServer rig, two-message pages; the phone's database is a fake with ChatDb's rules): once, no doubles, provisional and differing replies replaced once, display form for the reply only and the user's words untouched, a failed page read again, media-only taken, four concurrent pulls, another rig's conversation left alone, no sync without the rig, deleted meanwhile skipped. `RecordedRigTurnTest` (the shared turn, read off the wire): Stop before any call, after the probe, while the create is held, after the create and before the fallback's cloud call: no chat and no cloud request; another rig's conversation: zero requests for probe 200, 404 and a dropped connection; a binding lost during the preflight (probe 200, bind fails) and one changed during an off probe stop the turn with no chat or cloud; a conversation gone meanwhile sends nothing; the tools route sends only to the pinned rig, nothing for a conversation bound elsewhere, nothing after a Stop before or during its probe; a retry of an older message sends that message as the body's last user message, under its client id, and as the cloud's current message. `ConversationRecordingTest`: 14 authority answers and 9 ambiguous ends (5xx incl. "conversation write failed", empty/cut/error 200 streams) on a recorded turn never reach the cloud; the egress refusal keeps its type; unrecorded turns still fall back. `SafeErrorTextTest`: wording by reason code only. `ConversationSyncPersistenceTest` (Robolectric, real ChatDb): kept once, save after sync not a second row, provisional replaced, media-only kept, restore-then-pull and pull-then-restore show a job once, other refs merged, a failed second insert (SQLite trigger) rolls back the page and the cursor and the page then applies, concurrent applies and saves give one row per id with no worker failing, a row with its own words is not adopted (both texts kept, the job once), a local save after the pull adds its refs and keeps the rig's text and state, a local save before the pull keeps its refs under the rig's text, another rig refused, the old writer works, schema version pinned at 3. The screen wiring in `AppUi.kt` is not covered by a UI test.

## 11. Slice 4: the Windows desktop (writes and reads)

The same rules as Android after its review on #2610 (sections 9 and 10), on the desktop's own clients (`desktop/.../net/ConversationClient.kt`, `ConversationAuthority.kt`, `DesktopChatDb`):

- **Only against the rig.** The desktop's local source can be a plain Ollama (`/api/chat`) or the rig's backend (`/api/v1/chat`). Recording and sync apply only to the rig (`localPath == /api/v1/chat`) and only while it keeps conversations (O6). A plain Ollama is not even probed.
- **One rig per conversation.** The turn's settings are read once (`KalivChatTurnConfig`); the normal chat turn runs through one shared function (`DesktopChatTurn.run`). A conversation is bound to the rig it was first recorded on (`conversation.rig_key`, a hash of the device token). The turn's rig is route-aware (rev. after ChatGPT P2.2 on #2613): only a local source that is the rig (`/api/v1/chat`) is a rig at all; a direct Ollama has no rig key, whatever token the settings keep, so a rig-bound conversation is not sent there, nor to the cloud. `ConversationRecording.prepareTurn` checks the binding before anything is sent, records the turn if the rig keeps conversations, and checks the binding again right before the chat; a conversation bound to another rig, one that cannot be bound while this rig keeps conversations, or one that is gone is not sent (`conversation_other_rig` / `conversation_refused`), not to the model and not to the cloud. The tools route, which also sends the history, checks the binding too. The same residual window as Android (a concurrent sync between the last read and the request) applies.
- **Writes.** A normal chat turn the rig runs carries the two U1-S2 headers (`ChatRouter(localRecord = ...)` passes them to the local source only; the cloud source never gets them). A turn the cloud answered (cloud preferred, or the opt-in fallback) is written to the rig afterwards (O5), user first, the reply under the derived id, only for a conversation that is this rig's. Every way a recorded turn can end before its first reply byte is typed and ends the turn without the cloud: the authority's reasons, any other 4xx, every 5xx, a request that cannot be built or sent, and a broken, empty, cut or error stream (`conversation_uncertain`). A recorded turn is a success only with a non-blank reply (the rig records no blank one): `done=true` without one is uncertain too (rev. after P2.3). The chat shows each refusal by its type (`ChatErrorText`): the app's sentence for the reason, the fixed sentence for a deleted conversation, never the exception's or the server's text (rev. after P2.4). The egress refusal keeps its type. An unrecorded turn keeps its fallback. Tools and document chat are not recorded (U1-S2b).
- **One connection, one lock.** The desktop database is one JDBC connection for the app's lifetime. Every use of it -- reads, writes, settings, close -- runs under the database's one reentrant lock, so nothing runs inside a sync transaction, is rolled back with it, or reads its uncommitted rows (rev. after P2.1). The lock is never held over the network. Every write of a sync page checks its row count.
- **Provenance (rev. after ChatGPT review 6388292107 on #2613).** A conversation is created on the rig by the route that actually answers the turn that creates it, as the desktop's own provenance contract says (`ChatConversationProvenance`: the source that delivered the answer). The rig's preflight (probe, binding, create) runs only when the local source is about to be tried (`ChatRouter(localRecordFor = ...)`): local first, the rig answers → `rig` with the local model; cloud first, the cloud answers → nothing is created or sent on the rig during the turn, and O5 creates it afterwards as `cloud` with the cloud model; cloud first, the cloud fails or no cloud key → the preflight runs then and creates it as `rig`. The binding is checked before anything, the cloud included. The authority's check is kept apart from the creation (rev. after review 6388492104): cloud first, before the cloud is asked, `ConversationRecording.validateTurn` checks the binding and -- when the local source is the rig and it keeps conversations -- reads the conversation (`GET`, read-only, nothing created or bound): deleted on the rig (`410`) ends the turn as `ConversationGoneException`, any answer but `200`/`404` (or none) as `conversation_store_unavailable`; then the local binding is made (`bind`; it cannot be made → `conversation_other_rig`, a failure → `conversation_refused`) and read once more (rev. after review 6388845975). When the rig keeps no conversations for this device (probe not `200`), nothing is bound, but the binding is still read once more after the probe (rev. after review 6389671763). So a conversation the rig deleted or cannot answer for, or one that cannot be bound to this rig, is not sent to the cloud either, as before the deferral; only the rig-side create waits. Residual window, accepted in review 6388845975: a conversation deleted on the rig after this read and before the cloud call can still be answered by the cloud; the rig refuses to recreate it, so O5 writes nothing and the next turn is refused as deleted. The preflight stays fail-closed wherever it runs: its refusal, or anything else it throws, ends the turn as the rig's refusal, and no other source is tried. The rig keeps the metadata of the turn that created the conversation (the store does not update it later); the desktop's own list shows the latest answering source.
- **Reads.** Opening the conversation panel pulls in the background (one pull at a time) into the desktop's database. The conversation list is walked to its end every time (the list cursor is not kept, so a capped walk never reached conversations past the cap; Codex P2 on #2613); only a repeated cursor or a 10 000-page guard ends it early. Each page is applied in one transaction under the database's write lock: deduped by client id, the rig's text replacing a provisional (interrupted) or different local copy, media reconciled as on Android (a restore row with no text and no id is adopted; a row with its own words never is; a job is shown once; refs merged in both orders), `rig_seq` moved with it or not at all. Unique partial indexes back it.
- **Not on the desktop.** The desktop chat has no Stop button and no retry of an earlier message, so Android's sticky Stop and retry prefix have no counterpart here. No emoji cleaning, so text is compared as is.

**Evidence (desktop JVM tests; not physical).** `ConversationAuthorityClientTest` (22, real HTTP servers for rig and cloud): reply id equals the Go derivation; a recorded turn carries the headers and the same body; 15 answers to a recorded turn reach the cloud zero times and show no server text, and each status gives its exact reason (409 with and without reason, 400, 413, 401, 403, 404, 503, 507, 500, 502; 410 Gone; egress 403 keeps its type); ambiguous streams and terminal streams without a reply (done only, empty, whitespace) are uncertain, cloud zero; a request that cannot be built (bad host) or sent (nothing listening) is uncertain, cloud zero; cloud first then a recorded refusal tries the cloud exactly once, the cloud sees neither header and the rig both; unrecorded turns still fall back; the shared turn: a rig-bound conversation with the token kept and the source switched to a direct Ollama sends nothing to it or the cloud (both route orders), an unbound one on a direct Ollama works with no probe, a rig-bound one on its rig is recorded; recording follows the rig; another rig's, an unbindable and a gone conversation are refused; O5 user first and not for another rig; two held pulls never apply concurrently; media-only taken; another rig's left alone; the chat's text for every reason, an unknown one and raw text. `DesktopConversationSyncDbTest` (13, real SQLite): kept once, own save after sync not a second row, provisional replaced (also with the same text), a different complete local copy gives way, another rig and a gone conversation refused, media in both orders, own-words row not adopted, refs merged, RAISE(ABORT) and RAISE(IGNORE) on an insert and IGNORE on an update roll back the page and the cursor, concurrent applies and saves give one row per id, the unique indexes hold (empty and null ids free), and -- with the sync held open by a test seam -- a new conversation, a rename, a route change and a setting wait for it, survive its rollback, and read no rolled-back row (fails if `newConversation` loses the lock). Desktop suite 696/696 locally.

## 12. O1: the per-device `conversations` grant

Owner decision O1 (#2541) says installation scope only as a pilot, and an explicit per-device grant, default deny, before ordinary activation. Anders chose on 17/12 (in this session): administer it like `agent4:read`, and make the grant the default once the API is on.

- **The grant.** A fixed, code-defined grant `conversations` on the paired device (`store.SetConversationsGrant`, the same persisted, idempotent, fail-closed mechanism as `agent4:read`, now through one shared `setFixedGrant`). It is absent for every device, including ones paired before it existed. The two grants are independent.
- **Enforcement.** Every conversation route (`conversationCaller`) and a recorded chat turn (`recordedChatTurn`, before its body is read and before any model call) require it, unless `KALIV_CONVERSATIONS_SCOPE` is exactly `installation`. Any other value, including `Installation`, ` installation`, `1` or `all`, is the grant. Without it: `403 {"reason":"conversations_grant_required"}`, nothing about any conversation in the answer, nothing stored, nothing sent. An unrecorded chat turn from the same device is unchanged.
- **Administration.** `PUT` / `DELETE /api/v1/admin/devices/{id}/grants/conversations`, mounted only on the exact opt-in `KALIV_CONVERSATIONS_GRANT_ADMIN=1`, loopback callers only, `X-Admin-Key` against `MODELRIG_ADMIN_KEY` (constant time), never Bearer (a device must not grant itself), every attempt audited (`audit=conversations_grant`). Registered from `conversations.go` (the sealed `server.go` is unchanged) and independent of `KALIV_CONVERSATIONS_API`, so devices can be granted before the authority is switched on. Recorded as its own DC-L16 transition, `docs/devcontrol/dc-l16/conversation-grant-admin-route-transition.json` (Anders' choice, #2541 comment 7800363179): two non-Bearer routes, the exact opt-in, loopback, the separate key, `server.go` blob unchanged; the product-integration contract requires the record once the administration exists in code and pins the exact normalized source (sha256) of `registerConversationRoutes`, the handler and the loopback, client-IP and key helpers, so an added route (`Handle` or `HandleFunc`, here or delegated elsewhere), a widened opt-in or a weakened guard fails it (rev. after review 6394204663; each of those mutants checked). The five hashes are fixed in the contract itself, not read from the record, so changing a guard together with the record's hash still fails; and every non-test `httpapi` file, the two O1 files included, may hold the handler name only for its one definition and the two pinned registrations, and the route path only in those two registrations (rev. after review 6394605397).
- **Clients (no client change).** Android and the desktop already treat any probe answer but `200` as "not available" (`403` maps to `UNAVAILABLE`; read in code, no dedicated client test): no recording, no sync, the turn goes unrecorded as before U1. A recorded turn that is refused this way is a typed refusal, never the cloud's (§9, §11).
- **Pilot after this change.** A rig with `KALIV_CONVERSATIONS_API=1` and no scope setting now refuses devices without the grant. To keep the pilot as it was, set `KALIV_CONVERSATIONS_SCOPE=installation`; or grant the pilot devices (below).

Granting on the rig (PowerShell, on the rig itself; the backend needs `KALIV_CONVERSATIONS_GRANT_ADMIN=1` and `MODELRIG_ADMIN_KEY` set when it starts):

```powershell
$h = @{ 'X-Admin-Key' = $env:MODELRIG_ADMIN_KEY }
Invoke-RestMethod -Method Put -Uri "http://127.0.0.1:8080/api/v1/admin/devices/<device-id>/grants/conversations" -Headers $h
```

Revoking is the same with `-Method Delete`.

**Evidence (Go tests; not physical).** `internal/store`: grant, idempotent re-grant, persisted across reopen, independent of `agent4:read`, revoke removes only its own grant, unknown device, persistence failure rolls back. `internal/httpapi`: without the grant all eight conversation requests (list, create, create another, get, patch, delete, read messages, append) are `403 conversations_grant_required`, leak no title or content and change nothing; granting opens and revoking shuts at once; zero worker hits. The installation scope only on the exact value (seven near-miss values stay the grant) and reported as `access_scope`. A recorded turn without the grant: `403`, zero model calls, nothing recorded; an unrecorded turn from the same device still works. Administration: no route with the flag off; a device's own Bearer, a remote caller and a wrong key are refused; grant, idempotent re-grant (`::1`), unknown device `404`, revoke, an unconfigured key `503`; the audit lines. A device holding only `agent4:read` is refused everywhere; the refusal comes before the body is read (counted) and is exactly its two fields; title, revision, history unchanged; the installation pilot lets an ungranted device record a turn. Store: revocation durable across reopen, a failed revoke keeps the grant in memory and on disk, the grants independent both ways. Administration: no route for seven near-miss flag values, both methods refused the same way, a change that cannot be persisted is `503`, audited and leaves the grant. An ungranted device gets byte-identical refusals for an existing, a missing and a deleted conversation on every route and a recorded turn, and history and metadata are unchanged byte for byte; refused administration requests leave the grant exactly as it was right after each request (present before a refused revoke), each with its own audit reason, also for a remote caller sending loopback forwarding headers and for an unconfigured key; a failed grant or revoke restores the exact grant list in memory and on disk; a second revoke is a no-op. Mutation checks (each fails a test): removing either enforcement point; `agent4:read` implying access; no pilot exception for recorded turns; reading the body before refusing; extra fields in the refusal; any non-empty admin flag. Backend suite green locally; `ACTIVATION_READINESS.md` regenerated (two new entries, both default off/unset).

## 13. Slice 2b-1: the rig records a document-chat turn

**Same turn, other route.** `POST /api/v1/rag/chat` with the two U1-S2 headers is recorded exactly as a chat turn (section 8): the same order, the same claim, the same grant (O1, before the body is read), the same idempotency and the same derived reply id. Without the headers the route is the existing worker forward, unchanged. The code is one `recordedTurn` with a per-route `recordedTurnKind` (body limit, how the user text is read, the stream observer, the unchanged handler that runs the turn); `/api/v1/chat` uses the chat kind and behaves as before.

**The user text.** The worker reads `QueryReq.query`. The body must be one JSON object, no duplicate keys, no key that is `query` only case-insensitively, no trailing data, `query` a non-blank string; otherwise `400 unrecordable_turn` before the worker is reached. The body is forwarded byte for byte, and at most 1 MiB is accepted on the recorded path. The other fields (`top_k`, `source`, `min_score`, `model`) are the worker's to validate.

**The answer.** The worker's stream is passed through unchanged. Before the model's frames it sends its own lines, `{"phase": ...}` and `{"sources": [...]}`; on the recorded path only an object with exactly one of those keys (a string phase, an array of sources) is skipped. Everything else is read as on `/api/v1/chat`: Ollama frames ending in one `done:true`, no error line (an embedding or model failure is an `{"error": ...}` line, so it is not recorded), nothing after the end, non-blank text. One difference: the worker's "nothing relevant in the sources" answer is one Ollama-shaped frame without a role, and on this route a frame without a role counts as the assistant's. The chat route keeps its strict rules: a phase or sources line or a frame without a role there is not a complete reply.

**What it does not change.** The worker request and the retrieval: the store is not read into the prompt, the sources list is not recorded (only the question and the answer text), and document chat runs on the rig's local model as before. A client sends the headers only after it has seen the conversation API answer; the clients' document-chat calls are a later step (they send no headers yet, so nothing changes for them).

**Evidence (Go tests; not physical).** `conversation_rag_turn_test.go`: a recorded turn stores the question and the answer, forwards the body unchanged, passes the stream through with its phase and sources lines, returns `X-Kaliv-Conversation-User-Seq`, and does not reach the chat model; without the headers nothing is written; the no-match answer is recorded; eleven incomplete answers leave the question alone (error line, error after text, cut off, unknown line, a phase line with an extra key, a duplicate key, sources not an array, a line after the end, another role, a blank answer, a 502); nine refusals before the worker with zero worker hits and no history; no grant: `403 conversations_grant_required` before the worker; a retry of a completed turn and a changed retry are `409` without a worker call; a client id used for a chat turn cannot be reused for a document turn. `TestChatTurnDoesNotTakeTheDocumentStreamsAllowances`: on `/api/v1/chat` a phase line, a sources line or a frame without a role is not recorded. All the section 8 tests pass on the refactored chat path. Mutation check (each caught): a status line with extra keys, any object as a status line, sources of any type, no document mode on the route, a frame without a role allowed on chat, status lines skipped on chat, a blank question accepted.

## 14. Slice 2b-2: the rig records a tool turn, including the card

**Same turn, two more routes.** `POST /api/v1/tools/chat` and `POST /api/v1/tools/chat/stream` with the two U1-S2 headers are recorded as in section 8 (grant, claim, user message first, idempotency, derived reply id). The user text is `ToolChatReq.message`, read strictly (one object, no duplicate or case-folded `message`, no trailing data, a non-blank string); the body (history, image, cloud fields and all) is forwarded byte for byte through the existing `forwardToolActor`, so the tool-actor grant in `bound` mode is issued exactly as before. Without the headers all three tool routes are unchanged.

**The answer.** `/tools/chat` answers one JSON object; `/tools/chat/stream` answers `{"phase": string}` lines and then exactly one `{"result": {...}}` line. On the stream, any other line (an `{"error": ...}` line included), a line with more than one key, a line after the result or no result at all means nothing is recorded; so does a non-2xx status, a body that is not one JSON object, or more than 4 MiB. The result is read by its `status`:

- `answered`, `executed`, `denied`: recorded as the reply, `answer` as its text and each `media_jobs` entry as a media reference (`job_id`, `kind`; the store validates both). A reply with neither text nor media is not recorded (the store would refuse it as well).
- `confirmation_required`: the turn is parked on a card. Nothing is recorded; the rig binds the card's `confirmation_id` (a lowercase UUID) to the turn: store, conversation, the user message's client id and the device that ran it, for at most two minutes (the worker's own limit is 60 s and decides).
- any other status, or a field of the wrong type: nothing.

**The card.** `POST /api/v1/tools/confirm` with the two headers naming the parked turn (the conversation and the user message's client id) finishes it. Before the worker is reached, and a refusal sends nothing (so the write on the card is not executed): a valid header pair, an authenticated device with the grant (O1), the store, one unambiguous `confirmation_id` (`400 unrecordable_turn` otherwise), the turn's claim (`409 turn_in_progress`), and a binding that is this turn's, from this device, in this store, not expired: otherwise `409 confirmation_not_bound`. A refused confirmation does not use the binding up; a forwarded one does (the worker's card is single-use too). If the turn has a recorded reply already (a retry of the turn ran and answered meanwhile), `409 turn_already_recorded` before the worker. The worker's answer is read as above: a final status records the reply; an approved write that proposes another write binds the new card to the same turn.

**What it does not change.** The tool request, the gate, the actor binding and the cloud rules: the body is forwarded unchanged, nothing is read from the store into it, and a tool turn that runs on a cloud model (the client's own `cloud_key`) is recorded on the rig only. `tools_used`, `sources`, `context`, `client_actions` and the tool's raw result are not recorded, only the answer and the media references.

**Known limits (accepted for S2b-2).**
- The bindings live in the rig process, as the worker's cards live in the worker process. After a restart of either, a confirmation with the headers is refused (`409 confirmation_not_bound`); the card is gone in the worker after a worker restart anyway.
- A retry of a parked turn runs the turn again and may park a second card; both are bound to the turn. The first to finish records the reply; the other is then refused with `turn_already_recorded` before the worker.
- No client sends the headers on the tool routes yet (that is the client slice); nothing changes for them until it does.

**Evidence (Go tests; not physical).** `conversation_tool_turn_test.go`: both turn routes record the message and the answer with its media reference and forward the body unchanged; without headers the three routes write nothing; a media-only answer is recorded; a parked turn records nothing and its confirmation records the answer, for approve and for deny, and a second confirmation is refused before the worker; a chained card stays bound to the turn; seven confirmations that do not name their turn (unknown card, other device, other user message, other conversation, a bad id, a duplicate key, a case-folded key) are refused before the worker, and the right one still works afterwards; an expired binding and an ungranted device are refused before the worker; eighteen incomplete answers (an error line with and without other keys, no result, a line after the result, a phase line with an extra key, a phase that is not a string, two results, an unknown status, no status, a blank answer, a 502, not JSON, trailing data, a duplicate key, a bad card id, a media reference without a kind, media that is not an array, an answer that is not a string) record nothing; six bad bodies and an ungranted device are refused before the worker; a card for a turn answered meanwhile is refused before the worker; in `bound` mode the actor grant is still issued. Also under `-race`. Mutation check, each caught: the binding not checking the device, or the user message; the card not single-use; no answered-turn check on confirm; an unknown line or an error line accepted; a phase line with extra keys; a line after the result; any status; a media reference without a kind; no expiry; no grant check on confirm; a result that is not strict JSON; any card id; no binding at all; a phase of any type. A blank reply allowed by the observer is still refused by the store (defence in depth, not caught by a test on its own).

## 15. Slice 2b-3: the rig records a voice turn

**Same opt-in, one difference in order.** `POST /api/v1/voice/converse` (the worker's `/voice/converse/upload`) and `POST /api/v1/voice/converse/stream` with the two U1-S2 headers are recorded; without them both routes are unchanged. The user's words exist only after the worker's speech recognition, so the user message **cannot** be recorded before the worker is reached, as section 8 does for text. Instead, everything that can be checked without the words is checked before the worker, and a refusal sends nothing: the headers, the device, the grant (O1), the store, the body (one JSON object, no duplicate or case-folded `audio_base64`, a non-empty string, at most 32 MiB; `400 unrecordable_turn`), the turn's claim (`409 turn_in_progress`), the conversation (404, 410, 503 from the store) and whether the turn is already answered (`409 turn_already_recorded`). The budget (507) is known only at the append.

**Recorded after the turn, both or none.** When the turn has ended complete, the rig records the transcript as the user message under the client's id, then the reply under the derived id. Complete means: buffered, a 2xx and one strict JSON object with string `transcript` and `reply`; stream, a 2xx and `{"type": ...}` lines in order, exactly one `transcript` first, `chunk` lines after it, exactly one `done` with a string `reply` last. An `error` line, an unknown type, a line after `done`, a blank transcript or reply, or a non-strict line: nothing is recorded, not even the transcript (unlike a text turn, where the user message stays unanswered). The audio is not recorded, neither the user's nor the reply's.

**Retries.** A retry whose user message an earlier attempt recorded (with no reply) runs again; its reply is recorded only if the new transcript is exactly the recorded text. Speech recognition can hear a retry differently; then nothing is added and a fixed word is logged (`transcript_differs`).

**What it does not change.** The voice request and its cloud rules: the body (audio, history, the client's own cloud fields) is forwarded byte for byte, nothing is read from the store into it, and a turn whose model step ran in the cloud is recorded on the rig only.

**Evidence (Go tests; not physical).** `conversation_voice_turn_test.go`: both routes record the transcript and the reply under the right ids and forward the body unchanged; without headers nothing is written; twenty-one incomplete answers record nothing (error line, error after done, no done, no transcript, a chunk before the transcript, two transcripts, an unknown type, no type, a duplicate key, a blank reply, a blank transcript, a reply that is not a string, a chunk after done, a 502 stream, and buffered: a 503, no reply, not JSON, trailing data, a blank reply, a duplicate key); eight refusals before the worker (bad bodies, an unknown conversation, a bad header) and an ungranted device; a retry of an answered turn is refused without a worker call; after a lost reply, a retry that hears the same words records the reply and one that hears other words records nothing; an overlapping attempt is refused. Also under `-race`. Mutation check, each caught: an unknown or error line accepted, a line after done, two transcripts, a chunk before the transcript, done without a transcript, a non-strict line, a blank transcript, no transcript comparison on retry, no grant check, no body check, any status, a non-strict buffered answer, no claim, no answered check.

### Rev. after ChatGPT review 6405557594 on #2628 (sections 13-15)

- **P1.1, a card from a recorded turn without the headers.** `/api/v1/tools/confirm` without the U1 headers is still the existing forward, body unchanged, for a card the rig does not hold. A card that passed through a recorded tool turn is held by the rig from **before** the bytes carrying it are written to the client (the observer scans the bytes for a UUID after `"confirmation_id"`): first as retired, then bound when the turn ends complete. A held card (bound or retired) is refused without the headers, before the worker (`409 confirmation_bound_to_turn`), from any device, so a revoked grant or another device cannot confirm it that way. The held cards are written to disk (beside the conversation store's directory, `<dir>.tool-cards.json`, temporary file, sync, rename) before a card's bytes are written to the client; a card that cannot be written does not reach the client (the response stops). After a restart the rig loads them at its first tool or confirmation request (the route registration is sealed by the DC-L16 pins), bound to the new store, so a recorded turn's card is still refused without the headers and still confirmable with them. No file means no earlier cards: a legacy card is forwarded at once (the tool-actor activation probe relies on this; an earlier version of this fix refused every unknown card for two minutes after a start and failed that probe in CI). A file that cannot be read, and a registry that was full (4096 cards), make the rig refuse every unknown card without headers for two minutes (`503 confirmation_unverifiable`); the worker's own cards live 60 s. An unheadered body that is not one unambiguous JSON object (duplicate or case-variant `confirmation_id`, trailing data) is `400`, nothing sent.
- **P2.2, one chain of cards per turn.** Choosing a card (`take`) retires it and every other card bound to the same turn, so a second card from a retry cannot execute after the first chain was chosen, with or without headers; a card the chosen confirmation chains to is bound and goes on.
- **P2.1, voice both or none.** The transcript and the reply are written by `conversations.Store.AppendPair`: both events checked in order, the budgets and the message limit checked for both, one write and one sync; a refusal or a failed write writes neither; a retry whose transcript an earlier attempt recorded adds the reply alone. A crash inside the single write can still leave the transcript alone (replay keeps a valid prefix); that is the text turn's "unanswered" state, and a retry with the same words completes it.
- **P2.3, a body that did not end cleanly.** `proxy.Client.forward` now tells a writer that implements `proxy.TransportObserver` how the body ended: `io.EOF` for a clean end, the error otherwise (an upstream read or a client write). The document, tool and voice observers record nothing without a clean end, also when the end marker had already passed.
- **P2.4, exact keys and types.** Every line and result is read from `strictJSONObject` by its exact keys: no duplicate key, no case variant of a key read, every read field of its own JSON type (`null` is none: no phase, sources, role, answer, reply or done of `null`). This applies to the `/api/v1/chat` frame reader as well (the same function). The document route's role-less frame is accepted only as the worker's exact no-match frame (`{"message": {"content": string}, "done": true}`, nothing else) and only as the first and only frame.

Evidence: `conversation_s2b_review_test.go` (a recorded card refused without headers from both devices and still confirmable with them, then refused both ways; a revoked grant; a card from a cut turn refused both ways; a card held while the worker is still streaming; held cards surviving a restart of the store and the registry; no file and a legacy card forwarded at once; an unreadable file and a full registry refusing unknown cards for a while; a card that cannot be written not reaching the client; ambiguous unheadered bodies; one chain per turn; six bodies cut on a real connection after or before their end marker; seventeen case-variant, null and loose-shape lines; a case-variant `done` on `/api/v1/chat`), `internal/conversations/append_pair_test.go` (both and a restart, idempotent and completing a half, over budget writes nothing while one message would fit, a failed write and a failed sync write nothing), `internal/proxy/transport_observer_test.go` (clean end, a cut body, an unreachable upstream not reported). Mutation check, each caught: the unheadered guard, loading no cards, persisting nothing, an unreadable file read as none, a card that could not be written still sent, the full window, the chain exclusion, the early hold, the clean-end check on each of the three observers, the exact keys on the chat frame, the tool result and the voice line, `null` read as a string, the role-less frame not first or loosely shaped, a phase or sources of any type. Equivalent survivors: exact keys on the tool line (a single-key rule already refuses every variant), and keeping a bound card bound when it is seen again.

### Rev. 2 after ChatGPT review 6406484739 on #2628

- **P1.1, full registry and unreadable file across restarts.** A card the registry cannot hold (full, 4096 cards, or its write failed) is never exposed: `retire` refuses and the response stops before the card's bytes, so nothing exposed can be forgotten by a restart, and a full registry needs no fence (legacy cards are forwarded). An unreadable card file sets a fence (`503 confirmation_unverifiable` for every unknown card for two minutes) that is written to the file at once and with every later write (`fence_until`), so recovering from the bad file and restarting again keeps it. The directory sync after the rename is now an error when it fails, as for the conversation store's own files (`conversations.SyncDirectory`; on Windows the file's own sync, as the store).
- **P2.2, the chosen chain is a turn state.** Choosing a card records the turn as having a chain under way (`chains` in the same file, refreshed when the chain binds its next card, two minutes). While it stands, the turn's own request (`/api/v1/tools/chat` or `/stream` with the same user message) is refused before the worker (`409 confirmation_in_progress`), also after a restart, so a retry cannot start a second branch; the chosen chain goes on.
- **P2.1, the crash guarantee (owner decision).** Anders, 18/12: accept the weaker guarantee. `AppendPair` writes both messages in one write and one sync, and refusals and failed writes write neither; a crash inside that one write can leave the transcript without its reply (a torn second line is cut at the next start). That is the text turn's unanswered state, and the same pair written again completes it. Pinned by `TestAPairTornByACrashLeavesTheTranscriptAndARetryCompletesIt`.
- **P2.4, malformed UTF-8 and voice chunks.** `strictJSONObject` refuses bytes that are not valid UTF-8 before decoding (encoding/json would read them as U+FFFD), so a request body with them is `400 unrecordable_turn` before anything is written or sent, on all four recorded routes. A voice `chunk` needs the worker's fields: an integer `index`, a string `text` and a string `audio_base64` (exact keys, no null).

Evidence: `TestAnUnreadableCardFileFencesUnknownCardsAcrossRestarts` (fence across two restarts, legacy after it), `TestAFullRegistryNeverExposesACard` (both routes; a legacy card still forwarded), `TestARetryCannotStartASecondBranchAfterACardWasChosen` (both turn routes refused with zero worker calls, before and after a restart; the chosen chain finishes), `TestMalformedUTF8AndBadChunksAreNotRecorded` (four routes; seven bad chunks; the real chunk still recorded), `TestAPairTornByACrashLeavesTheTranscriptAndARetryCompletesIt`. Mutation check, each caught: no chain block, `take` not recording the chain, a full registry exposing the card, the fence not written to the file, a chunk index, text or audio of any type, UTF-8 unchecked. Not caught by a test: ignoring the directory sync's error (no fault seam on Linux), and the load-time write of the fence (any later write carries it too).

### Rev. 3 after ChatGPT review 6407022576 on #2628

- **P1.1, a card file that parses but is not whole.** The card file is validated whole before anything of it is used (`parseToolCardFile`): exactly `v` (the integer 1), `fence_until`, `cards` and `chains`, each present and of its type (arrays, not null); every card record exactly its six fields (`id`, `conversation_id`, `client_message_id`, `device_id`, `expires`, `retired`), every chain record its three, each present and of its type; ids valid and not repeated; a bound card with its conversation, user message and device; no expiry or fence past a bound (the in-flight cap, a card's life and an hour); at most 4096 records of each kind; at most 8 MiB. Anything else is fenced exactly as an unreadable file (written at once, surviving the next restart); nothing of it is installed. The writer now always writes every field.
- **P2.2, a slow or uncertain confirmation.** Choosing a card blocks its turn for as long as the confirmation call can take (the worker client's timeout, 10 minutes on the rig, capped at 30) plus a card's life, so a slow approved write and model loop cannot outlive the block. The confirmation's own outcome then settles it: a next card renews the block from that card (lineage passed from `recordedToolConfirm` to `bind`, whether or not the old entry is still there); a recorded answer ends it; an answer the rig could not use (an error, a cut body, a refused append) leaves the write's fate unknown and blocks the turn for one card's life more, after which it can be retried. While a fence stands, a recorded unanswered tool turn is not run again either (its chain may be lost); a new turn is.
- **P2.4 coverage.** Malformed UTF-8 on the tool stream, the voice stream and the confirmation (with and without headers) is `400` before the worker.

Evidence: `TestASemanticallyMalformedCardFileFences` (thirteen malformed files, each fenced for both devices across two restarts; a valid empty file and the rig's own file reload), `TestASlowContinuationKeepsTheTurnBlocked` (3 and 13 minutes: blocked while under way, both routes refused before and after a restart, the chain finishes), `TestAnAbandonedOrUncertainChainIsRetryableAfterOneCardLife` (an unused next card and a cut confirmation: blocked, then retryable after one card's life), `TestAFenceBlocksRetriesOfUnansweredTurns`, `TestMalformedUTF8OnStreamAndConfirm`. The registry's clock is injectable (`toolCardNow`); the test rig's slow worker client has the rig's 10-minute timeout. Mutation check, each caught: top-level fields not required, null cards, unbounded expiry, repeated ids, a bound card without its turn, the lineage ignored (13 minutes), no in-flight bound, an uncertain outcome forgotten, a fence not blocking retries. Equivalent: a record field missing (its typed read fails anyway).

### Rev. 4 after ChatGPT review 6408741269 on #2628

- **P1.1, zero expiry.** A card or chain record whose expiry is zero or before 2000 is not a record the writer makes; the whole file is then fenced as unreadable. A zero fence is still valid (no fence).
- **P2.2, uncertainty lasts as long as a confirmation can run.** A confirmation that ended without a usable answer (a cut body, an error, a client gone) does not shorten the turn's block: the in-flight deadline set when the card was chosen (the worker client's timeout and a card's life) stays, and only a later one replaces it. A next card that is left unused ends after one card's life (the call is over). When the card file cannot be trusted, the chains are lost, so a separate retry fence (`retry_fence_until`, in the file) blocks recorded, unanswered tool turns for a whole confirmation call and a card's life; unknown cards keep the shorter fence, new turns are not blocked, and both fences end at their stated bounds. Effects are not exactly-once beyond these bounds.
- **P2.3, the writer keeps the parser's limits.** A chain the registry cannot hold (4096 live chains) is not started: the choice is refused before the worker (`503 confirmation_capacity`), so the write does not run; a continuation whose lineage cannot be held leaves its card refused. The writer refuses to write a file over 4096 cards, 4096 chains or 8 MiB, and the reader reads at most 8 MiB + 1 byte. A file written at the limits reloads without a fence.

Evidence: `TestASemanticallyMalformedCardFileFences` (now also zero card and chain expiry and a missing retry fence), `TestAnAbandonedOrUncertainChainIsRetryableAfterItsBound` (an unused next card: free after one card's life; a cut confirmation: still blocked after three minutes, free after the in-flight bound), `TestLostChainsFenceRetriesForAWholeConfirmation` (blocked at once, at three and at nine minutes across a restart; a new turn allowed; free after the bound), `TestTheRegistryOnlyWritesWhatItCanLoad` (4096 live chains: the next choice is refused before the worker; the file reloads unfenced with all chains). Mutation check, each caught: zero expiry accepted, a settle that shortens, a retry fence of one card's life, no chain capacity, the retry fence not loaded.

### Rev. 5 after ChatGPT review 6409280756 on #2628

- **P2.3, every insertion keeps the limit.** All additions to the chain map go through one place (`putChainLocked`), which adds a turn not already there only while the map has room; the file the registry writes can therefore always be loaded. A late uncertain end whose chain was already pruned (its in-flight bound passed) comes back only if there is room, and never displaces another turn's chain; with no room it is logged and left, since its bound has passed. `take` and a continuation `bind` use the same rule (a refused continuation leaves its card refused).
- **Rollback in `bind`.** A bind whose write fails takes back a chain it added; a chain that was there before is restored unchanged. The card stays held as refused.
- **Test coverage named in the review.** One file at every limit (4096 cards, 4096 chains, a retry fence) is written and loads whole, retry fence included; a write one byte over the size limit is refused and leaves the file as it was; such a file is not read (the registry fences); the read stops at its limit even for an endless file.

Evidence: `TestALateSettlementNeverOverfillsTheChains`, `TestAFailedBindTakesBackItsChain`, `TestTheCardFileAtItsLimits`, `TestTheCardFileReadIsBounded`. Mutation check, each caught: no room check in the insertion helper, a settlement writing the map directly, no rollback in `bind`, no size check in the writer, an unbounded read, no length check on read.

## 16. Slice 3c-1: a conversation deleted on the rig (Android)

**Owner decision.** _Since 24/12 the copy is also removed; see section 26. What marks a conversation, and that it is read-only until then, still stands._ Anders, 17/12 (#2541 comment 7812736026): a conversation deleted on the rig is **marked as deleted and kept locally**. It stays readable on the phone and cannot be written to; the user deletes it here when they no longer need it.

**When the phone marks it.** Only the rig's own `410 Gone` for that conversation, from the rig the conversation is bound to (`conversation.rig_key`), marks it; the time is stored in `conversation.rig_deleted_at` (added in place, no version bump; never cleared). The 410 can arrive in three ways:
- during a pull, reading the messages of a listed conversation;
- after a pull that walked the conversation list **to its end**, for a bound conversation the list no longer holds: the phone reads one message of it, and only a 410 marks it. A 404, a 503, a network error or anything else leaves it as it is, and a walk stopped by the list guard or a repeated cursor asks for nothing. Absence from the list alone never marks;
- a turn in the conversation answered 410 by the rig.

**What a marked conversation does.** It keeps its messages. A pull takes nothing more for it (`rigSeq` null, and `applyFromRig` refuses it inside its transaction). A turn refuses before anything is sent, to the rig or the cloud: the binding is `DeletedOnRig` and `checkBinding` throws `ConversationGoneException` (the existing sentence "Samtalen er slettet på rig'en og kan ikke bruges igen."). On screen the composer is disabled (text, image, microphone, send, retry, and the offline queue does not take it) and a line says that it was deleted on the rig, that it can be read, and that it can be deleted from the list. In the conversation list the row says "Slettet på rig'en · kan kun læses" instead of its preview. The user's own delete removes it as before.

**Not in this slice.** Renames from the rig, the desktop (S3c-2, the same rules), and a retry after a restart reusing the saved client id. A bound conversation that the rig never had (404) is asked for again on every complete pull; that costs one request each and marks nothing.

**Evidence (JVM and Robolectric tests; not physical).** `ConversationSyncTest.onlyTheRigsOwn410MarksAConversationDeleted`: of six bound conversations, the one listed and readable, the one answering 404 and the one answering 503 are kept; the one gone from the list answering 410 and the listed one answering 410 on read are marked; another rig's is never asked for; a second pull asks for neither marked one again. `anIncompleteListWalkMarksNothing`: a repeated cursor and the list guard ask for nothing. `RecordedRigTurnTest.aGoneConversationSendsNothing`: `DeletedOnRig` sends nothing. `ConversationSyncPersistenceTest` (real SQLite): marked only for its own rig and only once; kept with its messages; binding `DeletedOnRig`; `rigSeq` null; `applyFromRig` refused; listed with `rigDeletedAt`; the user's delete removes it; a turn's 410 marks only this rig's conversation. The screen itself is not tested (no Compose test for the composer state). Mutation check, each caught: a walk counted as complete when it was not, a 404 that marks, a 410 on read that does not mark, `rigSeq`, `applyFromRig` or the binding ignoring the mark, a mark not bound to the rig key. Full Android unit suite locally: 1036 tests, one failure in `VideoExportTest` (a file-name timestamp that depends on the machine's time zone; not touched here).

### Rev. after ChatGPT review 6405718969 on #2629 (section 16)

- **P1.1, one read-only check before every send.** `RigReadOnly.check(db::isRigDeleted, conversation)` reads the database, not the screen, and runs first inside every sending block of `AppUi.kt`: the text turn (tools, document chat, cloud, rig), the retry, the voice turn (before any audio or history is encoded) and a confirmation card's decision. It throws a local `ConversationGoneException(fromRig = false)`: nothing is sent, and nothing new is known about the rig. Starting the microphone in a marked conversation is refused too. A source guard (`RigReadOnlyTest`) fails when any send call in `AppUi.kt` (voice, card, document chat, tools, cloud, `RecordedRigTurn.run`/`tools`) has no check before it in its block, or when the number of checks changes.
- **P2.1, only the authority's own 410.** `ConversationClient.isAuthorityGone`: status 410 as the first answer (no redirect was followed to get it) and a body that is exactly `{"error":"conversation deleted"}` (what the rig's conversation store answers). Any other 410 is a plain failure on the conversation routes and a typed refusal on a recorded chat turn; only the authority's own 410 throws the marking `ConversationGoneException`, and only that marks (`fromRig`).
- **P2.2, the database refuses writes.** `addMessage`, `addMissingMediaJobs` and `addCompletedVoiceTurn` write nothing to a conversation with `rig_deleted_at` set; the check and the mark both run under `persistLock`, so a turn already under way when the mark lands writes nothing after it.
- **P2.3, a cloud turn's 410.** `ConversationRecording.recordCloudTurn(onGone = ...)`: the authority's own 410 while the turn is written to the rig calls `onGone`, which marks the conversation for the turn's own rig key; any other failure or 410 does not.
- **P2.4, the turn's owner.** The text turn fixes its conversation, rig target and navigation revision before it suspends; a conversation it creates becomes the screen's only if the screen is still on a new conversation with the same navigation revision. The retry fixes its rig target with its conversation.
- **P2.5, a list read strictly.** A page is an object with a `conversations` array of objects with a lowercase-UUID `id`, a boolean `has_more`, and a non-empty string `next_cursor` when `has_more` is true; anything else ends the pull before anything is asked for. Unavailable conversations count as listed (`listedIds`), so they are not asked for as missing.

Evidence: `ConversationClientTest.onlyTheAuthoritysOwn410IsADeletion` (seven other 410 bodies, a 410 behind a redirect, an unverified 410 on a recorded turn: none is a deletion; the authority's is, `fromRig`), `aConversationListPageIsReadStrictly` (thirteen bad pages; an unavailable item is listed but not an item), `ConversationRecordingTest.theRigsOwn410OnACloudTurnIsReported`, `RigReadOnlyTest` (the check; the source guard), `ConversationSyncPersistenceTest.aMarkedConversationTakesNoMoreLocalWrites` (real SQLite: a reply under way, a new message and a voice turn write nothing), `ConversationSyncTest.aListThatIsNotAPageAsksForNothing`. Mutation check, each caught: the voice turn's check removed, a redirected 410 accepted, any 410 body accepted, `addMessage` without the guard, a cloud turn's 410 ignored, `has_more` without a cursor, `{}` taken as an empty page. Full Android unit suite locally: 1043 tests, one failure in `VideoExportTest` (the machine's time zone; untouched).

### Rev. 2 after ChatGPT review 6406484889 on #2629

- **P1.1, the fallback and the voice turn.** `RecordedRigTurn.run` checks the binding once more just before the cloud fallback (after the rig failed), so a mark that lands while the rig is asked sends nothing to the cloud. The voice turn fixes what it sends when it starts, on the UI thread: the history shown then, the rig, the cloud key and model; the database check stays first in its send block. A queued offline message is taken from the queue only when it can be sent (not in a marked conversation, not while busy), so a refusal does not lose it. Starting the microphone still reads the screen's flag; nothing recorded leaves the phone without the database check.
- **P2.1, the authority's own read.** A 410 seen anywhere (a turn, a writeback, a message read) marks a conversation only after `ConversationClient.confirmGone` asked the conversation authority itself: `GET /api/v1/conversations/{id}`, served by the rig's backend and never forwarded to the worker or the model, with redirects not followed (the conversation client follows none). Only its 410 with its exact body confirms. A conversation missing from a complete list is asked the same way.
- **P2.3, writeback after the mark.** `bindRig` binds nothing for a marked conversation; `recordCloudTurn(stillWritable = ...)` checks the database before availability, before ensure and before each append.
- **P2.4, the turn's reply is its own.** `TurnOwner` collects the reply (text and media references) whatever the screen shows, and that is what both turns save to their own conversation. The screen, and a confirmation card, are touched only while the same conversation is shown in the same navigation revision (A → B and A → B → A both end that). Pinned by `TurnOwnerTest` and the source contract in `ToolsPathRefusalTest` (both turns save `owner.text()`, none reads the list's text). A card proposed after a switch is not shown anywhere; nothing has executed, and the card expires.
- **P2.5, a contradictory or repeated last page.** A page with `has_more: false` and a cursor is not a page; a repeated cursor is checked before the walk can count as ended, so it never ends a walk "to the end".

Evidence: `RecordedRigTurnTest.aMarkWhileTheRigIsAskedStopsTheFallback` (zero cloud calls; the same failure without the mark does fall back), `ConversationClientTest.confirmGoneAsksTheAuthorityItself` (exact 410 confirms; 200, another 410, 404, a redirect not followed, a bad id do not), `ConversationRecordingTest.theRigsOwn410OnACloudTurnIsReported` (a 410 the authority does not confirm does not mark), `aMarkedConversationWritesNothingBack` (zero requests when marked; a mark after one, two or three steps stops the rest), `ConversationSyncPersistenceTest.aMarkedConversationIsNotBoundToItsRig`, `ConversationSyncTest.aRepeatedCursorOntoALastPageAsksForNothing`, `TurnOwnerTest`. `ConversationSyncTest.aReadsOwn410MarksOnlyWhenTheAuthorityConfirms` (a read's exact 410 marks with the authority's 410, not with its 200). Mutation check, each caught: the fallback unchecked, a read's 410 unconfirmed, any 410 confirming, redirects followed, a marked conversation bound, the last writeback step unchecked, a repeated cursor counted as the end, a last page with a cursor, `TurnOwner` ignoring the navigation. Not tested at runtime: the Compose screen itself (switching while a turn streams); its logic is `TurnOwner` and the source contract.

### Rev. 3 after ChatGPT review 6407836557 on #2629

- **P1.1, the offline queue.** A queued message leaves the queue only when its turn is accepted for its conversation: the user message is in that conversation (`ChatDb.addMessage` now says whether it is, and is refused for a conversation deleted on the rig). Every refusal before that (busy, an open card, the screen's or the database's read-only state) leaves it queued, and nothing is sent.
- **P2.5, the rig's real last page.** The rig answers a last page with `"next_cursor": ""` (`conversations.go`); the empty string is no cursor and ends the walk. A non-empty cursor on a last page is still refused. An item's `last_seq` must be a non-negative integer, `title`/`source`/`model` strings when present, `unavailable` a boolean when present. The fixtures now send the rig's real format; the earlier test passed only because it left the cursor out.
- **P2.4, the card's owner.** `CardOwner` fixes, when a card is proposed, its conversation, navigation revision and rig (base and token). A decision is refused unless the screen still shows that conversation in that navigation and the app still points at that rig, and is sent to that rig; a chained card keeps the owner.
- **P2.3, after the binding.** `recordCloudTurn` checks `stillWritable` again after the binding is read, before `ensure`.

Evidence: `ConversationSyncTest.theRigsRealLastPageEndsTheWalk`, `theWholeConversationListIsWalked` (now with the real cursor), `ConversationClientTest.aConversationListPageIsReadStrictly` (six bad item fields; the real last page), `ConversationRecordingTest.aMarkWhileTheBindingIsReadStopsTheWriteback`, `aMarkedConversationWritesNothingBack` (four check points), `CardOwnerTest`. Mutation check, each caught: no check after the binding, an empty cursor refused, `last_seq` of any type, a card decided on any rig. Not tested at runtime: the queue and card wiring in the Compose screen (their rules are in `ChatDb.addMessage` and `CardOwner`).

### Rev. 4 after ChatGPT review 6408722123 on #2629

- **P1.1, admission is a stored row.** `ChatDb.addMessage` returns true only when `insert` stored the row (`-1` is a refusal, not a save). The chat screen takes every text turn through `logic/TurnAdmission`: the database decides (a conversation marked deleted on the rig is refused before anything is written, whatever the screen shows), the user message must be stored, and a queued message leaves the queue exactly when its turn was admitted (`settleQueued`). On a refusal nothing is sent, the two bubbles the send put up are taken down, the draft comes back and one line says why (deleted on the rig, or could not be stored on the phone). A queued message that cannot start now (busy, an open card, a read-only screen) leaves both the queue and the draft untouched. Not covered: atomic recovery across a process death between the stored row and the queue file (the item is then sent again from the queue; the turn id differs).
- **P2.5, one item per conversation.** A list page that names a conversation twice is refused (whatever the two items say). A conversation named again on a later page is applied but leaves the walk incomplete, so nothing missing is asked for that time; it is not treated as deletion.

Evidence: `TurnAdmissionTest` (real SQLite under Robolectric: an INSERT trigger that aborts → `NotStored`, queue kept, no row; a DB-marked conversation with a writable screen → `DeletedOnRig`, no write attempted; busy/card/read-only do not start; an admitted turn stores one row and removes the queued item once; the chat screen's send path goes through the seam), `ConversationClientTest` (two duplicate terminal pages, including the contradictory available/unavailable pair, refused), `ConversationSyncTest.repeatedConversationsAskForNothing` (same page and across pages: no missing-ref probe, no mark). Mutation check, each caught: insert result ignored, duplicate check off, cross-page repeat ignored, queue item always removed, no database check before writing.

### Rev. 5 after ChatGPT review 6410523503 on #2629

- **P1.1a, a queued message never touches the draft.** A message sent from the queue is sent as itself (`TurnAdmission.take`): its own text, no picture. The draft's text and picture stay where they are, whether the send is admitted or refused. A refused send of the draft puts its text and picture back (`TurnAdmission.restore`), ahead of anything typed since; a picture chosen since is kept.
- **P1.1b, a storage error is a refusal.** `admit` turns any exception from the database (opening it, the read-only check, making the conversation, storing the message) into `NotStored`: nothing is sent, the pending bubbles go, the draft comes back, busy ends. Cancellation is rethrown. Once the message row is stored, a failure to move the conversation up the list no longer undoes that: the message is taken (`ChatDb.addMessage` catches that update's error only).
- **Test gap.** A conversation repeated across list pages must leave the pull successful (only the walk is incomplete); a pull that fails there no longer passes.

Not covered: a refusal that arrives after the user navigated away does not restore the draft into the other screen (a direct send's text is then lost on that screen; a queued message is still queued). No Compose UI test; the composer's use of `take`/`restore` is a source check.

Evidence: `TurnAdmissionDraftTest` (queue send keeps draft A and its picture on admission and refusal; a refused draft send gets text and picture back, with later typing and a later picture kept), `TurnAdmissionTest.aStorageErrorIsARefusal` (exceptions from store, read-only check and new conversation → `NotStored`, queue kept; cancellation rethrown), `aStoredRowStaysTakenWhenTheListUpdateFails` (UPDATE trigger aborts → admitted, one row), the composer source check (no `input = item.text`; `take` before admission; restored draft and picture assigned before dispatch), `ConversationSyncTest.repeatedConversationsAskForNothing` (across pages: success required). Mutation check, each caught: queue send overwrites the draft, take consumes the draft's picture, no picture restore, restore not applied in the composer, exceptions escape admit, the list-update failure escapes, a cross-page repeat fails the pull.

## 17. Slice 3c-2: the Windows desktop, deletions from the rig

The desktop follows the rules section 16 sets for Android (#2629, after its review rounds 6405718969 to 6411038416), as Anders chose 17/12 (#2541 comment 7812736026): a conversation deleted on the rig is **marked, kept locally, read-only** (since 24/12 until the list is opened; see section 26).

**What marks it.** Only the rig's conversation authority's own word: a 410 that was the first answer (no redirect is followed; one that was is not the authority's) with the body exactly `{"error":"conversation deleted"}` (`ConversationClient.isAuthorityGone`), confirmed by the authority's read of that conversation (`confirmGone`: `GET /api/v1/conversations/{id}`; 404, an error or no answer is false). Any other 410 is not a deletion: a create, append or read fails as before, a recorded turn is refused (`conversation_refused`), never treated as deleted. Three paths mark:
- **A sync walked to the end.** The list is read strictly (an object; a `conversations` array of objects; a lowercase-UUID `id`, named once per page; boolean `has_more`; a string `next_cursor`, always present, non-empty exactly when there is more, `""` on the last page; an available item's integer `last_seq` >= 0; `unavailable` a boolean and the text fields strings, each of them absent or of its type, never `null`). This matches what the rig sends (`next_cursor` always, `unavailable` always). Anything else ends the pull. Only a walk that reached the last page, with no repeated cursor, under the guard, and with no conversation named again on a later page, asks for the conversations bound to this rig that the list no longer names (an unavailable one is still named). Each is marked only on `confirmGone`.
- **Deleted between list and read.** A 410 for its messages, then `confirmGone`.
- **A turn.** A recorded chat turn answered with the authority's 410, then `confirmGone`. A cloud turn written afterwards (O5) marks only on the same confirmation.

**Kept, read-only.** `rig_deleted_at` on the conversation (added to an existing file on open). The conversation and its messages stay; the list says "slettet på rig'en (kun læsning)". Nothing writes to it: `addMessage` (every message, a restore's media, a reply that arrives after the mark), `bindRig`, the route update, the sync (`rigSeq` is null, `applyFromRig` refuses, it is no longer among the bound refs). The mark and the write checks share the database lock. Its binding reads `DeletedOnRig`, which refuses a turn here, before anything is sent: not the rig, not the model, not the cloud (`ConversationGoneException(fromRig = false)`). The cloud record (O5) reads the mark again before each write to the rig. The composer is read-only on it; a tool card of it is not decided.

**Admission.** A turn is taken only when its user message is stored in its conversation (`DesktopTurnAdmission`, as Android's `TurnAdmission`): a marked conversation is refused before any write, an insert that stores nothing or any storage exception is a refusal (cancellation rethrown). On a refusal nothing is sent, the turn's bubbles go, the text returns to the composer and one line says why. A stored row stays taken if moving the conversation up the list fails.

**Evidence.** `ConversationRigDeletionTest` (the exact body and redirect rule, `confirmGone`, other systems' 410s, the strict page, the walk to the end and what it may ask for, the read-time 410, `DeletedOnRig` sends nothing to the rig or the cloud, the cloud record's re-checks and confirmation, admission, the chat screen's wiring as a source check), `DesktopRigDeletionDbTest` (real SQLite: kept and read-only on every write path, the mark bound to its rig, a failed insert, a failed list update, an older file), and the updated `ConversationAuthorityClientTest` fixtures (a 410 is the authority's only with its body). Mutation check, each caught (18): any 410 body accepted, the redirect rule ignored, `confirmGone` on any 410, duplicates on a page, a cursor on the last page, the walk's end unchecked, a repeat across pages ignored, a read-time 410 unconfirmed, `DeletedOnRig` allowed, the cloud reply unchecked, the cloud's 410 unconfirmed, admission ignoring the store, writes to a marked conversation, binding it, syncing into it, its seq, an unchecked insert, a mark by any rig.

**Not in this slice.** Renames from the rig. Recovery of a draft after switching conversations mid-refusal. A tools turn (unrecorded) does not mark: it has no 410 from the authority. No Compose UI test; the screen's wiring is a source check. No Windows rig run.

**Rev. 1 after ChatGPT's branch review of `1d0935c4` (P2.1).** The page parser took a missing or `null` `next_cursor` as the last page, and `null` for `unavailable` and the text fields as their defaults. All of these are now refused, so such a page ends the pull and nothing missing is asked for. Evidence: `aListPageIsReadStrictly` (missing and `null` cursor, `null` in `unavailable`, `title`, `source`, `model`, `last_seq`, `id` and `has_more`), `anInvalidLastPageAsksForNothing` (a walk ending on such a page: the pull fails, no probe, no mark; the same walk with the rig's real last page marks). Mutation check, each caught: a missing or `null` cursor accepted, a `null` cursor accepted, a `null` `unavailable` accepted, a `null` text field accepted. On the review's lock question: every write path to a conversation or its messages, and every read of the mark, runs under `persistLock`, checked statically: `addMessage` and `addMissingMediaJobs`, `bindRig`, `updateConversationRoute`, both `markRigDeleted`, `isRigDeleted`, `bindingOf`, and the sync's `rigSeq`, `boundRefs` and `applyFromRig`. No test exercises the lock concurrently.


**Rev. 2 after ChatGPT's delta review on #2275 (comment 7843966443, P2.1a).**
- An unavailable item skipped the check of its other fields. Every item is now read whole before an unavailable one is set aside: `title`, `source` and `model` are absent or strings, and `last_seq` is absent or an integer >= 0. An available item still needs `last_seq`.
- The rig's own unavailable item (every field, `unavailable: true`) and a bare one are still listed.
- The lock is now tested as well as read. `aMarkWaitsForTheLockEveryWriteHolds` holds a sync page's transaction open and checks that neither mark runs until the sync releases it. The page lands first, exactly one mark applies, and nothing is written after the mark.
- Evidence: `aListPageIsReadStrictly` (unavailable items with `title: null`, `source: 123`, `model: []`, a string, negative or `null` `last_seq`; the rig-shaped and bare unavailable items accepted) and `anInvalidLastPageAsksForNothing` (an invalid unavailable item on the last page: no probe, no mark).
- Mutation check, each caught: the skip moved back before the field check, a loose `last_seq` on an unavailable item, `markRigDeleted(id)` without the lock, `markRigDeleted(ref)` without the lock.
- **Local rename and delete (the review's question).** Read-only covers the conversation's messages and everything tied to the rig: turns, sync, binding, route and media. The user may still rename the local title or delete the local copy. This matches Android as accepted on #2629 (`renameConversation` and `deleteConversation` are not guarded there either). It is the reading of "Markér som slettet, behold lokalt" that both clients now share. A stricter rule would be a new owner decision.

**Rev. 3 after ChatGPT's review on #2275 (comment 7844160159, P2.2).**
- **The fix.** The RAG turn did not read the mark again between admission and its request: a sync could mark the conversation in between, and the RAG request still went out. It now runs through `DesktopRagTurn`. That reads the mark right before the request, refuses with `ConversationGoneException(fromRig = false)`, and refuses too if the read fails. This makes it the same as the chat path (`checkBinding` in `DesktopChatTurn`) and the tools path (the binding after admission). The window between that last read and the network call is unchanged and accepted, as on the other paths.
- **Evidence.**
  - `aRagTurnMarkedAfterAdmissionReachesNoRig` is deterministic and uses real SQLite. It admits the turn with the message stored, marks the conversation through the sync, then runs the RAG turn with the screen's check. The rig gets 0 requests.
  - `aRagTurnMarkedAfterAdmissionSendsNothing` shows that a still-writable conversation's RAG turn is sent as before.
  - A source check shows the screen sends RAG only through `DesktopRagTurn`, with the database check.
- **Lock test.** It now waits for both marks to have started before it checks that neither finished (a start barrier).
- **Mutation check, each caught:** no re-check in `DesktopRagTurn`, the screen passing an always-writable check.

## 18. Slice 3d: Android records document (RAG) turns

**Depends on** #2628 (the rig records `POST /api/v1/rag/chat`, section 13) and #2629 (this branch starts from it). It must not land before #2628: a rig without it ignores the headers, so the phone would create the conversation on the rig but the document turn would not be recorded there.

**The turn.** `RecordedRigTurn.rag` gives a document turn what a chat turn has:
- the binding, checked before and after the preflight (another rig's conversation, or one deleted on the rig, sends nothing);
- the preflight (O6: only while the rig keeps conversations; the conversation is bound to this rig and created there, as source `rag`);
- the sticky Stop.

`ModelRigClient.ragChatStream(record = …)` sends the two U1-S2 headers. The body is unchanged byte for byte, so the rig records what the worker reads. The phone saves the reply under the derived reply id, as for chat, so the next sync finds it under the same id. Send and retry both go through it; a retry sends the message's own id.

**Answers.** They are typed as on the chat route:
- The rig's refusals keep their reason (`turn_already_recorded`, `turn_in_progress`, `unrecordable_turn`, a store that cannot answer).
- Only the authority's own 410 is a deletion.
- Any other non-2xx, an `{"error"}` line, or a stream that ends before any answer is `conversation_uncertain`. The worker's `phase` and `sources` lines are not an answer.
- A document turn has no cloud route, so no refusal and no failure leads to the cloud. An unrecorded document turn fails as before.

**Evidence.**
- `RecordedRagTurnTest` (MockWebServer):
  - the headers and the `rag` create;
  - the same body with and without the record;
  - eight typed answers, among them a stream that ended after only phase and sources lines, and an error line;
  - the authority's 410;
  - the unrecorded turn unchanged;
  - deleted on the rig and another rig's conversation send nothing, and the same holds when the binding changes during the preflight;
  - Stop;
  - the screen sends document turns only through the recorded turn (a source check).
- Mutation check, each caught: no headers, any 410 taken as a deletion, no `uncertain`, a sources line counted as an answer, no second binding check, the wrong source, the screen sending without the record.

**Not covered.** The desktop's document turns (the same step there). Tool and voice turns from the clients (#2628 sections 14 and 15). No phone and no rig run.

**Rev. 1 after ChatGPT's branch review (#2275 comment 7844906751).**
- **P2.1, a rig without #2628.** A rig that records a turn sets `X-Kaliv-Conversation-User-Seq` before it runs the turn (#2628, `conversation_turn.go`). A rig with the conversation API but without #2628 forwards the document turn unrecorded and without that header. The phone now checks for the header at runtime: a recorded document turn whose 2xx answer lacks a positive user seq is refused as `turn_not_recorded` before any word is shown ("Rig'en gemmer ikke dokumentsvar i samtalen endnu (den skal opdateres) …"). The header says the rig took the user's message into the conversation before running the turn; it does not say the answer will be stored there (an incomplete answer is not, section 13). So the phone never shows an answer to a turn the rig did not take at all; a partial answer follows the provisional rule below. With mixed versions, document chat on such a rig shows this refusal until the rig is updated; a rig without the conversation API (O6 off) answers unrecorded as before.
- **P2.2, a failure after the first words.** The rule is the chat route's (section 9, P2.4). Before any word of the answer, an ending that is not the rig's typed decision is `conversation_uncertain`. After the first word, the failure is the stream's own error (an error line, or the end without `done`): the words already shown stay, and the screen keeps them as a provisional reply under the derived reply id. The rig recorded no answer (section 13), so a retry of the same message asks it again. The doc for this slice previously named only the first case.
- **Evidence.**
  - `aRigThatDoesNotRecordTheDocumentTurnShowsNoAnswer`: no header, `""`, `0`, `-1` or `x` gives `turn_not_recorded` with nothing shown; without the conversation API the turn is answered.
  - `aFailureAfterTheFirstWordsKeepsThemAndIsTheStreamsError`: text then an error line, and text then EOF, give the stream error and keep "Halv".
  - The body is now compared byte for byte.
  - `stopDuringThePreflightSendsNoDocumentTurn` and `stopAfterThePreflightSendsNoDocumentTurn`.
  - A source check that send and retry save the reply under the derived reply id.
- **Mutation check, each caught:** no capability check, a header that is only present (any value), a body changed when recorded, the document call not registered with Stop.

## 19. Slice 3d-2: the desktop records document (RAG) turns

**Depends on** #2628 (backend), and on the desktop slice U1-S3c-2: this branch starts from its accepted head `17ba5689`. The rules are those of the Android slice, as accepted on #2275 (comment 7845719802).

**The turn.** `DesktopRagTurn.run` reads the mark (U1-S3c-2), then runs the chat turn's preflight through `ConversationRecording.prepareTurn`:
- the binding before and after;
- O6 (only while the rig keeps conversations, and only when the local source is the rig);
- the conversation bound to this rig and created there as source `rag`.

It then reads the mark once more and sends the document turn with the record. `RagClient.chatStream(record = …)` sends the two U1-S2 headers with the body unchanged. The screen gives it the same conversation id, message id, rig and binding as the chat turn, and saves the reply under the derived reply id. There is no cloud route.

**Answers.** They are typed as on the recorded chat turn:
- The rig's refusals keep their reason.
- Only the authority's own 410 is a deletion.
- `conversation_uncertain` covers every other non-2xx, an error line before any word, a stream that ends before any word, and a `done` that comes without a reply. The `phase` and `sources` lines are not an answer.
- After the first words, a failure is the stream's own error, and the words shown stay as a provisional reply.
- A 2xx without a positive `X-Kaliv-Conversation-User-Seq` comes from a rig without #2628, and is refused as `turn_not_recorded` before any word is shown. The header says the rig took the user's message before running the turn, not that the answer will be stored (section 13; a partial answer follows the provisional rule).

**Evidence.**
- `RecordedRagDesktopTest`, a local HTTP rig:
  - the headers, the `rag` create, and sequence numbers 1, 2 and 42;
  - the same body byte for byte without the record;
  - nine typed answers and the authority's 410;
  - a rig without #2628 (no header, `""`, `0`, `-1`, `x`) shows nothing, while with O6 off the turn is answered;
  - text followed by an error line, and text followed by EOF;
  - the unrecorded turn is unchanged;
  - deleted on the rig, another rig's conversation and a mark already set send nothing, and the same holds when any of them changes during the preflight;
  - the screen's wiring (a source check).
- Mutation check, each caught (10):
  - no headers;
  - any 410 taken as a deletion;
  - no `uncertain`;
  - sources counted as an answer;
  - no capability check;
  - a sequence that must be 1;
  - `done` without a reply accepted;
  - no second mark check;
  - the wrong source;
  - the screen sending without the record.

**Not covered.** No Stop for a desktop turn exists to carry over: the desktop chat turn has none either. Tool and voice turns from the clients. No Windows rig run.

**After ChatGPT's ACCEPT of `9a6c5309` (comment 7846707101), its two nits.** `aBindThatDoesNotTakeSendsNoDocumentTurn`: a bind that does not take is refused as `conversation_other_rig`, with no create and no document request. The source check now pins the screen's real `bind` (`db.bindRig`). The `bind = { true }` mutant on the screen is caught. The header's meaning is stated as on Android.

## 20. Slice 3e: Android records voice turns

**Builds on** #2628 (the rig records `POST /api/v1/voice/converse/stream`, section 15) and section 16.

**The turn.**
- **The conversation exists before the turn,** so the rig can record it. A voice turn without one makes it first, titled "tale" as before. This mirrors how a text turn's admission makes its conversation. If the turn saves nothing, an empty conversation made for it is deleted again. If the turn saves a transcript, the conversation takes the transcript as its title, as before.
- **The preflight.** `RecordedRigTurn.prepareVoice` checks the binding before and after the preflight. Another rig's conversation, or one deleted on the rig, sends no audio. The preflight then runs O6: the rig must keep conversations, and the conversation is bound to this rig and created there, as source `rig` (what a voice conversation is locally). The voice turn's own Stop reaches the probe and the create.
- **The request.** `ModelRigClient.voiceConverseStream(record = …)` sends the two U1-S2 headers. The body (audio, history, the client's cloud fields) is unchanged byte for byte.
- **Saving.** The finished pair is saved under the turn's ids: the transcript under the message id, the reply under the derived id. The next sync therefore finds both under the same ids. A message the sync already brought is kept.

**Answers.**
- The rig's checks before the worker keep their reason: `turn_already_recorded`, `turn_in_progress`, `unrecordable_turn`, a store that cannot answer.
- Only the authority's own 410 is a deletion. Any other non-2xx is `conversation_uncertain`.
- The rig records a voice turn both or none, and only when its stream ends complete. A stream that ends here without `done`, for a reason that is not the rig's typed answer or Stop, may still have been recorded there. That ending is `conversation_uncertain`, and nothing is saved on the phone; the sync brings what the rig has. The phone already saved no partial voice turn before this slice.
- An `error` line is the rig's own failure, with nothing recorded, and is reported as before.
- An unrecorded voice turn fails exactly as before.

**Evidence.**
- `RecordedVoiceTurnTest` (MockWebServer) covers:
  - the headers, and the create as source `rig` titled "tale";
  - the same body without the record, and no create while O6 is off;
  - six typed checks and the authority's 410;
  - three endings without `done` (uncertain), and an error line (reported);
  - the unrecorded turn unchanged;
  - deleted on the rig, another rig, a bind that does not take, and a binding changed during the preflight, all sending no audio;
  - Stop before and during the create;
  - the screen's wiring, as a source check.
- `VoiceTurnIdsTest` (real SQLite) covers: both ids saved, a message the sync brought kept, and the unrecorded save unchanged.
- Mutation check, each caught (9): no headers, any 410 taken as a deletion, no `uncertain`, no second binding check, the wrong source, a sync duplicate that throws, no ids, the screen sending without the record, the screen saving without the ids.

**Not covered.**
- The rig's retry rule for voice (a retry that hears other words records nothing, section 15): the phone has no voice retry; each recording is a new turn.
- The desktop's voice turns.
- The clients' tool turns.
- No phone and no rig run.

**Rev. 1 after ChatGPT's review of #2643 (P2.1, P2.2).**
- **P2.1, the removal of an empty conversation.** It is now one statement: `DELETE … WHERE id=? AND NOT EXISTS (SELECT 1 FROM message WHERE conv_id=?)`, in `deleteConversationIfEmpty`, run under the lock every write takes. A sync that brings the rig's recorded voice turn (the `conversation_uncertain` case) therefore cannot land between a check and a delete. If the sync gets there first, the conversation is kept.
- **P2.2, what the save did.** `addCompletedVoiceTurn` now returns `SAVED`, `ALREADY_THERE` (a sync brought every message) or `NOT_SAVED` (nothing to save; the conversation is gone or deleted on the rig). The screen counts the turn as saved only when the result is not `NOT_SAVED`, so an empty conversation made for a turn that saved nothing is removed.
- **The review's mutation candidates.** `theRigsWordsWinOverTheLocalOnes`: a message the sync brought keeps the rig's text. `thePreflightsCallsReachTheVoiceTurnsStop`: the probe and the create are both handed to the voice turn's Stop.
- **Evidence.** The saves were already covered: `theSaveSaysWhatItDid` (saved, already there, blank, gone, deleted on the rig) and `onlyAnEmptyConversationIsRemoved`. The new test is `aSyncThatLandsDuringTheRemovalKeepsTheConversation`. In it a sync page holds its transaction through a test hook (`syncWriteHook`, as on the desktop). The removal waits, then finds the conversation filled and keeps it. The source check pins the one save-result assignment.
- **Mutation check.** Each of these is caught: a turn saved unconditionally, an unconditional delete, `ALREADY_THERE` read as not saved, a synced message overwritten, the preflight's calls not handed to Stop. One mutant is equivalent: removing the lock around the removal. The statement is single, and Android's SQLite gives the write connection to one transaction at a time, so the removal waits for the sync's transaction anyway. The lock stays as a second layer.

**Rev. 2 after ChatGPT's review 6424824792 on #2643 (P2.3, P2.4).**
- **P2.3, the screen and a removed conversation.** After a turn that saved nothing, the screen removes the empty conversation it made. It then lets go of that conversation (clears the messages, `convId = null`, `onConvChanged(null)`, as "Ny samtale" does), but only when the removal took place, the screen still shows that conversation, and nothing navigated since the turn started (`releaseRemovedVoiceConversation`). A newer conversation or a navigation is left alone. If a sync filled the conversation, it is kept and stays on screen.
- **P2.4, the saved reply.** A recorded turn saves the rig's final `done.reply`. That is what the rig records under the derived reply id (section 15), so the phone and the rig hold the same words, and a complete turn without chunks still saves its reply. An unrecorded turn keeps the earlier contract and saves the spoken chunks (`voiceReplyToSave`).
- **Evidence.** `VoiceTurnRev2Test`: `theScreenLetsGoOfARemovedConversationItStillShows` (removed and shown: let go; not removed, another conversation, none, or a navigation since: kept) and `aRecordedTurnSavesTheRigsFinalReply` (different chunk and done texts, done without chunks, unrecorded, no done). A source check in `RecordedVoiceTurnTest` pins the screen's use of both: the reply is chosen from the turn's record and `done.reply`, and the release follows the removal's result.
- **Mutation check.** Each of these is caught: the release ignores navigation, the release ignores which conversation is shown, the reply is always the chunks, an unrecorded turn uses `done.reply`, `done.reply` is not captured, and the recorded flag is never set.
- **The review's notes.** N1: the concurrency test waits 300 ms for the removal to block. That shows the removal waited behind the sync's transaction, but not that it reached the statement rather than being delayed by the scheduler. Either way it cannot delete, since the conversation then holds messages. N2: the Stop test shows both calls are handed to Stop, not that a blocked call is cut off; that rests on OkHttp's `Call.cancel`. N3: "both or neither" in this section is read with section 15's crash exception: a crash while the rig writes can leave the transcript alone.

**Rev. 3 after ChatGPT's review 6424945169 on #2643 (P2.3a, P2.4a).**
- **P2.3a, a Stop during the cleanup.** Rev. 2 returned from `withContext(NonCancellable + IO)` to a coroutine that was already cancelled, so the result could be discarded, a `CancellationException` thrown, and both the release and the rest of `finally` skipped. Now `removeEmptyVoiceConversation` runs the removal (on IO) and the decision (back on the screen's dispatcher) inside one `withContext(NonCancellable)`, so both run after a Stop and `finally` goes on.
- **P2.4a, when a recorded turn is complete.** The phone now reads a recorded turn the way the rig's journal does (`voiceTurnObserver.completedVoice`). That means one transcript, then `done`, then only blank lines up to a clean end of the stream, with words in both. `onDone` comes at that end. Some cases mean the rig did not record the turn: a non-blank line after `done`, a `done` without a transcript, a blank transcript or reply, or a second transcript. A broken stream after `done` leaves the turn unknown. In all of these the phone answers `conversation_uncertain` and saves nothing; the next sync brings what the rig has. An unrecorded turn still ends at its first `done`, as before.
- **Evidence.** `aStoppedTurnStillLetsGoAndFinishesItsCleanup`: on a single-thread "screen" dispatcher, a coroutine cancelled before the cleanup and one cancelled while waiting. Both remove off the screen, decide on it with the result, and run the rest of `finally`; a failing removal decides with false. `aRecordedTurnIsCompleteOnlyAsTheRigSeesIt`: three kinds of line after `done` (a chunk, an invalid line, an error), a disconnect after `done`, four `done`s the rig does not record, and blank lines with a clean end (complete). `anUnrecordedTurnStillEndsAtDone` covers the old contract. The source check pins the screen's call and that no unshielded removal is left.
- **Mutation check.** Each of these is caught: NonCancellable only around the removal, the removal on the screen's dispatcher, lines after `done` ignored, a recorded `done` returned at once, blank words accepted, a second transcript accepted, an unrecorded turn read strictly.
- **Known limit, not closed here.** A clean end of the stream does not prove that the rig's write succeeded. The rig ends the response after `AppendPair`, but it only logs a failed write. If that happens, the phone holds the turn under ids the rig lacks. That is the weaker guarantee accepted on 18/12; only an acknowledgement from the rig would close it.

**Rev. 4 after ChatGPT's review 6425122150 on #2643 (P2.4b, P2.4c): the rig's journal is the receipt.**
- **Why not parity.** Both findings are differences between the phone's reading of the stream and the rig's `voiceTurnObserver`: event types, order and field checks (P2.4b), and the definition of whitespace (P2.4c). The review's closing criterion asks for the same validation on the phone. That keeps two validators in step by hand, and every review so far has found another gap. It also leaves open the accepted case where both read the stream as complete but `AppendPair` fails.
- **What the phone does now.** For a recorded turn, the phone no longer stores what it read from the stream. When the stream has ended it reads the rig's journal of that one conversation (`ConversationSync.pullOne`: the same page loop, the same `applyFromRig` and the same normalization as the sync). The rig ends the stream only when its handler returns, after its journal write: the proxy copies no `Content-Length` and flushes, so the response is chunked. So what the rig recorded is readable at once. The receipt then decides (`readVoiceReceipt`). `SAVED`: the turn's message is in the conversation, as the rig holds it. `MISSING`: the rig was read and lacks the turn; nothing is stored, the screen says so, and an empty conversation made for the turn is removed as before. `UNREAD`: the rig could not be read; the conversation is kept and the next sync brings the turn.
- **What this closes.** A stream the phone accepts but the rig does not record now stores nothing, whatever the reason: a phase line, an unknown event, a chunk before the transcript, Unicode whitespace, strict JSON, or a failed `AppendPair`. The weaker guarantee of 18/12 is therefore closed for the phone's copy. A stream the phone refuses but the rig recorded (for example U+001C, blank to Kotlin) still gives `conversation_uncertain` with nothing stored, and the next sync brings it. The phone's stream rules (Rev. 3) now decide only what the screen shows and when.
- **What is removed.** `voiceReplyToSave` (Rev. 2) and the recorded turn's local save under the turn's ids. An unrecorded turn saves as before, without ids.
- **Evidence.** `aRecordedTurnStoresWhatTheRigsJournalHolds` runs the stream and then the receipt against one rig. A phase line, a chunk before the transcript and a U+0085 reply each give `MISSING` with nothing stored. A recorded turn gives `SAVED` with the rig's words over the stream's. An unreadable rig gives `UNREAD`, and a U+001C reply gives `conversation_uncertain`. Further tests: `pullOneTakesOnlyThatConversationsNewMessages` (only that conversation, after its seq; nothing from another rig's; a failed read throws and changes nothing), `theReceiptSaysWhatTheRigHolds`, and `theReceiptFindsTheTurnOnlyInItsConversation` on the real database. The source check pins the receipt in the recorded branch and that no path stores the turn's ids from the stream.
- **Mutation check.** Each of these is caught: `MISSING` read as `UNREAD`, `UNREAD` read as `MISSING`, the check made before the pull, `pullOne` walking every conversation, the client-id check across conversations, the receipt ignored, and the turn always present. One mutant is equivalent: dropping `pullOne`'s guard for another rig's or a deleted conversation, which `applyFromRig` refuses inside its own transaction anyway.
- **UX change.** A recorded voice turn reaches the phone's history when the rig confirms it, normally right after the stream. The screen shows the exchange at once as before. If the rig did not record the turn, the screen now says so ("Rig'en gemte ikke stemmeturen i samtalen").

**Rev. 5 after ChatGPT's review 6425544789 on #2643 (P2.4d, P2.4e).** The journal-based design (Rev. 4) is accepted; these two make the receipt conclude no more than its read allows.
- **P2.4d, a complete read.** `pullOne` now returns `One(result, complete)`. `complete` is true only when the conversation's journal was read to its end: the last page says there is no more, or an empty page says so. It is false in these cases: the page limit was reached, `applyFromRig` refused a page, the rig answered 410, the conversation is another rig's or deleted on the rig (no call is made then), or the read threw. The screen also counts a read it could not make (no rig key or no reference) as incomplete. `MISSING`, with its message and the removal of an empty conversation made for the turn, is given only after a complete read that holds neither message.
- **P2.4e, both messages.** The receipt checks both of the turn's ids, the transcript's and the derived reply id. A new state, `PARTIAL`, covers one without the other: section 15's crash case (the transcript kept alone), or a read whose next page failed. The conversation is kept and the sync settles the rest. `SAVED` needs both.
- **N5.** `pullOne`'s guard is kept, and now tested: for another rig's or a deleted conversation, no request reaches the rig. The guard mutant from Rev. 4 is now caught, because a call to the rig changes the read's completeness.
- **Evidence.** `pullOneSaysWhetherItReadTheJournalToItsEnd` covers a page limit (not complete), enough pages (complete), up to date (complete), a refused page, a 410, and another rig's or a deleted conversation with no request. `theReceiptSaysWhatTheRigHolds` covers the full matrix: both, one, neither after a complete read, neither after an incomplete one, and a thrown read. `aRecordedTurnStoresWhatTheRigsJournalHolds` adds a user-only journal (`PARTIAL`, the transcript stored), page one with the turn then page two failing (`PARTIAL`), and page one without it then page two failing (`UNREAD`). The source check pins `.complete`, the skipped read as incomplete, and both lambdas whole.
- **Mutation check.** Each of these is caught: always complete, a refused page counted complete, a 410 counted complete, the guard's answer counted complete, the guard dropped, the transcript alone counted as saved, partial read as missing, the read's completeness ignored, and either id check bypassed.

**Rev. 6 after ChatGPT's review 6425684461 on #2643 (P2.4f).**
- **P2.4f, a malformed 200.** `ConversationClient.messages()` read a missing `messages` as an empty list and a missing `has_more` as false, and it skipped rows it could not read. So `{}` could end a read as complete and give `MISSING`. Each message page now carries `wellFormed`: true only when the page is exactly as the rig writes it (`handleConversationMessages`). That means a `messages` array and a boolean `has_more`. Each row needs an integer `seq` rising past `after_seq`, a UUID client id, a user or assistant role, and string content. `media_jobs` must be an array or absent/null (older entries are written with null), and every media job must be readable. `takeMessages` counts a read as complete only when every page was well-formed. The items are the same as before, so the sync takes what it took. A malformed page can now only make a receipt `UNREAD` or `PARTIAL`, never `MISSING`. An empty page that says there is more was already incomplete and is now tested.
- **Evidence.** `aMalformedPageNeverEndsAReadAsComplete` covers fifteen malformed 200s: `{}`; no `has_more`; a string `has_more`; null `messages`; an empty page that says more; a row that is not an object; another role; an invalid id; no seq; a seq that does not rise; a seq not past `after_seq`; a fractional seq; content that is not a string; non-array `media_jobs`; an unreadable media job. Each one is incomplete. The test also shows that the sync still takes the valid rows of a mixed page, and that pages as the rig writes them are complete (empty; `media_jobs` null, absent, empty or with a job). `aRecordedTurnStoresWhatTheRigsJournalHolds` adds `{}`, no `has_more`, and an empty page with more, each giving `UNREAD`. The receipt matrix adds reply-only after an incomplete read, and partial after a thrown read.
- **Mutation check.** Each of these is caught: the page flag ignored; `messages`, `has_more`, seq order, integral seq, content, the `media_jobs` type, role, id, non-object row and media job each unchecked; and the page flag not carried into the read.

**Rev. 7 after ChatGPT's review 6425885989 on #2643 (P2.4g, N6).**
- **P2.4g, a contiguous journal.** The rig's seq is contiguous from 1 (`Store.Messages`). The phone now requires each row's seq to be exactly one more than the last, starting from `after_seq + 1`. It also requires `next_after_seq` to be an integer equal to the last row's seq, or `after_seq` on an empty page. Only then can the page end a receipt's read as complete. A page with a gap, such as another device's message at seq 3 with 1 and 2 missing, is therefore never complete and cannot give `MISSING`.
- **The read position.** A malformed page used to be able to move the stored `rig_seq` past rows it lacked, so later reads would never fetch them. Each page now also carries `ordered`: contiguous, with `next_after_seq`, if given, agreeing. Only an ordered page moves the position. An unordered page still gives its valid rows (they are deduplicated by client id), but `applyFromRig` keeps the position where it was and the read stops there. A following page, asked after the gap, can therefore not carry the position past the missing rows. The next read starts from the last trusted position. This protects the ordinary sync as well. A missing `next_after_seq` cannot confirm a page (it is not well-formed), but it does not contradict one, so older test servers and rigs still advance on contiguous pages.
- **N6.** A media job's `job_id` and `kind` must be strings; they are no longer coerced.
- **Fixtures.** The test servers now write `next_after_seq` as the rig does. The review was right that the earlier fixture wrote 0 on pages with rows.
- **Evidence.** `aMalformedPageNeverEndsAReadAsComplete` adds six malformed 200s, each incomplete: a gap from `after_seq`, a gap between rows, no `next_after_seq`, a `next_after_seq` that is not the last seq, an empty page whose `next_after_seq` is not `after_seq`, and a numeric job id. It also adds two reads in a row: a gapped page leaves `rig_seq` at 0, and the next, contiguous read is complete and at 3. Two more: a gapped page that says more stops the read after one request, with the position unmoved; a wrong `next_after_seq` does not move it. `aRecordedTurnStoresWhatTheRigsJournalHolds` adds the review's counterexample end to end (seq 3 alone gives `UNREAD`). All earlier sync tests pass unchanged.
- **Mutation check.** Each of these is caught: rising instead of contiguous, the position always moving, no stop after a gap, a mismatching `next_after_seq` ignored, a missing one accepted, and a coerced job id. Two lines were removed rather than kept as equivalent mutants: a redundant `wellFormed` reset, and a separate empty-page branch.

**Rev. 8 after ChatGPT's review 6426104868 on #2643 (P2.4h): one invariant for the read position.**
- **The finding.** Rev. 7 checked seq before role and client id. A page whose seq ran 1, 2, 3 but whose rows 1 and 2 could not be read (an invalid id or role) still counted as ordered. Row 3 was taken and `rig_seq` moved to 3, so the next read started after the turn and could complete with `MISSING`. The ordinary sync used the same position, so those rows were lost to it as well.
- **The invariant.** The stored read position never moves past a journal row this phone could not process in full. `messages()` now computes `trustedThrough`: the seq of the last row in the unbroken run, from `after_seq + 1`, of rows processed in full. That means an object with the next seq, string content, a user or assistant role, a valid client id, and every media job readable. The first row that fails ends the run. Rows after it are still given (deduplicated by client id), but `applyFromRig` stores `trustedThrough`, not the page's last seq, and the read stops. A `next_after_seq` that is present and disagrees makes the whole page untrusted (`trustedThrough = after_seq`). A missing `next_after_seq` does not limit the run of a page whose rows are all valid and contiguous, but it never allows `complete`.
- **Trade-off, deliberately chosen.** A row with a media type this phone does not know, from a newer rig, now stops the position at that row. Before, the row was taken without that job and the position moved on. A rig ahead of the app therefore keeps that conversation's position at the unknown row until the app is updated. Rows on the same page are still taken each time, but pages beyond it are not read. That is fail-safe: nothing is skipped without trace. The alternative is silent loss of what the phone could not show.
- **Evidence.** `ConversationSyncTest` adds four unreadable rows ahead of a valid one (an invalid id, a system role, null content, an unknown media type). In each, the valid row is taken, `rig_seq` stays at 0 and the read is incomplete; the next read of the now readable journal completes at 2. Two more cases: a non-object row ahead of a valid one keeps the position at 0, and a valid run followed by an unreadable row stops at the run's end (1). `ConversationSyncPersistenceTest.theStoredPositionNeverPassesARowThePhoneCouldNotProcess` covers the review's counterexample on the real ChatDb. The turn at 1 and 2 with unreadable ids plus another message at 3: the stored `rig_seq` stays 0 and message 3 is taken. The next read with readable ids brings the turn, completes, and stores 3.
- **Mutation check.** Each of these is caught: `trustedThrough` ignored, the run not broken by a bad row, and each of an unusable row, non-string content, an unknown media type, a non-object row or a gap left out of the run. Also caught: a disagreeing `next_after_seq` trusting the run. The non-object case first survived and needed its own test.

**After Codex review 6428979906 on #2643 (P2, the thread on `AppUi.kt` at the voice turn).** A voice turn that learns of a deletion did not mark it. If the preflight or the recorded stream answered the authority's 410, the voice turn only showed the error. A text turn confirms it (`confirmGone`) and marks the conversation deleted on the rig (`markRigDeleted`), so later sends, cloud turns included, are refused by the read-only check. The voice turn now does the same through `ConfirmedDeletion.mark`: only the rig's own 410, only when the authority's own read confirms it, and only with the conversation's reference and the rig's key. The screen turns read-only if it still shows that conversation. Evidence: `ConfirmedDeletionTest` covers the rule (a local refusal, an unconfirmed 410, another error, no reference and no key: nothing asked or marked) and pins the voice turn's catch. Mutation check, each caught: a local refusal marked, an unconfirmed 410 marked, the screen not set read-only, the mark not persisted.

### Codex fix, rev. 1 (ChatGPT delta review on `cc27d2ad`, NO ACCEPT)

- **P2-CD1.** The mark and the screen's read-only state are now one step that a Stop cannot split:
  `ConfirmedDeletion.markAfterFailure`. The whole step runs `NonCancellable`. The read and the database
  mark run on IO, and the screen is told back on the caller's dispatcher, even if the turn was
  cancelled meanwhile. A failure on the way (reference, read, mark) leaves the conversation
  unmarked.
- **P2-CD2.** A deterministic cancellation test cancels the turn while the deletion is being
  confirmed. The voice turn's call is pinned exactly: the caught error, the turn's own conversation
  and the rig the turn started on. Every argument change the review tried fails the test.
- **N1.** Negative cases: no reference, a reference that throws, no rig key, no confirmation, a read
  that throws, a refused mark and a mark that throws. In each, the screen is not told.
- Mutants: 9 of 9 caught, including the review's three.

### Codex fix, rev. 2 (ChatGPT delta review 6432620357 on `ee6a0a76`, NO ACCEPT: P2-CD2a)

- **P2-CD2a.** The test now pins the voice turn's whole `catch (e: Exception)` block, line for
  line (comments aside). An early return on Stop, a condition around the call, or anything else
  before or after the call fails it. It also pins the turn's start: the conversation comes from
  the screen (`convId`) at the very top of the turn, and is set nowhere else.
- **N2.** The cancellation test checks that the screen is told on the caller's own thread, by
  thread identity.
- Mutants: 5 of 5 new ones caught, among them an early return on Stop, the call under a condition,
  the conversation from the database, and the callback moved to `Dispatchers.Default`.

### Codex fix, rev. 3 (ChatGPT delta review 6432665825 on `ef6d8997`, NO ACCEPT: P2-CD2b)

- **P2-CD2b.** The cancellation test records the thread of every step. The reference, the read and
  the mark must run on the IO executor's own thread; the screen's update must run on the caller's.
  Moving the blocking work off IO (`withContext(io)` replaced by `run`) fails the test again.
- **N3.** The voice turn catches exactly `CancellationException` and then `Exception`. An earlier
  catch for `ConversationGoneException` or a supertype fails the test. A behavioural integration
  test of the voice screen would replace the source pinning later. It needs a testable voice
  turn, which is out of this slice.
- **N4.** Both test executors are shut down in `finally`.
- Mutants: 4 of 4 caught: no IO context, no `NonCancellable`, a catch for
  `ConversationGoneException` and one for `RuntimeException`.

### Follow-up after #2643 (N5 of review 6432702273)

- The check of the voice turn's catches reads any valid layout: `catch (e : X)`, line breaks, and
  a type with a package. Its own test feeds it each layout. The review's mutant (`catch (e :
  ConversationGoneException)` before the pinned catch) is caught.

## 21. Slice 3f: Android records tool turns

**What changes.** The phone's tool turns (`/api/v1/tools/chat/stream`, on the rig's model or a cloud model through the rig) now carry the two U1-S2 headers, so the rig records them (section 14). Their cards are confirmed with the same headers (`/api/v1/tools/confirm`).
- **Preflight.** `RecordedRigTurn.tools` runs the chat turn's preflight in this order: the binding; in cloud mode, the reachability probe (so an unreachable rig still gives its own message); O6 (the conversation bound to this rig and created there, source `tools`); and the binding again. A turn whose rig keeps no conversations is unrecorded, exactly as before. Send and retry use the same message id, so a retry is recorded once.
- **The stream.** As with the document turn, a rig that records the turn says so before it runs it (`X-Kaliv-Conversation-User-Seq`). A 2xx without that header is `turn_not_recorded`, and its answer is not shown. A non-2xx is typed. Only the authority's own 410 is a deletion; `confirmation_in_progress` (a confirmation of this turn is under way) is a type of its own. A stream that ends without its result, for a reason that is neither the rig's typed decision nor Stop, is `conversation_uncertain`. An error line is the worker's own failure, which the rig records nothing for, so it keeps its own text. The body is unchanged.
- **The card.** `CardOwner` keeps the record the turn ran with, and `toolsConfirm` sends it as the two headers. The rig's own refusals before the worker (nothing was sent) are typed by `ofConfirm`, and `ToolConfirmationPolicy` maps them:
  - `confirmation_not_bound` (expired, used or never bound), `confirmation_bound_to_turn` and `unrecordable_turn`: the card is no longer active.
  - `turn_in_progress`, `confirmation_in_progress`, `confirmation_capacity`/`confirmation_unverifiable` (503) and a 503 without a reason: the card stays for a retry, with a retry sentence that promises nothing. At capacity the binding is intact. After a failed write of the held cards they are already retired, so the next try can answer `confirmation_not_bound` and the card then resolves as no longer active. A 503 without a reason can also be the worker's own (its `detail`), so it is not read as the store's.
  - `turn_already_recorded`: the card is resolved with a note, and the answer comes with the next sync.
  - The authority's 410: the conversation is deleted.

  The worker's own answers (410 expired, 409 no longer active) keep their status and their earlier meaning.
- **The answer to a card.** For a recorded turn, the confirmation's final answer is saved under the reply's client id, the id the rig records it under, so the two copies are one message. Outcome lines (expired, no longer active, answered elsewhere, deleted), this device's notices, and media carried to a next card stay this device's own notes, without an id.

**What does not change.** The tool request, the gate, the cloud rules and the card's UX. The turn itself is saved as chat and document turns are: the user message and the reply under their ids, a stopped reply as provisional, and the rig's words winning on the next sync.

**Rev. 1 after ChatGPT's review 6429113092 on #2649 (P2.1, P2.2).** The reply's client id is reserved for the turn's final answer (`RecordedToolSave.plan`).
- **P2.1, media before a card.** A parked turn's media were saved under the reply id. The final answer then found the id taken, and its words were not saved. They are now kept as a local note without the id, on both send and retry, as media carried to a next card already are.
- **P2.2, a refused later model call.** This device's line was saved inside the answer under the reply id. The rig records only the answer and its media, so a sync replaced the text and removed the line, which broke #2586's durability. For a recorded turn, the row under the id now holds the rig's answer, and the line is a separate local note after it. The screen still shows both at once.
- **N2/N3.** `confirmation_in_progress` is tested through the confirmation itself (typed, card kept, the app's sentence). The not-recorded sentence no longer names document answers.
- **Evidence.** `RecordedToolSavePersistenceTest` (Robolectric, real ChatDb, sync both before and after the local save, and again):
  - media, card, approve: one media note and one answer with its words;
  - deny: the same;
  - a refused later call: the answer with its media under the id and the line once;
  - the plan's cases.

  The source checks pin both routes to the plan. Mutation check, each caught: the parked row taking the id, the line inside the reply, the answer not cleaned, either note dropped, the id not from the plan, and `confirmation_in_progress` untyped.

**Rev. 2 after ChatGPT's review 6429338013 on #2649 (P2.2a).** The reply and its note were two writes; on the retry path there were even two IO blocks with a suspension between them, so leaving the chat or a crash could keep the answer and lose the refusal line. `ChatDb.addReplyAndNote` now writes the reply row and the note in one transaction under the persist lock, on both send and retry: both are kept or neither. Evidence: `theReplyAndItsNoteAreOneWrite` (real ChatDb). A note refused by an SQLite trigger takes the reply with it; written again, both are there once; a gone conversation writes nothing; a note alone is written. The source checks pin the single call on both routes and that no separate reply or note write is left. Mutation check, each caught: committing despite a failed write, the note dropped in the transaction, the retry's note dropped.

**Known limits.**
- **Phone rows the rig never journaled.** A reply the phone saved under the reply id may never have been journaled by the rig, for example a stopped turn, or one whose result the rig's observer refused. Chat and document turns share this class (#2641). Voice closed it with the journal receipt (section 20); a follow-up slice can do the same for all recorded turn types.
- **Not marked deleted locally.** The authority's 410 on a confirmation resolves the card, but the conversation is not marked deleted there; the next sync marks it.
- **Desktop.** Desktop tool turns are a separate slice. The desktop has no voice, so section 20 has no desktop counterpart.

**Evidence (JVM, not physical).**
- `RecordedToolTurnTest`:
  - the headers, with a body identical to the unrecorded one;
  - `turn_not_recorded` (no seq, 0, -1, not a number);
  - eight typed answers plus the authority's 410;
  - three cut streams `conversation_uncertain`, and an error line keeps its text;
  - an unrecorded turn as before;
  - the binding before and after the preflight, bind refused, and Stop during the preflight;
  - a parked turn's card confirmed with the turn's headers;
  - eight typed card refusals, the authority's 410, and the worker's 410/409 with their status;
  - the screen's wiring (both routes, both cards, the confirmation, the reply id, and no unrecorded call left).
- `ToolConfirmationPolicyTest` covers the classification by reason, and that only a recorded turn's answer is saved under the reply id, with outcome lines, notices and carried media without it. The existing route tests (`RecordedRigTurnTest`) pass with no conversation reference.
- **Mutation check.** Each of these is caught:
  - the stream's headers dropped;
  - no seq check;
  - an error line read as uncertain;
  - no uncertain at all;
  - the confirmation's headers dropped;
  - `confirmation_not_bound`, `confirmation_unverifiable` or `confirmation_in_progress` untyped;
  - answered read as no longer active;
  - unavailable not retried;
  - an outcome line saved under the reply id;
  - the deletion unclassified;
  - the second binding check dropped;
  - the wrong source;
  - the screen's confirmation without the record.

### Follow-up: a card's 410 marks the conversation (parity with #2663 P2.1)

- When the rig itself answers 410 to a tool card's decision, the conversation that proposed the
  card is now marked read-only on Android too. It is marked only when the authority confirms
  the deletion on the card's own rig (`ConfirmedDeletion.markAfterFailure`, as for voice). A
  worker's 410, which means an expired card, is a different error and marks nothing.
- The call is pinned exactly: the error, the card's conversation (`ownerConv`) and the card's
  rig. Mutants: 4 of 4 caught.

## 22. Slice 3c-3: Android offers a retry for an unanswered message after a reopen

**Owner decision.** Anders, 19/12 (#2541 comment 7876084291): show "Prøv igen". Until now (section 9, "Retry"), a message's client id was saved but not restored onto the screen, and error bubbles are not saved. So after a reopen or restart, an unanswered last message offered no retry, and writing it again became a second user message on the rig.

**What changes.**
- `ChatDb.loadMessagesWithMedia` returns each message's `client_id`, and the chat screen puts it back on user messages when it opens a conversation.
- If the conversation then ends in a user message (`ReopenRetry.offers`), the screen adds an error bubble ("Beskeden blev ikke besvaret …"). Like every error bubble, it is shown only: never saved, never sent as history. Its retry is the existing one, so it sends the message under its saved id with the history before it (`TurnHistory.forRetry`), on the current route. The rig therefore records the message once.
- An answer the rig already holds is refused before the model (`turn_already_recorded`, the app's own sentence), and the sync brings it.
- No bubble is offered while a turn is running (it may still answer the message), or for a conversation deleted on the rig.

**Not changed.** The retry itself, the routes and their checks. ~~A message saved without an id (an older one) gets a new id on retry, as before.~~ *Superseded by rev. 2 (P2.2): a message without a saved id is not retried at all.*

**Evidence (JVM; the database test runs on Robolectric).**
- `ReopenRetryTest`: only an unanswered last message is offered (answered, empty, while busy, and deleted on the rig are not). The screen's wiring is pinned: ids restored for user rows only; the bubble only from the rule, once, as an error bubble; the retry's reuse of the id; the deletion mark read in the load on IO.
- `ConversationSyncPersistenceTest.loadedMessagesCarryTheirClientIds`: the ids, with null for a message saved without one.
- The retry under a saved id is covered by `RecordedRigTurnTest` (a retry of an older message sends it under its client id).

**Mutation check.** Each of these is caught: the busy check dropped, the deletion check dropped, any last message offered, the id not read, the id not restored.

**Limits.** A desktop slice follows. The bubble is not a check with the rig: an answer another device recorded meanwhile appears only after the next sync, and a retry before that is refused as already answered.

### Rev. 1 (on #2649)

- P2.1: a tool message retried after a reopen is sent under its saved id, because tool turns
  are now recorded (#2649). The rig's fences apply before the worker: a chosen chain gives
  `confirmation_in_progress`, an answer gives `turn_already_recorded`, and one chain is allowed per turn.
  A route change between the message and its retry keeps the id.
- N2: the reopen step is one pure function, `ReopenRetry.restore`. A Robolectric test runs the chain
  from the saved rows on the real `ChatDb` to the retry's id, with and without a deletion on the rig.

### Rev. 2 (ChatGPT review on `f7286e34`, NO ACCEPT: P2.1a, P2.2; N3, N4)

- **P2.2: a retry needs a saved id.** `ReopenRetry.retryId` returns only a saved, valid
  client id. A message without one (saved before U1, or a voice transcript) is never retried:
  - no reopen offer (`offers` checks the last message's id);
  - no arrow on its error bubble (`canRetry`);
  - no fresh id in the retry itself.

  A fresh id would differ on every retry and reopen, so the rig could record the message
  twice. With the saved id, the same message is recorded once however often it is retried and
  reopened. A test on the real `ChatDb` reopens three times and gets the same id each time.
- **P2.1a: each route checked on its own call.** The test reads the arguments of each route's
  own call (`RecordedRigTurn.tools`, `.rag`, `.run`; balanced parentheses) and requires
  `userMessageId = userMessageId` and `conversationRef = convRef` there. The id is set once in
  the retry and never reassigned. Giving any one route a fresh id fails the test.

### Rev. 3 (ChatGPT review on `51d82cb8`, NO ACCEPT: P2.1a; N5)

- **P2.1a.** The route test now splits each call's arguments at top-level commas, which handles
  nested calls, lambdas and strings. It requires the *whole* value of `userMessageId` to be
  exactly `userMessageId`, and of `conversationRef` to be exactly `convRef`. An expression built
  from the id (for example `userMessageId.uppercase()`) fails it on every route.
- **N6 (second review; N5 in the first).** The rev. 0 line about a fresh id for a message without one is marked as superseded.
- **N7 (second review on `51d82cb8`; follow-up, not in this PR).** The arrow can show while a
  retry is temporarily blocked (a running turn, a card waiting, or a deletion on the rig). The
  retry itself refuses in each case, so this is UX only.
- Mutants: 7 of 7 caught: `userMessageId.uppercase()` and `userMessageId.take(0)` on each of the
  three routes, and `convRef?.trim()` on the document route.

### Rev. 4 (ChatGPT review on `5d9e203b`, NO ACCEPT: P2.1b; N8, N9)

- **P2.1b.** The route test reads the retry's code with its comments blanked out, so a
  commented-out argument can never stand in for the real one. A named argument given twice
  fails the test instead of silently overwriting the first. Both readers (call arguments and
  named arguments) step over string and char literals, escapes included, so a parenthesis, a
  quote or a comma inside a string is not structure.
- **N8 (bounded on purpose).** The reader does not try to be a Kotlin parser. It reads only
  from the retry's start to its closing brace. It refuses, rather than guesses, a raw string, a
  template that holds a literal, and a literal that does not close on its own line; the retry
  has none of these. Generic type arguments are not read; a comma in them could only make the
  test fail, not pass.
- **N9.** The doc-line finding is numbered as in both reviews.
- Mutants: 6 of 6 caught. On each route, a changed id (`uppercase()` / `take(0)`) next to a
  commented copy of the old value, once as a block comment and once as a line comment.

### Rev. 5 (ChatGPT review on `3408130d`, NO ACCEPT: P2.1c; N10)

- **P2.1c.** Kotlin nests block comments, and the reader stopped at the first `*/`. The reader
  no longer guesses where a block comment ends: it refuses every block comment (the retry has
  none). There is now one comment reader (`scanCode`), shared by the retry's body and the
  reader's own test.
- **N10.** `callArgs` looks for the call in code only. A call written inside a string is not found.
- Mutants: 6 of 6 caught. On each route: a changed id next to a nested block comment holding
  the old value, and a changed id next to a line comment holding it.
- **N3 (limitation).** A parked tool turn whose media were saved as a local assistant note
  (#2649, `RecordedToolSave`) ends in an assistant row, so the reopen offers no retry for it.
  The rig still holds the turn, and its answer comes with the sync; restoring a parked
  confirmation after a reopen is a later slice.
- **N4 (limitation, existing O5 behaviour).** On the direct cloud route the model is called
  before the turn is recorded on the rig, under the same id. The rig's fences therefore apply
  to the record, not to the cloud call.
- Mutants: 9 of 9 caught. They include one per route (tools, document, chat each given a fresh
  id), a fresh-id fallback in the retry, the arrow without the id check, and `retryId`,
  `offers` and `canRetry` without the id check.

**P2.1, P2.1a and P2.1b of the reviews of #2668, on Android.** The phone's retry (#2650) had the
same gap: a saved id protects against running an action twice only if the rig recorded the turn.
`RecordedRigTurn.tools` now refuses a retry without a record, marks an unrecorded first turn as
never to be sent again (`message.repeatable`, `ChatDb.markNotRepeatable`) before the request, and
sends nothing to a rig that did not answer its one probe. Stop and the binding are read last.
Messages saved before the column are kept and shown, never offered after a reopen; this holds for
chat and document messages too (N1).

Rev. 1 (ChatGPT review on `971697f2` of #2671, NO ACCEPT: P2.1, P2.2; N1-N4):
- **P2.1:** a tool retry asks the database first (`ChatDb.mayRepeat`). A marked or missing row is
  refused before anything reaches the rig, whatever id the screen still holds.
- **P2.2:** the screen's id is taken away in the turn's own course, right after the request, and
  only while the screen still shows that turn (`ReopenRetry.withdraw`), not in a task of its own.
- **N2:** `mayRepeat` and `markNotRepeatable` answer false by default. **N4:** the refused note's
  contract is tested as false, not an exception.
- Mutants: 5 of 5 caught.

### Android: the line under an interrupted reply is never history (P2.2 of the review of #2668)

As on the desktop (section 24). A stopped or cut-off reply was kept as "text + _[afbrudt]_",
so the line went to the model as Kaliv's own words in the next chat turn, a retry and a spoken
turn's history.

- `logic.InterruptedReply`: the line is `Msg.note`, shown under the text and never part of it.
- `message.provisional` is 2 for a reply saved as only what arrived. 1 is a row from an earlier
  version, whose last paragraph is the line. A row is split by that value, never by its words.
- Sharing, export, the list's preview and the import's duplicate check see the text with its
  line, as before (`ChatDb.loadMessages`).
- Known limits: a conversation imported from a file holds the line in its text, as does a row from
  before `provisional`; nothing in them tells it from an answer.

Rev. 1 (ChatGPT review on `e373b5fb` of #2680, NO ACCEPT: P2.1): a reply cut off after only spaces or
an emoji is empty once cleaned. It was shown with its line but not saved. It is now a failed turn
everywhere (`InterruptedReply.ending`, used by send and retry): an error with a retry, not saved,
not shared, not history.

## 23. Slice 3f-2: the Windows desktop records tool turns

**What changes (as Android, section 21, with its review rounds' lessons).**
- **The turn.** The desktop's tool turn (`/api/v1/tools/chat/stream`) carries the U1-S2 headers. `DesktopToolTurn.run` checks the read-only mark before and after the preflight and runs the O6 preflight as source `tools` through `ConversationRecording.prepareTurn`, as `DesktopRagTurn` does. The binding check before it stays. The user message is saved with its client id.
- **Typed answers.** A 2xx without a positive `X-Kaliv-Conversation-User-Seq` is `turn_not_recorded`, and its answer is not shown. Only the authority's 410 is a deletion; it is confirmed and marked as the chat turn's is, and the screen turns read-only. A recorded turn's other non-2xx answers are typed (`confirmation_in_progress` included). A broken request, or a stream without its result, is `conversation_uncertain`. An error line keeps its own text.
- **The card.** The card keeps the turn's record (`pendingCardRecord`, cleared with the card) and `toolsConfirm` sends it as the headers. `ofConfirm` types the rig's own refusals before the worker. Here a 503 without a reason stays the worker's (status kept), the point raised as N1 on #2649. `chatCardFailure` classifies them before the agent cockpit's shared rules:
  - `turn_already_recorded`: resolved with a note, and the answer comes with the sync;
  - busy or undecidable: the card stays;
  - not bound, bound to the turn, unrecordable: no longer active;
  - the authority's 410: deleted.
- **The saves.** `DesktopToolSave.plan` decides what is saved. For a recorded turn, the rig's answer (not blank) goes under the reply id, and the refused-call line becomes a local note beside it. The answer of an ordinary turn and the confirmation's final answer are saved this way, and `DesktopChatDb.addReplyAndNote` writes both in one transaction. Media queued before a card were already a local note without an id on the desktop (P2.1 on #2649 does not arise). An unrecorded turn saves its shown words without an id, as before.

**Evidence (JVM, not physical).**
- `RecordedToolDesktopTest` (a local HTTP rig):
  - the headers and the body unchanged against an unrecorded turn;
  - not recorded, six typed answers and the authority's 410, a cut stream as uncertain, an error line not uncertain;
  - the read-only mark and the binding before and after the preflight;
  - a parked turn's card confirmed with the headers, an unrecorded card without;
  - eight typed card refusals, the authority's 410, and the worker's 410/409/503 with their status;
  - the card's handling of each;
  - the plan;
  - the screen's wiring, where every exit that clears the card clears its record.
- `DesktopToolSaveDbTest` (real SQLite): a failing note takes the reply with it; written again, both once; written again, no double reply; a gone conversation writes nothing; a note alone; the connection commits afterwards.
- Three older source tests follow the new code and still require the same: the call's conversation id, and the saved words through the plan in one write. A trusted-error guard caught a `ToolsException` built in the policy, which now uses the classification directly.
- **Mutation check.** 14 of 15 caught:
  - the stream's headers dropped;
  - the seq check;
  - an error line read as uncertain;
  - a cut stream untyped;
  - the confirmation's headers dropped;
  - `confirmation_not_bound` or `confirmation_in_progress` untyped;
  - answered read as gone;
  - unavailable not kept;
  - a blank answer taking the id;
  - the line inside the reply;
  - the wrong source;
  - the second mark check dropped;
  - the card without its record.

  The survivor, committing despite a false result, is equivalent: both rows go to one conversation under the persist lock, so the note can only fail after the reply by throwing, and that rolls back (tested).

### Rev. 1 (ChatGPT review on `1b5e5736`, NO ACCEPT: P2.1-P2.4)

- **P2.1: a card's 410 marks the conversation.** `DesktopConfirmedDeletion.mark` is shared by the
  tool turn and the card's decision. Only the rig's own 410
  (`ConversationGoneException.fromRig`), confirmed by the authority's read, marks the
  conversation read-only. The card's decision confirms on the card's own rig
  (`rigKeyFor(confirmationConfig…)`) with the record captured with the card, and marks the
  conversation that proposed it (`ownerConv`). A worker's 410, an expired card, is a different
  error and marks nothing.
  *Same gap on Android (#2649): a card's 410 does not mark. That is a follow-up.*
- **P2.2: a refused save is a failure.** `addReplyAndNote` answers false when the conversation
  is gone or read-only on this pc. `requireSaved` turns that into an error, on both saves:
  - the tool turn's save ends in `endTurnAfterFailure`, so the answer stays shown and is marked
    "ikke gemt på denne pc";
  - the card's save goes through `save {}`, which reports it once.

  Neither sends anything again, and neither reopens a card.
- **P2.3: the card chain is a class with its own behaviour.** `DesktopCardChain` holds the
  record:
  - `park` (the first card);
  - `answered(anotherCard)`: a chained card keeps the record, and the final answer takes it and
    lets it go;
  - `release` (a released card);
  - `finalPlan` (saved under the turn's reply id, with the refusal line as a note).

  A test follows a recorded turn → a card → a chained card → the final answer. The answer is
  saved on the real database under the reply id, with the note without one, and the record is
  released. The screen's wiring is read argument by argument from `send` and `decide`, without
  comments, with whole values (`SourceReader`).
- **P2.4: tools on the rig's route only.** `DesktopToolTurn.run` refuses a turn outside the
  rig's own route (`ToolsNeedRigException`) before anything is sent. The tools switch is
  offered only on that route (`toolsReady`). A rig that keeps no conversations still answers,
  unrecorded (O6 compatibility).
- **N1 (follow-up, RAG and tools).** A failed read of the mark is reported as a deletion here,
  as on the document route. `STORE_UNAVAILABLE` would be truer; both routes change together.
  **Closed after #2683:** a failed read also locked the conversation on screen. The document and
  tool routes and the card's decision now refuse with `ConversationUnreadableException`: nothing is
  sent, the text says that this pc could not read the conversation, a retry or the card stays, and
  nothing is locked. `STORE_UNAVAILABLE` speaks of the rig's store, so it was not used.
  "Nothing is sent" means neither the turn nor a card's decision; the preflight may already have
  asked the rig and created the conversation there when a late read fails (N3 on #2685).
  P2.1 on #2685: a read that fails after an unrecorded tool turn was marked takes the mark back
  (`undoNotRepeatable`): it was the first send and nothing left this pc. If that fails too, the
  mark stays and the text asks for the message to be written again.
- Mutants: 14 of 14 caught. They include the review's: the card's record always null, and the
  refusal line not passed on.

### Rev. 2 (ChatGPT review on `0a21d2d5`, NO ACCEPT: P2.1a; N5-N8)

- **P2.1a.** When a card is released, its deletion mark now comes before its line is saved on this
  pc, so a failing save can no longer skip the mark. A UI test drives the whole decision against
  a fake rig:
  - the turn is recorded;
  - the rig answers the card with its own 410;
  - the authority's read confirms the deletion;
  - every save on this pc fails.

  The conversation is marked read-only and the card is released. The old order (save before the
  mark) fails the test.
- **Follow-ups, not in this PR:**
  - N5: bind the card's conversation to the card itself, not to the decision.
  - N6: client actions run before the card's state is updated.
  - N7: a behavioural test of the whole card lifecycle (begun with the P2.1a test).
  - N8: a non-rig route still saves the user message before it is refused.

## 24. Slice 3c-4: the Windows desktop offers "Prøv igen"

Owner decision 20/12 (#2541 comment 7886754545): build retry as on Android. It builds on the
desktop's recorded tool turns (section 23), so a retried tool message is recorded with its id.

- **During the session.** A turn that gave nothing (tools, document or chat) leaves an error
  bubble with "Prøv igen". A cut-off reply is kept (provisional) and the sync brings the rig's
  whole one, so it offers no retry.
- **After a reopen.** `DesktopRetry.restore` shows the saved rows. User messages keep their
  saved client ids (`loadMessages` now returns `client_id`). An unanswered last message with a
  saved id gets an error bubble that offers "Prøv igen". A conversation deleted on the rig gets
  none, and a failed read of that mark counts as deleted.
- **One path.** `send(retry)` runs a retry on the same path as a new message. A retry drops its
  error bubble, keeps the composer, and sends under the message's saved id on every route. The
  history is what came before the message. Storing the user message again is the same row
  (`addMessage` is idempotent by client id). The rig refuses an answer it already has
  (`turn_already_recorded`), and the sync brings that answer.
- **Error bubbles are never history.** This holds for a first send too (Android parity), and for
  every line that only says a turn failed: a failure outside the request
  (`endTurnAfterFailure`), a card's failure without a bubble, and a refused new message.
- **Deliberate limits (fail-closed).** Only the last bubble offers a retry, so a retry never
  runs under a later turn. A message saved before U1 has no client id and is not retried,
  because a new id could make the rig record it twice. A refused retry keeps the message, and its
  bubble offers the retry again unless the conversation is now read-only.
- Tests: `DesktopRetryTest` (5, including the chain on the real `DesktopChatDb`). Mutants: 7 of 7
  caught. Full desktop suite green.

### Rev. 1 (ChatGPT review on `1e8bf70e`, NO ACCEPT: P2.1-P2.3; N1-N3)

- **P2.1: only a recorded tool turn may be sent again.** A saved id protects against running an
  action twice only if the rig recorded the turn. `DesktopToolTurn.run` therefore:
  - refuses a retry that gets no record (`ToolRetryNeedsRecordException`); nothing is sent;
  - lets a first turn without a record give up its saved id (`forgetClientId`) before the request.
    It is then never offered again, in the session or after a reopen. Checking only at the retry
    would not be enough: a rig that has begun to record meanwhile would take the id as new;
  - sends nothing to a rig that does not answer the probe at all. That message keeps its id, so
    "Prøv igen" works when the rig is back. O6 is unchanged for a rig that answers.
- **P2.2: this pc's status line is not part of the answer.** `UiMessage.note` holds
  "[afbrudt: ...]" and "[ikke gemt på denne pc: ...]"; it is shown under the text and never sent.
  An interrupted reply is saved as what arrived, with `provisional`; reopened, it shows
  "[afbrudt]" (the reason is not saved). Rows saved earlier are split by `InterruptedReply`.
- **P2.3: the retry is tested through the window** against a simulated rig: the request's ids and
  history, one user row and one bubble, the draft, and a refused retry, on the chat and tool routes.
- **N1:** a turn that ends without a word is an error, is not saved, and can be retried.
- **N2:** `DesktopRetry.Target` names its conversation.
- **Found on the way:** the chat showed the general error text for `ToolsNeedRigException` (#2663).
  Every `ToolTurnNotSentException` now shows its own sentence.
- **Open, Android:** the same P2.1 gap is on main since the retry there; it is fixed in the Android
  follow-ups PR. A card's failure line is still saved as a message: it states what became of the
  proposed action.
- Mutants: 14 of 14 caught, the three from the review included. Full desktop suite green (827).

### Rev. 2 (ChatGPT review on `fd3deee1`, NO ACCEPT: P2.1a, P2.1b, P2.2a; N4-N6)

- **P2.1a: whether a message may be sent again is saved, not inferred.** `message.repeatable` is
  set when a user message is stored and cleared (`markNotRepeatable`) before an unrecorded tool
  turn is sent. This replaces rev. 1's removal of the id; the id stays for the sync. Messages from
  before the column are 0, whatever route they took: kept and shown, never offered.
- **P2.1b, N4: one probe, and the checks come last.** The preflight's own probe also decides
  whether the rig is unreachable (`onNotKept`). The mark is written only in a writable
  conversation, under the same lock. Binding and deletion are read again after it, right before
  the request.
- **P2.2a: a row is split by how it was saved.** `provisional` is 2 when the text is only what
  arrived and 1 for rows saved before this PR, whose last line is "[afbrudt: ...]". Any other row
  is its whole text, also when it ends in "[afbrudt]".
- **Known limit:** a reply interrupted before `provisional` existed (U1-S4) keeps the line in its
  text; nothing in the row tells it from an answer.
- **N6:** the UI tests ran 7 times under full CPU load without the failure; its cause is not found.
- Mutants: 12 of 12 caught. Full desktop suite green (829).

### Rev. 3 (found by the author after the ACCEPT on `d4d51ae2`)

- **The answer is kept apart from the bubble.** Each part of a streamed answer was added to the
  bubble by a task of its own, and the turn's end read the bubble to decide what to save. The end
  can run first: 29,875 of 128,594 rounds in a test scene whose work all ran on the UI thread. An
  answer that had arrived was then called empty and not saved (since rev. 1, N1); before that, its
  last words could be missing in the database. The turn now collects the text itself
  (`arrived`), and the end reads that. How often it happens in the app's window is not measured.
- Test: `anAnswerIsWholeWhateverOrderItsPartsAreDrawnIn` runs the newest waiting task first.
- **N7:** `bothFormatsOfAnInterruptedReplyGiveWay` covers `provisional` 1 and 2 in the sync.

### Rev. 4 (ChatGPT review on `e93dd3f1`, NO ACCEPT: P2.3a, P2.3b; N8, N9)

- **P2.3a: a turn owns its answer and its updates.** `StreamedTurn` collects text, source and
  document sources. Every update a turn launches runs through `whileOpen` and does nothing after
  `end()`, which is the first thing after the request. A late one cannot change the finished
  bubble, the source badge, or a later turn's bubble at the same place. Shown, saved and judged
  empty is `end()`'s one snapshot. The tool turn's status updates are bound the same way.
- **P2.3b: a failure while a deletion is confirmed or marked never skips the turn's end.** The chat
  turn uses `DesktopConfirmedDeletion.mark`, as the tool turn and the card do. A conversation that
  is marked still takes no reply.
- **N8:** the test queues the first words and the rest separately, by the rig's gates.
- **N9:** a broken stream is covered in the reversed order too. `ChatRouter` never changes source
  after part of an answer (it throws), so a fallback cannot mix two. The document route shares
  `StreamedTurn` and is covered by its unit test and the wiring test, not through the window.
- Mutants: 6 of 6 caught. Full desktop suite green (836).

### Follow-ups after the landing of #2668 (N10-N13)

- **N13: a reply this pc did not store says so.** The chat turn checks what `addMessage` answers.
  A read-only conversation and a failed write have texts of their own; an interruption's line stays
  beside it. The chat showed the general error text for `LocalSaveRefused` (also from the tool turn
  and the card, #2663); it now shows the sentence.
- **N11:** the chat and tool turns also end their `StreamedTurn` in `finally`; the shared guard
  (`workflow_agent3_pkt8_integration_chrome.py`) requires it.
- **N10:** `StreamedTurn` keeps its documented contract: `whileOpen` and `end` on the UI thread.
- **N12:** a deletion that fails after part of an answer cannot occur: the rig's 410 is read from
  the status line, before the first word. No test pretends otherwise.
- **N9:** the document route is tested through the window: a retry, the source, a cut-off answer.
- Mutants: 4 of 4 caught.

Rev. 1 (ChatGPT review on `1e0ec6a0` of #2679, NO ACCEPT: P2.1, P2.2):
- **P2.1:** a failed local save no longer ends the turn early. `saveReply` runs the route update
  whatever the save did and gives the failure back; it is shown, and O5 still writes a cloud answer
  to the rig, under its own binding and read-only rules.
- **P2.2:** every save asks the conversation why it was refused (`takesMessages`), so a failed write
  is never called a deleted conversation. There is no default.

### Android: a reply the phone did not store says so (parity with N13, #2663 P2.2 and #2679)

- **The gap.** The phone ignored what `addReplyAndNote` and `addMessage` answered. A refused save
  (read-only or gone conversation, failed insert) was silent: the answer was on screen and gone
  after a reopen. A database exception was not caught where the turn ends: `busy` stayed set and
  O5 was skipped.
- **Now.** `logic.LocalSave` runs every save of an assistant line: send, retry, a card's answer and
  notes, a card's expiry. A failure is a line under the bubble, `[ikke gemt på telefonen: ...]`,
  after any `[afbrudt]`. As a `note` it is never history. The turn goes on, so O5 still runs.
  The reason comes from the write itself (rev. 1).
- **After a switch** only the very message is marked, never an equal row in the reloaded list.
- **A card's expiry line** was saved in the card's own effect, which ends when the card goes. It is
  now saved in the screen's scope.
- **Not covered.** The screen wiring is checked in the source, not through a running window. The
  user message (`TurnAdmission`) and spoken turns (`VoiceSave`) have their own checks already.
- Mutants: 8 of 8 caught.

Rev. 1 (ChatGPT review 6484514634 on `bde012d0`, NO ACCEPT: P2.1, P2.2):

- **P2.1: the reason is the write's own.** `addReplyAndNote` and `saveLine` answer `LocalSave.Outcome`
  (stored, read-only, failed), decided inside the locked write. Nothing is read afterwards, so a
  deletion that lands after a failed write cannot rename the failure. `takesMessages` is gone.
- **P2.2: a card's lines have an order and an owner.** `LocalSave.cards` is a queue that lives with
  the app: an expiry line, a card's answer and its notes are added in the step that shows them, so
  leaving the screen does not stop them. Send, retry, a spoken turn's save and a reopen wait until it
  is empty, so the line is never stored after the next question. (The same gap existed for a card's
  answer: the card went before the answer was stored.) The expiry line is saved to
  the card's owner, not to the conversation shown.
- **N1:** send and retry end through one function, `LocalSave.finishTurn`: save, line, O5, release
  in `finally`. It is tested with a failing database.
- **N2:** the comments on O5 and on screen changes after a suspension say what happens now.
- **Not covered.** The queue is in memory: if the process dies before a queued line is written, the
  line is lost. A card whose screen is left before its time is up still leaves no line, as before.
- Mutants: 10 of 10 caught, after the leaving test was tightened (a save that starts only when asked
  for had survived it).

Rev. 2 (ChatGPT review 6485527610 on `26b07632`, NO ACCEPT: P2.2a, P2.3; P2.1 closed):

- **P2.2a: a card's answer and note are one step.** `ToolConfirmationPolicy.Host.persist` gets every
  line at once, and the screen puts them all in the queue (`Queue.addAll`) before its first
  suspension. Tested with a UI thread that never gives the card's coroutine a second turn: whoever
  waits for the queue still sees both lines.
- **P2.3: no turn starts from a conversation that is not on screen yet.** `ConversationOpen` closes
  send, retry, the offline queue and voice from the moment the list is cleared until its messages and
  metadata are published in one step. An opening that was left publishes nothing and does not open
  the gate for its successor; a failed read does not close it for good.
- **N3, known:** the queue waits for every conversation's lines, without a time limit. A line that
  fails lets the next one through; a storage thread that never returns would hold send and reopen,
  as it would hold every other read and write of the same database.
- **O5 when the screen is left** during a turn's end is not guaranteed, as before.
- Mutants: 10 of 10 caught (one by `ToolConfirmationPolicyTest`, the rest by `LocalSaveTest`).

Rev. 3 (ChatGPT review 6486866136 on `035d6818`, NO ACCEPT: P2.3a; P2.2a closed):

- **P2.3a: a conversation that could not be read is not an empty one.** `ConversationOpen` has three
  states: ready, loading, failed. A failed read is not thrown into the screen's effect any more; the
  chat stays closed for turns, says "Samtalen kunne ikke hentes på telefonen." and offers "Prøv igen",
  which reads it again. This replaces rev. 2's rule that a failed read opened the gate.
- **A -> B -> A:** only the last opening decides, whether the others end with rows, a failure or a
  cancellation. Tested with held reads in each combination.
- **N5:** read-only is published with the messages, not by a read of its own. A mark that lands while
  the rows are read is kept.
- Mutants: 8 of 8 caught, one only after a test for a cancelled opening was added.

Rev. 4 (ChatGPT review 6487350047 on `9e5ea7a1`, NO ACCEPT: P2.3a missing metadata, P2.3b):

- **P2.3a: a conversation that is not here is a failure.** The read gives null when there is no
  metadata, and `ConversationOpen` ends as failed. An existing conversation without messages opens
  as before. The metadata is read last, so one deleted during the read is missing, not empty.
- **P2.3b: only a READY conversation is left as it is.** "Prøv igen" twice cancelled the first read,
  and the second was skipped because the id was the same: closed, with nothing under way. The whole
  step (skip or not, clear, wait, read, publish) is now `ConversationOpen.open`, which the screen's
  effect only calls; it is tested by cancelling and restarting it on the same id.
- **N5:** the retry offer uses the read-only state on screen, so a mark that landed during the read
  removes it too.
- Mutants: 6 of 6 caught.

## 25. Slice 5: "Slet" on the phone also deletes on the rig

Owner decision (Anders 24/12, #2541): "Slet" also deletes on the rig. His decision of 17/12 stands beside
it: another device that already has the conversation keeps its own copy, marked as deleted.

- **One rule.** A conversation removed on the phone is remembered by its rig id (`removed_conversation`), in
  the same transaction as the removal and for good. A sync never takes it again, and when the rig's list
  holds it, the sync deletes it there. So a rig that was off, an error, a lost grant or a new pairing needs
  no queue: the next time the conversations are opened settles it.
- **At once when it can.** After the answer in the dialog, the phone also asks the rig right away if the
  conversation is bound to one. Without its confirmation the screen says just that, and that the phone looks
  again at the next sync: the rig may have deleted it and the answer been lost.
  That includes a conversation bound to another rig than the one the phone is on: that this one never had it
  says nothing about the other.
- **A sync that fails** on one conversation still deletes the removed ones it can find on the rig's list.
  The caller gets the sync's own failure; one more on the way out goes along with it.
- **The limits.** The rig marks it deleted at once and removes its file then or at its next start. If the
  app's data is cleared before the rig has answered, the pending deletion is forgotten with it.
- **What counts as deleted.** Only the authority's own answers: 200 with `deleted: true`, or its 404 for an
  id it never had. Anything else is tried again.
- **Both or neither.** If the removal cannot be remembered, nothing is removed.
- **The dialog** says the same for a bound and an unbound conversation, since a sync may bind it while the
  dialog is open: deleted from the phone; if the rig has it, deleted there when it can be reached; a copy on
  another device stays; and it cannot be undone.
- **Not here:** whether other devices should drop their copy too (open
  owner question). Only the id is kept on the phone, no title or text.
- **Evidence.** `ConversationSyncPersistenceTest`, `ConversationSyncTest`, `ConversationClientTest` and
  `ConversationsScreenDeleteTest` (the real screen, database and client against a fake rig).
  Mutants: 15 of 16 caught; the last (the check for a redirect) is equivalent, since the client never
  follows one.
- **The Windows desktop** follows the same rule (`DesktopChatDb.deleteConversation`, `ConversationSync.pull`,
  `ConversationClient.delete`), and its dialog says the same with "computeren". For a conversation already
  deleted on the rig, it says that. Evidence: `DesktopConversationSyncDbTest`, `ConversationRigDeletionTest`;
  the panel's wiring is held by a source check, not driven. Mutants: 15 of 15 caught.

Changed after ChatGPT review 6498626783 on `40e8739c` (NO ACCEPT: P2.1, P2.2, both about the words). And 6499141664 on
`80906718` (NO ACCEPT: P2.1, the first failure could be replaced; mended on both).

## 26. Slice 5b: "Slet" also removes the copy on the other devices

Owner decision (Anders 24/12, #2541 comment 8042764103): "Slet" also removes the copy on his other devices.
Accepted: a conversation deleted by mistake cannot be saved from another device. This replaces the decision of
17/12 that another device keeps a read-only copy.

- **What removes it.** The mark from sections 16 and 17, which only the rig's own confirmed 410 makes. Nothing
  else: a conversation missing from the list, a 404 or an error removes nothing.
- **When.** When the conversations are opened, after the sync, also if the rig is off and the mark was made
  earlier. Until then the conversation is read-only, as before, so nothing disappears under a turn or while it
  is read. The desktop waits for the next opening if a turn is running.
- **How.** All of them in one transaction, remembered as removed, so no sync brings them back. If one of them
  was on screen, the view is cleared. The list says how many went.
- **If it fails,** nothing is removed, the list says so, and the next opening tries again.
- **The dialog** says that the other devices remove their copy when they hear it from the rig, and that a copy may
  stay on a device with an older app or one that has been paired anew.
- **The limits.** An app from before this keeps its copy. So does a device that has been paired anew since it
  took the conversation: the rig is only believed about conversations bound to the present pairing.
- **Evidence.** `whatTheRigDeletedIsRemovedHereToo` (both databases), `openingTheListRemovesWhatWasDeletedElsewhere`
  (the real Android screen), `onlyAConfirmedDeletionEndsInARemoval` (the real client and database), `aRemovalThatFailsIsSaidAndTriedAgain`
  (both), `openingThePanelRemovesWhatTheRigDeleted` (a source check of the desktop panel), and
  `workflow_android_delete_asks_first.py`, which holds the one place that may remove without asking. Mutants: 11 of 11 caught.

Changed after ChatGPT review 6500206683 on `37b1f05d` (NO ACCEPT: P2.1 the words, P2.2 a removal that failed was not said).
