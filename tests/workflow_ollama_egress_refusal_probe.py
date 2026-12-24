"""The egress-lock probe must read the rig correctly, or its evidence is worth nothing.

scripts/ollama_egress_refusal_probe.py records when each path to Ollama refuses and when it
recovers. The numbers go into a gate decision, so the classification is driven here against a
fake rig that answers in the exact shapes Kaliv uses: the backend's guard, the worker in
2.0.21 (502 with the code in the text) and the worker from #2573 on (403 with a reason).
The worker's real exception classes produce the 2.0.21 text, so a change of wording there
fails here.

Run: PYTHONPATH=worker python3 tests/workflow_ollama_egress_refusal_probe.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "ollama_egress_refusal_probe", ROOT / "scripts" / "ollama_egress_refusal_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

passed = failed = 0


def check(cond, msg):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {msg}")
    else:
        failed += 1
        print(f"  FAIL: {msg}")


def body(doc) -> bytes:
    return json.dumps(doc).encode("utf-8")


TOKEN = "f" * 64
SECRET_REPLY = "HEMMELIGT MODELSVAR"
STALE = "attestation is stale (151 s old; the watchdog has not verified the barrier)"

print("\n-- the refusal text of the worker in 2.0.21 comes from the worker's own classes")
try:
    from app import local_model, ollama_egress_lock
    lock_text = str(ollama_egress_lock.EgressLockUnverified(STALE))
    model_text = str(local_model.ModelNotLocal("model_unverified", "qwen3:14b"))
    check(ollama_egress_lock.UNVERIFIED == probe.LOCK_CODE, "the probe's lock code is the worker's")
except Exception as exc:  # the import is part of the contract: no silent skip
    lock_text = model_text = ""
    check(False, f"the worker's classes could not be imported ({type(exc).__name__}: {exc})")
# Read as CODE: a code that only survives in a comment must not satisfy these.
guard = code_of(ROOT / "backend" / "internal" / "httpapi" / "local_model_guard.go")
check(all(f'"{code}"' in guard for code in probe.MODEL_CODES) and f'"{probe.LOCK_CODE}"' in guard,
      "every code the probe knows is a code the backend's guard answers with")
main_impl = code_of(ROOT / "worker" / "app" / "main_impl.py")
check(f'@app.get("{probe.ADMISSION_PATH}")' in main_impl and f'"{probe.ADMISSION_SCHEMA}"' in main_impl,
      "the admission endpoint and its schema are the worker's")

print("\n-- requests: a 200 is admitted only in the shape of completed work (#2583 review)")


def c(status, raw, error):
    return probe.classify_request(status, raw, error, probe.chat_reply)


def q(status, raw, error):
    return probe.classify_request(status, raw, error, probe.query_reply)


DONE = {"model": "qwen3:14b", "message": {"role": "assistant", "content": "ok"}, "done": True, "eval_count": 2}
r = c(200, body(DONE), None)
check(r["state"] == "admitted" and r["reason"] is None and r["reply_characters"] == 2 and r["eval_count"] == 2,
      f"a finished chat reply -> admitted, with its length and token count ({r})")
check(c(200, body({**DONE, "message": {"role": "assistant", "content": "", "thinking": "hm"}, "eval_count": None}), None)["state"] == "admitted"
      and c(200, body({**DONE, "message": {"role": "assistant", "content": ""}, "eval_count": 8}), None)["state"] == "admitted",
      "a thinking model that spent its tokens before any text still shows generation")
for doc, why in [
    ({}, "an empty object"),
    ({"error": "generation failed"}, "an error in a 200"),
    ({**DONE, "error": "partial"}, "a reply that also carries an error"),
    ({"message": {"role": "assistant", "content": "ok"}}, "no done"),
    ({**DONE, "done": False}, "done false"),
    ({**DONE, "done": "true"}, "done that is not a boolean"),
    ({**DONE, "message": {"role": "user", "content": "ok"}}, "a message that is not the assistant's"),
    ({**DONE, "message": {"role": "assistant", "content": None}}, "content that is not text"),
    ({**DONE, "message": "ok"}, "a message that is not an object"),
    ({"message": {"role": "assistant", "content": ""}, "done": True}, "a finished reply with no token generated"),
    ({"message": {"role": "assistant", "content": "  "}, "done": True, "eval_count": 0}, "blank content and eval_count 0"),
    ({"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": True}, "eval_count that is a boolean"),
    ({"matches": []}, "the OTHER route's success shape"),
]:
    r = c(200, body(doc), None)
    check(r["state"] == "other" and r["status"] == 200 and r["detail"], f"chat, 200 with {why} -> other ({r['detail']})")
for raw, why in [(b"", "an empty body"), (b"<html>It works!</html>", "a page from something else on the port"),
                 (body([DONE]), "a list"), (b"\xff\xfe", "bytes that are not text")]:
    check(c(200, raw, None)["state"] == "other" and q(200, raw, None)["state"] == "other", f"200 with {why} -> other on both paths")
r = q(200, body({"matches": []}), None)
check(r["state"] == "admitted" and r["matches"] == 0, f"a query result -> admitted, with the number of matches only ({r})")
check(q(200, body({"matches": [{"id": 1, "text": "privat tekst", "score": 1.0}]}), None) == {
    "state": "admitted", "status": 200, "reason": None, "detail": None, "matches": 1},
      "a query result with a match keeps the count and nothing of the match")
for doc, why in [
    ({}, "an empty object"),
    ({"error": "embedding failed"}, "an error in a 200"),
    ({"matches": [], "error": "partial"}, "a result that also carries an error"),
    ({"matches": None}, "matches that is null"),
    ({"matches": "none"}, "matches that is text"),
    ({"matches": [1, 2]}, "matches that are not objects"),
    (DONE, "the OTHER route's success shape"),
]:
    r = q(200, body(doc), None)
    check(r["state"] == "other" and r["status"] == 200 and r["detail"], f"query, 200 with {why} -> other ({r['detail']})")

print("\n-- requests: only a named code is a refusal")
r = c(403, body({"error": "the Ollama egress lock is not verified; nothing was sent",
                 "reason": "egress_lock_unverified", "detail": STALE}), None)
check(r == {"state": "refused_lock", "status": 403, "reason": "egress_lock_unverified", "detail": STALE},
      "backend guard, and the worker from #2573: 403 with the reason -> refused_lock, with the why")
r = c(502, body({"detail": lock_text}), None)
check(r["state"] == "refused_lock" and r["status"] == 502 and r["detail"] == STALE + "; nothing was sent to Ollama",
      f"worker in 2.0.21: 502 with the code in the text -> refused_lock ({r})")
r = c(403, body({"error": "the model is not verified as local; nothing was sent", "reason": "model_unverified"}), None)
check(r["state"] == "refused_model" and r["reason"] == "model_unverified",
      "the model proof's refusal is its own state (a stopped daemon looks like this)")
r = c(502, body({"detail": model_text}), None)
check(r["state"] == "refused_model" and r["reason"] == "model_unverified",
      f"the model proof's refusal in the worker's 2.0.21 text -> refused_model ({r})")
for status, doc, why in [
    (502, {"detail": "cannot reach Ollama"}, "an outage is not a refusal"),
    (403, {"detail": "the tool layer is disabled"}, "another 403 is not a refusal"),
    (403, {"reason": 42}, "a reason that is not text"),
    (403, {"reason": "something_else"}, "an unknown reason"),
    (403, {"detail": "prefix egress_lock_unverified: x"}, "the code must start the text"),
    (500, {"reason": "egress_lock_unverified"}, "a code under another status"),
    (401, {"error": "unauthorized"}, "a dead token"),
    (404, {}, "a missing route"),
]:
    r = c(status, body(doc), None)
    check(r["state"] == "other" and r["status"] == status, f"{why} -> other ({status})")
check(c(403, b"not json", None)["state"] == "other" and c(403, body(["egress_lock_unverified"]), None)["state"] == "other",
      "a body that is not one JSON object is never a refusal")
r = c(None, None, "ConnectionRefusedError: refused")
check(r["state"] == "unreachable" and r["detail"] == "ConnectionRefusedError: refused", "no answer -> unreachable")
check(len(c(403, body({"reason": "egress_lock_unverified", "detail": "x" * 5000}), None)["detail"]) < 320,
      "a long detail is cut")

print("\n-- admission: 'off' is never reported as admitted")
a = probe.classify_admission
verdict = {"schema": probe.ADMISSION_SCHEMA, "endpoint": "http://127.0.0.1:11434"}
r = a(200, body({**verdict, "mode": "required", "admitted": True, "reason": "barrier verified for the running daemon"}), None)
check(r["state"] == "admitted" and r["mode"] == "required", "required and admitted -> admitted")
r = a(200, body({**verdict, "mode": "required", "admitted": False, "reason": STALE}), None)
check(r["state"] == "refused_lock" and r["detail"] == STALE, "required and not admitted -> refused_lock, with the why")
r = a(200, body({**verdict, "mode": "off", "admitted": True, "reason": "egress lock not required"}), None)
check(r["state"] == "lock_off", "mode off -> lock_off, not admitted")
r = a(200, body({**verdict, "mode": "invalid", "admitted": False, "reason": "must be 'required' or 'off'"}), None)
check(r["state"] == "refused_lock", "an invalid mode refuses")
for doc, why in [
    ({**verdict, "mode": "weird", "admitted": True}, "an unknown mode that admits"),
    ({**verdict, "mode": "off", "admitted": False}, "off that does not admit"),
    ({"schema": "something/v1", "mode": "required", "admitted": True}, "another schema"),
    ({**verdict, "mode": "required", "admitted": "yes"}, "admitted that is not a boolean"),
]:
    check(a(200, body(doc), None)["state"] == "other", f"{why} -> other")
check(a(500, body({**verdict, "mode": "required", "admitted": True}), None)["state"] == "other",
      "a verdict under another status is not a verdict")
check(a(None, None, "TimeoutError: timed out")["state"] == "unreachable", "no answer -> unreachable")

print("\n-- the probe talks to loopback and nothing else")
for raw in ["https://127.0.0.1:8080", "http://localhost:8080", "http://192.168.1.20:8080", "http://127.0.0.1",
            "http://127.0.0.1:8080/api", "http://user:pw@127.0.0.1:8080", "http://127.0.0.1:8080/?x=1", "nonsense"]:
    try:
        probe.loopback_base(raw, "--backend")
        check(False, f"{raw} was accepted")
    except probe.ProbeError:
        check(True, f"{raw} is refused")
check(probe.loopback_base("http://127.0.0.1:8080/", "--backend") == "http://127.0.0.1:8080", "the loopback address is accepted")


class FakeRig(BaseHTTPRequestHandler):
    """One server plays the backend and the worker. `state` is what the lock would answer."""
    state = "admitted"
    worker_shape = "2.0.21"
    seen: list[dict] = []
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _reply(self, status: int, doc) -> None:
        raw = body(doc)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _record(self, payload) -> None:
        with FakeRig.lock:
            FakeRig.seen.append({"method": self.command, "path": self.path, "payload": payload,
                                 "authorization": self.headers.get("Authorization")})

    def do_GET(self):
        self._record(None)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/elsewhere")
            self.end_headers()
            return
        if self.path != probe.ADMISSION_PATH:
            self._reply(404, {})
            return
        admitted = FakeRig.state in ("admitted", "broken-200")
        self._reply(200, {"schema": probe.ADMISSION_SCHEMA, "mode": "required", "endpoint": "http://127.0.0.1:11434",
                          "admitted": admitted,
                          "reason": "barrier verified for the running daemon" if admitted else STALE})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        self._record(payload)
        if self.path == "/api/v1/pair/start":
            self._reply(200, {"code": "123456"})
        elif self.path == "/api/v1/pair/claim":
            self._reply(200, {"token": TOKEN, "device_id": "d1"})
        elif self.headers.get("Authorization") != "Bearer " + TOKEN:
            self._reply(401, {"error": "unauthorized"})
        elif FakeRig.state == "broken-200" and self.path == "/api/v1/chat":
            self._reply(200, {"error": "generation failed"})
        elif FakeRig.state == "broken-200" and self.path == "/api/v1/rag/query":
            self._reply(200, {})
        elif self.path == "/api/v1/chat":
            if FakeRig.state == "admitted":
                self._reply(200, {"message": {"role": "assistant", "content": SECRET_REPLY}, "done": True})
            else:
                self._reply(403, {"error": "the Ollama egress lock is not verified; nothing was sent",
                                  "reason": "egress_lock_unverified", "detail": STALE})
        elif self.path == "/api/v1/rag/query":
            if FakeRig.state == "admitted":
                self._reply(200, {"matches": []})
            elif FakeRig.worker_shape == "2.0.21":
                self._reply(502, {"detail": lock_text})
            else:
                self._reply(403, {"error": "the Ollama egress lock is not verified; nothing was sent",
                                  "reason": "egress_lock_unverified", "detail": STALE})
        else:
            self._reply(404, {})


server = ThreadingHTTPServer(("127.0.0.1", 0), FakeRig)
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{server.server_address[1]}"
work = Path(tempfile.mkdtemp(prefix="egress-probe-test-"))


def wait_for(session, name: str, state: str, after: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(r.get("probe") == name and r["state"] == state for r in session.records[after:]):
            return True
        time.sleep(0.02)
    return False


class SteppedSession(probe.Session):
    """The fake rig changes state only while no request is on its way.

    A sample carries the time it was SENT. One sent before the mark but answered after the
    change is a refusal dated before the break, and the summary then rightly says the lock
    already refused (exact-head-core 159252334504). A real rig can do that; a test that
    wants "admitted before, refused after" must not."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._gate = threading.Condition()
        self._in_flight = 0
        self._changing = False

    def sample(self, name: str, ask) -> None:
        with self._gate:
            self._gate.wait_for(lambda: not self._changing)
            self._in_flight += 1
        try:
            super().sample(name, ask)
        finally:
            with self._gate:
                self._in_flight -= 1
                self._gate.notify_all()

    def change(self, label: str, state: str) -> int:
        """Mark, then change the rig. Returns how many records came before the mark."""
        with self._gate:
            self._changing = True
            try:
                if not self._gate.wait_for(lambda: self._in_flight == 0, timeout=20):
                    raise RuntimeError("a request to the fake rig never finished")
                cut = len(self.records)
                self.mark(label)
                FakeRig.state = state
            finally:
                self._changing = False
                self._gate.notify_all()
        return cut


