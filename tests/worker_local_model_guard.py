"""#2545: the local Ollama route sends a conversation only to a model PROVEN local.

A local Ollama daemon also serves Ollama Cloud models and forwards the prompt
upstream. These tests record every request that would leave the worker
(httpx MockTransport) and check that, for a model that is not proven local,
NO /api/chat request is made at all -- not history, not system prompt, not RAG,
not tool results. Statuses alone are not the evidence; the recorded requests are.

Run: PYTHONPATH=worker python3 tests/worker_local_model_guard.py
"""
from __future__ import annotations

import asyncio
import json
import sys

import httpx

from app import local_model as LM
from app import ollama_client as oc

FAILS = PASSES = 0


def check(cond: bool, label: str) -> None:
    global FAILS, PASSES
    PASSES += bool(cond)
    FAILS += not cond
    print(("  ok   " if cond else "  FAIL ") + label)


LOCAL_SHOW = {"details": {"format": "gguf"}, "modelfile": "FROM local"}
CLOUD_SHOW = {"details": {"format": "gguf"}}  # measured 18/11: no remote_*, no modelfile


def tags(*names, **override):
    return {"models": [{"name": n, "size": 4_700_000_000, "details": {"format": "gguf"}, **override} for n in names]}


STATE = {"tags": tags("qwen3:14b", "llama3:latest"), "show": LOCAL_SHOW, "tags_status": 200}
sent: list[httpx.Request] = []


def handler(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    if request.url.path == "/api/tags":
        return httpx.Response(STATE["tags_status"], json=STATE["tags"])
    if request.url.path == "/api/show":
        return httpx.Response(200, json=STATE["show"])
    if request.url.path in ("/api/embed", "/api/embeddings"):
        body = json.loads(request.content)
        n = len(body["input"]) if isinstance(body.get("input"), list) else 1
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2]] * n, "embedding": [0.1, 0.2]})
    body = json.loads(request.content)
    if body.get("stream"):
        return httpx.Response(200, content=b'{"message":{"content":"hej"},"done":true}\n')
    return httpx.Response(200, json={"message": {"content": "hej"}, "done": True})


real_client = oc.httpx.AsyncClient
constructed: list[dict] = []


def factory(*a, **k):
    constructed.append(dict(k))
    return real_client(*a, **{**k, "transport": httpx.MockTransport(handler)})


oc.httpx.AsyncClient = factory

HISTORY = [{"role": "system", "content": "SYSTEM-PROMPT"}, {"role": "user", "content": "SECRET-HISTORY"},
           {"role": "tool", "content": "TOOL-RESULT"}, {"role": "user", "content": "nu"}]


def chats() -> list[httpx.Request]:
    return [r for r in sent if r.url.path in ("/api/chat", "/api/embed", "/api/embeddings")]


def leaked() -> bool:
    return any(b"SECRET-HISTORY" in r.content or b"SYSTEM-PROMPT" in r.content or b"TOOL-RESULT" in r.content
               for r in sent)


async def stream(model):
    out = []
    async for line in oc.chat_stream(HISTORY, model=model):
        out.append(line)
    return out


CALLS = {
    "chat": lambda m: oc.chat(HISTORY, model=m),
    "chat_tools": lambda m: oc.chat_tools(HISTORY, [], model=m),
    "chat_stream": stream,
    "embed": lambda m: oc.embed("SECRET-HISTORY document text", model=m),
    "embed_many": lambda m: oc.embed_many(["SECRET-HISTORY a", "SECRET-HISTORY b"], model=m),
}


def run(fn, model):
    sent.clear()
    try:
        asyncio.run(fn(model))
        return None
    except oc.ModelNotLocalError as e:
        return e.code


print("\n-- a proven local model gets the conversation (control: the checks below are not vacuous)")
for name, fn in CALLS.items():
    code = run(fn, "qwen3:14b")
    check(code is None and len(chats()) == 1 and b"SECRET-HISTORY" in chats()[0].content, f"{name}: sent")
check(run(CALLS["chat"], "llama3") is None, "an untagged name is checked as name:latest")

print("\n-- one transport for proof and payload on the local route (#2546 review P1.1)")
for name, fn in CALLS.items():
    constructed.clear()
    run(fn, "qwen3:14b")
    check(constructed and all(k.get("trust_env") is False and k.get("follow_redirects") is False for k in constructed),
          f"{name}: every local client ignores env proxies and redirects ({len(constructed)} clients)")

print("\n-- not proven local: refused, and NOTHING of the conversation leaves")
cases = [
    ("cloud tag -cloud", "gpt-oss:120b-cloud", {}, LM.CLOUD_TAGGED),
    ("cloud tag :cloud", "kimi-k2.6:cloud", {}, LM.CLOUD_TAGGED),
    ("cloud tag, mixed case", "Kimi-K2:Thinking-CLOUD", {}, LM.CLOUD_TAGGED),
    ("not installed", "mistral:7b", {}, LM.NOT_INSTALLED),
    ("cloud model as measured (show without modelfile)", "deep:671b",
     {"tags": tags("deep:671b"), "show": CLOUD_SHOW}, LM.NOT_LOCAL),
    ("remote field in show", "qwen3:14b",
     {"show": {**LOCAL_SHOW, "remote_host": "https://ollama.com"}}, LM.NOT_LOCAL),
    ("remote field in tags", "qwen3:14b", {"tags": tags("qwen3:14b", remote_model="x")}, LM.NOT_LOCAL),
    ("zero size", "qwen3:14b", {"tags": {"models": [{"name": "qwen3:14b", "size": 0, "details": {"format": "gguf"}}]}},
     LM.NOT_LOCAL),
    ("not gguf", "qwen3:14b", {"tags": {"models": [{"name": "qwen3:14b", "size": 9, "details": {"format": "x"}}]}},
     LM.NOT_LOCAL),
    ("malformed tags", "qwen3:14b", {"tags": ["x"]}, LM.UNVERIFIED),
    ("tags error", "qwen3:14b", {"tags_status": 500}, LM.UNVERIFIED),
    ("empty model name", "  ", {}, LM.UNVERIFIED),
]
default = dict(STATE)
for label, model, override, expected in cases:
    for name, fn in CALLS.items():
        STATE.update(default)
        STATE.update(override)
        code = run(fn, model)
        check(code == expected and chats() == [] and not leaked(), f"{name}: {label} -> {expected}, nothing sent")
