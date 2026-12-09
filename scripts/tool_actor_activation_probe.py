#!/usr/bin/env python3
"""Collect the rig evidence for ``KALIV_TOOL_ACTOR_MODE=bound`` (#2265, G01).

The readiness gate (``worker/app/tool_actor.py:assess_activation``) only says
yes to a recorded, version-bound activation report. Until now nothing produced
that report. This tool runs the five probes against a live backend and worker
on loopback and writes it.

It writes evidence. It never decides:

- It changes no mode, no secret and no configuration, and starts nothing.
  Running it with meaning needs both processes already in ``bound`` mode,
  which is Anders' decision for a test window.
- It never writes ``security_review`` or ``owner_go``. Those are human acts.
  Without them the gate stays NO, whatever the probes say.

Every probe is non-destructive:

- ``direct_propose_status`` / ``direct_confirm_status``: POST ``{}`` straight to
  the worker's ``/tools/propose`` and ``/tools/confirm``. Bound mode closes
  them (403). Legacy mode rejects the empty body (422): no proposal is made.
- ``grantless_confirm_chat_status``: a ``deny`` straight to the worker's
  ``/tools/confirm/chat`` without a grant (403 in bound mode).
- ``granted_confirm_chat_status``: through the backend with the device token,
  the model is asked for a note; the card it returns is answered ``deny``.
  Nothing executes. 200 means the backend minted a grant the worker accepted:
  both sides bound, with the same secret.
- ``replayed_grant_status``: a grant minted here with the secret from the
  environment is sent to the worker twice for a ``deny`` of an unknown id. The
  first use is accepted (409, unknown id), the second must be 403 (replayed).

A probe that cannot run is recorded as ``null`` with its reason; it is never
guessed. ``secret_fingerprints_match`` is true only when the backend-granted
deny returned 200 (the worker accepted the backend's grant) and the locally
minted grant was accepted too (the worker's secret is the one in the
environment).
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True

ACTIVATION_SCHEMA = "kaliv-tool-actor-activation/v1"
GRANT_SCHEMA = "kaliv-tool-actor-grant/v1"
GRANT_HEADER = "X-Kaliv-Tool-Actor-Grant"
SECRET_ENV = "KALIV_TOOL_ACTOR_SECRET"
TOKEN_ENV = "MODELRIG_TOKEN"
FINGERPRINT_DOMAIN = b"kaliv-tool-actor-secret-fingerprint/v1\x00"
DEFAULT_PROMPT = "Tilføj en note med teksten 'aktiveringsprobe'. Brug note_append."
HUMAN_FIELDS = ("security_review", "owner_go")


class ProbeError(Exception):
    pass


class RedirectRefused(OSError):
    """A loopback endpoint answered with a redirect. Never followed (#2542 P1.1)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefused(f"refused to follow a {code} redirect")


# No proxy from the environment and no redirects: what was validated as loopback
# is the only place a token or a grant can go (#2542 P1.1).
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def loopback_url(value: str) -> str:
    """Only http(s) on a loopback host: this tool never talks to anything else."""
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ProbeError(f"not an http(s) URL: {value!r}")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ProbeError(f"URL must be scheme://host:port only: {value!r}")
    host = parsed.hostname
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise ProbeError(f"not a loopback host: {host!r}")
        except ValueError as exc:
            raise ProbeError(f"not a loopback host: {host!r}") from exc
    return value.rstrip("/")


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines as in modelrig.env; comments and blanks skipped."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def fingerprint(secret: bytes) -> str:
    """A domain-separated digest prefix: names the secret, never reveals it."""
    return hashlib.sha256(FINGERPRINT_DOMAIN + secret).hexdigest()[:16]


def mint_grant(secret: bytes, *, device_id: str, action: str, request_id: str, method: str,
               path: str, query: str, body: bytes, now: float, lifetime: int = 30,
               nonce: bytes | None = None) -> str:
    """A grant exactly as the backend issues it (tool_actor_grants.go)."""
    claims = {
        "schema": GRANT_SCHEMA, "nonce": _b64(nonce or secrets.token_bytes(32)),
        "device_id": device_id, "action": action, "request_id": request_id,
        "method": method, "path": path, "query": query,
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "issued_at": int(now), "expires_at": int(now) + lifetime,
    }
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret, GRANT_SCHEMA.encode("ascii") + b"\x00" + payload.encode("ascii"),
                   hashlib.sha256).digest()
    return payload + "." + _b64(sig)