def observe(worker_shape: str) -> tuple[list[dict], dict, str]:
    """Admitted, then a break (mark), then the repair (mark): what did the probe write down?"""
    FakeRig.state, FakeRig.worker_shape = "admitted", worker_shape
    out = work / f"run-{worker_shape}.jsonl"
    lines: list[str] = []
    session = SteppedSession(out, echo=lines.append)
    stop = threading.Event()
    rig = probe.Rig(BASE, BASE, TOKEN, "qwen3:14b", timeout=5)
    threads = probe.start(rig, session, stop, interval=0.05, chat_interval=0.1, backend_chat=True, worker_query=True)
    ok = all(wait_for(session, name, "admitted", 0) for name in probe.PROBES)
    cut = session.change("public profile off", "refused")
    ok = ok and all(wait_for(session, name, "refused_lock", cut) for name in probe.PROBES)
    cut = session.change("public profile on", "admitted")
    ok = ok and all(wait_for(session, name, "admitted", cut) for name in probe.PROBES)
    stop.set()
    for thread in threads:
        thread.join(10)
    ok = ok and not any(thread.is_alive() for thread in threads)
    session.close()
    check(ok, f"[{worker_shape}] every probe saw admitted, then refused, then admitted again")
    return session.records, probe.summarize(session.records, 0.05, 0.1), out.read_text(encoding="utf-8")


