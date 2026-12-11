"""The G01 activation probe (#2265) against the REAL worker over HTTP.

The worker app runs under uvicorn on literal loopback in bound or legacy mode.
A small stand-in backend plays the Go side: it checks the bearer token and
forwards a confirm with a grant it mints exactly as tool_actor_grants.go.

Deterministic (#2542 review P2.3): no model turn, no proposal; every confirm is
a deny of an id that does not exist, so the gate and the audit are untouched.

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
STATE = {"backend_secret": SECRET, "forward_to": None, "concurrent": False}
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
        if self.path == "/api/v1/tools/confirm":
            # Like tool_actor_grants.go: the grant is bound to the client's X-Request-ID.
            rid = self.headers.get("X-Request-ID") or "rid-" + os.urandom(6).hex()
            if STATE["concurrent"]:
                # Legitimate traffic to the PROBED worker at the same moment: one confirm
                # with a valid grant of its own (another request id).
                other = "rid-other-" + os.urandom(6).hex()
                deny = json.dumps({"confirmation_id": "other-" + os.urandom(8).hex(), "decision": "deny"}).encode()
                g = P.mint_grant(SECRET, device_id=DEVICE, action="confirm", request_id=other, method="POST",
                                 path="/tools/confirm/chat", query="", body=deny, now=time.time())
                try:
                    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(
                        WORKER + "/tools/confirm/chat", data=deny, method="POST",
                        headers={"Content-Type": "application/json", P.GRANT_HEADER: g, "X-Request-ID": other}), timeout=10)
                except urllib.error.HTTPError:
                    pass
            grant = P.mint_grant(STATE["backend_secret"], device_id=DEVICE, action="confirm", request_id=rid,
                                 method="POST", path="/tools/confirm/chat", query="", body=body,
                                 now=time.time())
            target = STATE["forward_to"] or WORKER
            req = urllib.request.Request(target + "/tools/confirm/chat", data=body, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  P.GRANT_HEADER: grant, "X-Request-ID": rid})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(req, timeout=10) as r:
                    return self._send(r.status, r.read())
            except urllib.error.HTTPError as e:
                return self._send(e.code, e.read())
        return self._send(404, b"{}")


BACKEND_PORT = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", BACKEND_PORT), FakeBackend).serve_forever,
                 daemon=True).start()
BACKEND = f"http://127.0.0.1:{BACKEND_PORT}"
HEAD = P.checkout_commit(ROOT)


LEDGER = os.environ["KALIV_TOOL_ACTOR_GRANT_DB"]


def run(token=TOKEN, secret=SECRET, worker=None, backend=None, ledger=LEDGER):
    return P.run_probes(backend=backend or BACKEND, worker=worker or WORKER, token=token, secret=secret,
                        timeout=10, ledger=ledger)


def report(r, expected=None, matches=True):
    return P.build_report(r, version=VERSION, secret=SECRET, collected_at="x", expected_commit=expected or HEAD,
                          checkout_sha=HEAD, backend_worker_url_matches=matches)


print("\n-- grant format: the worker's own Verifier accepts a grant minted by the probe")
ledger = TA.ReplayLedger(os.path.join(_tmp, "vec.db"))
v = TA.Verifier(SECRET, ledger, clock=lambda: 1010.0)
tok = P.mint_grant(SECRET, device_id="d1", action="confirm", request_id="r1", method="POST",
                   path="/tools/confirm/chat", query="", body=b"{}", now=1000.0)
actor = v.verify(token=tok, method="POST", path="/tools/confirm/chat", query="",
                 body_sha256=hashlib.sha256(b"{}").hexdigest(), request_id="r1")
check(actor.principal == "device:d1", "minted grant verifies and names its device")

print("\n-- bound worker, bound backend, same secret: deterministic, nothing executed")
pending_before, audit_before = dict(T.GATE._pending), len(T.GATE.audit.recent(500))
r = run()
p = r["probes"]
check(p["direct_propose_status"] == 403 and p["direct_confirm_status"] == 403, "direct routes are 403")
check(p["grantless_confirm_chat_status"] == 403 and r["reasons"]["grantless_confirm_chat"] == "required",
      "grantless confirm/chat is 403 required")
check(p["granted_confirm_chat_status"] == 409 and r["reasons"]["granted_confirm_chat"] == "unknown_confirmation",
      "backend-granted deny reaches the gate (409, exact unknown confirmation)")
check(p["local_grant_first_use_status"] == 409 and r["reasons"]["local_grant_first_use"] == "unknown_confirmation",
      "local grant first use reaches the gate")
check(p["replayed_grant_status"] == 403 and r["reasons"]["replayed_grant"] == "replayed", "second use refused AS replay")
check(r["worker_mode"] == "bound" and r["backend_mode"] == "bound" and r["secret_fingerprints_match"] is True,
      "modes and matching secrets read off the probes")
rows = P.ledger_uses(LEDGER)
check(rows and all(row[2] == TA.INSTANCE for row in rows.values()) and len({row[1] for row in rows.values()}) == len(rows),
      "every use in the ledger names this worker process and its own request")
check(r["backend_grant_correlated"] is True and r["correlation"] == {
    "ledger_readable": True, "probed_worker_writes_ledger": True, "backend_grant_consumed_by_probed_worker": True},
    f"P1.1: the backend's grant is consumed by the PROBED worker's ledger ({r['correlation']})")
check(dict(T.GATE._pending) == pending_before and len(T.GATE.audit.recent(500)) == audit_before,
      "no proposal was made and the audit is untouched: nothing could execute")
check(r["observed"]["backend_version"] == VERSION and r["observed"]["worker_commit_sha"] == HEAD and HEAD,
      "backend version and worker commit are read from the live processes")
rep = report(r)
check(all(f not in rep for f in P.HUMAN_FIELDS), "the probe never writes security_review or owner_go")
verdict = TA.assess_activation(rep, current_version=VERSION)
check(verdict["ready"] is False and sorted(verdict["blockers"]) == [
    "owner_go is not recorded", "security_review is not recorded"],
    f"the gate accepts the probes and stays NO only for the two human fields ({verdict['blockers']})")
check(SECRET.decode() not in json.dumps(rep), "the report names the secret by fingerprint only")
check(any("expected commit" in b for b in TA.assess_activation(report(r, expected="b" * 40),
                                                               current_version=VERSION)["blockers"]),
      "a live commit that differs from the release evidence is refused")
check(any("configured worker" in b for b in TA.assess_activation(report(r, matches=False),
                                                                  current_version=VERSION)["blockers"]),
      "a backend configured for another worker is refused")

print("\n-- #2542 P1.1: a 409 through the backend from ANOTHER worker is not evidence")


class LegacyWorker(http.server.BaseHTTPRequestHandler):
    """A legacy worker: no grant check, answers an unknown deny with the exact 409."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        data = json.dumps({"detail": P.UNKNOWN_CONFIRMATION}).encode()
        self.send_response(409)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