def request(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> tuple[int, dict | None]:
    method = "GET" if body is None else "POST"
    extra = {} if body is None else {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=body, method=method, headers={**extra, **headers})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:  # loopback only, no proxy, no redirect
            status, raw = resp.status, resp.read(1 << 20)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(1 << 20)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = None
    return status, parsed if isinstance(parsed, dict) else None


def post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, dict | None]:
    return request(url, body, headers, timeout)


def get(url: str, timeout: float) -> tuple[int, dict | None]:
    return request(url, None, {}, timeout)


UNKNOWN_CONFIRMATION = "unknown or already-used confirmation"


def _body(value: dict) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def run_probes(*, backend: str, worker: str, token: str | None, secret: bytes | None,
               prompt: str, model: str | None, timeout: float, now=time.time) -> dict:
    probes: dict[str, int | None] = {}
    notes: dict[str, str] = {}
    reasons: dict[str, str | None] = {"replayed_grant": None, "local_grant_first_use": None}
    observed: dict = {"backend_version": None, "worker_commit_sha": None,
                      "backend_routes_to_probed_worker": False, "model_probe_executed_tools": None,
                      "model_probe_other_audit": None}

    # Which code answers on each port (#2542 P2.2): the report binds these, not a file.
    # The backend reports its compiled version; the worker its commit (build
    # identity). The worker's own "version" string is not maintained, so it is not used.
    try:
        status, health = get(backend + "/healthz", timeout)
        if status == 200 and health and isinstance(health.get("version"), str):
            observed["backend_version"] = health["version"]
        else:
            notes["backend_version"] = f"backend /healthz answered {status} without a version"
    except (OSError, urllib.error.URLError) as exc:
        notes["backend_version"] = f"could not read: {type(exc).__name__}"
    try:
        status, full = get(worker + "/health/full", timeout)
        build = (full or {}).get("build") if status == 200 else None
        sha = build.get("commit_sha") if isinstance(build, dict) else None
        if isinstance(sha, str):
            observed["worker_commit_sha"] = sha
        else:
            notes["worker_commit_sha"] = f"worker /health/full answered {status} without build.commit_sha"
    except (OSError, urllib.error.URLError) as exc:
        notes["worker_commit_sha"] = f"could not read: {type(exc).__name__}"

    def attempt(name, fn):
        try:
            probes[name] = fn()
        except (OSError, urllib.error.URLError) as exc:
            probes[name] = None
            notes[name] = f"could not run: {type(exc).__name__}"

    attempt("direct_propose_status", lambda: post(worker + "/tools/propose", b"{}", {}, timeout)[0])
    attempt("direct_confirm_status", lambda: post(worker + "/tools/confirm", b"{}", {}, timeout)[0])
    deny_unknown = _body({"confirmation_id": "activation-probe-" + secrets.token_hex(8),
                          "decision": "deny"})
    attempt("grantless_confirm_chat_status",
            lambda: post(worker + "/tools/confirm/chat", deny_unknown, {}, timeout)[0])

    # Through the backend: a real card, answered "deny". Nothing executes.
    probes["granted_confirm_chat_status"] = None
    if not token:
        notes["granted_confirm_chat_status"] = f"not run: {TOKEN_ENV} is not set"
    else:
        auth = {"Authorization": "Bearer " + token}
        conversation = "activation-probe-" + secrets.token_hex(8)
        # Local model only: no cloud fields are ever sent, so nothing leaves the rig.
        chat = {"message": prompt, "conversation_id": conversation}
        if model:
            chat["model"] = model
        try:
            status, card = post(backend + "/api/v1/tools/chat", _body(chat), auth, timeout)
            if status != 200 or not card or card.get("status") != "confirmation_required" \
                    or not isinstance(card.get("confirmation_id"), str):
                notes["granted_confirm_chat_status"] = (
                    f"not run: the turn returned {status} without a confirmation card "
                    "(the model did not propose a write; run again)")
            else:
                cid = card["confirmation_id"]
                deny = _body({"confirmation_id": cid, "decision": "deny"})
                probes["granted_confirm_chat_status"] = post(
                    backend + "/api/v1/tools/confirm", deny, auth, timeout)[0]
                # The probed worker's own audit (#2542 P2.2/P2.3): the denial must be
                # THERE (the backend talks to this worker) and nothing may have run
                # under the probe's conversation, read tools included.
                status, audit = get(worker + "/tools/audit?limit=500", timeout)
                rows = [r for r in (audit or {}).get("entries", [])
                        if isinstance(r, dict) and r.get("conversation_id") == conversation]
                if status != 200:
                    notes["audit"] = f"worker audit answered {status}"
                else:
                    observed["backend_routes_to_probed_worker"] = any(
                        r.get("confirmation_id") == cid and r.get("outcome") == "denied" for r in rows)
                    observed["model_probe_executed_tools"] = sorted(
                        str(r.get("tool")) for r in rows if r.get("outcome") == "executed")
                    observed["model_probe_other_audit"] = sorted(
                        f"{r.get('tool')}:{r.get('outcome')}" for r in rows
                        if r.get("outcome") != "executed"
                        and not (r.get("confirmation_id") == cid and r.get("outcome") == "denied"))
        except (OSError, urllib.error.URLError) as exc:
            notes["granted_confirm_chat_status"] = f"could not run: {type(exc).__name__}"

    # Replay: one locally minted grant, used twice on the worker.
    probes["replayed_grant_status"] = None
    first_use: int | None = None
    if secret is None:
        notes["replayed_grant_status"] = f"not run: {SECRET_ENV} is not available"
    else:
        rid = "activation-probe-" + secrets.token_hex(8)
        grant = mint_grant(secret, device_id="activation-probe", action="confirm", request_id=rid,
                           method="POST", path="/tools/confirm/chat", query="",
                           body=deny_unknown, now=now())
        headers = {GRANT_HEADER: grant, "X-Request-ID": rid}
        try:
            first_use, first_body = post(worker + "/tools/confirm/chat", deny_unknown, headers, timeout)
            # Only an exact 409 "unknown confirmation" proves the grant passed the
            # boundary and reached the gate (#2542 P2.1); anything else is not evidence.
            if first_use == 409 and UNKNOWN_CONFIRMATION in str((first_body or {}).get("detail", "")):
                reasons["local_grant_first_use"] = "unknown_confirmation"
                second, second_body = post(worker + "/tools/confirm/chat", deny_unknown, headers, timeout)
                probes["replayed_grant_status"] = second
                reasons["replayed_grant"] = (second_body or {}).get("reason") if second == 403 else None
            else:
                notes["replayed_grant_status"] = (
                    f"not run: the first use answered {first_use}, not 409 unknown confirmation; "
                    f"the worker's secret is not the {SECRET_ENV} given here, or it is not bound")
        except (OSError, urllib.error.URLError) as exc:
            notes["replayed_grant_status"] = f"could not run: {type(exc).__name__}"

    probes["local_grant_first_use_status"] = first_use
    direct_closed = probes["direct_propose_status"] == 403 and probes["direct_confirm_status"] == 403
    backend_accepted = (probes["granted_confirm_chat_status"] == 200
                        and observed["backend_routes_to_probed_worker"] is True)
    local_accepted = reasons["local_grant_first_use"] == "unknown_confirmation"
    return {
        "probes": probes,
        "notes": notes,
        "reasons": reasons,
        "observed": observed,
        # Read off the probes, never off configuration: only a bound worker
        # closes the direct routes, and only a bound backend sends a grant the
        # bound worker accepts.
        "worker_mode": "bound" if direct_closed else "not_proven",
        "backend_mode": "bound" if direct_closed and backend_accepted else "not_proven",
        "secret_fingerprints_match": bool(direct_closed and backend_accepted and local_accepted),
    }


