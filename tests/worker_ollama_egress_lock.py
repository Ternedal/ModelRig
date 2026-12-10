"""#2554: Kaliv's inference admission for the Ollama egress lock (decision F option A).

With KALIV_OLLAMA_EGRESS_LOCK=required, nothing -- not the conversation, not even the
model name for the local-model proof -- is sent to Ollama unless a fresh, protected
attestation from the SYSTEM watchdog says the firewall barrier is verified for the
endpoint Kaliv uses. The requests that would leave the worker are recorded (httpx
MockTransport); statuses alone are not the evidence.

Run: PYTHONPATH=worker python3 tests/worker_ollama_egress_lock.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone

import httpx

from app import credential_acl as CA
from app import ollama_client as oc
from app import ollama_egress_lock as EL

FAILS = PASSES = 0


def check(cond: bool, label: str) -> None:
    global FAILS, PASSES
    PASSES += bool(cond)
    FAILS += not cond
    print(("  ok   " if cond else "  FAIL ") + label)


NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
URL = "http://127.0.0.1:11434"


def doc(**over) -> bytes:
    base = {"schema": EL.SCHEMA, "locked": True, "state": "locked",
            "checked_at": (NOW - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "port": 11434, "endpoint": URL}
    base.update(over)
    return json.dumps({k: v for k, v in base.items() if v is not ...}).encode()


print("\n-- assess: what admits and what refuses")
check(EL.assess(doc(), URL, NOW) is None, "a fresh locked attestation for Kaliv's port admits")
check(EL.assess(doc(state="locked-idle"), URL, NOW) is None, "locked-idle (daemon not running yet) admits")
check(EL.assess(b"\xef\xbb\xbf" + doc(), URL, NOW) is None, "a UTF-8 BOM (Windows PowerShell 5.1) is accepted")
REFUSE = {
    "no attestation": None,
    "not locked": doc(locked=False, state="not-locked"),
    "locked as a string": doc(locked="true"),
    "state that does not admit": doc(state="wrong-daemon"),
    "missing state": doc(state=...),
    "wrong schema": doc(schema="other/v1"),
    "stale (watchdog stopped)": doc(checked_at=(NOW - timedelta(seconds=EL.MAX_AGE_SECONDS + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")),
    "dated in the future": doc(checked_at=(NOW + timedelta(seconds=EL.MAX_FUTURE_SECONDS + 5)).strftime("%Y-%m-%dT%H:%M:%SZ")),
    "time without Z": doc(checked_at="2026-12-10T11:59:30"),
    "time not ISO": doc(checked_at="yesterdayZ"),
    "other port": doc(port=11435),
    "port as string": doc(port="11434"),
    "port as bool": doc(port=True),
    "duplicate key": doc()[:-1] + b',"locked":true}',
    "two locked keys, second false": doc()[:-1] + b',"locked":false}',
    "not JSON": b"locked",
    "a list": b"[]",
    "too large": b" " * (EL.MAX_BYTES + 1),
}
for label, raw in REFUSE.items():
    check(EL.assess(raw, URL, NOW) is not None, f"refuses: {label}")
for url in ("http://10.0.0.5:11434", "https://127.0.0.1:11434", "http://127.0.0.1:11434/api", "http://user@127.0.0.1:11434"):
    check(EL.assess(doc(), url, NOW) is not None, f"refuses when Kaliv's own endpoint is not plain loopback: {url}")
check(EL.assess(doc(port=80), "http://localhost", NOW) is None, "a URL without a port means port 80 on both sides")

print("\n-- the attestation ACL: Kaliv itself must not be able to write its admission")
USER = "S-1-5-21-1-2-3-1001"
R = CA.FILE_READ_DATA | 0x8 | CA.FILE_EXECUTE | CA.FILE_READ_ATTRIBUTES | CA.READ_CONTROL | CA.SYNCHRONIZE
ALLOW, DENY = CA.ACCESS_ALLOWED_ACE_TYPE, CA.ACCESS_DENIED_ACE_TYPE
ok_dacl = [CA.Ace(ALLOW, 0, 0x1F01FF, CA.SYSTEM_SID), CA.Ace(ALLOW, 0, 0x1F01FF, CA.ADMINISTRATORS_SID),
           CA.Ace(ALLOW, 0, R, "S-1-5-32-545")]
check(EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl, USER)[0], "SYSTEM-owned, Users read-only: accepted")
check(EL.evaluate_attestation_acl(CA.ADMINISTRATORS_SID, ok_dacl, USER)[0], "Administrators-owned: accepted")
check(not EL.evaluate_attestation_acl(USER, ok_dacl, USER)[0], "owned by the process user: refused (it could write its own admission)")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.FILE_WRITE_DATA, USER)], USER)[0],
      "the process user may write: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.DELETE, "S-1-5-32-545")], USER)[0],
      "Users may delete (replace): refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(ALLOW, 0, CA.WRITE_DAC, "S-1-1-0")], USER)[0],
      "Everyone may re-permission: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, None, USER)[0], "NULL DACL: refused")
check(not EL.evaluate_attestation_acl("not-a-sid", ok_dacl, USER)[0], "unknown owner: refused")
check(not EL.evaluate_attestation_acl(CA.SYSTEM_SID, [CA.Ace(7, 0, R, USER)], USER)[0], "unknown ACE type: refused")
check(EL.evaluate_attestation_acl(CA.SYSTEM_SID, ok_dacl + [CA.Ace(DENY, 0, 0x1F01FF, USER)], USER)[0],
      "a deny ACE does not make it unacceptable")

print("\n-- mode")
for value, want in (("", "off"), ("off", "off"), ("OFF", "off"), ("required", "required"), (" Required ", "required"),
                    ("yes", "invalid"), ("1", "invalid"), ("true", "invalid")):
    EL.os.environ[EL.MODE_ENV] = value
    check(EL.mode() == want, f"{EL.MODE_ENV}={value!r} -> {want}")
EL.os.environ[EL.MODE_ENV] = "yes"
check(EL.admission(URL)[0] is False, "an unknown mode refuses (fail closed), it is not 'off'")
if sys.platform != "win32":
    EL.os.environ[EL.MODE_ENV] = "required"
    check(EL.admission(URL)[0] is False, "required off Windows: nothing to verify -> refused")

print("\n-- the worker sends NOTHING to Ollama when not admitted (recorded requests)")
sent: list[httpx.Request] = []


def handler(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "size": 1, "details": {"format": "gguf"}}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"details": {"format": "gguf"}, "modelfile": "FROM x"})
    if request.url.path in ("/api/embed", "/api/embeddings"):
        body = json.loads(request.content)
        n = len(body["input"]) if isinstance(body.get("input"), list) else 1
        return httpx.Response(200, json={"embeddings": [[0.1]] * n, "embedding": [0.1]})
    if json.loads(request.content).get("stream"):
        return httpx.Response(200, content=b'{"message":{"content":"hej"},"done":true}\n')
    return httpx.Response(200, json={"message": {"content": "hej"}, "done": True})


real_client = oc.httpx.AsyncClient
oc.httpx.AsyncClient = lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(handler)})
HISTORY = [{"role": "user", "content": "SECRET-HISTORY"}]


async def stream(model):
    return [x async for x in oc.chat_stream(HISTORY, model=model)]


CALLS = {
    "chat": lambda m: oc.chat(HISTORY, model=m),
    "chat_tools": lambda m: oc.chat_tools(HISTORY, [], model=m),
    "chat_stream": stream,
    "embed": lambda m: oc.embed("SECRET-HISTORY doc", model=m),
    "embed_many": lambda m: oc.embed_many(["SECRET-HISTORY a"], model=m),
}


def run(fn) -> str | None:
    sent.clear()
    try:
        asyncio.run(fn("qwen3:8b"))
        return None
    except oc.EgressLockUnverifiedError as e:
        return e.code


verdict = {"admitted": (True, "required", "ok")}
EL_admission = EL.admission
EL.admission = lambda url, now=None: verdict["admitted"]
for name, fn in CALLS.items():
    verdict["admitted"] = (True, "required", "ok")
    check(run(fn) is None and any(r.url.path.startswith("/api/") for r in sent), f"{name}: admitted -> reaches Ollama (control)")
    verdict["admitted"] = (False, "required", "attestation is stale")
    code = run(fn)
    check(code == EL.UNVERIFIED and sent == [], f"{name}: not admitted -> {code}, and NO request at all (not even the proof)")
EL.admission = EL_admission

print("\n-- the admission endpoint the backend asks")
from app import main_impl  # noqa: E402

EL.os.environ[EL.MODE_ENV] = "off"
out = main_impl.ollama_egress_admission()
check(out == {"schema": "kaliv-ollama-egress-admission/v1", "admitted": True, "mode": "off", "reason": "egress lock not required"},
      f"off -> admitted, mode off ({out})")
EL.os.environ[EL.MODE_ENV] = "invalid-value"
out = main_impl.ollama_egress_admission()
check(out["admitted"] is False and out["mode"] == "invalid", "an invalid mode -> not admitted")
EL.os.environ.pop(EL.MODE_ENV, None)

print(f"\n===== OLLAMA EGRESS ADMISSION: {PASSES} passed, {FAILS} failed =====")
sys.exit(1 if FAILS else 0)
