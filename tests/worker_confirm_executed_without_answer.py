"""#2587: an approved write that ran stays answered when what follows it fails.

    PYTHONPATH=worker python3 tests/worker_confirm_executed_without_answer.py

A note_append is parked, approved and executed. Then the model's follow-up (or a later
step) fails. Before #2587 the confirm request answered 502 or 403, the apps read that as
"the decision did not arrive", and a retry met the used confirmation (409). Now:

- the turn is ``executed`` with ``executed_write`` and a fixed sentence;
- ``answer_fallback`` names why the model's words are missing: ``model_unavailable``
  (Ollama down), the egress lock's code ``egress_lock_unverified`` (with ``refusal``), or
  ``continuation_failed``;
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
    check(d.get("answer") == "Handlingen er udført. Modellens svar mangler.", f"{label}: the fixed sentence")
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