LEGACY_PORT = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", LEGACY_PORT), LegacyWorker).serve_forever,
                 daemon=True).start()
LEGACY = f"http://127.0.0.1:{LEGACY_PORT}"
STATE["forward_to"] = LEGACY
r = run()
check(r["probes"]["granted_confirm_chat_status"] == 409 and r["reasons"]["granted_confirm_chat"] == "unknown_confirmation"
      and r["backend_grant_correlated"] is False and r["backend_mode"] == "not_proven"
      and r["secret_fingerprints_match"] is False,
      f"the backend forwards to a legacy worker that answers the same exact 409: NOT bound ({r['correlation']})")
rep_legacy = report(r)
check(any("P1.1" in b for b in TA.assess_activation(rep_legacy, current_version=VERSION)["blockers"]),
      "and the gate names the missing correlation")
STATE["concurrent"] = True
r = run()
check(r["backend_grant_correlated"] is False and r["backend_mode"] == "not_proven"
      and "0 uses carry" in r["notes"].get("backend_grant_correlated", ""),
      f"review 6295991503: legacy forward + ONE concurrent legitimate confirm on the probed worker -> NOT bound "
      f"({r['notes'].get('backend_grant_correlated')})")
STATE["concurrent"] = False
STATE["forward_to"] = None
STATE["concurrent"] = True
r = run()
check(r["backend_grant_correlated"] is True and r["backend_mode"] == "bound",
      "concurrent legitimate traffic does not break a correct bound topology")
STATE["concurrent"] = False
r = run(ledger=None)
check(r["backend_grant_correlated"] is False and r["backend_mode"] == "not_proven"
      and "could not be read" in r["notes"]["backend_grant_correlated"],
      "no readable ledger: not proven, with the reason")
other_ledger = TA.ReplayLedger(os.path.join(_tmp, "someone-elses.db"))
r = run(ledger=other_ledger.path)
check(r["correlation"]["probed_worker_writes_ledger"] is False and r["backend_mode"] == "not_proven",
      "a ledger the probed worker does not write: not proven")
