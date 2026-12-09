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
    body = json.loads(request.content)
    if body.get("stream"):
        return httpx.Response(200, content=b'{"message":{"content":"hej"},"done":true}\n')
    return httpx.Response(200, json={"message": {"content": "hej"}, "done": True})


real_client = oc.httpx.AsyncClient
oc.httpx.AsyncClient = lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(handler)})

HISTORY = [{"role": "system", "content": "SYSTEM-PROMPT"}, {"role": "user", "content": "SECRET-HISTORY"},
           {"role": "tool", "content": "TOOL-RESULT"}, {"role": "user", "content": "nu"}]


def chats() -> list[httpx.Request]:
    return [r for r in sent if r.url.path == "/api/chat"]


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
