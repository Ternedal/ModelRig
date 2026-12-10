# Local-model proof (#2545, #2546)

**Invariant:** A conversation goes only to an Ollama model that is *proven* to run on this rig. This covers history, system prompt, injected memory, RAG text, tool results and embedding input. If the model is not proven local, the request is refused and nothing is sent. There is no fallback to cloud.

## Why a local URL is not enough
A local Ollama daemon also serves **Ollama Cloud** models (tags like `gpt-oss:120b-cloud`) and forwards their prompts upstream. This was measured on the rig on 18 Nov 2026 with Ollama 0.40.16 (#2418). So `MODELRIG_OLLAMA_URL=http://127.0.0.1:11434` says where the *daemon* is, not where *inference* happens.

## The rule (one rule, two implementations)
`worker/app/local_model.py:assess` and `backend/internal/httpapi/local_model_guard.go:assessLocalModel` apply the same rule. Both are tested against the same fixture file, `tests/fixtures/local_model_cases.json`. A model is proven local only when all of these hold:

1. The name is not cloud-tagged (`name:cloud`, a tag ending `-cloud`, or a name ending `-cloud`; case-insensitive).
2. `/api/tags` lists it (an untagged name is matched as `name:latest`) with:
   - `details.format == "gguf"`;
   - an **integer** `size` > 0 (`1.0` and `1e0` are refused);
   - no truthy `remote*` field.
3. `/api/show` reports:
   - `details.format == "gguf"`;
   - a non-empty `modelfile`;
   - no truthy `remote*` field.

A malformed, ambiguous or trailing-data answer, an error or a timeout refuses the request.

## Where it is enforced
| Path | Enforced in |
|---|---|
| Tools chat, tools stream, voice, RAG answer, Agent turns | `ollama_client.chat / chat_tools / chat_stream` (local route) |
| RAG ingest and query embeddings | `ollama_client.embed / embed_many` |
| `POST /api/v1/chat` (Go → Ollama directly) and the Memory 4 path that injects private memory | `handleChat` → `guardChatModel` (403) |
| Media prompt translation | `media_prompt_translation` (same decision) |

The client's **explicit** cloud route (`cloud_key`/`cloud_base_url`, `llm_*`) is a separate, consented path. It keeps the #2248 policy: cloud gets only the current message. It is not affected.

### Transport and request integrity
- On the local route the proof and the request that carries the conversation use **one** transport: no proxy from the environment and no redirects (Python `trust_env=False`, `follow_redirects=False`; Go one shared transport with `Proxy: nil` and redirects returned, not followed).
- The Go guard accepts only one unambiguous JSON object. It refuses a duplicate key, a key that differs from `model` only in case (Go and Ollama match field names case-insensitively), a non-string model, and trailing data. The model it verified is therefore the model Ollama will read.

## Residual risk: check, then use (TOCTOU)
The proof and the chat are two requests. Between them, the model bound to the name could change.

**Who can change what a model name points to:**
- **Kaliv itself:**
  - `pull_model` and `delete_model` (tool layer, write/admin, each needs a confirmation card);
  - `POST /api/v1/models/pull` and `/api/v1/models/delete` (backend, Bearer-authenticated device).
- **Anyone with local access to the Ollama daemon:** `ollama pull`, `ollama cp`, `ollama rm`, or the HTTP API on `127.0.0.1:11434`. Ollama binds to loopback by default. If `OLLAMA_HOST` exposes it to the LAN, anyone on the LAN can too.
- **The user signing the daemon in to Ollama Cloud,** which makes cloud models available by name.

**How long the window is:**
- **Chat:** one proof per turn, immediately before the request, so the window is about one request.
- **Embeddings:** a proof is made **before every batch** and before the legacy fallback (#2546 P1.4). A long RAG import therefore never reuses a proof made minutes earlier. A rebinding mid-import stops the next batch: tested in `tests/worker_local_model_guard.py`.

**Who could exploit the remaining window (corrected threat model, #2546 P2.4):**
- *Rig shell or daemon access:* such an actor could already read the rig's data directly.
- *A Bearer-authenticated client* can pull or delete models through the backend without the right to read another conversation's private data. Model administration and access to private data are **different privileges**. A paired device could therefore pull a cloud model under a name another device uses and race that device's next turn. That is the residual that matters.

**Not closed by this change:**
- an atomic proof-and-use. A digest check is not atomic either: the name can be rebound between the digest read and the request.

**Recommended closure: enforced network isolation of the Ollama daemon.** A host firewall rule that blocks `ollama.exe` from reaching the internet makes the whole class impossible, whatever any name points to. Kaliv's own downloads (`pull_model`, `/api/v1/models/pull`) would then need a deliberate, temporary exception. That is a rig and product decision for Anders.

**Until then the residual must be accepted separately by Anders.** It is not implied by decision E.
