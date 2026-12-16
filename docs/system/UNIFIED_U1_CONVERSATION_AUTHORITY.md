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
| **U1-S1** | rig store + API, default off. Merged (#2600, `76bce22a`); rig smoke 34/34 on Windows 15/12 (two hard kills) | — |
| **U1-S2** | turns write to the authority on `POST /api/v1/chat` (section 8) | S1; O2 (decided) |
| U1-S2b | the same for `/tools/chat`, `/rag/chat` and `/voice/converse` (worker-forwarded, other stream formats) | S2 |
| **U1-S3a** | Android writes to the authority: rig turns recorded by the rig, cloud turns written afterwards (section 9) | S2; O5, O6 (decided) |
| **U1-S3b** | Android reads from the authority: conversations and messages another device wrote appear (section 10) | S3a |
| U1-S3c | deletes and renames from the rig; a retry after a restart reusing the saved client id; a conversation list that marks where a conversation lives | S3b |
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
- **O4 — retention and backup: open.** Deleting removes the log; backups of the data directory are outside this store. To be decided with U2 (person memory, G18).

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

**Known limits (S3c).** Nothing local is deleted or renamed from the rig. Messages from another device are added after the phone's own, by arrival, not interleaved by time. A conversation started on this phone before the switch was on, and not yet sent to the rig, stays local. The previous app version (schema 3) still opens and writes the file; it does not know `provisional` or `rig_key` and writes them as their defaults.

**Evidence (local JVM tests; the database test runs in CI only, Robolectric could not be downloaded here).** `ConversationSyncTest` (MockWebServer rig, two-message pages; the phone's database is a fake with ChatDb's rules): once, no doubles, provisional and differing replies replaced once, display form for the reply only and the user's words untouched, a failed page read again, media-only taken, four concurrent pulls, another rig's conversation left alone, no sync without the rig, deleted meanwhile skipped. `RecordedRigTurnTest` (the shared turn, read off the wire): Stop before any call, after the probe, while the create is held, after the create and before the fallback's cloud call: no chat and no cloud request; another rig's conversation: zero requests for probe 200, 404 and a dropped connection; a binding lost during the preflight (probe 200, bind fails) and one changed during an off probe stop the turn with no chat or cloud; a conversation gone meanwhile sends nothing; the tools route sends only to the pinned rig, nothing for a conversation bound elsewhere, nothing after a Stop before or during its probe; a retry of an older message sends that message as the body's last user message, under its client id, and as the cloud's current message. `ConversationRecordingTest`: 14 authority answers and 9 ambiguous ends (5xx incl. "conversation write failed", empty/cut/error 200 streams) on a recorded turn never reach the cloud; the egress refusal keeps its type; unrecorded turns still fall back. `SafeErrorTextTest`: wording by reason code only. `ConversationSyncPersistenceTest` (Robolectric, real ChatDb): kept once, save after sync not a second row, provisional replaced, media-only kept, restore-then-pull and pull-then-restore show a job once, other refs merged, a failed second insert (SQLite trigger) rolls back the page and the cursor and the page then applies, concurrent applies and saves give one row per id with no worker failing, a row with its own words is not adopted (both texts kept, the job once), a local save after the pull adds its refs and keeps the rig's text and state, a local save before the pull keeps its refs under the rig's text, another rig refused, the old writer works, schema version pinned at 3. The screen wiring in `AppUi.kt` is not covered by a UI test.

## 11. Slice 4: the Windows desktop (writes and reads)

The same rules as Android after its review on #2610 (sections 9 and 10), on the desktop's own clients (`desktop/.../net/ConversationClient.kt`, `ConversationAuthority.kt`, `DesktopChatDb`):

- **Only against the rig.** The desktop's local source can be a plain Ollama (`/api/chat`) or the rig's backend (`/api/v1/chat`). Recording and sync apply only to the rig (`localPath == /api/v1/chat`) and only while it keeps conversations (O6). A plain Ollama is not even probed.
- **One rig per conversation.** The turn's settings are read once (`KalivChatTurnConfig`). A conversation is bound to the rig it was first recorded on (`conversation.rig_key`, a hash of the device token). `ConversationRecording.prepareTurn` checks the binding before anything is sent, records the turn if the rig keeps conversations, and checks the binding again right before the chat; a conversation bound to another rig, one that cannot be bound while this rig keeps conversations, or one that is gone is not sent (`conversation_other_rig` / `conversation_refused`), not to the model and not to the cloud. The tools route, which also sends the history, checks the binding too. The same residual window as Android (a concurrent sync between the last read and the request) applies.
- **Writes.** A normal chat turn the rig runs carries the two U1-S2 headers (`ChatRouter(localRecord = ...)` passes them to the local source only; the cloud source never gets them). A turn the cloud answered (cloud preferred, or the opt-in fallback) is written to the rig afterwards (O5), user first, the reply under the derived id, only for a conversation that is this rig's. Every way a recorded turn can end before its first reply byte is typed and ends the turn without the cloud: the authority's reasons, any other 4xx, every 5xx and a broken, empty, cut or error stream (`conversation_uncertain`). The egress refusal keeps its type. An unrecorded turn keeps its fallback. Tools and document chat are not recorded (U1-S2b).
- **Reads.** Opening the conversation panel pulls in the background (one pull at a time) into the desktop's database. Each page is applied in one transaction under the database's write lock: deduped by client id, the rig's text replacing a provisional (interrupted) or different local copy, media reconciled as on Android (a restore row with no text and no id is adopted; a row with its own words never is; a job is shown once; refs merged in both orders), `rig_seq` moved with it or not at all. Unique partial indexes back it.
- **Not on the desktop.** The desktop chat has no Stop button and no retry of an earlier message, so Android's sticky Stop and retry prefix have no counterpart here. No emoji cleaning, so text is compared as is.

**Evidence (desktop JVM tests; not physical).** `ConversationAuthorityClientTest` with real HTTP servers for rig and cloud: the reply id equals the Go derivation; titles and labels cleaned; a recorded turn carries the headers and the same body; 15 answers to a recorded turn (authority reasons, missing reasons, 4xx, 5xx, 410) are typed, show no server text and reach the cloud zero times; four ambiguous 200 streams are uncertain, cloud zero; unrecorded turns still fall back; the cloud never gets the recording headers; recording follows the rig; another rig's conversation sends nothing for probe 200/404/503, a failed binding stops the turn without a create, a binding changed during the probe and a gone conversation are refused; a cloud turn is written user-first and not for another rig's conversation; sync takes a conversation once, a media-only message with its job, and leaves another rig's alone. `DesktopConversationSyncDbTest` (real SQLite): kept once under its rig id, own save after sync not a second row, provisional replaced once, another rig and a gone conversation refused, restore-then-pull and pull-then-restore show a job once, a row with its own words not adopted, refs merged in both orders, a failed second insert (SQLite trigger) rolls back the page and the cursor, concurrent applies and saves give one row per id with no worker failing. Desktop suite 683/683 locally.