for shape in ("2.0.21", "from-2573"):
    print(f"\n-- a break and a repair, with the worker answering as {shape}")
    FakeRig.seen.clear()
    records, summary, text = observe(shape)
    written = [json.loads(line) for line in text.splitlines()]
    check(written == records and all(r["schema"] == probe.SCHEMA for r in written),
          f"[{shape}] the file holds exactly the records, one JSON object per line")
    for name in probe.PROBES:
        steps = [(t["from"], t["to"]) for t in summary["probes"][name]["transitions"]]
        check(steps == [("admitted", "refused_lock"), ("refused_lock", "admitted")],
              f"[{shape}] {name}: transitions are admitted -> refused_lock -> admitted ({steps})")
    off, on = summary["marks"]
    check(off["mark"] == "public profile off" and on["mark"] == "public profile on", f"[{shape}] both marks are in the summary, in order")
    for name in probe.PROBES:
        first, second = off["probes"][name], on["probes"][name]
        check(first["state_before"] == "admitted" and first["first_refusal_after_seconds"] is not None
              and first["first_refusal_after_seconds"] >= 0 and first["refusal_detail"],
              f"[{shape}] {name}: time from the break to the first refusal is measured ({first})")
        check(second["state_before"] == "refused_lock" and second["readmitted_after_seconds"] is not None
              and second["readmitted_after_seconds"] >= 0,
              f"[{shape}] {name}: time from the repair to the first admission is measured ({second})")
    worker_refusals = {r["status"] for r in records if r.get("probe") == "worker_query" and r["state"] == "refused_lock"}
    check(worker_refusals == ({502} if shape == "2.0.21" else {403}),
          f"[{shape}] the worker path's refusal was read in this version's shape ({worker_refusals})")
    check(SECRET_REPLY not in text and TOKEN not in text, f"[{shape}] no model output and no token in the evidence file")
    replies = [r.get("reply_characters") for r in records if r.get("probe") == "backend_chat" and r["state"] == "admitted"]
    check(replies and all(n == len(SECRET_REPLY) for n in replies), f"[{shape}] an admitted chat records the reply's length only")

    chats = [s for s in FakeRig.seen if s["path"] == "/api/v1/chat"]
    queries = [s for s in FakeRig.seen if s["path"] == "/api/v1/rag/query"]
    admissions = [s for s in FakeRig.seen if s["path"] == probe.ADMISSION_PATH]
    check(chats and all(s["payload"] == {"model": "qwen3:14b", "stream": False, "options": {"num_predict": 8},
                                         "messages": [{"role": "user", "content": probe.PROMPT}]} for s in chats),
          f"[{shape}] the chat turn is the fixed synthetic prompt and nothing else")
    check(queries and all(s["payload"] == {"query": probe.PROMPT, "top_k": 1, "synthesize": False, "min_score": 1.0}
                          for s in queries),
          f"[{shape}] the worker query asks for no generation and no document text")
    check(all(s["authorization"] == "Bearer " + TOKEN for s in chats + queries), f"[{shape}] the token goes to the backend")
    check(admissions and all(s["authorization"] is None for s in admissions), f"[{shape}] the token never goes to the worker")
    check({s["path"] for s in FakeRig.seen} == {"/api/v1/chat", "/api/v1/rag/query", probe.ADMISSION_PATH},
          f"[{shape}] nothing else was requested")

