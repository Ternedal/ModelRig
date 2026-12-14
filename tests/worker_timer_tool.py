#!/usr/bin/env python3
"""#2166 option A: ``set_timer`` proposes a client action; the rig schedules nothing.

1. Gate: default off -- no tool, no system rule; ``KALIV_TIMER_TOOL_ENABLED=1``
   (literal) registers it, idempotently, and refuses to shadow another tool.
2. Validation: whole seconds 1..86400, bools/strings/fractions/NaN refused,
   unknown arguments named (never valued), label <= 60 chars, whitespace collapsed.
3. A WRITE: the model's call returns a confirmation card that states the duration
   exactly; nothing is minted before approval.
4. Approve -> ``client_actions`` carries exactly one action with a fresh
   ``action_id``; deny -> none; replaying the confirm -> 409 and no second action.
   The answer is the rig's fixed text even when the model claims the timer is set.
5. A model failure after approval still delivers the approved action (no 502 that
   would lose a timer the human already approved).
6. Invalid arguments: the card says it will be refused, approval mints nothing.
7. ``parse_client_action`` re-validates: tampered/extra fields lift nothing.
8. No answered turn lacks ``client_actions``; the label never reaches a log line.
9. A chained card carries the approved timer once; the stream route mints nothing;
   the production entrypoint registers the tool only with the literal switch.

Run: PYTHONPATH=worker python3 tests/worker_timer_tool.py
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["KALIV_TOOLS_ENABLED"] = "1"
os.environ["KALIV_WORKER_ALLOW_LAN"] = "1"
os.environ.pop("KALIV_ALLOW_RAG_CLOUD", None)
os.environ.pop("KALIV_TIMER_TOOL_ENABLED", None)
_tmp = tempfile.mkdtemp(prefix="kaliv-timer-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app import tools  # noqa: E402
from app import timer_tool as tt  # noqa: E402

client = TestClient(main.app)
passed = failed = 0
LABEL = "pasta til middag"


def check(cond, name):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


def call(name, args=None):
    return {"tool_calls": [{"function": {"name": name, "arguments": args or {}}}], "content": ""}


def answer(text):
    return {"tool_calls": [], "content": text}


seen: list[list[dict]] = []


def script(responses):
    seq = list(responses)

    async def _mock(messages, *a, **k):
        seen.append(list(messages))
        item = seq.pop(0) if seq else answer("ok")
        if isinstance(item, Exception):
            raise item
        return item

    main.oc.chat_tools = _mock


def chat(msg="sæt en timer på fem minutter"):
    return client.post("/tools/chat", json={"message": msg, "model": "qwen3:14b"})


def confirm(cid, decision="approve"):
    return client.post("/tools/confirm/chat", json={"confirmation_id": cid, "decision": decision})


def systems():
    return [m["content"] for m in (seen[-1] if seen else []) if m.get("role") == "system"]


# --- 1. gate ----------------------------------------------------------------------------
print("== gate")
check(tt.TOOL_NAME not in tools.REGISTRY, "default off: set_timer is not registered")
check(tt.register_timer_tool() is False, "register without the switch does nothing")
for value in ("true", "yes", " 2", "0", ""):
    os.environ[tt.TIMER_TOOL_FLAG] = value
    check(tt.register_timer_tool() is False, f"only the literal 1 opts in (not {value!r})")
script([answer("hej")])
r = chat("hej")
check(r.status_code == 200 and r.json().get("client_actions") == [], "answered turn carries client_actions: []")
check(not any("set_timer" in s for s in systems()), "no timer rule while unregistered")
script([call("set_timer", {"duration_seconds": 300})])
check(chat().status_code == 404, "unregistered: the model's call is an unknown tool")

os.environ[tt.TIMER_TOOL_FLAG] = "1"
check(tt.register_timer_tool() is True, "the literal 1 registers")
check(tt.register_timer_tool() is True, "idempotent")
check(tools.REGISTRY[tt.TOOL_NAME].risk == "write", "risk=write: the card is mandatory")
check(tools.requires_confirmation(tools.REGISTRY[tt.TOOL_NAME], "local"), "requires confirmation locally")
check(tools.REGISTRY[tt.TOOL_NAME].schedulable is False, "never schedulable")
check(tools.REGISTRY[tt.TOOL_NAME].network == "none", "network none")
_saved = tools.REGISTRY.pop(tt.TOOL_NAME)
import dataclasses  # noqa: E402
tools.REGISTRY[tt.TOOL_NAME] = dataclasses.replace(_saved, run=lambda a: "x")
try:
    tt.register_timer_tool()
    check(False, "refuses to shadow another registration")
except RuntimeError:
    check(True, "refuses to shadow another registration")
tools.REGISTRY[tt.TOOL_NAME] = _saved

# --- 2. validation ----------------------------------------------------------------------
print("== validation")
ok = tt.validate_args({"duration_seconds": 300, "label": "  pasta \n til\tmiddag "})
check(ok == {"duration_s": 300, "label": "pasta til middag"}, "whitespace collapsed, no newline survives")
check(tt.validate_args({"duration_seconds": 300.0})["duration_s"] == 300, "a whole float is accepted")
check(tt.validate_args({"duration_seconds": 1})["duration_s"] == 1, "lower bound 1 s")
check(tt.validate_args({"duration_seconds": 86400})["duration_s"] == 86400, "upper bound 24 h")
for bad, why in [({"duration_seconds": 0}, "zero"), ({"duration_seconds": 86401}, "over 24 h"),
                 ({"duration_seconds": -5}, "negative"), ({"duration_seconds": True}, "bool"),
                 ({"duration_seconds": "300"}, "numeric string"), ({"duration_seconds": 2.5}, "fraction"),
                 ({"duration_seconds": float("nan")}, "NaN"), ({"duration_seconds": float("inf")}, "inf"),
                 ({}, "missing"), ({"duration_seconds": 60, "label": 5}, "label not text"),
                 ({"duration_seconds": 60, "label": "x" * 61}, "label too long"),
                 ({"duration_seconds": 60, "label": "a\x7fb"}, "control character"),
                 ({"duration_seconds": 60, "label": "pasta\u202eatsap"}, "bidi override U+202E"),
                 ({"duration_seconds": 60, "label": "pa\u200bsta"}, "zero-width space"),
                 ({"duration_seconds": 60, "label": "a\u2066b"}, "bidi isolate U+2066"),
                 ({"duration_seconds": 60, "label": "a\ue000b"}, "private use"),
                 ({"duration_seconds": 60, "label": "a\u0378b"}, "unassigned"),
                 ({"duration_seconds": 60, "when": "nu"}, "unknown argument"), ([], "not an object")]:
    try:
        tt.validate_args(bad)
        check(False, f"refuses {why}")
    except tt.TimerArgsInvalid as e:
        check(True, f"refuses {why}")
        if why == "unknown argument":
            check("when" in str(e) and "nu" not in str(e), "names the argument, never its value")
check(tt.validate_args({"duration_seconds": 60, "label": "æg 🍝"})["label"] == "æg 🍝", "Danish letters and emoji are fine")
check(tt.validate_args({"duration_seconds": 60, "label": "a\u2028b"})["label"] == "a b",
      "a Unicode line separator is collapsed like any whitespace")
check(tt.human_duration(3905) == "1 time 5 minutter 5 sekunder", "exact Danish duration")
check(tt.human_duration(60) == "1 minut", "singular")

# --- 3/4. card, approve, deny, replay ---------------------------------------------------
print("== card and approval")
script([call("set_timer", {"duration_seconds": 300, "label": LABEL})])
r = chat()
body = r.json()
check(r.status_code == 200 and body["status"] == "confirmation_required", "the model's call returns a card")
check(body.get("client_actions") == [], "nothing minted before approval")
check("5 minutter" in body["summary"] and LABEL in body["summary"], "the card states duration and label")
check("riggen planlægger intet" in body["summary"], "the card says the rig schedules nothing")
check(any("set_timer" in s for s in systems()), "the timer rule is in the prompt while registered")
cid = body["confirmation_id"]

with_logs = logging.getLogger()
records: list[str] = []


class _Cap(logging.Handler):
    def emit(self, record):
        records.append(record.getMessage())


cap = _Cap()
with_logs.addHandler(cap)
script([answer("Færdig! Timeren er sat og ringer om 5 minutter.")])  # the model lies
r = confirm(cid)
with_logs.removeHandler(cap)
out = r.json()
check(r.status_code == 200 and out["status"] == "executed", "approve executes")
acts = out.get("client_actions") or []
check(len(acts) == 1, "exactly one client action")
a = acts[0] if acts else {}
check(a.get("schema") == tt.SCHEMA and a.get("kind") == "timer", "schema and kind")
check("er sat" not in out["answer"] and "ringer om" not in out["answer"],
      "P2.1: the model's false 'sat' never reaches the client")
check(out["answer"] == tt.honest_answer(acts) and out.get("answer_source") == "client_action",
      "P2.1: the answer is the rig's fixed text, and says so")
check("Enheden viser selv" in out["answer"] and LABEL in out["answer"], "fixed text names duration/label, defers to the device")
check(a.get("duration_s") == 300 and a.get("label") == LABEL, "duration and label carried")
check(isinstance(a.get("action_id"), str) and len(a["action_id"]) == 32, "a 32-hex action_id")
tool_msgs = [m["content"] for m in seen[-1] if m.get("role") == "tool"]
check(any("Påstå ikke, at den er sat" in m for m in tool_msgs), "the model is told not to claim it is set")
check(not any(LABEL in m for m in records), "the label never reaches a log line")

r2 = confirm(cid)
check(r2.status_code in (409, 410) and "client_actions" not in r2.text, "replayed confirm: refused, no second action")

script([call("set_timer", {"duration_seconds": 60})])
cid2 = chat().json()["confirmation_id"]
r = confirm(cid2, "deny")
check(r.status_code == 200 and r.json()["status"] == "denied" and r.json()["client_actions"] == [],
      "deny: no action")

script([call("set_timer", {"duration_seconds": 60})])
cid3 = chat().json()["confirmation_id"]
script([answer("ok")])
a3 = confirm(cid3).json()["client_actions"][0]["action_id"]
check(a3 != a["action_id"], "every approval mints a fresh action_id")

# --- 5. model failure after approval -----------------------------------------------------
print("== continuation failure")
script([call("set_timer", {"duration_seconds": 120})])
cid4 = chat().json()["confirmation_id"]
script([main.oc.OllamaError("model gone")])
r = confirm(cid4)
out = r.json()
check(r.status_code == 200, "no 502 after an approved timer")
check(len(out.get("client_actions") or []) == 1 and out["client_actions"][0]["duration_s"] == 120,
      "the approved action is still delivered")
check(out.get("answer_fallback") == "model_unavailable" and "enhed" in out.get("answer", ""),
      "fixed honest sentence, reason named")
check("refusal" not in out, "an outage carries no refusal")

# --- 5b. the egress lock refuses the continuation (#2579 review, P2) ----------------------
# The timer was approved and its action exists. The model call that follows is refused by
# the lock. The action is still delivered, and the refusal is on the turn as the lock's code
# instead of disappearing into "model_unavailable".
print("== continuation refused by the egress lock")
from app import ollama_egress_lock as _lock  # noqa: E402

_STALE = "attestation is stale (159 s old, 150 s allowed)"
script([call("set_timer", {"duration_seconds": 90})])
cid5 = chat().json()["confirmation_id"]
script([main.oc.EgressLockUnverifiedError(_lock.EgressLockUnverified(_STALE), "qwen3:14b")])
r = confirm(cid5)
out = r.json()
check(r.status_code == 200 and len(out.get("client_actions") or []) == 1 and out["client_actions"][0]["duration_s"] == 90,
      "refused continuation: the approved action is still delivered")
check(out.get("answer_fallback") == "egress_lock_unverified"
      and out.get("refusal") == {"reason": "egress_lock_unverified", "detail": _STALE},
      f"refused continuation: the lock's code and reason are on the turn (got {out.get('answer_fallback')!r}, {out.get('refusal')!r})")
check("enhed" in out.get("answer", ""), "refused continuation: the fixed sentence about the timer is unchanged")

# --- 6. invalid arguments ----------------------------------------------------------------
print("== invalid arguments")
script([call("set_timer", {"duration_seconds": "fem minutter"})])
body = chat().json()
check(body["status"] == "confirmation_required" and "ugyldige" in body["summary"],
      "the card says the invalid timer will be refused")
script([answer("Det gik ikke.")])
out = confirm(body["confirmation_id"]).json()
check(out.get("client_actions") == [], "approving an invalid timer mints nothing")
check(any("invalid_arguments" in m["content"] for m in seen[-1] if m.get("role") == "tool"),
      "the model is told why")

# --- 7. parse_client_action --------------------------------------------------------------
print("== parse")
good = {"schema": tt.SCHEMA, "kind": "timer", "action_id": "a" * 32, "duration_s": 300, "label": "x"}
check(tt.parse_client_action(json.dumps(good) + "\ntext") == good, "the contract lifts")
check(tt.parse_client_action("<data>\n" + json.dumps(good) + "\n</data>") == good, "inside the data envelope")
for name, tamper in [("float duration", {**good, "duration_s": 300.0}), ("bool duration", {**good, "duration_s": True}),
                     ("bidi label", {**good, "label": "x\u202e"}),
                     ("extra field", {**good, "at": "03:00"}), ("bad id", {**good, "action_id": "A" * 32}),
                     ("short id", {**good, "action_id": "a" * 31}), ("zero", {**good, "duration_s": 0}),
                     ("string duration", {**good, "duration_s": "300"}), ("other schema", {**good, "schema": "x"}),
                     ("other kind", {**good, "kind": "alarm"}), ("label newline", {**good, "label": "a\nb"})]:
    check(tt.parse_client_action(json.dumps(tamper)) is None, f"refuses {name}")
check(tt.parse_client_action("Riggen afviste kaldet") is None, "a refusal text lifts nothing")
check(tt.parse_client_action(None) is None, "None lifts nothing")

# --- chained card, streaming, production entrypoint (P2.3) -------------------------------
print("== chained card")
check("note_append" in tools.REGISTRY, "note_append is registered (the chained write)")
script([call("set_timer", {"duration_seconds": 90})])
cid5 = chat().json()["confirmation_id"]
script([call("note_append", {"text": "kogt pasta"})])
r = confirm(cid5)
out = r.json()
check(r.status_code == 200 and out["status"] == "confirmation_required", "a write after the timer gets its own card")
check(out.get("executed_write") == "set_timer", "the card says the timer approval ran")
check([x["duration_s"] for x in out.get("client_actions") or []] == [90],
      "the approved timer rides on the chained card's answer, once")
script([answer("Noten er gemt.")])
out2 = confirm(out["confirmation_id"]).json()
check(out2.get("client_actions") == [], "approving the next card does not carry the timer again")
check(out2.get("answer") == "Noten er gemt.", "a turn without a timer keeps the model's words")

print("== streaming")
script([call("set_timer", {"duration_seconds": 30})])
with client.stream("POST", "/tools/chat/stream", json={"message": "sæt en timer", "model": "qwen3:14b"}) as resp:
    lines = [json.loads(x) for x in resp.iter_lines() if x]
final = next((x["result"] for x in lines if "result" in x), {})
check(final.get("status") == "confirmation_required" and final.get("client_actions") == [],
      "stream: a timer is a card, nothing minted on the stream")
check(not any("action_id" in json.dumps(x) for x in lines), "stream: no action id anywhere before approval")

print("== production entrypoint")
probe = ("import os,sys; sys.path.insert(0, 'worker'); from app import entrypoint; "
         "from app import tools; print('set_timer' in tools.REGISTRY)")
env = {k: v for k, v in os.environ.items() if k != tt.TIMER_TOOL_FLAG}
for flag, want in ((None, "False"), ("1", "True"), ("true", "False")):
    e = dict(env)
    if flag is not None:
        e[tt.TIMER_TOOL_FLAG] = flag
    pr = subprocess.run([sys.executable, "-c", probe], cwd=str(ROOT), env=e, capture_output=True, text=True,
                        timeout=180)
    check(pr.returncode == 0 and pr.stdout.strip().splitlines()[-1:] == [want],
          f"app.entrypoint with {tt.TIMER_TOOL_FLAG}={flag!r}: registered={want}")

print(f"\n===== TIMER TOOL: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
