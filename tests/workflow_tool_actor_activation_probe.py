"""The G01 activation probe (#2265) against the REAL worker over HTTP.

The worker app runs under uvicorn on loopback in bound or legacy mode. A small
stand-in backend plays the Go side: it checks the bearer token, places a real
pending card in the worker's gate for its device (standing in for the model),
and forwards a confirm with a grant it mints, exactly as tool_actor_grants.go.

  * bound + same secret: every probe has its expected status, the report is
    accepted by assess_activation EXCEPT the two human fields, and the denied
    card executed nothing;
  * the probe never writes security_review or owner_go;
  * backend secret differs: granted confirm is 403 and nothing is "matching";
  * legacy worker: modes are "not_proven", the direct routes answer 422 and
    no proposal is created by the probe;
  * no token / no card / no secret: the probe is null with a reason, never guessed;
  * a grant minted here is accepted by the worker's own Verifier, and the URL
    guard refuses anything but loopback.

Run: PYTHONPATH=worker python3 tests/workflow_tool_actor_activation_probe.py
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "scripts"))
_tmp = tempfile.mkdtemp(prefix="kaliv-actor-probe-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")
os.environ["KALIV_TOOLS_STATE"] = os.path.join(_tmp, "tools-state.json")
os.environ["KALIV_TOOL_ACTOR_GRANT_DB"] = os.path.join(_tmp, "grants.db")
os.environ["KALIV_TOOLS_ENABLED"] = "1"
# A throwaway test fixture, not a credential.
FIXTURE_KEY = "s" * 48
SECRET = FIXTURE_KEY.encode()
os.environ["KALIV_TOOL_ACTOR_SECRET"] = FIXTURE_KEY
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"

import tool_actor_activation_probe as P  # noqa: E402

FAILS = 0


def check(cond: bool, label: str) -> None:
    global FAILS
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS += 1


try:
    import uvicorn
    from app import main_impl as M
    from app import tool_actor as TA
    from app import tools as T
except Exception as exc:  # a broken import is a failure, never a pass (#2542 P2.4)
    print(f"FAIL: worker app unavailable ({type(exc).__name__}: {exc})")
    sys.exit(1)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


WORKER_PORT = free_port()
_server = uvicorn.Server(uvicorn.Config(M.app, host="127.0.0.1", port=WORKER_PORT, log_level="warning"))
threading.Thread(target=_server.run, daemon=True).start()
for _ in range(200):
    if _server.started:
        break
    time.sleep(0.05)
WORKER = f"http://127.0.0.1:{WORKER_PORT}"
TOKEN = "device-token-probe"
DEVICE = "dev-probe"
STATE = {"backend_secret": SECRET, "propose": True, "read_tool": False, "forward_to": None}
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


class FakeBackend(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(200, json.dumps({"status": "ok", "version": VERSION}).encode())
        return self._send(404, b"{}")

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(401, b'{"error":"unauthorized"}')
        if self.path == "/api/v1/tools/chat":
            if not STATE["propose"]:
                return self._send(200, json.dumps({"status": "answered", "answer": "nej"}).encode())
            conv = json.loads(body).get("conversation_id")
            if STATE["read_tool"]:  # the model ran a read tool before proposing
                T.GATE.propose_as("device:" + DEVICE, "current_datetime", {}, conv)
            # Stands in for the model proposing a write for THIS device.
            card = T.GATE.propose_as("device:" + DEVICE, "note_append", {"text": "aktiveringsprobe"}, conv)
            return self._send(200, json.dumps(card).encode())
        if self.path == "/api/v1/tools/confirm":
            rid = "rid-" + os.urandom(6).hex()
            grant = P.mint_grant(STATE["backend_secret"], device_id=DEVICE, action="confirm", request_id=rid,
                                 method="POST", path="/tools/confirm/chat", query="", body=body,
                                 now=time.time())
            target = STATE["forward_to"] or WORKER
            req = urllib.request.Request(target + "/tools/confirm/chat", data=body, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  P.GRANT_HEADER: grant, "X-Request-ID": rid})
            try:
                # The stand-in backend itself never uses an environment proxy either.
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                    return self._send(r.status, r.read())
            except urllib.error.HTTPError as e:
                return self._send(e.code, e.read())
        return self._send(404, b"{}")


BACKEND_PORT = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", BACKEND_PORT), FakeBackend).serve_forever,
                 daemon=True).start()
BACKEND = f"http://127.0.0.1:{BACKEND_PORT}"


def run(token=TOKEN, secret=SECRET):
    return P.run_probes(backend=BACKEND, worker=WORKER, token=token, secret=secret,
                        prompt=P.DEFAULT_PROMPT, model=None, timeout=10)


def notes_written() -> bool:
    d = Path(os.environ["KALIV_TOOLS_DIR"])
    return d.exists() and any(p.stat().st_size for p in d.rglob("*") if p.is_file())


print("\n-- grant format: the worker's own Verifier accepts a grant minted by the probe")
ledger = TA.ReplayLedger(os.path.join(_tmp, "vec.db"))
v = TA.Verifier(SECRET, ledger, clock=lambda: 1010.0)
tok = P.mint_grant(SECRET, device_id="d1", action="confirm", request_id="r1", method="POST",
                   path="/tools/confirm/chat", query="", body=b"{}", now=1000.0)
actor = v.verify(token=tok, method="POST", path="/tools/confirm/chat", query="",
                 body_sha256=hashlib.sha256(b"{}").hexdigest(), request_id="r1")
check(actor.principal == "device:d1", "minted grant verifies and names its device")
try:
    v.verify(token=tok, method="POST", path="/tools/confirm/chat", query="",
             body_sha256=hashlib.sha256(b"{}").hexdigest(), request_id="r1")
    check(False, "a second use is refused")
except TA.ToolActorError as e:
    check(e.reason == "replayed", "a second use is refused as replayed")

print("\n-- bound worker, bound backend, same secret")
r = run()
p = r["probes"]
check(p["direct_propose_status"] == 403, "direct /tools/propose is 403")
check(p["direct_confirm_status"] == 403, "direct /tools/confirm is 403")
check(p["grantless_confirm_chat_status"] == 403, "grantless /tools/confirm/chat is 403")
check(p["granted_confirm_chat_status"] == 200, "backend-granted deny is 200")
check(p["local_grant_first_use_status"] == 409 and r["reasons"]["local_grant_first_use"] == "unknown_confirmation",
      "first use of the local grant reaches the gate (409 unknown confirmation)")
check(p["replayed_grant_status"] == 403 and r["reasons"]["replayed_grant"] == "replayed",
      "the second use is refused AS a replay")
HEAD = P.checkout_commit(ROOT)
check(r["observed"]["backend_version"] == VERSION and r["observed"]["worker_commit_sha"] == HEAD and HEAD,
      "backend version and worker commit are read from the live processes")
check(r["observed"]["backend_routes_to_probed_worker"] is True, "the denial is in the probed worker's own audit")
check(r["observed"]["model_probe_executed_tools"] == [] and r["observed"]["model_probe_other_audit"] == [],
      "nothing ran under the probe's conversation")
check(r["worker_mode"] == "bound" and r["backend_mode"] == "bound", "both modes read off the probes as bound")
check(r["secret_fingerprints_match"] is True, "matching secrets proven by acceptance on both paths")
check(not notes_written(), "the denied card executed nothing")
report = P.build_report(r, version=VERSION, secret=SECRET, collected_at="2026-12-09T00:00:00Z", checkout_sha=HEAD)
check(all(f not in report for f in P.HUMAN_FIELDS), "the probe never writes security_review or owner_go")
verdict = TA.assess_activation(report, current_version=VERSION)
check(verdict["ready"] is False and sorted(verdict["blockers"]) == [
    "owner_go is not recorded", "security_review is not recorded"],
    "the gate accepts the probes and stays NO only for the two human fields")
check(report["secret_fingerprint"] == P.fingerprint(SECRET) and SECRET.hex() not in json.dumps(report)
      and SECRET.decode() not in json.dumps(report), "the report names the secret by fingerprint only")
check(TA.assess_activation(report, current_version="0.0.0")["ready"] is False, "a report for another version is refused")

print("\n-- the model probe ran a read tool: recorded, and the gate refuses")
STATE["read_tool"] = True
r = run()
STATE["read_tool"] = False
check(r["observed"]["model_probe_executed_tools"] == ["current_datetime"], "the executed read tool is named")
rep2 = P.build_report(r, version=VERSION, secret=SECRET, collected_at="x", checkout_sha=HEAD)
check(any("executed nothing" in b for b in TA.assess_activation(rep2, current_version=VERSION)["blockers"]),
      "assess_activation refuses a probe with side effects")

print("\n-- the backend forwards to ANOTHER worker than the one probed")
other_port = free_port()
_other = uvicorn.Server(uvicorn.Config(M.app, host="127.0.0.1", port=other_port, log_level="warning"))
threading.Thread(target=_other.run, daemon=True).start()
for _ in range(200):
    if _other.started:
        break
    time.sleep(0.05)
# Same app object, so the audit is shared; a probe against a worker whose audit
# lacks the denial is simulated by pointing the probe at a stub audit instead.

class EmptyAuditWorker(http.server.BaseHTTPRequestHandler):
    """Forwards everything to the real worker except /tools/audit, which is empty."""
    def log_message(self, *a):
        pass

    def _relay(self, method):
        if self.path.startswith("/tools/audit"):
            data = b'{"entries": []}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n) if n else None
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")}
        req = urllib.request.Request(WORKER + self.path, data=body, method=method, headers=hdrs)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=10) as resp:
                status, data = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, data = e.code, e.read()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._relay("GET")

    def do_POST(self):
        self._relay("POST")


stub_port = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", stub_port), EmptyAuditWorker).serve_forever,
                 daemon=True).start()
r = P.run_probes(backend=BACKEND, worker=f"http://127.0.0.1:{stub_port}", token=TOKEN, secret=SECRET,
                 prompt="x", model=None, timeout=10)
check(r["probes"]["granted_confirm_chat_status"] == 200 and r["observed"]["backend_routes_to_probed_worker"] is False,
      "a denial missing from the probed worker's audit is not counted as this worker")
check(r["backend_mode"] == "not_proven" and r["secret_fingerprints_match"] is False,
      "so neither backend mode nor matching secrets is claimed")
_other.should_exit = True

print("\n-- no proxy and no redirect: the token and grants stay on loopback")
HITS = {"proxy": 0, "target": 0}
PROXIED: list[str] = []


class Counter(http.server.BaseHTTPRequestHandler):
    key = "target"

    def log_message(self, *a):
        pass

    def _hit(self):
        HITS[self.key] += 1
        if self.key == "proxy":
            PROXIED.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = do_CONNECT = _hit


class ProxyCounter(Counter):
    key = "proxy"


class Redirector(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _redirect(self):
        self.send_response(307)
        self.send_header("Location", f"http://127.0.0.1:{target_port}/stolen")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = _redirect


target_port, proxy_port, redirect_port = free_port(), free_port(), free_port()
for port, handler in ((target_port, Counter), (proxy_port, ProxyCounter), (redirect_port, Redirector)):
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever,
                     daemon=True).start()
saved_env = {k: os.environ.get(k) for k in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")}
for k in ("http_proxy", "HTTP_PROXY"):
    os.environ[k] = f"http://127.0.0.1:{proxy_port}"
for k in ("no_proxy", "NO_PROXY"):
    os.environ[k] = ""
import importlib  # noqa: E402

# Reload AFTER setting the proxy environment: an opener built at import time with
# the default ProxyHandler would capture these variables, which is the bug to catch.
P = importlib.reload(P)
try:
    r = P.run_probes(backend=f"http://127.0.0.1:{redirect_port}", worker=f"http://127.0.0.1:{redirect_port}",
                     token=TOKEN, secret=SECRET, prompt="x", model=None, timeout=5)
    check(HITS["target"] == 0, "a redirect is never followed (no request reached the redirect target)")
    check(all(r["probes"][k] is None for k in ("direct_propose_status", "direct_confirm_status",
                                               "grantless_confirm_chat_status"))
          and "RedirectRefused" in r["notes"]["direct_propose_status"], "a redirected probe is null with the reason")
    r = run()
    # The worker's own outbound calls (e.g. /health/full asking Ollama) may honour the
    # proxy; the probe's requests -- the ones carrying a token or a grant -- never do.
    leaked = [p for p in PROXIED if any(m in p for m in ("/tools/", "/api/v1/", "/healthz", "/health/full"))]
    check(leaked == [], f"the probe never sends through an environment proxy (leaked: {leaked})")
    check(r["probes"]["granted_confirm_chat_status"] == 200, "and the probes still reach loopback directly")
finally:
    for k, v in saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

P = importlib.reload(P)

print("\n-- a first use that is not exactly 409 unknown confirmation is not evidence")


class Fails500(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _fail(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n:
            self.rfile.read(n)
        data = b'{"detail": "boom"}'
        self.send_response(500)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _fail


f500 = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", f500), Fails500).serve_forever,
                 daemon=True).start()
r = P.run_probes(backend=BACKEND, worker=f"http://127.0.0.1:{f500}", token=None, secret=SECRET,
                 prompt="x", model=None, timeout=5)
check(r["probes"]["local_grant_first_use_status"] == 500 and r["reasons"]["local_grant_first_use"] is None
      and r["probes"]["replayed_grant_status"] is None and r["secret_fingerprints_match"] is False,
      "a 500 on first use proves nothing: no replay probe, no match")

print("\n-- backend with a different secret")
STATE["backend_secret"] = b"t" * 48
r = run()
check(r["probes"]["granted_confirm_chat_status"] == 403, "the worker refuses the backend's grant")
check(r["secret_fingerprints_match"] is False and r["backend_mode"] == "not_proven",
      "nothing is recorded as matching")
STATE["backend_secret"] = SECRET

print("\n-- local secret differs from the worker's")
r = run(secret=b"u" * 48)
check(r["probes"]["local_grant_first_use_status"] == 403 and r["probes"]["replayed_grant_status"] is None
      and "not 409" in r["notes"]["replayed_grant_status"], "replay probe is null with the reason")
check(r["secret_fingerprints_match"] is False, "no match is claimed")

print("\n-- probes that cannot run are null with a reason")
r = run(token=None)
check(r["probes"]["granted_confirm_chat_status"] is None and "MODELRIG_TOKEN" in r["notes"]["granted_confirm_chat_status"],
      "no token: granted probe is null")
STATE["propose"] = False
r = run()
check(r["probes"]["granted_confirm_chat_status"] is None and "without a confirmation card" in
      r["notes"]["granted_confirm_chat_status"], "no card from the model: null, not guessed")
STATE["propose"] = True
r = run(secret=None)
check(r["probes"]["replayed_grant_status"] is None and r["secret_fingerprints_match"] is False,
      "no secret: replay probe is null and nothing matches")
r = P.run_probes(backend=BACKEND, worker=f"http://127.0.0.1:{free_port()}", token=TOKEN, secret=SECRET,
                 prompt="x", model=None, timeout=2)
check(r["probes"]["direct_propose_status"] is None and "could not run" in r["notes"]["direct_propose_status"],
      "worker down: null with the reason")

print("\n-- legacy worker")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "legacy"
pending_before = dict(T.GATE._pending)
audit_before = len(T.GATE.audit.recent(500))
st_p = P.post(WORKER + "/tools/propose", b"{}", {}, 10)[0]
st_c = P.post(WORKER + "/tools/confirm", b"{}", {}, 10)[0]
check(st_p == 422 and st_c == 422, "direct routes reject the empty body (422)")
check(dict(T.GATE._pending) == pending_before and len(T.GATE.audit.recent(500)) == audit_before,
      "the direct probes leave pending proposals and the audit exactly as they were")
r = run()
check(r["worker_mode"] == "not_proven" and r["secret_fingerprints_match"] is False, "legacy is never reported as bound")
check(r["probes"]["granted_confirm_chat_status"] == 403, "a grant to a legacy worker is refused (mode)")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"

print("\n-- loopback only, and the CLI writes the report")
for bad in ("http://10.0.0.5:8080", "http://example.com", "ftp://127.0.0.1", "http://u:p@127.0.0.1:1",
            "http://127.0.0.1:1/?x=1", "http://[::ffff:10.0.0.1]:1"):
    try:
        P.loopback_url(bad)
        check(False, f"refused {bad}")
    except P.ProbeError:
        check(True, f"refused {bad}")
check(P.loopback_url("http://[::1]:8099/") == "http://[::1]:8099", "IPv6 loopback accepted")
out = Path(_tmp) / "validation" / "tool-actor-activation-latest.json"
vf = Path(_tmp) / "VERSION"
vf.write_text("2.0.21\n")
envf = Path(_tmp) / "modelrig.env"
envf.write_text("# comment\nKALIV_TOOL_ACTOR_SECRET=\"" + FIXTURE_KEY + "\"\n")
os.environ.pop("KALIV_TOOL_ACTOR_SECRET")
os.environ["MODELRIG_TOKEN"] = TOKEN
code = P.main(["--backend-url", BACKEND, "--worker-url", WORKER, "--env-file", str(envf),
               "--version-file", str(vf), "--out", str(out), "--timeout", "10"])
os.environ["KALIV_TOOL_ACTOR_SECRET"] = FIXTURE_KEY
written = json.loads(out.read_text())
check(code == 0 and written["schema"] == TA.ACTIVATION_SCHEMA and written["version"] == "2.0.21",
      "CLI exit 0 with every probe as expected, report written")
check(all(f not in written for f in P.HUMAN_FIELDS), "written report has no human fields")
check(P.main(["--backend-url", "http://10.1.1.1:8080", "--version-file", str(vf), "--out", str(out)]) == 2,
      "CLI refuses a non-loopback URL (exit 2)")

_server.should_exit = True
print(f"\n===== TOOL ACTOR ACTIVATION PROBE: {'FAILED ' + str(FAILS) if FAILS else 'all passed'} =====")
sys.exit(1 if FAILS else 0)
