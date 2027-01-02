#!/usr/bin/env python3
"""U3-M1a (#2821): whose a task is, on one rig with two devices, through the real processes.

The backend's binary and the whole worker run as they do on the rig, with Agent 3 on, restarted between steps, on the
same files. Ollama is a stand-in that proposes one read and can be held, so a task can be met while it runs. The two
reports that open the task surface are made here, for the code that runs here: they are the test's own, say nothing of
any rig, and lie in the test's folder. The grant is given and taken back by the operator's way. This is not the physical run.

Run: python3 tests/backend_tasks_journey.py   (needs the backend at $MODELRIG_BIN)
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "worker")]

from app.build_identity import _hash_source_tree  # noqa: E402
from personal_memory_trial import Trial, free_port  # noqa: E402

BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
MODEL = "qwen2.5-coder:7b"
TASK = "/api/v1/experimental/agent3/task"
RUNS = "/api/v1/experimental/agent3/runs"
CONFIRMS = [{"step_id": "1", "digest": "a" * 64, "decision": what} for what in ("approve", "deny")] + [{}, {"approval_token": "x"}]  # the backend looks at these itself
ASKED = "Vis riggens status for projekt Solsikke"

passed = failed = 0


def check(condition, name, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + ("" if condition else f"  {detail!r}"), flush=True)


class Ollama(BaseHTTPRequestHandler):
    """The models it has are what the read on the rig asks for: held, the task is under way."""

    may_read = threading.Event()
    may_read.set()
    held = threading.Event()

    def log_message(self, *_args):
        pass

    def answer(self, value):
        body = json.dumps(value).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:  # who asked has been stopped
            pass

    def do_GET(self):
        if not self.may_read.is_set():
            self.held.set()
            self.may_read.wait(60)
        self.answer({"models": [{"name": MODEL, "size": 1, "details": {"format": "gguf"}}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.answer({"details": {"format": "gguf"}, "modelfile": "FROM local"} if self.path == "/api/show" else {
            "done": True, "message": {"role": "assistant", "content": '{"steps":[{"tool":"list_models","args":{}}],"rationale":"status"}'}})


def reports(folder):
    """What the rig's own runs of Agent 3 would have left, for exactly this code."""
    version, code = (ROOT / "VERSION").read_text().strip(), _hash_source_tree()
    now, digest = datetime.now(timezone.utc).isoformat(), "a" * 64
    read = ["run_created", "policy_decision", "step_started", "step_succeeded", "run_completed"]
    before = ["run_created", "policy_decision", "confirmation_required"]
    receipt = {"sha256": digest, "included_ids": ["m1"], "requested": True, "sent_to_model": True, "target": "local"}
    (folder / "validation.json").write_text(json.dumps({
        "schema": "kaliv-agent3-rig-validation/v1", "success": True, "finished_at": now,
        "target": {"code_sha256": code, "modelrig_version": version, "worker_version": version, "planner_model": MODEL, "write_decision": "deny"},
        "checks": {
            "status": {"enabled": True, "experimental": True, "production_tools_path_untouched": True},
            "context_preview": {"sha256": digest, "included_ids": ["m1"], "sent_to_model": False},
            "read_run": {"state": "completed", "event_kinds": read, "receipt": receipt},
            "write_preview": {"receipt": receipt},
            "confirmation_card": {"pre_confirmation_events": before, "digest_sha256": digest},
            "write_confirmation": {"decision": "deny", "state": "cancelled", "mutation_expected": False, "event_kinds": [*before, "confirmation_denied"]},
            "single_use": {"replay_blocked": True}},
        "cleanup": {"deleted": True, "content_erased": True, "source_ref_erased": True}}))
    (folder / "pilot.json").write_text(json.dumps({
        "schema": "kaliv-agent3-readonly-pilot/v1", "success": True, "finished_at": now,
        "candidate": {"version": version, "git_sha": "1" * 40, "code_sha256": code},
        "target": {"execution_mode": "experimental-read-only", "production_activation": False},
        "backend": {"production_tools_path_untouched": True, "production_activation": False},
        "summary": {"tasks": 20, "successes": 20, "failures": 0, "task_success_rate": 1.0, "replans": 0, "retry_events": 0, "error_types": {}},
        "stop_fallback": {"success": True, "agent3_state": "cancelled", "completed_agent3_steps": 1, "pending_steps_after_stop": 1,
                          "fallback_path": "/api/v1/chat"},
        "results": [{"task_id": f"{n:02d}", "success": True, "route": "rig_tools_local", "retry_events": 0, "event_kinds": read} for n in range(20)]}))