STATE.update(default)

print("\n-- the model binding changes during a long embedding import (#2546 P1.4)")
# Batch 1 goes out while the model is local; then the daemon starts reporting it as
# a cloud model (e.g. re-pulled under the same name). Batch 2's text must NOT leave.
STATE.update(default)
calls = {"n": 0}
orig_tags = STATE["tags"]


def swapping_handler(request):
    if request.url.path == "/api/embed":
        calls["n"] += 1
        if calls["n"] == 1:  # after the first batch is sent, the binding changes
            STATE["show"] = CLOUD_SHOW
    return handler(request)


oc.httpx.AsyncClient = lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(swapping_handler)})
sent.clear()
texts = [f"BATCH-ONE-{i}" for i in range(4)] + [f"SECRET-BATCH-TWO-{i}" for i in range(4)]
try:
    asyncio.run(oc.embed_many(texts, model="qwen3:14b", batch_size=4))
    swapped = None
except oc.ModelNotLocalError as e:
    swapped = e.code
embeds = [r for r in sent if r.url.path == "/api/embed"]
check(swapped == LM.NOT_LOCAL and len(embeds) == 1 and b"BATCH-ONE" in embeds[0].content
      and not any(b"SECRET-BATCH-TWO" in r.content for r in sent),
      "batch 2 is never sent once the model stops being proven local")
STATE.update(default)


def legacy_swap(request):
    if request.url.path == "/api/embed":
        STATE["show"] = CLOUD_SHOW  # the modern route is gone AND the binding changes
        return httpx.Response(404)
    return handler(request)


oc.httpx.AsyncClient = lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(legacy_swap)})
sent.clear()
try:
    asyncio.run(oc.embed("SECRET-FALLBACK", model="qwen3:14b"))
    fb = None
except oc.ModelNotLocalError as e:
    fb = e.code
check(fb == LM.NOT_LOCAL and not any(r.url.path == "/api/embeddings" for r in sent),
      "the legacy fallback is re-proven before it sends")
STATE.update(default)
oc.httpx.AsyncClient = factory

print("\n-- strict metadata: duplicate keys and oversize are unverified (#2546 P2.3)")


def raw_tags_handler(body: bytes):
    def h(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, content=body, headers={"content-type": "application/json"})
        return handler(request)
    return h


for label, raw in (
    ("duplicate key at the top", b'{"models":[],"models":[{"name":"qwen3:14b","size":1,"details":{"format":"gguf"}}]}'),
    ("duplicate key inside an entry", b'{"models":[{"name":"x:1","name":"qwen3:14b","size":1,"details":{"format":"gguf"}}]}'),
    ("oversize metadata", b'{"models":[],"pad":"' + b"x" * (4 << 20) + b'"}'),
):
    oc.httpx.AsyncClient = lambda *a, _r=raw, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(raw_tags_handler(_r))})
    sent.clear()
    code = run(CALLS["chat"], "qwen3:14b")
    check(code == LM.UNVERIFIED and chats() == [], f"{label}: unverified, nothing sent")
oc.httpx.AsyncClient = factory

print("\n-- shared fixtures: the same decisions as the Go guard (#2546 review)")
from pathlib import Path  # noqa: E402

fixtures = json.loads((Path(__file__).resolve().parent / "fixtures" / "local_model_cases.json").read_text())
check(len(fixtures) >= 20, f"{len(fixtures)} shared cases")
for case in fixtures:
    got = LM.assess(case["model"], case["tags"], case["show"])
    check(got == case["expected"], f"fixture: {case['name']} -> {case['expected']}")

print("\n-- the explicit cloud route keeps its existing policy and is not blocked by the local proof")
sent.clear()
try:
    asyncio.run(oc.chat_tools([{"role": "user", "content": "nu"}], [], model="kimi-k2.6",
                              base_url="https://ollama.com", api_key="k"))
except oc.OllamaError:
    pass
check(not any(r.url.path in ("/api/tags", "/api/show") for r in sent), "no local proof on the explicit cloud route")

print("\n-- the proof sends only the model name")
sent.clear()
run(CALLS["chat"], "qwen3:14b")
proof = [r for r in sent if r.url.path in ("/api/tags", "/api/show")]
check(len(proof) == 2 and all(b"SECRET" not in r.content for r in proof), "tags + show, model name only")

print("\n-- one rule: the media path uses the same decision")
from app import media_prompt_translation as MPT  # noqa: E402

check(MPT._is_cloud_tagged("x:7b-cloud") and not MPT._is_cloud_tagged("qwen3:14b"), "media path shares the cloud-tag rule")
check(MPT.PromptTranslator._looks_local({"details": {"format": "gguf"}}) is True
      and MPT.PromptTranslator._looks_local({"details": {"format": "gguf"}, "remote_host": "h"}) is False,
      "media path shares the local-record rule")

oc.httpx.AsyncClient = real_client
print(f"\n===== LOCAL MODEL GUARD: {PASSES} passed, {FAILS} failed =====")
sys.exit(1 if FAILS else 0)