def checkout_commit(root: Path) -> str | None:
    """HEAD of the checkout the probe runs from; None if git cannot say."""
    import subprocess  # noqa: PLC0415
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                             text=True, timeout=20, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out if len(out) == 40 and all(c in "0123456789abcdef" for c in out) else None


def build_report(result: dict, *, version: str, secret: bytes | None, collected_at: str,
                 checkout_sha: str | None = None) -> dict:
    report = {
        "schema": ACTIVATION_SCHEMA,
        "version": version,
        "checkout_commit_sha": checkout_sha,
        "collected_at": collected_at,
        "collected_by": "scripts/tool_actor_activation_probe.py",
        "backend_mode": result["backend_mode"],
        "worker_mode": result["worker_mode"],
        "secret_fingerprints_match": result["secret_fingerprints_match"],
        "secret_fingerprint": fingerprint(secret) if secret is not None else None,
        "probes": result["probes"],
        "probe_reasons": result["reasons"],
        "probe_notes": result["notes"],
        **result["observed"],
        "version_source": ("version and checkout_commit_sha: this checkout; backend_version: live backend "
                           "/healthz; worker_commit_sha: live worker /health/full build identity"),
    }
    for field in HUMAN_FIELDS:
        assert field not in report  # never written by this tool
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--backend-url", default="http://127.0.0.1:8080")
    ap.add_argument("--worker-url", default="http://127.0.0.1:8099")
    ap.add_argument("--env-file", type=Path,
                    help=f"read {SECRET_ENV} from this file (e.g. C:\\Rig\\ModelRig\\modelrig.env)")
    ap.add_argument("--version-file", type=Path, default=Path("VERSION"))
    ap.add_argument("--out", type=Path, default=Path("validation/tool-actor-activation-latest.json"))
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--model")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args(argv)
    try:
        backend = loopback_url(args.backend_url)
        worker = loopback_url(args.worker_url)
        version = args.version_file.read_text(encoding="utf-8").strip()
        if not version:
            raise ProbeError(f"{args.version_file} is empty")
        raw = os.environ.get(SECRET_ENV)
        if args.env_file is not None:
            raw = read_env_file(args.env_file).get(SECRET_ENV, raw)
        secret = raw.encode("utf-8") if raw else None
        if secret is not None and not 32 <= len(secret) <= 4096:
            raise ProbeError(f"{SECRET_ENV} must be 32-4096 bytes")
        if args.out.exists() and args.out.is_symlink():
            raise ProbeError(f"refusing to write through a symlink: {args.out}")
    except (OSError, ProbeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    result = run_probes(backend=backend, worker=worker, token=os.environ.get(TOKEN_ENV) or None,
                        secret=secret, prompt=args.prompt, model=args.model, timeout=args.timeout)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = build_report(result, version=version, secret=secret, collected_at=stamp,
                          checkout_sha=checkout_commit(Path(__file__).resolve().parents[1]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, args.out)
    # The console gets the verdict-relevant part only; the fingerprint stays in the file.
    print(json.dumps({key: report[key] for key in ("version", "backend_version", "checkout_commit_sha",
                                                    "worker_commit_sha",
                                                    "backend_mode", "worker_mode", "secret_fingerprints_match",
                                                    "backend_routes_to_probed_worker", "model_probe_executed_tools",
                                                    "probes", "probe_reasons", "probe_notes")},
                     indent=2, sort_keys=True))
    print(f"\nwritten: {args.out}\nsecurity_review and owner_go are not set by this tool; "
          "the readiness gate stays NO until a human records them.", file=sys.stderr)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
    from app.tool_actor import assess_activation  # noqa: PLC0415 - the gate's own rules
    blockers = [b for b in assess_activation(report, current_version=version)["blockers"]
                if not any(b.startswith(f) for f in HUMAN_FIELDS)]
    for b in blockers:
        print("probe blocker: " + b, file=sys.stderr)
    return 0 if not blockers else 1


if __name__ == "__main__":
    sys.exit(main())