print("\n-- a 200 that did no work is not a recovery (#2583 review)")
# After the break the lock is verified again (the admission says so), but both request paths
# answer 200 without having done their work: an error in a 200, and an empty object. The probe
# must not write that down as "admitted", and the summary must not credit a recovery.
FakeRig.state, FakeRig.worker_shape = "admitted", "from-2573"
session = SteppedSession(work / "broken-200.jsonl", echo=lambda line: None)
stop = threading.Event()
threads = probe.start(probe.Rig(BASE, BASE, TOKEN, "qwen3:14b", timeout=5), session, stop,
                      interval=0.05, chat_interval=0.1, backend_chat=True, worker_query=True)
ok = all(wait_for(session, name, "admitted", 0) for name in probe.PROBES)
cut = session.change("break", "refused")
ok = ok and all(wait_for(session, name, "refused_lock", cut) for name in probe.PROBES)
cut = session.change("repair that answers 200 without working", "broken-200")
ok = ok and wait_for(session, "admission", "admitted", cut) and all(
    wait_for(session, name, "other", cut) for name in ("backend_chat", "worker_query"))
time.sleep(0.4)  # several more samples of the broken state
stop.set()
for thread in threads:
    thread.join(10)
ok = ok and not any(thread.is_alive() for thread in threads)
session.close()
FakeRig.state = "admitted"
check(ok, "the fake rig went admitted, refused, then 200-without-work")
after = [r for r in session.records[cut:] if r.get("probe") in ("backend_chat", "worker_query") and r["state"] != "refused_lock"]
check(after and all(r["state"] == "other" and r["status"] == 200 for r in after),
      f"every 200-without-work sample is 'other', none is 'admitted' ({sorted({r['state'] for r in after})})")
