"""U1-S1 rig smoke: the rig's conversation authority on the real machine.

Starts the ModelRig server binary in an isolated work directory with
KALIV_CONVERSATIONS_API=1 on loopback, pairs two devices (pc, phone), runs a
conversation across both, KILLS the server process hard (no shutdown) twice,
restarts it and checks that every acknowledged write survived. Worker and
Ollama URLs point at local listeners that count every request: they must stay 0.

Proves: process-crash durability on this machine's filesystem, restart,
idempotent replay, title conflict, delete is final across restart, revocation.
Does NOT prove: power loss (OS cache), sync from real clients, any UI.

Usage (from anywhere):
    python u1_rig_smoke.py --server-exe <path to modelrig-server(.exe)> --work-dir <new empty dir>
Exit code 0 = all PASS. A JSON report is written to <work-dir>/u1-rig-smoke-report.json.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CONV = "/api/v1/conversations"


class Counter(http.server.BaseHTTPRequestHandler):
    hits = 0

    def _any(self):
        type(self).hits += 1
        self.send_response(599)
        self.end_headers()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _any

    def log_message(self, *a):
        pass


def listener():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("C", (Counter,), {"hits": 0}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Rig:
    def __init__(self, exe: Path, work: Path, port: int, worker_url: str, ollama_url: str):
        self.exe, self.work, self.port = exe, work, port
        self.base = f"http://127.0.0.1:{port}"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("MODELRIG_", "KALIV_"))}
        self.env.update({
            "MODELRIG_HOST": "127.0.0.1",
            "MODELRIG_PORT": str(port),
            "MODELRIG_DATA": str(work / "modelrig-data.json"),
            "MODELRIG_WORKER_URL": worker_url,
            "MODELRIG_OLLAMA_URL": ollama_url,
            "KALIV_CONVERSATIONS_API": "1",
            "MODELRIG_CONVERSATIONS_DIR": str(work / "conversations"),
        })
        self.proc = None
        self.starts = 0

    def start(self):
        self.starts += 1
        log = open(self.work / f"server-{self.starts}.log", "wb")
        self.proc = subprocess.Popen([str(self.exe)], cwd=self.work, env=self.env,
                                     stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"server exited at start {self.starts}: see server-{self.starts}.log")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.2)
        raise SystemExit("server did not listen within 30 s")

    def kill(self):
        # Hard kill: TerminateProcess on Windows, SIGKILL elsewhere. No shutdown runs.
        self.proc.kill()
        self.proc.wait(timeout=15)

    def call(self, method, path, token=None, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {}), raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw), raw
            except ValueError:
                return e.code, {}, raw


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-exe", required=True, type=Path)
    ap.add_argument("--work-dir", required=True, type=Path)
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    exe = a.server_exe.resolve()
    work = a.work_dir.resolve()
    if not exe.is_file():
        print(f"no server binary at {exe}")
        return 2
    if work.exists() and any(work.iterdir()):
        print(f"{work} is not empty; give a new directory")
        return 2
    work.mkdir(parents=True, exist_ok=True)

    worker, ollama = listener(), listener()
    rig = Rig(exe, work, a.port or free_port(),
              f"http://127.0.0.1:{worker.server_address[1]}",
              f"http://127.0.0.1:{ollama.server_address[1]}")
    results: list[dict] = []

    def check(name, ok, detail=""):
        results.append({"step": name, "pass": bool(ok), "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
        return ok

    def expect(name, got, want_status):
        st, body, raw = got
        check(name, st == want_status, f"HTTP {st}, want {want_status}: {raw[:300]!r}")
        return body

    conv_id = str(uuid.uuid4())
    path = f"{CONV}/{conv_id}"
    msg_ids = [str(uuid.uuid4()) for _ in range(4)]

    def msg(i, role, text):
        return {"client_message_id": msg_ids[i], "role": role, "content": text}

    try:
        rig.start()
        # Pair two devices over loopback.
        tokens = {}
        for name in ("rig-smoke-pc", "rig-smoke-phone"):
            code = expect(f"pair/start for {name}", rig.call("POST", "/api/v1/pair/start"), 200).get("code")
            out = expect(f"pair/claim for {name}",
                         rig.call("POST", "/api/v1/pair/claim", body={"device_name": name, "code": code}), 200)
            tokens[name] = (out.get("token"), out.get("device_id"))
        pc, pc_id = tokens["rig-smoke-pc"]
        phone, phone_id = tokens["rig-smoke-phone"]

        check("no token is refused", rig.call("GET", CONV)[0] == 401)

        # PC starts the conversation; phone continues it.
        c = expect("pc creates the conversation",
                   rig.call("PUT", path, pc, {"title": "Rig-smoke", "source": "chat", "model": "none"}), 201)
        check("scope is installation", c.get("access_scope") == "installation", str(c.get("access_scope")))
        expect("pc appends #1", rig.call("POST", path + "/messages", pc, msg(0, "user", "Hej fra pc'en \u00e6\u00f8\u00e5")), 201)
        expect("pc appends #2", rig.call("POST", path + "/messages", pc, msg(1, "assistant", "Svar 2")), 201)
        lst = expect("phone lists", rig.call("GET", CONV, phone), 200)
        ids = [x.get("id") for x in lst.get("conversations", [])]
        check("phone sees the conversation", ids == [conv_id], str(ids))
        m3 = expect("phone appends #3", rig.call("POST", path + "/messages", phone, msg(2, "user", "Fortsat p\u00e5 telefonen")), 201)
        check("phone's message has seq 3", m3.get("message", {}).get("seq") == 3, str(m3))

        before = expect("pc reads history", rig.call("GET", path + "/messages", pc), 200)
        hist = [(m["seq"], m["role"], m["content"], m["device_id"]) for m in before.get("messages", [])]
        check("history is 3 messages in order",
              hist == [(1, "user", "Hej fra pc'en \u00e6\u00f8\u00e5", pc_id), (2, "assistant", "Svar 2", pc_id),
                       (3, "user", "Fortsat p\u00e5 telefonen", phone_id)], str(hist))
        rev = before.get("conversation", {}).get("revision") or 0

        # Crash 1: kill without shutdown, restart, everything acknowledged is there.
        rig.kill()
        rig.start()
        after = expect("pc reads history after hard kill", rig.call("GET", path + "/messages", pc), 200)
        check("hard kill lost nothing",
              [(m["seq"], m["role"], m["content"], m["device_id"]) for m in after.get("messages", [])] == hist)
        rp = expect("replay of #3 after restart", rig.call("POST", path + "/messages", phone, msg(2, "user", "Fortsat p\u00e5 telefonen")), 200)
        check("replay is recognised, not written twice", rp.get("replayed") is True and rp.get("message", {}).get("seq") == 3, str(rp))
        expect("same id, other text is a conflict",
               rig.call("POST", path + "/messages", phone, msg(2, "user", "noget andet")), 409)
        expect("stale title change is a conflict",
               rig.call("PATCH", path, phone, {"title": "x", "base_revision": rev - 1}), 409)
        t = expect("title change on the current revision",
                   rig.call("PATCH", path, phone, {"title": "Omd\u00f8bt", "base_revision": rev}), 200)
        check("title stored", t.get("conversation", {}).get("title") == "Omd\u00f8bt", str(t))
        expect("pc appends #4", rig.call("POST", path + "/messages", pc, msg(3, "assistant", "Svar 4")), 201)

        # Delete, crash 2, restart: delete is final and the id stays dead.
        expect("pc deletes", rig.call("DELETE", path, pc), 200)
        rig.kill()
        rig.start()
        expect("deleted conversation answers 410 after hard kill", rig.call("GET", path, phone), 410)
        expect("deleted id cannot be recreated", rig.call("PUT", path, phone, {"title": "igen"}), 410)
        lst2 = expect("list after delete", rig.call("GET", CONV, phone), 200)
        check("list is empty after delete", lst2.get("conversations") == [], str(lst2.get("conversations")))
        log_file = work / "conversations" / f"{conv_id}.jsonl"
        check("the log file is removed from disk", not log_file.exists(), str(log_file))

        # Revocation: pc revokes phone; phone is refused at once.
        expect("pc revokes phone", rig.call("DELETE", f"/api/v1/devices/{phone_id}", pc), 200)
        check("revoked phone is refused", rig.call("GET", CONV, phone)[0] == 401)

        check("worker received 0 requests", worker.RequestHandlerClass.hits == 0,
              str(worker.RequestHandlerClass.hits))
        check("ollama received 0 requests", ollama.RequestHandlerClass.hits == 0, str(ollama.RequestHandlerClass.hits))
    except Exception as exc:  # any surprise is a FAIL with a report, not a traceback only
        check("run aborted", False, f"{type(exc).__name__}: {exc}")
    finally:
        if rig.proc and rig.proc.poll() is None:
            rig.proc.terminate()
            try:
                rig.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                rig.proc.kill()

    failed = [r for r in results if not r["pass"]]
    report = {
        "schema": "u1-rig-smoke/v1",
        "verdict": "PASS" if not failed and results else "FAIL",
        "server_exe": str(exe),
        "server_exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "hard_kills": 2,
        "steps": results,
        "not_proven": ["power loss (OS cache)", "real Android/desktop clients", "UI"],
    }
    (work / "u1-rig-smoke-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{report['verdict']}: {len(results) - len(failed)}/{len(results)} steps. Report: {work / 'u1-rig-smoke-report.json'}")
    print(f"server sha256 {report['server_exe_sha256']}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
