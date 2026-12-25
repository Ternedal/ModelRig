#!/usr/bin/env python3
"""End-to-end integration test for the ModelRig server stack.

Starts the REAL Go backend and the REAL Python worker (with a fake Ollama), then
drives the whole flow through the reference CLI: pair -> models -> chat (stream)
-> rag-ingest -> rag-query -> devices -> revoke. Proves the backend<->worker<->
Ollama chain works together, not just each piece in isolation.

Run:  python3 tests/e2e.py   (from the repo root)
Requires: the backend binary at /tmp/modelrig-server, worker deps installed.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
CLI = os.path.join(REPO, "tools", "modelrig-cli.py")
CFG = "/tmp/e2e-cli.json"
OLLAMA_PORT, WORKER_PORT, BACKEND_PORT = 11600, 8099, 8080
BACKEND = f"http://127.0.0.1:{BACKEND_PORT}"


# ---------------- fake Ollama (tags + chat stream/non-stream + embeddings) ----
def _vec(text):
    v = [0.0] * 26
    for ch in text.lower():
        i = ord(ch) - 97
        if 0 <= i < 26:
            v[i] += 1.0
    return v


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/tags":
            # #2545: the local route proves its model local (gguf, positive size, /api/show).
            self._json({"models": [{"name": n, "size": 1, "details": {"format": "gguf"}}
                                   for n in ("qwen2.5-coder:7b", "nomic-embed-text:latest")]})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/show":
            self._json({"details": {"format": "gguf"}, "modelfile": "FROM local"})
        elif self.path == "/api/embeddings":
            self._json({"embedding": _vec(payload.get("prompt", ""))})
        elif self.path == "/api/chat":
            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for c in ["stream", "-", "ok"]:
                    self.wfile.write((json.dumps({"message": {"role": "assistant", "content": c}, "done": False}) + "\n").encode())
                    self.wfile.flush()
                    time.sleep(0.03)
                self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())
                self.wfile.flush()
            else:
                self._json({"message": {"role": "assistant", "content": "SYNTH-ANSWER"}, "done": True})
        else:
            self.send_response(404)
            self.end_headers()


# ---------------- helpers ----------------------------------------------------
passed = failed = 0
def check(cond, name):
    global passed, failed
    print(f"  {'PASS' if cond else 'FAIL'}: {name}")
    passed += bool(cond); failed += (not cond)


def wait_health(url, proc, timeout=60):
    """True when `url` answers. False when `proc` has ended, or after `timeout`. Ten
    seconds were once not enough on a CI runner, and nothing said why (job 160066356528)."""
    end = time.time() + timeout
    while time.time() < end and proc.poll() is None:
        try:
            with urllib.request.urlopen(url + "/healthz", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def cli(*args):
    return subprocess.run([sys.executable, CLI, "--config", CFG, *args],
                          capture_output=True, text=True, timeout=60)


def main():
    for f in (CFG, "/tmp/e2e-worker.db", "/tmp/e2e-backend.json", "/tmp/e2e-backend.json.tmp"):
        try: os.remove(f)
        except FileNotFoundError: pass

    srv = HTTPServer(("127.0.0.1", OLLAMA_PORT), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    fake = f"http://127.0.0.1:{OLLAMA_PORT}"
    worker = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(WORKER_PORT)],
        cwd=os.path.join(REPO, "worker"),
        env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "worker"),
                 MODELRIG_OLLAMA_URL=fake, MODELRIG_DB="/tmp/e2e-worker.db"),
        stdout=open("/tmp/e2e-worker.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)

    backend = subprocess.Popen(
        [BIN],
        env=dict(os.environ, MODELRIG_HOST="127.0.0.1", MODELRIG_PORT=str(BACKEND_PORT),
                 MODELRIG_OLLAMA_URL=fake, MODELRIG_WORKER_URL=f"http://127.0.0.1:{WORKER_PORT}",
                 MODELRIG_DATA="/tmp/e2e-backend.json"),
        stdout=open("/tmp/e2e-backend.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)

    try:
        for name, url, proc in (("worker", f"http://127.0.0.1:{WORKER_PORT}", worker), ("backend", BACKEND, backend)):
            began = time.time()
            healthy = wait_health(url, proc)
            check(healthy, f"{name} healthy ({time.time() - began:.1f} s)")
            if not healthy:
                # Everything below needs it, and its own log is the only thing that says why.
                print(f"--- {name}: exit code {proc.poll()}, end of its log:")
                print(open(f"/tmp/e2e-{name}.log", errors="replace").read()[-4000:])
                raise SystemExit(1)

        # mint a pairing code directly, then pair via the CLI
        with urllib.request.urlopen(urllib.request.Request(
                BACKEND + "/api/v1/pair/start", data=b"{}", method="POST"), timeout=5) as r:
            code = json.loads(r.read())["code"]

        p = cli("--url", BACKEND, "pair", "--code", code, "--name", "e2e")
        check(p.returncode == 0 and "paired as" in p.stdout, "CLI pair -> ok")

        p = cli("whoami")
        check(p.returncode == 0 and "token=" in p.stdout, "CLI whoami shows saved token")

        p = cli("models")
        check(p.returncode == 0 and "qwen2.5-coder:7b" in p.stdout, "CLI models (proxy /api/tags)")

        p = cli("chat", "hello there")
        check(p.returncode == 0 and p.stdout.strip() == "stream-ok", f"CLI streaming chat -> '{p.stdout.strip()}'")

        p = cli("rag-ingest", "ModelRig binds zero point zero point zero point zero for LAN access",
                "--source", "docs")
        ok = p.returncode == 0 and json.loads(p.stdout).get("chunks_added", 0) >= 1
        check(ok, "CLI rag-ingest through backend -> chunks stored")

        p = cli("rag-query", "what does it bind for LAN", "--no-synth", "--top-k", "3")
        matches = json.loads(p.stdout).get("matches", []) if p.returncode == 0 else []
        check(len(matches) >= 1 and matches[0].get("source") == "docs", "CLI rag-query (matches only) via backend->worker")

        p = cli("rag-query", "what does it bind", "--top-k", "2")
        check(p.returncode == 0 and json.loads(p.stdout).get("answer") == "SYNTH-ANSWER",
              "CLI rag-query with synthesis -> answer from (fake) Ollama")

        # ---- source management through the CLI ----
        p = cli("rag-ingest", "second document about modelrig deployment on windows", "--source", "docs2")
        check(p.returncode == 0 and json.loads(p.stdout).get("chunks_added", 0) >= 1, "CLI rag-ingest second source")

        p = cli("rag-sources")
        check(p.returncode == 0 and "docs" in p.stdout and "docs2" in p.stdout, "CLI rag-sources lists both sources")

        p = cli("rag-stats")
        check(p.returncode == 0 and json.loads(p.stdout).get("sources") == 2, "CLI rag-stats -> 2 sources")

        p = cli("rag-delete", "--source", "docs2")
        check(p.returncode == 0 and json.loads(p.stdout).get("removed", 0) >= 1, "CLI rag-delete removes source")

        p = cli("rag-sources")
        check(p.returncode == 0 and "docs2" not in p.stdout and "docs" in p.stdout, "CLI rag-sources after delete -> only docs")

        p = cli("rag-query", "what does it bind", "--source", "docs", "--no-synth", "--top-k", "3")
        srcs = {m["source"] for m in json.loads(p.stdout).get("matches", [])} if p.returncode == 0 else set()
        check(srcs == {"docs"}, f"CLI rag-query --source docs returns only docs (got {srcs})")

        p = cli("rag-chat", "what does it bind", "--source", "docs")
        check(p.returncode == 0 and p.stdout.strip() == "stream-ok" and "context:" in p.stderr,
              f"CLI rag-chat streams answer + shows sources (out={p.stdout.strip()!r})")

        # ---- request-id propagation (cross-service tracing) ----
        tok = json.loads(open(CFG).read())["token"]
        req = urllib.request.Request(BACKEND + "/api/v1/rag/stats",
                                     headers={"Authorization": "Bearer " + tok, "X-Request-ID": "e2e-trace-xyz"})
        with urllib.request.urlopen(req, timeout=10) as r:
            echoed = r.headers.get("X-Request-ID")
        check(echoed == "e2e-trace-xyz", "backend echoes X-Request-ID back to client")
        time.sleep(0.3)
        blog = open("/tmp/e2e-backend.log").read()
        wlog = open("/tmp/e2e-worker.log").read()
        check("e2e-trace-xyz" in blog, "backend logs the request id")
        check("e2e-trace-xyz" in wlog, "worker logs the propagated request id (cross-service trace)")

        p = cli("doctor")
        check(p.returncode == 0 and "all systems go" in p.stdout, f"CLI doctor -> all green (rc={p.returncode})")

        p = cli("doctor", "--deep")
        check(p.returncode == 0 and "round-trip" in p.stdout and "all systems go" in p.stdout,
              "CLI doctor --deep round-trips ollama + worker")

        # ---- token rotation through the CLI ----
        old_tok = json.loads(open(CFG).read())["token"]
        p = cli("rotate")
        check(p.returncode == 0 and "rotated" in p.stdout, "CLI rotate -> ok")
        new_tok = json.loads(open(CFG).read())["token"]
        check(new_tok and new_tok != old_tok, "rotate stored a new token")
        st_old = None
        try:
            urllib.request.urlopen(urllib.request.Request(
                BACKEND + "/api/v1/status", headers={"Authorization": "Bearer " + old_tok}), timeout=5)
        except urllib.error.HTTPError as e:
            st_old = e.code
        check(st_old == 401, "old token rejected after rotate (401)")
        with urllib.request.urlopen(urllib.request.Request(
                BACKEND + "/api/v1/status", headers={"Authorization": "Bearer " + new_tok}), timeout=5) as r:
            st_new = r.status
        check(st_new == 200, "new token accepted after rotate (200)")

        p = cli("devices")
        check(p.returncode == 0 and "e2e" in p.stdout, "CLI devices lists the paired device")

        dev_id = json.loads(open(CFG).read())["device_id"]
        p = cli("revoke", dev_id)
        check(p.returncode == 0 and "revoked" in p.stdout, "CLI revoke -> ok")

        p = cli("models")  # token now revoked -> should fail
        check(p.returncode != 0, "CLI call after revoke fails (token invalidated)")

        print(f"\n===== E2E: {passed} passed, {failed} failed =====")
    finally:
        for proc in (backend, worker):
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=3)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        srv.shutdown()

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