repair = probe.summarize(session.records, 0.05, 0.1)["marks"][1]["probes"]
check(repair["admission"]["readmitted_after_seconds"] is not None,
      "the admission endpoint, which did recover, is credited with its recovery")
check(repair["backend_chat"]["readmitted_after_seconds"] is None and repair["worker_query"]["readmitted_after_seconds"] is None,
      f"neither request path is credited with a recovery ({repair['backend_chat']}, {repair['worker_query']})")

print("\n-- the summary on its own (synthetic records)")


def row(name, mono, state, **extra):
    return {"schema": probe.SCHEMA, "t": f"T{mono}", "mono": mono, "probe": name, "state": state, **extra}


synthetic = [row("admission", 0, "admitted"), row("admission", 5, "admitted"),
             {"schema": probe.SCHEMA, "t": "T7", "mono": 7.0, "mark": "watchdog disabled"},
             row("admission", 10, "admitted"), row("admission", 60, "admitted"),
             row("admission", 155, "refused_lock", detail=STALE), row("admission", 160, "refused_lock", detail=STALE),
             {"schema": probe.SCHEMA, "t": "T170", "mono": 170.0, "mark": "watchdog enabled"},
             row("admission", 175, "refused_lock", detail=STALE), row("admission", 230, "admitted"),
             row("backend_chat", 1, "admitted"), row("backend_chat", 16, "unreachable"), row("backend_chat", 31, "admitted")]