class Rig(Trial):
    def __init__(self, folder, ollama):
        super().__init__(folder, BIN, source=ROOT, model=MODEL, admin_key="journey-admin-key-0123456789", ollama=ollama, port=free_port(), memory=False)
        self.env.update(KALIV_AGENT3_ENABLED="1", KALIV_AGENT3_TASK_UI="1", KALIV_TOOLS_ENABLED="1", KALIV_TASKS_GRANT_ADMIN="1",
                        KALIV_AGENT3_VALIDATION_REPORT=str(folder / "validation.json"), KALIV_AGENT3_PILOT_REPORT=str(folder / "pilot.json"))

    def pair(self, name):
        got = json.loads(self.ask("POST", "/api/v1/pair/claim", {"device_name": name, "code": self.pairing_code()})[1])
        return got["token"], got["device_id"]

    def got(self, method, path, token, body=None, headers=None):
        status, text = self.ask(method, path, body, token, {"Content-Type": "application/json", **(headers or {})})
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def plan(self, token):
        status, answer = self.got("POST", f"{TASK}/plan", token, {"message": ASKED})
        assert status == 200 and answer["plan_id"], (status, answer, self.written("worker.log")[-3000:])
        return answer["plan_id"]

    def begin(self, token, held=False):
        plan = self.plan(token)
        if held:  # only now: the plan asks Ollama too
            Ollama.held.clear()
            Ollama.may_read.clear()
        status, answer = self.got("POST", f"{TASK}/plans/{plan}/start", token)
        assert status == 202, (status, answer)
        return answer["task_id"]

    def ended(self, run, token):
        for _ in range(300):
            status, answer = self.got("GET", f"{TASK}/runs/{run}", token)
            if status == 200 and answer["terminal"]:
                return answer
            time.sleep(0.1)
        raise AssertionError((status, answer))


