"""Thin async client for the local Ollama HTTP API.

Only the two calls the RAG worker needs: embeddings and non-streaming chat.
All failures are surfaced as OllamaError so the API layer can return 502 instead
of leaking a stack trace.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
from urllib.parse import urlparse

import httpx

from . import local_model
from . import ollama_egress_lock

OLLAMA_URL = os.getenv("MODELRIG_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.getenv("MODELRIG_EMBED_MODEL", "nomic-embed-text")
GEN_MODEL = os.getenv("MODELRIG_GEN_MODEL", "qwen2.5-coder:7b")
# Timeout for calls to Ollama. The default must accommodate a COLD model: a
# first voice turn (or first chat) makes Ollama load e.g. hermes3:8b (~4.7 GB)
# into VRAM before generating a single token, which alone can exceed 60s.
# Verified on Anders' rig 2026-07-09: a too-short timeout anywhere in the chain
# (Android -> Go server -> worker -> Ollama) surfaces on the phone as
# "Software caused connection abort". The shortest timeout wins, so all three
# layers had to be raised.
TIMEOUT = float(os.getenv("MODELRIG_OLLAMA_TIMEOUT", "600"))

# Keep the model resident in VRAM between turns. Without this, Ollama unloads
# it after each idle window, so every turn -- especially the non-streaming
# tools path, which cannot show a token until generation finishes -- pays the
# full cold reload (~5 GB into a 3060). On Anders' rig this surfaced as a 25s
# /health and back-to-back tool turns timing out even at a 5 min client
# timeout. "30m" holds it for half an hour idle; "-1" pins it, "0" unloads.
KEEP_ALIVE = os.getenv("MODELRIG_OLLAMA_KEEP_ALIVE", "30m")


def _local_client(timeout: float) -> httpx.AsyncClient:
    """The ONE transport for the local route (#2546 review P1.1): no proxy from the
    environment and no redirects, for the model proof AND for the request that
    carries the conversation, so what was verified is exactly where the data goes."""
    return httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False)


class OllamaError(RuntimeError):
    """Any failure talking to Ollama (unreachable, non-200, malformed body)."""


async def embed(text: str, model: str | None = None) -> list[float]:
    """Embed via /api/embed, falling back to the legacy /api/embeddings.

    Ollama 0.33.x removed the legacy route on the rig (it answered 405 on
    29/08 and broke RAG ingest for every era at once). The modern route
    takes {"model","input"} and answers {"embeddings": [[...]]}; older
    servers only know {"model","prompt"} -> {"embedding": [...]}. Try
    modern first, keep legacy so a downgraded Ollama still works.
    """
    model = model or EMBED_MODEL
    # Embedding input is document text (RAG): the same proof as chat (#2546 P1.2).
    await require_local_model(model)
    try:
        async with _local_client(TIMEOUT) as c:
            r = await c.post(f"{OLLAMA_URL}/api/embed",
                             json={"model": model, "input": text, "keep_alive": KEEP_ALIVE})
            if r.status_code in (404, 405):
                await require_local_model(model)  # re-proven before the fallback send (#2546 P1.4)
                r = await c.post(f"{OLLAMA_URL}/api/embeddings",
                                 json={"model": model, "prompt": text, "keep_alive": KEEP_ALIVE})
    except httpx.HTTPError as e:
        raise OllamaError(f"cannot reach Ollama at {OLLAMA_URL}: {e}") from e
    if r.status_code != 200:
        raise OllamaError(f"embeddings failed ({r.status_code}): {r.text[:200]}")
    body = r.json()
    emb = body.get("embedding")
    if not emb:
        rows = body.get("embeddings")
        if isinstance(rows, list) and rows and isinstance(rows[0], list):
            emb = rows[0]
    if not emb:
        raise OllamaError("embeddings response missing 'embedding' "
                          f"(is model '{model}' pulled?)")
    return emb


# Chunks per /api/embed request during ingest. Measured on the rig (RAG_BENCHMARK.md):
# 10.000 chunks took >35 min because every chunk was its own HTTP round trip with a
# fresh connection. /api/embed takes a list and embeds it in one model pass, so one
# request per batch replaces one per chunk. Kept modest: a batch is one prompt
# evaluation, and a too-large one only trades round trips for a long single call.
EMBED_BATCH = max(1, int(os.getenv("MODELRIG_EMBED_BATCH", "32")))


async def embed_each(texts: list[str], model: str | None = None) -> list[list[float]]:
    """One embed() call per text, in order. The legacy-server path of embed_many.

    Resolves ``embed`` at call time, so a stubbed single-text embedder is honoured."""
    return [await embed(t, model) for t in texts]


async def embed_many(texts: list[str], model: str | None = None,
                     batch_size: int | None = None) -> list[list[float]]:
    """Embed many texts through batched /api/embed calls; order is preserved.

    Falls back to embed_each() when the server lacks the batch route (404/405),
    so a downgraded Ollama still ingests, just one chunk at a time. A batch
    whose response does not carry exactly one vector per input is an error:
    the caller (ingest) commits nothing until every vector is in hand, so a
    short answer must fail here rather than misalign chunks and vectors.
    """
    if not texts:
        return []
    model = model or EMBED_MODEL
    size = batch_size or EMBED_BATCH
    out: list[list[float]] = []
    try:
        async with _local_client(TIMEOUT) as c:
            for start in range(0, len(texts), size):
                batch = texts[start:start + size]
                # Proven before EVERY batch (#2546 P1.4): a long ingest must not
                # reuse a proof made minutes ago. embed_each re-proves per text.
                await require_local_model(model)
                r = await c.post(f"{OLLAMA_URL}/api/embed",
                                 json={"model": model, "input": batch,
                                       "keep_alive": KEEP_ALIVE})
                if r.status_code in (404, 405):
                    return out + await embed_each(texts[start:], model)
                if r.status_code != 200:
                    raise OllamaError(f"embeddings failed ({r.status_code}): {r.text[:200]}")
                rows = r.json().get("embeddings")
                if (not isinstance(rows, list) or len(rows) != len(batch)
                        or not all(isinstance(v, list) and v for v in rows)):
                    got = len(rows) if isinstance(rows, list) else "none"
                    raise OllamaError(f"embeddings response carries {got} vectors for "
                                      f"{len(batch)} inputs (is model '{model}' pulled?)")
                out.extend(rows)
    except httpx.HTTPError as e:
        raise OllamaError(f"cannot reach Ollama at {OLLAMA_URL}: {e}") from e
    return out


class ModelNotLocalError(OllamaError):
    """#2545: the requested model is not proven local; nothing was sent to it."""

    def __init__(self, exc: local_model.ModelNotLocal):
        super().__init__(str(exc))
        self.code = exc.code
        self.model = exc.model


class EgressLockUnverifiedError(OllamaError):
    """#2554: the egress lock is required and not verified; nothing was sent to Ollama."""

    def __init__(self, exc: ollama_egress_lock.EgressLockUnverified, model: str = ""):
        super().__init__(str(exc))
        self.code = exc.code
        self.reason = exc.reason
        self.model = model


_PROOF_MAX_BYTES = 4 << 20


def _strict_json(response: httpx.Response) -> object:
    """Metadata as the Go guard reads it (#2546 P2.3): within the size bound, one
    document, no duplicate key at any level. Anything else is unverified."""
    raw = response.content
    if len(raw) > _PROOF_MAX_BYTES:
        raise ValueError("metadata exceeds the size bound")

    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key in metadata")
        return dict(pairs)

    return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)