forged = dict(report(run()), backend_grant_correlated=False)
check(any("P1.1" in b for b in TA.assess_activation(forged, current_version=VERSION)["blockers"]),
      "a report without the correlation is refused by the gate")

print("\n-- the detail must be EXACT, not a substring")


class AlmostUnknown(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(n)
        data = json.dumps({"detail": "unknown or already-used confirmation (but also something else)"}).encode()
        self.send_response(409)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


almost = free_port()
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", almost), AlmostUnknown).serve_forever,
                 daemon=True).start()
r2 = run(worker=f"http://127.0.0.1:{almost}")
check(r2["reasons"]["local_grant_first_use"] is None and r2["probes"]["replayed_grant_status"] is None
      and r2["secret_fingerprints_match"] is False, "a 409 with a different detail is not evidence")

print("\n-- backend with a different secret / local secret differs / missing inputs")
STATE["backend_secret"] = b"t" * 48
r = run()
check(r["probes"]["granted_confirm_chat_status"] == 403 and r["backend_mode"] == "not_proven"
      and r["secret_fingerprints_match"] is False, "a backend with another secret is not bound or matching")
STATE["backend_secret"] = SECRET
r = run(secret=b"u" * 48)
check(r["probes"]["local_grant_first_use_status"] == 403 and r["probes"]["replayed_grant_status"] is None
      and r["secret_fingerprints_match"] is False, "a wrong local secret proves nothing")
r = run(token=None)
check(r["probes"]["granted_confirm_chat_status"] is None and "MODELRIG_TOKEN" in r["notes"]["granted_confirm_chat_status"],
      "no token: granted probe is null with the reason")
r = run(secret=None)
check(r["probes"]["replayed_grant_status"] is None and r["secret_fingerprints_match"] is False,
      "no secret: replay probe is null")
r = run(worker=f"http://127.0.0.1:{free_port()}")
check(r["probes"]["direct_propose_status"] is None and "could not run" in r["notes"]["direct_propose_status"],
      "worker down: null with the reason")

print("\n-- no proxy and no redirect")
HITS = {"target": 0, "proxied": []}


class Target(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _hit(self):
        HITS["target"] += 1
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = _hit


class ProxyCounter(Target):
    def _hit(self):
        HITS["proxied"].append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = _hit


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
for port, handler in ((target_port, Target), (proxy_port, ProxyCounter), (redirect_port, Redirector)):
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever,
                     daemon=True).start()
import importlib  # noqa: E402

