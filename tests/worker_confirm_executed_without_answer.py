"""#2587: an approved write that ran stays answered when what follows it fails.

    PYTHONPATH=worker python3 tests/worker_confirm_executed_without_answer.py

A note_append is parked, approved and executed. Then the model's follow-up (or a later
step) fails. Before #2587 the confirm request answered 502 or 403, the apps read that as
"the decision did not arrive", and a retry met the used confirmation (409). Now:

- the turn is ``executed`` with ``executed_write``, and the answer is the tool's RECEIPT, a
  fixed sentence true of its result, never the raw result (review 6379477864 P2.1a: a secret
  desktop result or a private read must not end up in the chat); a tool without a receipt
  gets a neutral sentence; cancel_job of an unknown job and an invalid set_timer say nothing
  happened (review 6378614073 P2.1); an approved timer travels as a client action;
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
from app import tools as t  # noqa: E402

_script: list = []
_n = {"i": 0}


async def _fake_chat_tools(messages, tools, model=None, base_url=None, api_key=None):
    i = _n["i"]
    _n["i"] += 1
    step = _script[i] if i < len(_script) else {"content": "Færdig.", "tool_calls": []}
    if isinstance(step, Exception):
        raise step
    # Through the real validator, as an answer from /api/chat would be (review 6379477864 P2.2a).
    return oc.valid_chat_message({"message": step})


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
    check(answer == "Noten er gemt. Modellens svar mangler.", f"{label}: note_append's receipt ({answer[:80]!r})")
    check("TOOL_OUTPUT" not in str(d) and "appended " not in str(d) and _tmp not in str(d),
          f"{label}: no raw result, no envelope, no rig path on the wire")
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

print("== a cloud turn whose app sends no cloud key with the decision (U5-V5b) ==")
_seen: list = []


async def _cloud_then_real(messages, tools, model=None, base_url=None, api_key=None):
    _seen.append((base_url, bool(api_key)))
    if base_url:
        return await _fake_chat_tools(messages, tools, model, base_url, api_key)
    return await _REAL_CHAT_TOOLS(messages, tools, model=model, base_url=base_url, api_key=api_key)


def approve_cloud(text: str, **confirm):
    _seen.clear()
    _script[:] = [call("note_append", {"text": text}), oc.OllamaError("cloud down")]
    _n["i"] = 0
    parked = client.post("/tools/chat", json={
        "message": "gem en note", "rag": False, "model": "gpt-oss:120b-cloud",
        "cloud_base_url": "https://ollama.com", "cloud_key": "k"}).json()
    check(parked.get("origin") == "cloud", "cloud turn: parked with origin cloud")
    return client.post("/tools/confirm/chat", json={
        "confirmation_id": parked["confirmation_id"], "decision": "approve", **confirm}).json()


STAYED = ("Noten er gemt. Resultatet blev på riggen og blev ikke sendt til cloudmodellen, "
          "så der er intet svar fra den.")
_validate = oc._validate_cloud_url
oc._validate_cloud_url = lambda url: None   # no DNS in the test; the cloud call itself is scripted
main.oc.chat_tools = _cloud_then_real
try:
    d = approve_cloud("notat-sky")
    check(d.get("status") == "executed" and d.get("answer") == STAYED, f"cloud turn: says the result stayed ({d.get('answer')!r})")
    check(_seen == [("https://ollama.com", True), (None, False)], f"cloud turn: nothing goes to the cloud after the decision ({_seen})")
    check(notes_text().count("notat-sky") == 1, "cloud turn: the note was written once")
    d = approve_cloud("notat-sky-med-noegle", cloud_base_url="https://ollama.com", cloud_key="k")
    check(d.get("answer") == "Noten er gemt. Modellens svar mangler.",
          f"cloud turn with a key that then fails: does not claim the result stayed ({d.get('answer')!r})")
finally:
    main.oc.chat_tools = _fake_chat_tools
    oc._validate_cloud_url = _validate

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

print("== the model's answer is malformed (reviews 6378614073 P2.2, 6379477864 P2.2a) ==")
shapes = {
    "tool_calls not a list": {"content": "", "tool_calls": "not a list"},
    "tool_calls false": {"content": "", "tool_calls": False},
    "tool_calls an object": {"content": "", "tool_calls": {}},
    "a call not an object": {"content": "", "tool_calls": ["x"]},
    "function a string": {"content": "", "tool_calls": [{"function": "x"}]},
    "function null": {"content": "", "tool_calls": [{"function": None}]},
    "name not a string": {"content": "", "tool_calls": [{"function": {"name": [], "arguments": {}}}]},
    "name empty": {"content": "", "tool_calls": [{"function": {"name": "", "arguments": {}}}]},
    "arguments a number": {"content": "", "tool_calls": [{"function": {"name": "rig_status", "arguments": 3}}]},
    "content an object": {"content": {"unexpected": "object"}, "tool_calls": []},
}
for i, (label, shape) in enumerate(shapes.items()):
    text = f"notat-form-{i}"
    cid, r = approve_after([shape], text)
    d = executed_without_answer(r, "model_unavailable", text, cid, label)
    check(isinstance(d.get("answer"), str), f"{label}: the answer is a string")
cid, r = approve_after([ValueError("boom")], "notat-uventet")
d = executed_without_answer(r, "continuation_failed", "notat-uventet", cid, "unexpected exception")
check("boom" not in str(d), "unexpected exception: no exception text on the wire")

print("== an empty answer from the follow-up is a missing answer too (P2.2a) ==")
cid, r = approve_after([{"content": "", "tool_calls": []}], "notat-tomt")
executed_without_answer(r, "model_answer_empty", "notat-tomt", cid, "empty answer")
cid, r = approve_after([{"content": "   "}], "notat-blankt")
executed_without_answer(r, "model_answer_empty", "notat-blankt", cid, "blank answer")

print("== the answer follows the tool's result, not the absence of an exception (P2.1) ==")
_script[:] = [call("cancel_job", {"job_id": "job-findes-ikke"}), oc.OllamaError("down")]
_n["i"] = 0
parked = client.post("/tools/chat", json={"message": "stop jobbet", "rag": False, "model": "qwen3:14b"}).json()
r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
d = r.json()
check(r.status_code == 200 and d.get("status") == "executed", f"cancel unknown job: executed turn ({r.status_code})")
check(d.get("answer") == "Jobbet findes ikke eller er allerede afsluttet. Intet blev annulleret. Modellens svar mangler.",
      f"cancel unknown job: the receipt says nothing was cancelled ({d.get('answer')!r})")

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
    check(d.get("answer") == "Der blev ikke sat nogen timer. Modellens svar mangler." and not d.get("client_actions"),
          f"invalid timer: the receipt says no timer was set, no client action ({d.get('answer')!r})")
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
check(isinstance(_with_body(b'["a"]'), oc.OllamaError), "a top-level JSON list -> OllamaError (was {}: review 6379477864)")
check(isinstance(_with_body(b'{}'), oc.OllamaError), "no message -> OllamaError")
check(isinstance(_with_body(b'{"message":"x"}'), oc.OllamaError), "a message that is not an object -> OllamaError")
check(isinstance(_with_body(b'{"message":{"content":{"a":1}}}'), oc.OllamaError), "content an object -> OllamaError")
check(isinstance(_with_body(b'{"message":{"content":"","tool_calls":false}}'), oc.OllamaError), "tool_calls false -> OllamaError")
check(isinstance(_with_body(b'{"message":{"content":"","tool_calls":[{"function":{"name":[]}}]}}'), oc.OllamaError),
      "a name that is not a string -> OllamaError")
check(_with_body(b'{"message":{"content":"hej"}}') == {"content": "hej"}, "a normal answer is unchanged")
check(_with_body(b'{"message":{"content":null,"tool_calls":null}}') == {"content": ""}, "null content and calls read as none")
ok_call = _with_body(b'{"message":{"content":"","tool_calls":[{"function":{"name":"rig_status","arguments":{}}}]}}')
check(isinstance(ok_call, dict) and ok_call.get("tool_calls", [{}])[0]["function"]["name"] == "rig_status",
      "a well-formed tool call passes")

print("== a secret or private result never reaches the chat (review 6379477864 P2.1a) ==")
import dataclasses  # noqa: E402
SYNTH_TYPED = "HEMMELIG-TYPE-TEXT-42"
SYNTH_PLAN = "plan-ref-abc123"
SYNTH_IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
SYNTH_TITLE = "Privat vindue – kontoudtog"
import json as _json  # noqa: E402
_desktop_result = _json.dumps({"image_base64": SYNTH_IMAGE, "plan_token": SYNTH_PLAN, "type_text": SYNTH_TYPED,
                              "window": {"title": SYNTH_TITLE}}, sort_keys=True)
t.REGISTRY["fake_desktop_secret"] = t.Tool(
    name="fake_desktop_secret", risk="desktop", network="none", sensitivity="secret",
    description="synthetic secret desktop tool", params={"type": "object", "properties": {}},
    run=lambda a: _desktop_result)
t.REGISTRY["fake_private_read"] = t.Tool(
    name="fake_private_read", risk="read", network="public", sensitivity="private",
    network_destinations=("example.invalid",),
    description="synthetic private public-read", params={"type": "object", "properties": {}},
    run=lambda a: "PRIVAT-KONNEKTOR-DATA: issue #9 'lønforhandling'")
for tool_name, leaks in (("fake_desktop_secret", (SYNTH_TYPED, SYNTH_PLAN, SYNTH_IMAGE, SYNTH_TITLE)),
                         ("fake_private_read", ("PRIVAT-KONNEKTOR-DATA", "lønforhandling"))):
    _script[:] = [call(tool_name, {}), oc.OllamaError("down")]
    _n["i"] = 0
    parked = client.post("/tools/chat", json={"message": "kør", "rag": False, "model": "qwen3:14b"}).json()
    if parked.get("status") != "confirmation_required":
        check(False, f"{tool_name}: did not park (status {parked.get('status')!r})")
        continue
    r = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id"), "decision": "approve"})
    wire = r.text
    d = r.json()
    # No response text in these labels (review 6381439342): if the protection failed, the log
    # would carry exactly what it protects.
    check(r.status_code == 200 and d.get("status") == "executed", f"{tool_name}: executed turn (HTTP {r.status_code})")
    check(d.get("answer") == "Handlingen blev kørt efter din godkendelse, men resultatet vises ikke her. Modellens svar mangler.",
          f"{tool_name}: the neutral sentence")
    # The labels name the synthetic value by position only: a test log is a log (CodeQL,
    # review 6381343545).
    for i, leak in enumerate(leaks):
        check(leak not in wire, f"{tool_name}: synthetic value #{i} is not on the wire")
    check("TOOL_OUTPUT" not in wire, f"{tool_name}: no data envelope on the wire")

print("== a job queued after the approved write survives an unexpected error (P2.2b) ==")
from app import image_generate_tool as _img  # noqa: E402
_job = "0123456789abcdef0123456789abcdef"
_ref = _json.dumps({"schema": _img.JOB_REFERENCE_SCHEMA, "job_id": _job, "state": "queued",
                    "status_url": _img.STATUS_URL_PREFIX + _job})
t.REGISTRY[_img.TOOL_NAME] = t.Tool(
    name=_img.TOOL_NAME, risk="read", network="none", sensitivity="private",
    description="synthetic image tool", params={"type": "object", "properties": {}},
    run=lambda a: _ref + "\nBilledet er sat i kø.")
_orig_valid = oc.valid_chat_message
cid, r = approve_after([call(_img.TOOL_NAME, {"prompt": "a cat"}), TypeError("name was a list")], "notat-billede")
d = r.json()
jobs = d.get("media_jobs") or []
check(r.status_code == 200 and d.get("status") == "executed", f"queued image then TypeError: executed turn ({r.status_code})")
check(len(jobs) == 1 and jobs[0].get("job_id") == _job, f"queued image then TypeError: the job reference is kept ({jobs!r})")
check(d.get("answer_fallback") == "continuation_failed", f"queued image: answer_fallback ({d.get('answer_fallback')!r})")
check("notat-billede" in notes_text(), "queued image: the note was written")
check(d.get("answer") == "Noten er gemt. Billedet er på vej — det vises her, når det er færdigt.",
      f"queued image: the note's receipt AND the image's sentence (review 6381343545) ({d.get('answer')!r})")
cid, r = approve_after([call(_img.TOOL_NAME, {"prompt": "a dog"}),
                        {"content": "", "tool_calls": [{"function": {"name": [], "arguments": {}}}]}], "notat-billede-2")
d = r.json()
jobs = d.get("media_jobs") or []
check(len(jobs) == 1 and d.get("status") == "executed", f"queued image then a malformed call: the job is kept ({jobs!r})")
check((d.get("answer") or "").startswith("Noten er gemt. "), f"queued image then a malformed call: the receipt comes first ({d.get('answer')!r})")

print("== a media refusal after the approved write survives a model failure (review 6381439342) ==")
t.REGISTRY[_img.TOOL_NAME] = dataclasses.replace(
    t.REGISTRY[_img.TOOL_NAME], run=lambda a: "Billedgenerering er ikke tilgængelig lige nu (backend_unavailable).")
cid, r = approve_after([call(_img.TOOL_NAME, {"prompt": "a cat"}), oc.OllamaError("down")], "notat-afvist-billede")
d = r.json()
check(r.status_code == 200 and d.get("status") == "executed", f"refused image then failure: executed turn ({r.status_code})")
check(d.get("media_refusals") == [{"tool": _img.TOOL_NAME, "code": "backend_unavailable"}],
      f"refused image then failure: the refusal code is kept ({d.get('media_refusals')!r})")
check(d.get("media_jobs") == [], "refused image then failure: no job")
check(d.get("answer") == "Noten er gemt. Billedet kunne ikke laves.",
      f"refused image then failure: the receipt and the refusal's sentence ({d.get('answer')!r})")
check("notat-afvist-billede" in notes_text(), "refused image then failure: the note was written")

print("== the happy path is unchanged ==")
cid, r = approve_after([{"content": "Noten er gemt.", "tool_calls": []}], "notat-ok")
d = r.json()
check(r.status_code == 200 and d.get("status") == "executed", "happy path: executed")
check(d.get("answer") == "Noten er gemt.", f"happy path: the model's own answer ({d.get('answer')!r})")
check("answer_fallback" not in d, "happy path: no answer_fallback")

print("== a tool that fails at execution is still an error, not executed ==")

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