s = probe.summarize(synthetic, 5, 15)
first, second = s["marks"]
check(first["probes"]["admission"]["first_refusal_after_seconds"] == 148.0
      and first["probes"]["admission"]["readmitted_after_seconds"] is None,
      "a refusal is timed from its mark; a repair after the NEXT mark is not credited to this one")
check(second["probes"]["admission"] == {"state_before": "refused_lock", "samples_after": 2,
                                        "first_refusal_after_seconds": 5.0, "refusal_detail": STALE,
                                        "readmitted_after_seconds": 60.0, "refused_for_seconds": 75.0},
      f"the repair is timed from its own mark, and the refusal from its first sample ({second['probes']['admission']})")
quick = probe.summarize([row("admission", 0, "admitted"), row("admission", 5, "refused_lock"),
                         row("admission", 10, "refused_lock"),
                         {"schema": probe.SCHEMA, "t": "T12", "mono": 12.0, "mark": "repair"},
                         row("admission", 15, "admitted")], 5, 15)["marks"][0]["probes"]["admission"]
check(quick["first_refusal_after_seconds"] is None and quick["readmitted_after_seconds"] == 3.0
      and quick["refused_for_seconds"] == 10.0,
      f"a path that recovers before its next sample is still credited to the repair ({quick})")
never = probe.summarize([row("admission", 0, "admitted"),
                         {"schema": probe.SCHEMA, "t": "T2", "mono": 2.0, "mark": "nothing happened"},
                         row("admission", 5, "admitted")], 5, 15)["marks"][0]["probes"]["admission"]
check(never["first_refusal_after_seconds"] is None and never["readmitted_after_seconds"] is None,
      "a path that was never refused has no recovery time, however many admitted samples follow")
