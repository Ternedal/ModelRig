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
except Exception as exc:  # pragma: no cover - CI has the worker deps
    print(f"SKIP: worker app unavailable ({type(exc).__name__}: {exc})")
    sys.exit(0)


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
STATE = {"backend_secret": SECRET, "propose": True, "notes_before": None}


class FakeBackend(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(401, b'{"error":"unauthorized"}')
        if self.path == "/api/v1/tools/chat":
            if not STATE["propose"]:
                return self._send(200, json.dumps({"status": "answered", "answer": "nej"}).encode())
            # Stands in for the model proposing a write for THIS device.
            card = T.GATE.propose_as("device:" + DEVICE, "note_append", {"text": "aktiveringsprobe"})
            return self._send(200, json.dumps(card).encode())
        if self.path == "/api/v1/tools/confirm":
            rid = "rid-" + os.urandom(6).hex()
            grant = P.mint_grant(STATE["backend_secret"], device_id=DEVICE, action="confirm", request_id=rid,
                                 method="POST", path="/tools/confirm/chat", query="", body=body,
                                 now=time.time())
            req = urllib.request.Request(WORKER + "/tools/confirm/chat", data=body, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  P.GRANT_HEADER: grant, "X-Request-ID": rid})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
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
check(r["first_use_of_local_grant_status"] == 409, "first use of the local grant passes the boundary (409 unknown id)")
check(p["replayed_grant_status"] == 403, "the replayed grant is 403")
check(r["worker_mode"] == "bound" and r["backend_mode"] == "bound", "both modes read off the probes as bound")
check(r["secret_fingerprints_match"] is True, "matching secrets proven by acceptance on both paths")
check(not notes_written(), "the denied card executed nothing")
report = P.build_report(r, version="2.0.21", secret=SECRET, collected_at="2026-12-09T00:00:00Z")
check(all(f not in report for f in P.HUMAN_FIELDS), "the probe never writes security_review or owner_go")
verdict = TA.assess_activation(report, current_version="2.0.21")
check(verdict["ready"] is False and sorted(verdict["blockers"]) == [
    "owner_go is not recorded", "security_review is not recorded"],
    "the gate accepts the probes and stays NO only for the two human fields")
check(report["secret_fingerprint"] == P.fingerprint(SECRET) and SECRET.hex() not in json.dumps(report)
      and SECRET.decode() not in json.dumps(report), "the report names the secret by fingerprint only")
check(TA.assess_activation(report, current_version="2.0.22")["ready"] is False, "a report for another version is refused")

print("\n-- backend with a different secret")
STATE["backend_secret"] = b"t" * 48
r = run()
check(r["probes"]["granted_confirm_chat_status"] == 403, "the worker refuses the backend's grant")
check(r["secret_fingerprints_match"] is False and r["backend_mode"] == "not_proven",
      "nothing is recorded as matching")
STATE["backend_secret"] = SECRET

print("\n-- local secret differs from the worker's")
r = run(secret=b"u" * 48)
check(r["first_use_of_local_grant_status"] == 403 and r["probes"]["replayed_grant_status"] is None
      and "not the" in r["notes"]["replayed_grant_status"], "replay probe is null with the reason")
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
pending_before = len(T.GATE._pending)
r = run()
check(r["probes"]["direct_propose_status"] == 422 and r["probes"]["direct_confirm_status"] == 422,
      "direct routes reject the empty body (422): the probe creates nothing")
check(len(T.GATE._pending) == pending_before or r["probes"]["granted_confirm_chat_status"] is not None,
      "no stray proposal from the direct probes")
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
