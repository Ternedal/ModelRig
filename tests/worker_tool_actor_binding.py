"""Actor-bound tool confirmations (P0 #2265, slice 1).

Acceptance from the master roadmap's P0 row: authorization, replay, revocation
(expiry) and audit, plus policy-version binding and the direct-call bypass.

  * Grant verification: a valid grant yields its device; every bound field
    (signature, path, method, query, body, request id, action, time) is
    enforced; a nonce is consumed once, also across a restart (durable ledger).
  * Gate: in bound mode only the device that received a proposal may answer
    it, a wrong device does NOT consume it, internal (in-process) proposals
    stay internal, the tool's policy at proposal time is bound, and the audit
    names the actor. Legacy mode is unchanged.
  * HTTP boundary: in bound mode the direct /tools/propose and /tools/confirm
    are closed, /tools/confirm/chat without a grant is refused, and with a
    grant the verified device reaches the gate.
  * Cross-language vector: the signature over a fixed payload equals the one
    backend/internal/httpapi/tool_actor_grants_test.go pins.

Run: PYTHONPATH=worker python3 tests/worker_tool_actor_binding.py
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="kaliv-tool-actor-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")
os.environ["KALIV_TOOLS_STATE"] = os.path.join(_tmp, "tools-state.json")
os.environ["KALIV_TOOL_ACTOR_GRANT_DB"] = os.path.join(_tmp, "grants.db")
os.environ["KALIV_TOOLS_ENABLED"] = "1"
os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)

from app import tool_actor as TA  # noqa: E402
from app import tools as T  # noqa: E402

SECRET = b"k" * 40
passed = failed = 0


def check(cond, name):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


def raises(fn, needle=""):
    try:
        fn()
    except (TA.ToolActorError, T.ToolDenied) as e:
        return needle in str(e)
    return False


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def mint(*, device="dev-A", action="confirm", request_id="rid-1", method="POST",
         path="/tools/confirm/chat", query="", body=b"{}", iat=1000.0, exp=1030.0,
         nonce=None, key=SECRET, schema=TA.GRANT_SCHEMA, extra=None, drop=None):
    """Mint a grant exactly like issueToolActorGrant (Go)."""
    claims = {
        "schema": schema, "nonce": nonce or b64(os.urandom(32)), "device_id": device,
        "action": action, "request_id": request_id, "method": method, "path": path,
        "query": query, "body_sha256": hashlib.sha256(body).hexdigest(),
        "issued_at": int(iat), "expires_at": int(exp),
    }
    if extra:
        claims.update(extra)
    if drop:
        claims.pop(drop)
    payload = b64(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(key, TA.GRANT_SCHEMA.encode() + b"\x00" + payload.encode(), hashlib.sha256).digest()
    return payload + "." + b64(sig)


def verifier(now=1010.0, ledger=None):
    return TA.Verifier(SECRET, ledger or TA.ReplayLedger(os.path.join(_tmp, f"l{os.urandom(4).hex()}.db")),
                       clock=lambda: now)


def verify(v, token, *, path="/tools/confirm/chat", method="POST", query="", body=b"{}", rid="rid-1"):
    return v.verify(token=token, method=method, path=path, query=query,
                    body_sha256=hashlib.sha256(body).hexdigest(), request_id=rid)


# ---------------------------------------------------------------------------
print("\n-- cross-language vector (pinned in tool_actor_grants_test.go)")
VECTOR_PAYLOAD = "eyJzY2hlbWEiOiJrYWxpdi10b29sLWFjdG9yLWdyYW50L3YxIn0"
VECTOR_SIG = b64(hmac.new(b"0123456789abcdef0123456789abcdef",
                          TA.GRANT_SCHEMA.encode() + b"\x00" + VECTOR_PAYLOAD.encode(),
                          hashlib.sha256).digest())
check(VECTOR_SIG == "mSYCCFTLN-0x3FYKq3t6cQb0p9KzCUudV0tBW6XeJhc",
      "HMAC domain and encoding match the Go issuer's vector")

print("\n-- grant verification")
v = verifier()
actor = verify(v, mint())
check(actor.principal == "device:dev-A" and actor.action == "confirm", "a valid grant yields its device and action")
check(raises(lambda: verify(verifier(), mint(key=b"x" * 40)), "signature"), "a grant signed with another key is refused")
tok = mint()
p, s = tok.split(".")
check(raises(lambda: verify(verifier(), p + "." + s[:-2] + ("AA" if not s.endswith("AA") else "BB"))),
      "a tampered signature is refused")
check(raises(lambda: verify(verifier(), mint(), path="/tools/chat"), "path mismatch"), "path is bound")
check(raises(lambda: verify(verifier(), mint(), method="PUT"), "method mismatch"), "method is bound")
check(raises(lambda: verify(verifier(), mint(), query="x=1"), "query mismatch"), "query is bound")
check(raises(lambda: verify(verifier(), mint(), body=b'{"confirmation_id":"other"}'), "body mismatch"),
      "body is bound: a grant for one confirmation can not answer another")
check(raises(lambda: verify(verifier(), mint(), rid="rid-2"), "request mismatch"), "request id is bound")
check(raises(lambda: verify(verifier(), mint(action="propose")), "action mismatch"),
      "a propose grant can not confirm")
check(raises(lambda: verify(verifier(), mint(path="/tools/chat", action="confirm"), path="/tools/chat"),
             "action mismatch"), "a confirm grant can not run a chat turn")
check(raises(lambda: verify(verifier(now=1031.0), mint()), "expired"), "an expired grant is refused (revocation by time)")
check(raises(lambda: verify(verifier(now=900.0), mint()), "future"), "a future-dated grant is refused")
check(raises(lambda: verify(verifier(), mint(exp=1500.0)), "lifetime"), "an overlong lifetime is refused")
check(raises(lambda: verify(verifier(), mint(schema="other/v1")), "schema is invalid"),
      "a grant naming another schema is refused")
check(raises(lambda: verify(verifier(), mint(drop="nonce")), "shape"), "a grant missing a claim is refused")
check(raises(lambda: verify(verifier(), mint(extra={"admin": True})), "shape"), "a grant with an extra claim is refused")
check(raises(lambda: verify(verifier(), ""), "required"), "no grant is refused")

print("\n-- replay")
ledger_path = os.path.join(_tmp, "replay.db")
v1 = verifier(ledger=TA.ReplayLedger(ledger_path))
nonce = b64(os.urandom(32))
verify(v1, mint(nonce=nonce))
check(raises(lambda: verify(v1, mint(nonce=nonce)), "already been used"), "the same nonce is refused the second time")
v2 = verifier(ledger=TA.ReplayLedger(ledger_path))   # a worker restart
check(raises(lambda: verify(v2, mint(nonce=nonce)), "already been used"),
      "the ledger is durable: a restart does not reopen the replay window")

# ---------------------------------------------------------------------------
print("\n-- #2508 review: an expired proposal keeps its own actor in the audit")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"
sweep = T.ToolGate(audit=T.AuditLog(os.path.join(_tmp, "sweep-audit.db")), state_file=None)
sweep.enabled = True
by_a = sweep.propose_as("device:A", "note_append", {"text": "glemt"}, "conv-sweep-a")["confirmation_id"]
internal = sweep.propose("note_append", {"text": "intern"}, "conv-sweep-i")["confirmation_id"]
for cid in (by_a, internal):
    sweep._pending[cid].expires_at = 0.0  # both proposals are now stale
sweep.propose_as("device:B", "note_append", {"text": "udløser oprydning"}, "conv-sweep-b")
expired = {r["confirmation_id"]: r for r in sweep.audit.recent(20) if r["outcome"] == "expired"}
check(by_a in expired and expired[by_a]["actor"] == "device:A",
      "an expired proposal is attributed to its proposer, not to the request that swept it")
check(internal in expired and expired[internal]["actor"] is None,
      "an expired actorless (in-process) proposal stays actorless")
check(not any(r["actor"] == "device:B" and r["outcome"] == "expired" for r in sweep.audit.recent(20)),
      "the sweeping actor appears on no expiry row")
sweep.audit.record(tool="note_append", args={}, risk="write", outcome="probe", actor=None)
token = T._ACTOR.set("device:C")
try:
    sweep.audit.record(tool="note_append", args={}, risk="write", outcome="probe-ctx")
    sweep.audit.record(tool="note_append", args={}, risk="write", outcome="probe-none", actor=None)
finally:
    T._ACTOR.reset(token)
rows = {r["outcome"]: r for r in sweep.audit.recent(20)}
check(rows["probe-ctx"]["actor"] == "device:C", "an omitted actor is taken from the gate call")
check(rows["probe-none"]["actor"] is None, "an explicit None is recorded as no actor, not filled in")
os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)

# ---------------------------------------------------------------------------
print("\n-- gate: bound mode")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"
gate = T.ToolGate(audit=T.AuditLog(os.path.join(_tmp, "gate-audit.db")), state_file=None)
gate.enabled = True
res = gate.propose_as("device:A", "note_append", {"text": "hej"}, "conv-1")
cid = res.get("confirmation_id")
check(res.get("status") == "confirmation_required" and cid, "a write from device A waits for confirmation")
check(raises(lambda: gate.confirm(cid, "approve", "device:B"), "another actor"), "device B can not approve A's proposal")
check(cid in gate._pending, "B's attempt did not consume A's proposal")
check(raises(lambda: gate.confirm(cid, "deny", "device:B"), "another actor"), "device B can not deny it either")
check(raises(lambda: gate.confirm(cid, "approve", None), "another actor"), "an actor-less call can not answer a device's proposal")
out = gate.confirm(cid, "approve", "device:A")
check(out.get("status") == "executed", "device A approves its own proposal")
check(raises(lambda: gate.confirm(cid, "approve", "device:A"), "already-used"), "a used confirmation is refused (replay)")

internal = gate.propose("note_append", {"text": "intern"}, "conv-2")
check(raises(lambda: gate.confirm(internal["confirmation_id"], "approve", "device:A"), "another actor"),
      "a device can not answer an internal (in-process) proposal")
check(gate.confirm(internal["confirmation_id"], "approve").get("status") == "executed",
      "in-process callers (Agent 3) still propose and confirm with no actor")

rows = gate.audit.recent(20)
check(any(r["outcome"] == "executed" and r["actor"] == "device:A" for r in rows), "the audit names the approving actor")
check(any(r["outcome"] == "blocked" and r["actor"] == "device:B"
          and "another actor" in (r["result_summary"] or "") for r in rows),
      "the refused attempt is audited with the device that tried")

print("\n-- gate: policy binding")
res = gate.propose_as("device:A", "note_append", {"text": "politik"}, "conv-3")
original = T.REGISTRY["note_append"]
try:
    T.REGISTRY["note_append"] = dataclasses.replace(original, params={**original.params, "extra": {"type": "string"}})
    check(raises(lambda: gate.confirm(res["confirmation_id"], "approve", "device:A"), "policy changed"),
          "a changed parameter schema voids the approval")
finally:
    T.REGISTRY["note_append"] = original
res = gate.propose_as("device:A", "note_append", {"text": "politik2"}, "conv-4")
try:
    T.REGISTRY["note_append"] = dataclasses.replace(original, description=original.description + " (ny tekst)")
    check(gate.confirm(res["confirmation_id"], "approve", "device:A").get("status") == "executed",
          "a changed description alone (prose for the model) does not")
finally:
    T.REGISTRY["note_append"] = original
check(T.policy_fingerprint(original) != T.policy_fingerprint(dataclasses.replace(original, risk="read")),
      "risk is part of the policy fingerprint")

print("\n-- gate: legacy mode is unchanged")
os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)
res = gate.propose_as("device:A", "note_append", {"text": "legacy"}, "conv-5")
check(gate.confirm(res["confirmation_id"], "approve", "device:B").get("status") == "executed",
      "legacy: any authenticated caller may answer, as before")
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bund"   # typo
check(TA.bound(), "a malformed mode counts as bound: fail closed")
os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)

print("\n-- gate: other modules' wrappers of propose/_execute stay compatible")
# desktop_screenshot_tool and desktop_action_preview_tool wrap ToolGate.propose and
# ToolGate._execute with FIXED signatures. Binding the actor through a new
# parameter broke every tool turn once they were installed; it travels inside the
# gate instead. Install both wrappers and prove an actor-bound turn still works.
from app import desktop_action_preview_tool as _dap  # noqa: E402
from app import desktop_screenshot_tool as _dst  # noqa: E402
_dst._install_gate_extension(T)
_dap._install_gate_extensions(T)
os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"
wrapped = T.ToolGate(audit=T.AuditLog(os.path.join(_tmp, "wrapped-audit.db")), state_file=None)
wrapped.enabled = True
res = wrapped.propose_as("device:W", "note_append", {"text": "indpakket"}, "conv-w")
check(res.get("status") == "confirmation_required", "propose_as works with the desktop wrappers installed")
check(raises(lambda: wrapped.confirm(res["confirmation_id"], "approve", "device:X"), "another actor"),
      "the binding holds through the wrappers")
check(wrapped.confirm(res["confirmation_id"], "approve", "device:W").get("status") == "executed",
      "the right actor executes through the wrapped _execute")
check(any(r["outcome"] == "executed" and r["actor"] == "device:W" for r in wrapped.audit.recent(10)),
      "the audit still names the actor through the wrappers")
# A wrapper's OWN audit row (written inside the gate call without an actor
# argument) names the actor too: the audit takes it from the gate.
inner = {}
orig_exec = T.ToolGate._execute


def recording_execute(self, tool, args, conv, cid, origin="local"):
    self.audit.record(tool=tool.name, args={}, risk=tool.risk, outcome="wrapper-note",
                      conversation_id=conv, confirmation_id=cid, origin=origin)
    return orig_exec(self, tool, args, conv, cid, origin)


T.ToolGate._execute = recording_execute
try:
    res = wrapped.propose_as("device:W", "note_append", {"text": "egen række"}, "conv-w2")
    wrapped.confirm(res["confirmation_id"], "approve", "device:W")
    check(any(r["outcome"] == "wrapper-note" and r["actor"] == "device:W" for r in wrapped.audit.recent(10)),
          "a wrapper's own audit row names the actor without passing it")
finally:
    T.ToolGate._execute = orig_exec
wrapped.set_enabled(False, "note_append")
check(raises(lambda: wrapped.propose_as("device:W", "note_append", {"text": "slukket"}, "conv-w3"), "disabled"),
      "a refused proposal is refused")
check(any(r["outcome"] == "blocked" and r["actor"] == "device:W" and r["conversation_id"] == "conv-w3"
          for r in wrapped.audit.recent(10)), "and its audit row names the actor that proposed it")
wrapped.set_enabled(True, "note_append")
check(T.AuditLog.record is not None and T._ACTOR.get() is None, "no actor leaks out of a gate call")
os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)

# ---------------------------------------------------------------------------
print("\n-- #2508 P2.1: malformed tokens are refusals, never other exceptions")
v = verifier()
good = mint()
for label, token in [
    ("non-ASCII in payload", good.split(".")[0][:-1] + "\u00e9." + good.split(".")[1]),
    ("non-ASCII in signature", good.split(".")[0] + "." + good.split(".")[1][:-1] + "\u00e9"),
    ("non-ASCII only", "\u00e9\u00e9.\u00e9"),
    ("payload not base64url", "a+b." + good.split(".")[1]),
]:
    try:
        verify(v, token)
        outcome = "accepted"
    except TA.ToolActorError:
        outcome = "refused"
    except Exception as exc:  # noqa: BLE001 - the regression under test
        outcome = type(exc).__name__
    check(outcome == "refused", f"{label}: ToolActorError ({outcome})")

# ---------------------------------------------------------------------------
print("\n-- #2508 P2.2: clock rollback can not reopen a replay window")
rb_path = os.path.join(_tmp, "rollback.db")
clock_now = [1000.0]
rb = TA.Verifier(SECRET, TA.ReplayLedger(rb_path), clock=lambda: clock_now[0])
first = mint(iat=1000, exp=1030)
check(verify(rb, first).principal == "device:dev-A", "a fresh grant is accepted at t=1000")
clock_now[0] = 1200.0
later = mint(iat=1200, exp=1230)
verify(rb, later)  # this consume prunes `first` (expired relative to 1200)
clock_now[0] = 1010.0  # the wall clock is set back
check(raises(lambda: verify(rb, first), "behind the ledger clock"),
      "after rollback a pruned grant is still refused (judged against the high-water mark)")
restarted = TA.Verifier(SECRET, TA.ReplayLedger(rb_path), clock=lambda: clock_now[0])
check(raises(lambda: verify(restarted, first), "behind the ledger clock"),
      "the high-water mark survives a worker restart")
fresh_after_rollback = mint(iat=1010, exp=1040)
check(raises(lambda: verify(restarted, fresh_after_rollback), "behind the ledger clock"),
      "while the clock is behind the mark, every grant fails closed")
clock_now[0] = 1201.0
check(verify(restarted, mint(iat=1201, exp=1231)).principal == "device:dev-A",
      "once the clock passes the mark again, grants work")
try:
    verify(restarted, first)
    reason = None
except TA.ToolActorError as exc:
    reason = exc.reason
check(reason == "expired", "an old grant is expired by the real clock again")

# ---------------------------------------------------------------------------
print("\n-- #2508 P2.3: coordinated-mode activation gate (fail closed)")
good_report = {
    "schema": TA.ACTIVATION_SCHEMA, "version": "9.9.9",
    "backend_mode": "bound", "worker_mode": "bound", "secret_fingerprints_match": True,
    "probes": {"direct_propose_status": 403, "direct_confirm_status": 403,
               "grantless_confirm_chat_status": 403, "granted_confirm_chat_status": 409,
               "local_grant_first_use_status": 409, "replayed_grant_status": 403},
    "probe_reasons": {"granted_confirm_chat": "unknown_confirmation", "local_grant_first_use": "unknown_confirmation",
                      "grantless_confirm_chat": "required", "replayed_grant": "replayed"},
    "backend_version": "9.9.9", "expected_commit_sha": "a" * 40,
    "worker_commit_sha": "a" * 40, "checkout_commit_sha": "a" * 40, "backend_worker_url_matches": True,
    "backend_grant_correlated": True,
    "security_review": "https://example.invalid/review", "owner_go": "Anders 2026-12-03",
}
check(TA.assess_activation(good_report, current_version="9.9.9")["ready"] is True,
      "a complete, version-bound report opens the gate")
check(TA.assess_activation(None, current_version="9.9.9")["ready"] is False, "no report: closed")


def variant(**changes):
    r = json.loads(json.dumps(good_report))
    for key, value in changes.items():
        if key == "probe_reasons":
            r[key] = value
        elif key.startswith("probe_"):
            r["probes"][key[6:]] = value
        elif value is None:
            r.pop(key)
        else:
            r[key] = value
    return TA.assess_activation(r, current_version="9.9.9")["ready"]


for label, changes in [
    ("worker legacy (the mismatch itself)", {"worker_mode": "legacy"}),
    ("backend legacy", {"backend_mode": "legacy"}),
    ("other version", {"version": "9.9.8"}),
    ("secrets differ", {"secret_fingerprints_match": False}),
    ("secrets unknown", {"secret_fingerprints_match": "true"}),
    ("direct propose open", {"probe_direct_propose_status": 200}),
    ("direct confirm open", {"probe_direct_confirm_status": 200}),
    ("grantless chat open", {"probe_grantless_confirm_chat_status": 200}),
    ("granted chat refused", {"probe_granted_confirm_chat_status": 403}),
    ("replay accepted", {"probe_replayed_grant_status": 200}),
    ("probe as boolean", {"probe_direct_propose_status": True}),
    ("granted chat 200 (a real card was used)", {"probe_granted_confirm_chat_status": 200}),
    ("first use of the local grant not 409", {"probe_local_grant_first_use_status": 500}),
    ("first use missing", {"probe_local_grant_first_use_status": None}),
    ("granted reason missing", {"probe_reasons": {"local_grant_first_use": "unknown_confirmation",
                                                  "grantless_confirm_chat": "required", "replayed_grant": "replayed"}}),
    ("second use refused for another reason", {"probe_reasons": {"granted_confirm_chat": "unknown_confirmation",
                                                                 "local_grant_first_use": "unknown_confirmation",
                                                                 "grantless_confirm_chat": "required",
                                                                 "replayed_grant": "signature"}}),
    ("grantless refused for another reason", {"probe_reasons": {"granted_confirm_chat": "unknown_confirmation",
                                                                "local_grant_first_use": "unknown_confirmation",
                                                                "grantless_confirm_chat": "mode", "replayed_grant": "replayed"}}),
    ("backend runs another version", {"backend_version": "9.9.8"}),
    ("no expected commit from evidence", {"expected_commit_sha": None}),
    ("expected commit not a sha", {"expected_commit_sha": "main"}),
    ("worker runs another commit", {"worker_commit_sha": "b" * 40}),
    ("checkout is another commit", {"checkout_commit_sha": "b" * 40}),
    ("worker and checkout agree but not with the evidence", {"worker_commit_sha": "b" * 40, "checkout_commit_sha": "b" * 40}),
    ("backend grant not seen on the probed worker (#2542 P1.1)", {"backend_grant_correlated": False}),
    ("backend talks to another worker", {"backend_worker_url_matches": False}),
    ("no security review", {"security_review": None}),
    ("blank owner go", {"owner_go": "  "}),
    ("unknown schema", {"schema": "x/v2"}),
]:
    check(variant(**changes) is False, f"activation gate stays closed: {label}")

# ---------------------------------------------------------------------------
print("\n-- HTTP boundary (bound mode)")
try:
    from fastapi.testclient import TestClient
except Exception as e:  # pragma: no cover - environment without httpx
    print(f"  SKIP: TestClient unavailable ({e})")
    TestClient = None
if TestClient is not None:
    from app import main_impl as M
    os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"
    os.environ["KALIV_TOOL_ACTOR_SECRET"] = SECRET.decode()
    TA.reset_for_tests()
    seen = {}

    def fake_confirm(cid, decision, actor=None):
        seen["actor"] = actor
        return {"status": "denied", "tool": "note_append"}

    real_confirm, real_enabled = T.GATE.confirm, T.GATE.enabled
    T.GATE.confirm = fake_confirm
    T.GATE.enabled = True
    client = TestClient(M.app, client=("127.0.0.1", 5555))
    try:
        r = client.post("/tools/confirm", json={"confirmation_id": "x", "decision": "approve"})
        check(r.status_code == 403 and "closed" in r.text, "direct /tools/confirm is closed in bound mode")
        r = client.post("/tools/propose", json={"tool": "note_append", "args": {"text": "x"}})
        check(r.status_code == 403, "direct /tools/propose is closed in bound mode")
        body = json.dumps({"confirmation_id": "c1", "decision": "deny"}).encode()
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h"})
        check(r.status_code == 403 and "required" in r.text, "confirm/chat without a grant is refused")
        import time as _time
        now = _time.time()
        tok = mint(device="dev-H", request_id="rid-h", body=body, iat=now, exp=now + 30)
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: tok})
        check(r.status_code == 200 and seen.get("actor") == "device:dev-H",
              "with a valid grant the verified device reaches the gate")
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: tok})
        check(r.status_code == 403 and "already been used" in r.text, "the same grant can not be replayed over HTTP")
        other = json.dumps({"confirmation_id": "c2", "decision": "approve"}).encode()
        tok2 = mint(device="dev-H", request_id="rid-h", body=body, iat=now, exp=now + 30)
        r = client.post("/tools/confirm/chat", content=other,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: tok2})
        check(r.status_code == 403 and r.json().get("reason") == "binding",
              "a grant for one body can not carry another confirmation")
        check(r.json().get("detail") == TA.REFUSALS["binding"],
              "a refusal carries only the fixed text for its reason (CodeQL #66)")
        # #2508 P2.1: a non-ASCII grant is a controlled refusal, not a 500.
        payload_part = tok2.split(".")[0]
        hostile = (payload_part[:-1] + "\u00e9." + tok2.split(".")[1]).encode("latin-1")
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: hostile})
        check(r.status_code == 403 and r.json().get("reason") == "invalid",
              "a non-ASCII grant header is refused with 403, not a 500")
        real_verify = TA.Verifier.verify

        def exploding_verify(self, **_kw):
            raise RuntimeError("internal detail /secret/path")

        TA.Verifier.verify = exploding_verify
        try:
            r = client.post("/tools/confirm/chat", content=body,
                            headers={"content-type": "application/json", "x-request-id": "rid-h",
                                     TA.GRANT_HEADER: tok2})
        finally:
            TA.Verifier.verify = real_verify
        check(r.status_code == 403 and "secret" not in r.text and r.json().get("reason") == "invalid",
              "an unexpected verification error is a refusal that leaks nothing")
        os.environ.pop("KALIV_TOOL_ACTOR_SECRET")
        TA.reset_for_tests()
        tok3 = mint(device="dev-H", request_id="rid-h", body=body, iat=now, exp=now + 30)
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: tok3})
        check(r.status_code == 503, "bound mode without a secret fails closed (503)")
        os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)
        seen.clear()
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json"})
        check(r.status_code == 200 and seen.get("actor") is None, "legacy mode: the route is unchanged")
        # #2508 P2.3: backend bound, worker legacy -> the grant is refused, the
        # call does not silently run unbound.
        seen.clear()
        tok4 = mint(device="dev-H", request_id="rid-h", body=body, iat=now, exp=now + 30)
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h",
                                 TA.GRANT_HEADER: tok4})
        check(r.status_code == 403 and r.json().get("reason") == "mode" and "actor" not in seen,
              "mode mismatch (grant sent to a legacy worker) fails closed")
        os.environ["KALIV_TOOL_ACTOR_MODE"] = "bound"
        os.environ["KALIV_TOOL_ACTOR_SECRET"] = SECRET.decode()
        TA.reset_for_tests()
        seen.clear()
        r = client.post("/tools/confirm/chat", content=body,
                        headers={"content-type": "application/json", "x-request-id": "rid-h"})
        check(r.status_code == 403 and r.json().get("reason") == "required" and "actor" not in seen,
              "mode mismatch (legacy backend, bound worker) fails closed")
    finally:
        T.GATE.confirm, T.GATE.enabled = real_confirm, real_enabled
        os.environ.pop("KALIV_TOOL_ACTOR_MODE", None)
        TA.reset_for_tests()

print("\n-- #2542 review: each use records its request digest and the consuming worker process")
import sqlite3  # noqa: E402

_old = os.path.join(tempfile.mkdtemp(prefix="kaliv-old-ledger-"), "grants.db")
with sqlite3.connect(_old) as _c:  # a ledger written before the evidence columns existed
    _c.execute("CREATE TABLE uses (nonce_sha256 TEXT PRIMARY KEY, action TEXT NOT NULL, consumed_at REAL NOT NULL,"
               " expires_at REAL NOT NULL)")
    _c.execute("INSERT INTO uses VALUES ('old', 'confirm', 1.0, 9e9)")
_led = TA.ReplayLedger(_old)
_led.consume("n" * 43, "confirm", 1000.0, 1100.0, request_id="req-1")
with sqlite3.connect(_old) as _c:
    _rows = {r[0]: r[1:] for r in _c.execute("SELECT nonce_sha256, request_sha256, instance FROM uses")}
_new = hashlib.sha256(("n" * 43).encode()).hexdigest()
check(_rows.get(_new) == (hashlib.sha256(b"req-1").hexdigest(), TA.INSTANCE),
      "an older ledger gains the columns in place; a new use names its request digest and this process")
check(_rows.get("old") == (None, None), "older uses are kept as they were (no evidence invented)")
try:
    _led.consume("n" * 43, "confirm", 1001.0, 1100.0, request_id="req-2")
    check(False, "replay is still refused after the migration")
except TA.ToolActorError as _exc:
    check(_exc.reason == "replayed", "replay is still refused after the migration")

_race = sqlite3.connect(_old)
try:
    # The race, made deterministic: PRAGMA says the column is missing, but another
    # process adds it before this ALTER runs.
    class _Racing:
        def __init__(self, inner):
            self.inner = inner
            self.first = True
        def execute(self, sql, *a):
            if sql.startswith("PRAGMA table_info") and self.first:
                self.first = False  # the stale view before the other process's ALTER
                return iter([(0, "nonce_sha256")])
            return self.inner.execute(sql, *a)
    TA._add_column(_Racing(_race), "uses", "instance")  # already exists in the real table
    check(True, "a concurrent migration that lost the race (duplicate column) is success, not a startup error")
except Exception as _exc:  # noqa: BLE001
    check(False, f"a concurrent migration that lost the race (duplicate column) is success ({_exc!r})")
finally:
    _race.close()


class _Failing:
    """Any OTHER schema error must still stop the ledger from opening."""

    def execute(self, sql, *a):
        if sql.startswith("PRAGMA table_info"):
            return iter([(0, "nonce_sha256")])
        raise sqlite3.OperationalError("database is locked")


try:
    TA._add_column(_Failing(), "uses", "instance")
    check(False, "any other OperationalError during migration still propagates")
except sqlite3.OperationalError as _exc:
    check("locked" in str(_exc), "any other OperationalError during migration still propagates")


class _Lying:
    """'duplicate column' claimed, but the column is still not there afterwards."""

    def execute(self, sql, *a):
        if sql.startswith("PRAGMA table_info"):
            return iter([(0, "nonce_sha256")])
        raise sqlite3.OperationalError("duplicate column name: instance")


try:
    TA._add_column(_Lying(), "uses", "instance")
    check(False, "a 'duplicate column' error is trusted only if the schema then shows the column")
except sqlite3.OperationalError:
    check(True, "a 'duplicate column' error is trusted only if the schema then shows the column")

print(f"\n===== TOOL ACTOR BINDING: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