async def require_local_model(model: str) -> None:
    """Prove ``model`` runs on this rig before any message is sent to it (#2545).

    The daemon at OLLAMA_URL also serves Ollama Cloud models, which forward the
    prompt upstream; the connection being local proves nothing. Only the model
    name leaves here. Fail closed: a missing, malformed or slow answer refuses.

    First, when the egress lock is required (#2554), the watchdog's attestation must
    show the firewall barrier verified for this very endpoint; otherwise nothing,
    not even the model name, is sent.
    """
    try:
        ollama_egress_lock.require(OLLAMA_URL)
    except ollama_egress_lock.EgressLockUnverified as exc:
        raise EgressLockUnverifiedError(exc, model) from None
    try:
        async with _local_client(10.0) as c:
            tags_r = await c.get(f"{OLLAMA_URL}/api/tags")
            tags = _strict_json(tags_r) if tags_r.status_code == 200 else None
            code = local_model.assess(model, tags, None)
            if code not in (None, local_model.UNVERIFIED) or tags is None:
                raise local_model.ModelNotLocal(code or local_model.UNVERIFIED, model)
            show_r = await c.post(f"{OLLAMA_URL}/api/show", json={"model": model})
            show = _strict_json(show_r) if show_r.status_code == 200 else None
    except local_model.ModelNotLocal as exc:
        raise ModelNotLocalError(exc) from None
    except (httpx.HTTPError, ValueError) as exc:
        raise ModelNotLocalError(local_model.ModelNotLocal(local_model.UNVERIFIED, model)) from exc
    code = local_model.assess(model, tags, show)
    if code is not None:
        raise ModelNotLocalError(local_model.ModelNotLocal(code, model))