def journey(rig, folder):
    phone, phone_id = rig.pair("phone")
    pc, pc_id = rig.pair("pc")

    def give(*what):
        """By the operator's way, on the rig, while it runs. The PC has these then, and no others."""
        for name in ("tasks", "conversations", "personal-memory"):
            status = rig.grant(pc_id, give=name in what, what=name)
            assert status == 200, (name, status)

    def refused(run, token, headers=None):
        """Every door to a task, and whether each says what it says of one that is not there."""
        doors = [("GET", f"{TASK}/runs/%s"), ("POST", f"{TASK}/runs/%s/cancel"), ("GET", f"{RUNS}/%s"), ("GET", f"{RUNS}/%s/events"),
                 ("GET", f"{RUNS}/%s/capability-receipt"), ("GET", f"{RUNS}/%s/replans"), ("POST", f"{RUNS}/%s/cancel"), ("POST", f"{RUNS}/%s/retry"),
                 ("POST", f"{RUNS}/%s/resume"), *[("POST", f"{RUNS}/%s/confirm", body) for body in CONFIRMS], ("POST", f"{RUNS}/%s/replan-preview"), ("POST", f"{RUNS}/%s/answer-preview")]
        wrong = []
        for method, door, *body in doors:
            one, none = (rig.got(method, door % which, token, None if method == "GET" else body[0] if body else {}, headers) for which in (run, "nothing"))
            if one != none or one != (404, {"detail": "task run not found" if "/task/" in door else "run not found"}):
                wrong.append((method, door, one, none))
        return wrong

    def listed(token):
        """The developer routes' list and the tasks' own. They are to have the same here: nobody makes other runs."""
        status, answer = rig.got("GET", RUNS, token)
        also, tasks = rig.got("GET", f"{TASK}/runs?limit=50", token)
        assert (status, also) == (200, 200), (answer, tasks)
        assert ASKED not in json.dumps(tasks) and sorted(r["id"] for r in answer["runs"]) == sorted(t["task_id"] for t in tasks["tasks"]), (answer, tasks)
        return status, [t["task_id"] for t in tasks["tasks"]]

    print("== its own device")
    run = rig.begin(phone)
    mine = rig.ended(run, phone)
    check(mine["run"]["state"] == "completed", "the task runs on the rig and ends", mine["run"]["state"])
    check(run in listed(phone)[1], "its device has it in the list", listed(phone))

    check(rig.got("POST", f"{RUNS}/{run}/retry", phone, {})[0] == 409 and len(listed(phone)[1]) == 1, "it is not copied into a run that everybody may see", listed(phone))

    print("== another device without the grant")
    check(not refused(run, pc), "every door says the same as for a task that is not there", refused(run, pc))
    check(listed(pc) == (200, []), "and the list does not have it", listed(pc))
    for claims in ({"X-Kaliv-Device": phone_id, "X-Kaliv-Tasks": "all"}, {"X-Kaliv-Tasks": "all"}):
        check(not refused(run, pc, claims), f"nor when it says in headers that it may ({', '.join(claims)})", refused(run, pc, claims))
    check(rig.ask("GET", f"{TASK}/runs/{run}")[0] == 401, "and nobody gets in without a token")
    plan = rig.plan(phone)
    tried = rig.got("POST", f"{TASK}/plans/{plan}/start", pc)
    check(tried[0] == 409 and tried == rig.got("POST", f"{TASK}/plans/nothing/start", pc), "it cannot start the phone's plan, and is not told that there is one", tried)
    check(rig.got("POST", f"{TASK}/plans/{plan}/start", phone)[0] == 202, "and did not use it up by trying")

    print("== with the grant, after a restart")
    check(rig.ask("PUT", f"/api/v1/admin/devices/{pc_id}/grants/tasks", None, pc)[0] == 401, "a device cannot give it to itself")
    rig.stop()
    rig.start()
    give("conversations", "personal-memory")
    check(not refused(run, pc), "the other grants do not open tasks", refused(run, pc))
    give("tasks")
    check(rig.got("GET", f"{TASK}/runs/{run}", pc) == (200, mine), "it sees the same task, revision and history as before the restart",
          rig.got("GET", f"{TASK}/runs/{run}", pc))
    check(phone_id not in json.dumps(rig.got("GET", f"{TASK}/runs/{run}", pc)), "and is not told whose it is")
    check(run in listed(pc)[1], "the list has it")
    first = rig.got("GET", f"{TASK}/runs?limit=1", pc)[1]
    rest = rig.got("GET", f"{TASK}/runs?limit=1&before={first['next_before']}", pc)[1]
    check([t["task_id"] for t in first["tasks"] + rest["tasks"]] == listed(pc)[1] and rest["next_before"] is None, "and it comes in pages", (first, rest))
    for what in ("retry", "resume"):
        check(rig.got("POST", f"{RUNS}/{run}/{what}", pc, {})[0] == 404, f"it may not {what} the phone's task")

    print("== a task that is running")
    going = rig.begin(phone, held=True)
    check(Ollama.held.wait(30), "the phone's task is under way")
    status, seen = rig.got("GET", f"{TASK}/runs/{going}", pc)
    check(status == 200 and not seen["terminal"], "the other device sees that it runs", (status, seen))
    status, _ = rig.got("POST", f"{TASK}/runs/{going}/cancel", pc)
    check(status == 200, "and stops it", status)
    Ollama.may_read.set()
    stopped = rig.ended(going, phone)
    check(stopped["run"]["state"] == "cancelled", "the phone sees that it was stopped", stopped["run"]["state"])
    check(stopped["revision"] > seen["revision"], "with a newer revision", (seen["revision"], stopped["revision"]))

    print("== the rig goes down in the middle of a task")
    cut = rig.begin(phone, held=True)
    check(Ollama.held.wait(30), "the phone's task is under way")
    before = rig.got("GET", f"{TASK}/runs/{cut}", phone)[1]
    for process, _port in list(rig.processes):
        process.kill()  # no goodbye
    rig.stop()
    until = time.monotonic() + 30
    while any(rig.who_listens(port) != "nobody" for port in (rig.worker_port, rig.port)) and time.monotonic() < until:
        time.sleep(0.1)  # Windows has the port of a killed process in its list a moment longer
    Ollama.may_read.set()
    rig.start()
    after = rig.ended(cut, phone)
    check(after["run"]["state"] == "completed" and after["revision"] > before["revision"], "the same task goes on to its end, with a newer revision",
          (before["revision"], after["revision"], after["run"]["state"]))
    check(rig.got("GET", f"{TASK}/runs/{cut}", pc) == (200, after), "and the other device sees that same end")

    print("== the grant is taken back")
    give()
    for which in (run, going, cut):
        check(not refused(which, pc), "the task is not there for it any more", refused(which, pc))
    check(listed(pc) == (200, []), "nor in the list", listed(pc))
    check(rig.got("GET", f"{TASK}/runs/{run}", phone) == (200, mine), "the phone has it as before")

    print("== when approvals are set up, as for writing")
    rig.stop()
    rig.env.update(KALIV_AGENT3_APPROVAL_REQUIRED="1", KALIV_AGENT3_APPROVAL_SECRET="journey-approval-secret-0123456789abcdef")
    rig.start()
    check(not refused(run, pc), "every door says the same then too", refused(run, pc))

    print("== the phone is paired again")
    again, _ = rig.pair("phone")
    check(not refused(run, again), "a new pairing is a new device: the old task is not its own", refused(run, again))

    print("== the rig had its tasks from a version that did not write whose they were")
    rig.stop()
    with closing(sqlite3.connect(folder / "data" / "kaliv-agent3.db")) as db:
        db.execute("DROP TABLE agent_run_owners")
        db.commit()
    rig.start()
    give("tasks")
    for who, token in (("the phone that began it", phone), ("another phone", again)):
        check(not refused(run, token), f"{who} does not have it at any door", refused(run, token))
        check(listed(token) == (200, []), "nor in the list", listed(token))
    check(rig.got("GET", f"{TASK}/runs/{run}", pc) == (200, mine), "with the grant it is the same task, with its history", rig.got("GET", f"{TASK}/runs/{run}", pc))


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="kaliv-tasks-") as name:
        folder = Path(name)
        reports(folder)
        rig = Rig(folder, f"http://127.0.0.1:{server.server_port}").start()
        try:
            journey(rig, folder)
        except BaseException:
            print(rig.written("worker.log")[-3000:])
            raise
        finally:
            Ollama.may_read.set()
            rig.stop()
            server.shutdown()
    print(f"===== tasks journey: {passed} passed, {failed} failed =====")
    return 1 if failed or not passed else 0


if __name__ == "__main__":
    sys.exit(main())
