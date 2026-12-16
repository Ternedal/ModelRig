"""#2587: an approved write that ran stays answered when what follows it fails.

    PYTHONPATH=worker python3 tests/worker_confirm_executed_without_answer.py

A note_append is parked, approved and executed. Then the model's follow-up (or a later
step) fails. Before #2587 the confirm request answered 502 or 403, the apps read that as
"the decision did not arrive", and a retry met the used confirmation (409). Now:

- the turn is ``executed`` with ``executed_write``, and the answer is the tool's OWN result,
  never a claim of success (review 6378614073 P2.1: cancel_job of an unknown job and an
  invalid set_timer return text that says nothing happened); an approved timer is answered
  as the timer path always is and travels as a client action;
- ``answer_fallback`` names why the model's words are missing: ``model_unavailable``
  (Ollama down, or a malformed model answer), the egress lock's code ``egress_lock_unverified``
  (with ``refusal``), or ``continuation_failed`` (anything else, also an unexpected exception,
  P2.2);
- the write really ran (the note file has the text, the audit says executed), and a second
  approval of the same card is still refused (409): nothing ran twice;
- a tool that fails at execution is still an error (503), not "executed";
- the happy path is unchanged.

The model is scripted (oc.chat_tools is replaced); no Ollama is needed.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["KALIV_TOOLS_ENABLED"] = "1"
os.environ["KALIV_WORKER_ALLOW_LAN"] = "1"
_tmp = tempfile.mkdtemp(prefix="kaliv-2587-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "worker"))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app import ollama_client as oc  # noqa: E402
from app import ollama_egress_lock as lock  # noqa: E402

_script: list = []
_n = {"i": 0}


async def _fake_chat_tools(messages, tools, model=None, base_url=None, api_key=None):
    i = _n["i"]
    _n["i"] += 1
    step = _script[i] if i < len(_script) else {"content": "Færdig.", "tool_calls": []}
    if isinstance(step, Exception):
        raise step
    return step


_REAL_CHAT_TOOLS = main.oc.chat_tools
main.oc.chat_tools = _fake_chat_tools
client = TestClient(main.app)

passed = failed = 0


def check(cond, name):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


def call(name, args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def notes_text() -> str:
    out = []
    for p in Path(os.environ["KALIV_TOOLS_DIR"]).rglob("*"):
        if p.is_file():
            out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def approve_after(follow_up, text: str):
    """Park a note_append with ``text``, approve it, let the follow-up be ``follow_up``."""
    _script[:] = [call("note_append", {"text": text})] + list(follow_up)
    _n["i"] = 0
    parked = client.post("/tools/chat", json={"message": "gem en note", "rag": False, "model": "qwen3:14b"}).json()
    cid = parked.get("confirmation_id")
    assert cid, parked
    return cid, client.post("/tools/confirm/chat", json={"confirmation_id": cid, "decision": "approve"})


def executed_without_answer(r, fallback: str, text: str, cid: str, label: str):
    d = r.json()
    check(r.status_code == 200, f"{label}: 200, not an error ({r.status_code})")
    check(d.get("status") == "executed", f"{label}: status executed ({d.get('status')!r})")
    check(d.get("executed_write") == "note_append", f"{label}: names the write that ran")
    answer = d.get("answer") or ""
    check(answer.startswith("Værktøjet svarede: ") and answer.endswith("\nModellens svar mangler."),
          f"{label}: the answer is the tool's own result ({answer[:80]!r})")
    check("TOOL_OUTPUT" not in answer, f"{label}: without the data envelope")
    check("udført" not in answer, f"{label}: no claim of success of its own")
    check(d.get("answer_fallback") == fallback, f"{label}: answer_fallback {fallback!r} ({d.get('answer_fallback')!r})")
    check(text in notes_text(), f"{label}: the note really was written")
    again = client.post("/tools/confirm/chat", json={"confirmation_id": cid, "decision": "approve"})
    check(again.status_code == 409, f"{label}: approving the same card again is refused, nothing runs twice ({again.status_code})")
    check(notes_text().count(text) == 1, f"{label}: the note is there once")
    return d


print("== Ollama down after the approved write ==")
cid, r = approve_after([oc.OllamaError("connection refused")], "notat-nede")
d = executed_without_answer(r, "model_unavailable", "notat-nede", cid, "model unavailable")
check("refusal" not in d, "model unavailable: no refusal field")
check("connection refused" not in str(d), "model unavailable: no exception text on the wire")

print("== the egress lock refuses the follow-up ==")
refusal = oc.EgressLockUnverifiedError(lock.EgressLockUnverified("stale"), "qwen3:14b")
cid, r = approve_after([refusal], "notat-laast")
d = executed_without_answer(r, "egress_lock_unverified", "notat-laast", cid, "lock refusal")
check(d.get("refusal") == {"reason": "egress_lock_unverified", "detail": "stale"},
      f"lock refusal: refusal carries the code and the why, as #2579's queued turns ({d.get('refusal')!r})")

print("== a later step of the continuation fails (model returns bad tool JSON) ==")
bad = {"content": "", "tool_calls": [{"function": {"name": "current_datetime", "arguments": "{not json"}}]}
cid, r = approve_after([bad], "notat-senere")
executed_without_answer(r, "continuation_failed", "notat-senere", cid, "later step")

print("== a read, then the model fails: still executed ==")
cid, r = approve_after([call("current_datetime", {}), oc.OllamaError("boom")], "notat-efter-laes")
executed_without_answer(r, "model_unavailable", "notat-efter-laes", cid, "read then failure")

print("== the model's answer is malformed (review 6378614073 P2.2) ==")
cid, r = approve_after([{"content": "", "tool_calls": "not a list"}], "notat-forkert-form")
executed_without_answer(r, "model_unavailable", "notat-forkert-form", cid, "tool_calls not a list")
cid, r = approve_after([{"content": "", "tool_calls": ["not an object"]}], "notat-forkert-kald")
executed_without_answer(r, "model_unavailable", "notat-forkert-kald", cid, "a call not an object")
cid, r = approve_after([{"content": "", "tool_calls": [{"function": "x"}]}], "notat-forkert-fn")
executed_without_answer(r, "model_unavailable", "notat-forkert-fn", cid, "function not an object")
cid, r = approve_after([ValueError("boom")], "notat-uventet")
d = executed_without_answer(r, "continuation_failed", "notat-uventet", cid, "unexpected exception")
check("boom" not in str(d), "unexpected exception: no exception text on the wire")

print("== the answer follows the tool's result, not the absence of an exception (P2.1) ==")
_script[:] = [call("cancel_job", {"job_id": "job-findes-ikke"}), oc.OllamaError("down")]
_n["i"] = 0
parked = client.post("/tools/chat", json={"message": "stop jobbet", "rag": False, "model": "qwen3:14b"}).json()
r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
d = r.json()
check(r.status_code == 200 and d.get("status") == "executed", f"cancel unknown job: executed turn ({r.status_code})")
check("findes ikke" in (d.get("answer") or "") and "udført" not in (d.get("answer") or ""),
      f"cancel unknown job: says what the tool said, not 'udført' ({d.get('answer')!r})")

from app import timer_tool as _tt  # noqa: E402
from app.timer_tool import TOOL_NAME as TIMER  # noqa: E402

os.environ[_tt.TIMER_TOOL_FLAG] = "1"
check(_tt.register_timer_tool() is True, "the timer tool is registered for these cases")
_script[:] = [call(TIMER, {"duration_seconds": "tre"}), oc.OllamaError("down")]
_n["i"] = 0
parked = client.post("/tools/chat", json={"message": "sæt en timer", "rag": False, "model": "qwen3:14b"}).json()
if parked.get("status") == "confirmation_required":
    r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
    d = r.json()
    check(r.status_code == 200 and d.get("status") == "executed", f"invalid timer: executed turn ({r.status_code})")
    check("ikke sat nogen timer" in (d.get("answer") or "") and not d.get("client_actions"),
          f"invalid timer: says no timer was set, no client action ({d.get('answer')!r})")
else:
    check(False, f"invalid timer: the write did not park ({parked!r})")

_script[:] = [call(TIMER, {"duration_seconds": 180, "label": "æg"}), {"content": "", "tool_calls": "x"}]
_n["i"] = 0
parked = client.post("/tools/chat", json={"message": "sæt en timer", "rag": False, "model": "qwen3:14b"}).json()
if parked.get("status") == "confirmation_required":
    r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
    d = r.json()
    acts = d.get("client_actions") or []
    check(r.status_code == 200 and len(acts) == 1 and acts[0].get("duration_s") == 180,
          f"valid timer then malformed answer: the action travels ({r.status_code}, {acts!r})")
    check("Enheden viser selv" in (d.get("answer") or ""), f"valid timer: the timer path's own sentence ({d.get('answer')!r})")
else:
    check(False, f"valid timer: the write did not park ({parked!r})")

print("== ollama_client: an answer that is not a JSON object is an OllamaError ==")
import asyncio  # noqa: E402
import httpx  # noqa: E402


def _with_body(body: bytes):
    async def _noop(model):
        return None

    oc.require_local_model, saved_req = _noop, oc.require_local_model
    saved_client = oc._local_client
    oc._local_client = lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body)))
    try:
        return asyncio.run(_REAL_CHAT_TOOLS([{"role": "user", "content": "hej"}], tools=[], model="m"))
    except oc.OllamaError as e:
        return e
    finally:
        oc.require_local_model, oc._local_client = saved_req, saved_client


check(isinstance(_with_body(b"not json"), oc.OllamaError), "a body that is not JSON -> OllamaError")
check(isinstance(_with_body(b'["a"]'), oc.OllamaError) is False and _with_body(b'["a"]') == {},
      "a JSON list without message -> {} (as before: no message)")
check(isinstance(_with_body(b'{"message":"x"}'), oc.OllamaError), "a message that is not an object -> OllamaError")
check(_with_body(b'{"message":{"content":"hej"}}') == {"content": "hej"}, "a normal answer is unchanged")

print("== the happy path is unchanged ==")
cid, r = approve_after([{"content": "Noten er gemt.", "tool_calls": []}], "notat-ok")
d = r.json()
check(r.status_code == 200 and d.get("status") == "executed", "happy path: executed")
check(d.get("answer") == "Noten er gemt.", f"happy path: the model's own answer ({d.get('answer')!r})")
check("answer_fallback" not in d, "happy path: no answer_fallback")

print("== a tool that fails at execution is still an error, not executed ==")
from app import tools as t  # noqa: E402

_orig_execute = t.EXECUTOR.execute


def _failing_execute(tool, args):
    raise RuntimeError("disk full")


t.EXECUTOR.execute = _failing_execute
try:
    _script[:] = [call("note_append", {"text": "aldrig"})]
    _n["i"] = 0
    parked = client.post("/tools/chat", json={"message": "gem", "rag": False, "model": "qwen3:14b"}).json()
    r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
    check(r.status_code == 503, f"execution failure: 503 as before ({r.status_code})")
    check("aldrig" not in notes_text(), "execution failure: nothing written")
finally:
    t.EXECUTOR.execute = _orig_execute

print(f"\n===== CONFIRM EXECUTED WITHOUT ANSWER: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