check(first["probes"]["backend_chat"]["first_refusal_after_seconds"] is None
      and first["probes"]["worker_query"] == {"state_before": None, "samples_after": 0,
                                              "first_refusal_after_seconds": None, "refusal_detail": None,
                                              "readmitted_after_seconds": None, "refused_for_seconds": None},
      "an unreachable sample is not a refusal, and a probe that did not run reports nothing")
check(s["probes"]["admission"]["max_gap_seconds"] == 95.0 and s["probes"]["worker_query"]["max_gap_seconds"] is None,
      "the largest gap between samples is reported, so nobody reads a time as sharper than it is")
check(s["probes"]["backend_chat"]["states"] == {"admitted": 2, "unreachable": 1}, "states are counted per probe")

print("\n-- redirects, pairing, the token and the command line")
rig = probe.Rig(BASE, BASE, TOKEN, "qwen3:14b", timeout=5)
FakeRig.seen.clear()
status, _body, error, _ms = rig._send(probe.Request(BASE + "/redirect"), 5)
check(status is None and "redirected" in (error or "") and [s["path"] for s in FakeRig.seen] == ["/redirect"],
      f"a redirect is not followed ({status}, {error})")
FakeRig.seen.clear()
check(probe.Rig(BASE, BASE, "", "m", 5).pair() == TOKEN
      and FakeRig.seen[1]["payload"] == {"device_name": "egress-lock-probe", "code": "123456"},
      "--pair pairs over loopback under a name that says what it is")
FakeRig.state = "admitted"
check(probe.Rig(BASE, BASE, "wrong", "m", 5).backend_chat()["state"] == "other", "a dead token is 'other', never a refusal")
dead = probe.Rig("http://127.0.0.1:1", "http://127.0.0.1:1", TOKEN, "m", 2)
check(dead.admission()["state"] == "unreachable" and dead.backend_chat()["state"] == "unreachable",
      "a rig that is down is 'unreachable', never a refusal")
token_file = work / "token.txt"
token_file.write_text("﻿" + TOKEN + "\r\n", encoding="utf-8")
check(probe.read_token(str(token_file)) == TOKEN, "a token file with a BOM and a line ending is read as the token")

import contextlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402

os.environ.pop("MODELRIG_TOKEN", None)
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
    code = probe.main(["--backend", BASE, "--worker", BASE, "--model", "qwen3:14b"])
check(code == 2 and "MODELRIG_TOKEN" in err.getvalue(), "no token and no --pair: exit 2 with what to do")
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
    # Bounded on purpose: if the address were ever accepted, this must end as a failed check, not hang.
    code = probe.main(["--backend", "http://192.168.1.20:8080", "--worker", BASE, "--model", "m",
                       "--token-file", str(token_file), "--no-backend-chat", "--no-worker-query",
                       "--duration", "0.5", "--out", str(work / "not-loopback.jsonl")])
check(code == 2 and "127.0.0.1" in err.getvalue(), "a backend that is not loopback: exit 2")
out = work / "main.jsonl"
sys.stdin = io.StringIO("")
with contextlib.redirect_stdout(io.StringIO()) as printed:
    code = probe.main(["--backend", BASE, "--worker", BASE, "--model", "qwen3:14b", "--token-file", str(token_file),
                       "--interval", "1", "--chat-interval", "1", "--duration", "1.5", "--out", str(out)])
sys.stdin = sys.__stdin__
summary_file = out.with_suffix(".summary.json")
check(code == 0 and out.exists() and summary_file.exists(), "a run writes the samples and a summary and exits 0")
if summary_file.exists():
    doc = json.loads(summary_file.read_text(encoding="utf-8"))
    check(all(doc["probes"][name]["samples"] >= 1 and doc["probes"][name]["states"].get("admitted") for name in probe.PROBES),
          f"the run sampled all three probes ({ {n: doc['probes'][n]['samples'] for n in probe.PROBES} })")
    check("not a pass" in printed.getvalue() and TOKEN not in printed.getvalue(),
          "the run says it is a record and not a pass, and prints no token")

server.shutdown()
print(f"\n===== OLLAMA EGRESS REFUSAL PROBE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