saved = {k: os.environ.get(k) for k in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")}
for k in ("http_proxy", "HTTP_PROXY"):
    os.environ[k] = f"http://127.0.0.1:{proxy_port}"
for k in ("no_proxy", "NO_PROXY"):
    os.environ[k] = ""
P = importlib.reload(P)  # an opener built at import with env proxies is the bug to catch
try:
    r = P.run_probes(backend=f"http://127.0.0.1:{redirect_port}", worker=f"http://127.0.0.1:{redirect_port}",
                     token=TOKEN, secret=SECRET, timeout=5)
    check(HITS["target"] == 0 and "RedirectRefused" in r["notes"]["direct_propose_status"],
          "a redirect is never followed")
    run()
    leaked = [x for x in HITS["proxied"] if any(m in x for m in ("/tools/", "/api/v1/", "/healthz", "/health/full"))]
    check(leaked == [], f"the probe never uses an environment proxy ({leaked})")
finally:
    for k, val in saved.items():
        if val is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = val
P = importlib.reload(P)

print("\n-- legacy worker")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "legacy"
pending_before, audit_before = dict(T.GATE._pending), len(T.GATE.audit.recent(500))
r = run()
check(r["probes"]["direct_propose_status"] == 422 and r["probes"]["direct_confirm_status"] == 422,
      "legacy direct routes reject the empty body (422)")
check(dict(T.GATE._pending) == pending_before and len(T.GATE.audit.recent(500)) == audit_before,
      "legacy: pending proposals and audit exactly unchanged")
check(r["worker_mode"] == "not_proven" and r["secret_fingerprints_match"] is False, "legacy is never reported as bound")
check(r["probes"]["granted_confirm_chat_status"] == 403, "a grant to a legacy worker is refused (mode)")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"

print("\n-- literal loopback only, never echoed")
for bad in ("http://10.0.0.5:8080", "http://localhost:8080", "https://127.0.0.1:8080", "ftp://127.0.0.1:1",
            "http://u:SECRETPW@127.0.0.1:1", "http://127.0.0.1:1/path", "http://127.0.0.1:1/?x=1",
            "http://127.0.0.1", "http://[::ffff:127.0.0.1]:1", "http://example.com:80"):
    try:
        P.loopback_url(bad)
        check(False, f"refused {bad}")
    except P.ProbeError as e:
        check("SECRETPW" not in str(e) and bad not in str(e), f"refused {bad} without echoing it")
check(P.loopback_url("http://[::1]:8099") == "http://[::1]:8099" and P.loopback_url("http://127.0.0.1:8099/")
      == "http://127.0.0.1:8099", "literal IPv4/IPv6 loopback accepted")

print("\n-- the CLI: secure write, exit codes")
out_dir = Path(_tmp) / "validation"
out = out_dir / "tool-actor-activation-latest.json"
vf = Path(_tmp) / "VERSION"
vf.write_text(VERSION + "\n")
envf = Path(_tmp) / "modelrig.env"
envf.write_text("# comment\nKALIV_TOOL_ACTOR_SECRET=\"" + FIXTURE_KEY + "\"\nMODELRIG_WORKER_URL=" + WORKER
                + "\nKALIV_TOOL_ACTOR_GRANT_DB=" + LEDGER + "\n")
os.environ["MODELRIG_TOKEN"] = TOKEN
args = ["--backend-url", BACKEND, "--worker-url", WORKER, "--env-file", str(envf), "--expected-commit", HEAD,
        "--version-file", str(vf), "--out", str(out), "--timeout", "10"]
code = P.main(args)
written = json.loads(out.read_text())
check(code == 0 and written["schema"] == TA.ACTIVATION_SCHEMA and written["backend_worker_url_matches"] is True,
      "CLI exit 0, report written, backend's worker is the probed one")
check(not list(out_dir.glob("*.tmp")), "no temp file is left behind")
other_env = Path(_tmp) / "other.env"
other_env.write_text("KALIV_TOOL_ACTOR_SECRET=" + FIXTURE_KEY + "\nMODELRIG_WORKER_URL=http://127.0.0.1:1\n")
code = P.main([*args[:5], str(other_env), *args[6:]])
check(code == 1 and json.loads(out.read_text())["backend_worker_url_matches"] is False,
      "a backend configured for another worker: recorded false, exit 1")
check(P.main([*args[:7], "b" * 40, *args[8:]]) == 1, "CLI exit 1 when the live commit is not the expected one")
check(P.main(["--backend-url", "http://10.1.1.1:8080", "--env-file", str(envf), "--expected-commit", HEAD,
              "--version-file", str(vf), "--out", str(out)]) == 2, "CLI exit 2 on a non-loopback URL")
check(P.main([*args[:7], "main", *args[8:]]) == 2, "CLI exit 2 on an expected commit that is not a sha")
victim = Path(_tmp) / "victim.txt"
victim.write_text("keep")
link = out_dir / "linked.json"
link.symlink_to(victim)
check(P.main([*args[:-4], "--out", str(link), "--timeout", "10"]) == 2 and victim.read_text() == "keep",
      "refuses to write through a symlinked report path")
link_dir = Path(_tmp) / "linkdir"
link_dir.symlink_to(out_dir)
check(P.main([*args[:-4], "--out", str(link_dir / "x.json"), "--timeout", "10"]) == 2,
      "refuses a symlinked report directory")

print("\n-- #2542 P1.1: the REAL Go backend, two workers and a stale env file")
import subprocess  # noqa: E402

BIN = os.environ.get("MODELRIG_BIN", "/tmp/modelrig-server")
if not os.path.isfile(BIN):
    build = subprocess.run(["go", "build", "-o", BIN, "./cmd/modelrig-server"], cwd=ROOT / "backend",
                           capture_output=True, text=True, timeout=900)
    check(build.returncode == 0, f"the Go backend builds ({build.stderr[-300:]})")


def go_backend(mode: str, worker_url: str) -> tuple[subprocess.Popen, str, str]:
    port = free_port()
    data = os.path.join(_tmp, f"backend-{mode}-{port}.json")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KALIV_", "MODELRIG_"))}
    env.update(MODELRIG_HOST="127.0.0.1", MODELRIG_PORT=str(port), MODELRIG_DATA=data,
               MODELRIG_OLLAMA_URL="http://127.0.0.1:9", MODELRIG_WORKER_URL=worker_url,
               KALIV_TOOL_ACTOR_MODE=mode, KALIV_TOOL_ACTOR_SECRET=FIXTURE_KEY)
    proc = subprocess.Popen([BIN], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if P.get(base + "/healthz", 2)[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    _, started = P.post(base + "/api/v1/pair/start", b"{}", {}, 5)
    _, claimed = P.post(base + "/api/v1/pair/claim",
                        json.dumps({"device_name": "probe", "code": (started or {}).get("code")}).encode(), {}, 5)
    return proc, base, (claimed or {}).get("token", "")


proc, base, tok = go_backend("legacy", LEGACY)
try:
    stale_env = Path(_tmp) / "stale.env"  # claims the probed worker, the backend actually uses another one
    stale_env.write_text("KALIV_TOOL_ACTOR_SECRET=" + FIXTURE_KEY + "\nMODELRIG_WORKER_URL=" + WORKER
                         + "\nKALIV_TOOL_ACTOR_GRANT_DB=" + LEDGER + "\n")
    r = run(token=tok, backend=base)
    check(bool(tok) and r["probes"]["granted_confirm_chat_status"] == 409
          and r["reasons"]["granted_confirm_chat"] == "unknown_confirmation",
          f"real legacy backend -> legacy worker answers the same exact 409 ({r['probes']['granted_confirm_chat_status']})")
    check(r["backend_grant_correlated"] is False and r["backend_mode"] == "not_proven"
          and r["secret_fingerprints_match"] is False,
          f"...and the probe does NOT record it as bound ({r['correlation']})")
    os.environ["MODELRIG_TOKEN"] = tok
    code = P.main(["--backend-url", base, "--worker-url", WORKER, "--env-file", str(stale_env), "--expected-commit", HEAD,
                   "--version-file", str(vf), "--out", str(out), "--timeout", "10"])
    written = json.loads(out.read_text())
    check(code == 1 and written["backend_worker_url_matches"] is True and written["backend_mode"] == "not_proven"
          and written["backend_grant_correlated"] is False,
          "with a STALE env file that names the probed worker, the CLI still records not_proven and exits 1")
finally:
    proc.kill()
    proc.wait()
proc, base, tok = go_backend("bound", WORKER)
try:
    r = run(token=tok, backend=base)
    check(bool(tok) and r["backend_grant_correlated"] is True and r["backend_mode"] == "bound"
          and r["secret_fingerprints_match"] is True,
          f"real bound backend -> the probed bound worker: correlated and bound ({r['probes']}, {r['notes']})")
finally:
    proc.kill()
    proc.wait()

print("\n-- review 6295991503: a SECOND bound worker sharing the secret AND the ledger")
B_PORT = free_port()
worker_b = subprocess.Popen(
    [sys.executable, "-c", "import uvicorn; from app import main_impl as M; "
     f"uvicorn.run(M.app, host='127.0.0.1', port={B_PORT}, log_level='warning')"],
    cwd=str(ROOT / "worker"), env={**os.environ, "PYTHONPATH": str(ROOT / "worker")},
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
WORKER_B = f"http://127.0.0.1:{B_PORT}"
for _ in range(200):
    try:
        if P.get(WORKER_B + "/healthz", 2)[0] == 200:
            break
    except OSError:
        time.sleep(0.1)
proc, base, tok = go_backend("bound", WORKER_B)
try:
    r = run(token=tok, backend=base)
    check(bool(tok) and r["probes"]["granted_confirm_chat_status"] == 409
          and r["reasons"]["granted_confirm_chat"] == "unknown_confirmation",
          "the real bound backend -> worker B (same secret, same ledger) answers the exact 409")
    check(r["backend_grant_correlated"] is False and r["backend_mode"] == "not_proven"
          and "ANOTHER worker process" in r["notes"].get("backend_grant_correlated", ""),
          f"...but the probe of worker A tells the processes apart: NOT bound ({r['notes'].get('backend_grant_correlated')})")
finally:
    proc.kill()
    proc.wait()
    worker_b.kill()
    worker_b.wait()
os.environ["MODELRIG_TOKEN"] = TOKEN

_server.should_exit = True
print(f"\n===== TOOL ACTOR ACTIVATION PROBE: {'FAILED ' + str(FAILS) if FAILS else 'all passed'} =====")
sys.exit(1 if FAILS else 0)