async def chat(messages: list[dict], model: str | None = None,
               format: dict | None = None) -> str:
    """One non-streamed chat. ``format`` is Ollama's structured output: a JSON
    schema the answer is constrained to. Left out of the request when None."""
    model = model or GEN_MODEL
    await require_local_model(model)
    body = {"model": model, "messages": messages, "stream": False, "keep_alive": KEEP_ALIVE}
    if format is not None:
        body["format"] = format
    try:
        async with _local_client(TIMEOUT) as c:
            r = await c.post(f"{OLLAMA_URL}/api/chat", json=body)
    except httpx.HTTPError as e:
        raise OllamaError(f"cannot reach Ollama at {OLLAMA_URL}: {e}") from e
    if r.status_code != 200:
        raise OllamaError(f"chat failed ({r.status_code}): {r.text[:200]}")
    return r.json().get("message", {}).get("content", "")


class NotThisMachineError(OllamaError):
    """The configured Ollama is not a loopback address; nothing was sent to it."""


async def chat_on_this_machine(messages: list[dict], model: str, *,
                               format: dict, num_predict: int, max_tokens: int) -> str:
    """One chat that must stay on this machine and must be read whole.

    For what Kaliv holds in mind: the user's words, what the camera reported,
    memory. ``chat`` proves that the *model* is local to the daemon it asks;
    where that daemon is comes from MODELRIG_OLLAMA_URL. Here the address must
    also be a loopback IPv4 literal, the rule the egress barrier uses, and it is
    checked before anything is sent, the model's name included. The model proof
    and the barrier's admission then run as for every local call, and proof and
    chat go to the same address, without proxies or redirects.

    Ollama's default is to drop text from a prompt that is too long, and to
    drop the start again while it answers. Both are switched off: it refuses the
    prompt, counted with the model's own tokenizer and template, or ends the
    answer. The window is the one the ordinary chat gets: asking for another size
    makes Ollama load the model again, now and for the next ordinary chat. So
    ``num_predict`` ends an answer that never stops.

    Any status but 200 is refused here. So is anything but one unambiguous
    document (no key twice) that says the model itself stopped: ``done`` true and
    ``done_reason`` "stop". In Ollama 0.40.26 the reason is "length" when the room
    or the limit ran out, and left out when the connection to the model was lost,
    so a missing reason is not a finished answer. Prompt and answer may use
    ``max_tokens`` together, by Ollama's own count. The caller plans for that; an
    answer that used more, or does not say, is refused all the same.

    Errors say what failed and never repeat what Ollama wrote back, which can
    hold the prompt.
    """
    if ollama_egress_lock.canonical_endpoint(OLLAMA_URL) is None:
        raise NotThisMachineError(
            "the configured Ollama address is not an IPv4 loopback address; nothing was sent")
    await require_local_model(model)
    body = {"model": model, "messages": messages, "stream": False, "keep_alive": KEEP_ALIVE,
            "format": format, "options": {"num_predict": num_predict}, "truncate": False, "shift": False}
    failure = ""
    try:
        async with _local_client(TIMEOUT) as c:
            r = await c.post(f"{OLLAMA_URL}/api/chat", json=body)
    except httpx.HTTPError as e:
        failure = type(e).__name__
    if failure:
        # Raised out here: httpx's error keeps the request, and that is the prompt.
        raise OllamaError(f"cannot reach the local Ollama ({failure})")
    if r.status_code != 200:
        raise OllamaError(f"the local chat was refused ({r.status_code})")
    try:
        answer = _strict_json(r)
    except (ValueError, RecursionError):
        answer = None  # refused below; the parser's error would hold the raw answer
    message = answer.get("message") if isinstance(answer, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or answer.get("done") is not True:
        raise OllamaError("the local Ollama gave no finished answer")
    if answer.get("done_reason") == "length":
        raise OllamaError("the answer did not fit the model's window or its limit")
    if answer.get("done_reason") != "stop":
        raise OllamaError("the local Ollama gave no finished answer")
    used = [answer.get("prompt_eval_count"), answer.get("eval_count")]
    if any(type(count) is not int or count < 1 for count in used):
        raise OllamaError("the local Ollama did not say how many tokens it used")
    if sum(used) > max_tokens:
        raise OllamaError("the prompt and the answer used more than the token budget")
    return content


def _validate_cloud_url(base_url: str) -> None:
    """SSRF guard for the client-supplied cloud upstream.

    A client passes cloud_base_url and the worker makes a server-side request to
    it. Reject non-http(s) schemes and any host that resolves to a
    loopback/private/link-local/reserved or otherwise non-global address, so a
    caller cannot turn the worker into a proxy for internal services (127.0.0.1,
    169.254.169.254, 10/172.16/192.168, 100.64/10, ...). Public cloud hosts
    (Ollama Cloud) are unaffected.

    Set KALIV_CLOUD_ALLOW_PRIVATE=1 to bypass -- e.g. a trusted Ollama upstream
    on your own LAN -- but only while the Ollama egress lock is off (#2554). NOTE: the check resolves the host at validation time; it is
    not a defence against DNS-rebinding between here and httpx's own connect.
    That residual is accepted for a single-user, token-gated platform.
    """
    if os.getenv("KALIV_CLOUD_ALLOW_PRIVATE", "0") == "1":
        # #2554 P1.17: a "private cloud" upstream can be the local Ollama itself, reached
        # without the egress admission and the local-model proof. While the egress lock is
        # required (or misconfigured) the override has no effect: private and loopback hosts
        # are refused as for everyone else, and public cloud hosts keep working.
        if ollama_egress_lock.mode() == "off":
            return
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https"):
        raise OllamaError(f"cloud url scheme not allowed: {parsed.scheme or '(none)'!r}")
    host = parsed.hostname
    if not host:
        raise OllamaError("cloud url has no host")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise OllamaError(f"cloud host does not resolve: {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        # An IPv4-mapped IPv6 address (::ffff:a.b.c.d) is classified as the IPv4 address
        # it carries (#2567 review): Python's classification of mapped addresses has
        # changed between versions, and the rig (3.11) and CI (3.12) must agree.
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        # not is_global also covers what is_private misses, e.g. the shared address
        # space 100.64.0.0/10 (carrier-grade NAT, and the range Tailscale assigns),
        # which is not "private" in Python's sense but is never a public cloud host.
        if (ip.is_loopback or ip.is_private or ip.is_link_local or not ip.is_global
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise OllamaError(
                f"cloud host {host} resolves to a non-public address ({ip}); "
                "refused to prevent SSRF (KALIV_CLOUD_ALLOW_PRIVATE=1 allows it only while the "
                "Ollama egress lock is off)")


async def chat_tools(messages: list[dict], tools: list[dict],
                     model: str | None = None, base_url: str | None = None,
                     api_key: str | None = None) -> dict:
    """One non-streaming chat turn that MAY return tool calls.

    Returns Ollama's message dict: {"content": str, "tool_calls": [...]} .

    A cloud model MAY propose tools (Anders' revision 2026-07-10, superseding
    the earlier "local only" rule) -- but proposing is not executing. WRITES
    are gated: they park server-side and require the confirmation card,
    regardless of origin. READS are NOT gated (the gate checks risk=="write"
    only) -- so a cloud-originated read runs without a card and its result
    travels back to the cloud model: the tool output leaves the house. That is
    a documented OPEN privacy point (SECURITY.md, decision #6 / egress
    classification); do not assume a read-consent gate exists because of an
    old version of this comment. See tools.ToolGate.propose(origin=...).

    Pass tools=[] to guarantee the model cannot request a tool -- that is how
    the follow-up turn after a tool result is made chain-free.
    """
    model = model or GEN_MODEL
    if base_url:
        _validate_cloud_url(base_url)
    else:
        # The local route: the conversation (history, system prompt, RAG, tool
        # results) may go only to a model proven local (#2545).
        await require_local_model(model)
    # keep_alive is a local-VRAM directive; don't send it to a cloud upstream
    # (same fix as chat_stream -- it can hang the cloud request).
    payload: dict = {"model": model, "messages": messages, "stream": False}
    if not base_url:
        payload["keep_alive"] = KEEP_ALIVE
    if tools:
        payload["tools"] = tools
    url = (base_url or OLLAMA_URL).rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        # Local route: the verified transport. Explicit cloud route: unchanged.
        async with (httpx.AsyncClient(timeout=TIMEOUT) if base_url else _local_client(TIMEOUT)) as c:
            r = await c.post(f"{url}/api/chat", json=payload, headers=headers)
    except httpx.HTTPError as e:
        raise OllamaError(f"cannot reach Ollama at {url}: {e}") from e
    if r.status_code != 200:
        raise OllamaError(f"chat failed ({r.status_code}): {r.text[:200]}")
    # #2612 reviews P2.2/P2.2a: the answer must have the shape the callers rely on. Anything
    # else is the model failing (OllamaError), never an empty success or a crash further on.
    try:
        body = r.json()
    except ValueError as e:
        raise OllamaError("chat answer is not JSON") from e
    return valid_chat_message(body)


def valid_chat_message(body: object) -> dict:
    """The "message" of a non-streaming /api/chat answer, checked; OllamaError if malformed.

    A message is an object. "content" is a string (absent or null reads as ""). "tool_calls"
    is absent, null or a list; each call an object whose "function" is an object with a
    non-empty string "name" and "arguments" that are an object or a string (a string is
    parsed by the caller). Nothing else passes.
    """
    if not isinstance(body, dict):
        raise OllamaError("chat answer is not an object")
    message = body.get("message")
    if not isinstance(message, dict):
        raise OllamaError("chat answer has no message object")
    content = message.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        raise OllamaError("chat answer content is not a string")
    calls = message.get("tool_calls")
    if calls is None:
        calls = []
    if not isinstance(calls, list):
        raise OllamaError("chat answer tool_calls is not a list")
    for call in calls:
        fn = call.get("function") if isinstance(call, dict) else None
        if not isinstance(fn, dict):
            raise OllamaError("chat answer has a tool call without a function object")
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            raise OllamaError("chat answer has a tool call without a name")
        args = fn.get("arguments", {})
        if args is not None and not isinstance(args, (dict, str)):
            raise OllamaError("chat answer has tool call arguments of the wrong type")
    checked = dict(message)
    checked["content"] = content
    if calls:
        checked["tool_calls"] = calls
    else:
        checked.pop("tool_calls", None)
    return checked


async def chat_stream(messages: list[dict], model: str | None = None,
                      base_url: str | None = None, api_key: str | None = None):
    """Async generator yielding raw NDJSON lines (bytes) from Ollama's streaming
    chat. Raises OllamaError (before the first yield) if the request can't start.

    base_url/api_key let a caller stream from a DIFFERENT Ollama upstream than
    the local rig -- specifically Ollama Cloud. Used by the voice pipeline so a
    spoken question can be answered by a large cloud model (e.g. kimi-k2.6)
    while ASR and TTS stay local. When omitted, behaviour is unchanged: the
    local rig's Ollama, no auth.

    The key is never persisted; it arrives per-request from the app and is used
    only for this call.
    """
    model = model or GEN_MODEL
    if base_url:
        _validate_cloud_url(base_url)
    else:
        await require_local_model(model)  # #2545, before the first yield
    url = (base_url or OLLAMA_URL).rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    # keep_alive tells a LOCAL Ollama how long to keep the model in VRAM. Ollama
    # Cloud doesn't manage your VRAM, and sending it to the cloud upstream is what
    # made voice-via-cloud hang (regular cloud chat works precisely because the
    # app's CloudClient never sends keep_alive). So only send it to the local rig.
    payload: dict = {"model": model, "messages": messages, "stream": True}
    if not base_url:
        payload["keep_alive"] = KEEP_ALIVE
    client = httpx.AsyncClient(timeout=TIMEOUT) if base_url else _local_client(TIMEOUT)
    try:
        async with client.stream("POST", f"{url}/api/chat", headers=headers,
                                 json=payload) as r:
            if r.status_code != 200:
                body = await r.aread()
                raise OllamaError(f"chat failed ({r.status_code}): {body[:200]!r}")
            async for line in r.aiter_lines():
                if line:
                    yield (line + "\n").encode()
    except httpx.HTTPError as e:
        raise OllamaError(f"cannot reach Ollama at {url}: {e}") from e
    finally:
        await client.aclose()
