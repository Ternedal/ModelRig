# Unified U1 — the rig as conversation authority

**Status:** slice 1 implemented on a branch, default off. Not merged, not activated, not physically verified.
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

### Durability and recovery (deterministic)
- Each event is written in one call and fsynced before it is applied in memory or acknowledged.
- A failed write is cut back to the previous length; if that also fails, the conversation becomes unavailable and is never written again until reopened.
- On start, a torn last line (crash mid-write) is cut off; any other unreadable line marks that conversation **unavailable**: listed, deletable, never written, id never reused, bytes untouched.
- Deletes write a durable tombstone first, then remove the log. An interrupted delete is finished on next start. A deleted id answers `410` to every device, so an offline device that replays an old message cannot resurrect it.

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
| GET | `/api/v1/conversations?limit=` | most recently updated first; `unavailable` marked |
| PUT | `/api/v1/conversations/{id}` | `{title, source, model}` → 201 created / 200 existing |
| GET | `/api/v1/conversations/{id}` | metadata |
| PATCH | `/api/v1/conversations/{id}` | `{title, base_revision}` → 200 / 409 + current |
| DELETE | `/api/v1/conversations/{id}` | 200 `{deleted, purged, already_deleted}` |
| GET | `/api/v1/conversations/{id}/messages?after_seq=&limit=` | `{messages, next_after_seq, has_more}` |
| POST | `/api/v1/conversations/{id}/messages` | `{client_message_id, role, content, media_jobs[]}` → 201 / 200 replay / 409 |

Errors: 400 invalid, 401 no device, 404 unknown, 409 conflict, 410 deleted, 413 too large, 503 unavailable or store not open, 507 limit.
Limits: content 256 KiB, title 200 characters, 32 media jobs, 20 000 messages per conversation, 10 000 conversations, page 500.

## 5. Evidence for slice 1

| Claim | Evidence | Kind |
|---|---|---|
| Windows→Android→Windows at the API, restart, revocation, no upstream traffic | `TestConversationJourneyWindowsToAndroid` | automated, simulated devices |
| Off unless exactly `1`; no directory created | `TestConversationRoutesAreOffUnlessTheSwitchIsExactlyOne` | automated |
| Unpaired and revoked devices refused on every route | `TestConversationRoutesRequireAPairedDevice`, journey step 8 | automated |
| Idempotent create/append, conflict refused, nothing written on replay | store + HTTP tests | automated |
| Torn tail, corrupt logs (9 forms), failed and unrecoverable writes, interrupted delete, unreadable tombstones | `internal/conversations` tests | automated, fault injection |
| Concurrent appends from two devices get unique contiguous seq | `TestConcurrentAppends…` under `-race` | automated |
| File semantics on Windows | `test-windows-appliance` job runs `./internal/conversations/` | CI on windows-latest |

Mutation check: 21 deliberate faults in the store and HTTP layer (tombstone ignored, replay never conflicts, no truncate after a failed write, torn tail kept, corrupt line skipped, seq gap accepted, switch ignored, body limits removed, …); every one is caught.

**Not shown:** any physical device, any real client, latency or size at scale, behaviour under a real power loss.

## 6. The first complete Windows–Android journey (U5) and the slices to it

| Slice | Content | Depends on |
|---|---|---|
| **U1-S1** (this) | rig store + API, default off | — |
| U1-S2 | turns write to the authority: the backend appends the user message and the assistant reply under the turn's `conversation_id`, so no client has to post the reply | S1; owner decision O2 |
| U1-S3 | Android client: sync list/messages, offline queue with `client_message_id`, opt-in upload of local conversations | S1 |
| U1-S4 | desktop (Windows) client: same | S1 |
| U1-S5 | physical journey on the rig: steps 1–8 of the brief on Windows + Pixel, with disconnect/restart and a revoked device | S2–S4; Anders |

## 7. Open decisions for Anders

- **O1 — access scope.** Keep "every paired device of the installation sees every conversation" (today's model), or add an explicit per-device grant (`conversations`, default deny, like `agent4:read`), or person-bound ownership once persons are bound to devices. Recommendation: keep installation scope for the first journey; the grant adds friction without protecting against anything a paired device cannot already do (revoke others).
- **O2 — where the assistant reply is recorded.** Recommendation: the backend records it at turn time (U1-S2), not the client, so a reply that reaches no client is still in the history.
- **O3 — migration of existing local conversations.** Recommendation: opt-in upload per device, never automatic, keeping the local ids.
- **O4 — retention and backup.** Deleting removes the log; backups of the data directory are outside this store. To be decided with U2 (person memory, G18).
