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


def post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, dict | None]:
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - loopback only
            status, raw = resp.status, resp.read(1 << 20)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(1 << 20)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = None
    return status, parsed if isinstance(parsed, dict) else None


def _body(value: dict) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def run_probes(*, backend: str, worker: str, token: str | None, secret: bytes | None,
               prompt: str, model: str | None, timeout: float, now=time.time) -> dict:
    probes: dict[str, int | None] = {}
    notes: dict[str, str] = {}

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
        chat = {"message": prompt}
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
                deny = _body({"confirmation_id": card["confirmation_id"], "decision": "deny"})
                probes["granted_confirm_chat_status"] = post(
                    backend + "/api/v1/tools/confirm", deny, auth, timeout)[0]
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
            first_use = post(worker + "/tools/confirm/chat", deny_unknown, headers, timeout)[0]
            if first_use == 403:
                notes["replayed_grant_status"] = (
                    "not run: the worker refused the first use (403), so its secret is not "
                    f"the {SECRET_ENV} given here, or it is not bound")
            else:
                probes["replayed_grant_status"] = post(
                    worker + "/tools/confirm/chat", deny_unknown, headers, timeout)[0]
        except (OSError, urllib.error.URLError) as exc:
            notes["replayed_grant_status"] = f"could not run: {type(exc).__name__}"

    direct_closed = probes["direct_propose_status"] == 403 and probes["direct_confirm_status"] == 403
    backend_accepted = probes["granted_confirm_chat_status"] == 200
    local_accepted = first_use is not None and first_use != 403
    return {
        "probes": probes,
        "notes": notes,
        "first_use_of_local_grant_status": first_use,
        # Read off the probes, never off configuration: only a bound worker
        # closes the direct routes, and only a bound backend sends a grant the
        # bound worker accepts.
        "worker_mode": "bound" if direct_closed else "not_proven",
        "backend_mode": "bound" if direct_closed and backend_accepted else "not_proven",
        "secret_fingerprints_match": bool(direct_closed and backend_accepted and local_accepted),
    }


def build_report(result: dict, *, version: str, secret: bytes | None, collected_at: str) -> dict:
    report = {
        "schema": ACTIVATION_SCHEMA,
        "version": version,
        "collected_at": collected_at,
        "collected_by": "scripts/tool_actor_activation_probe.py",
        "backend_mode": result["backend_mode"],
        "worker_mode": result["worker_mode"],
        "secret_fingerprints_match": result["secret_fingerprints_match"],
        "secret_fingerprint": fingerprint(secret) if secret is not None else None,
        "probes": result["probes"],
        "probe_notes": result["notes"],
        "first_use_of_local_grant_status": result["first_use_of_local_grant_status"],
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
    report = build_report(result, version=version, secret=secret, collected_at=stamp)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, args.out)
    # The console gets the verdict-relevant part only; the fingerprint stays in the file.
    print(json.dumps({key: report[key] for key in ("version", "backend_mode", "worker_mode",
                                                    "secret_fingerprints_match", "probes", "probe_notes")},
                     indent=2, sort_keys=True))
    print(f"\nwritten: {args.out}\nsecurity_review and owner_go are not set by this tool; "
          "the readiness gate stays NO until a human records them.", file=sys.stderr)
    expected = {"direct_propose_status": 403, "direct_confirm_status": 403,
                "grantless_confirm_chat_status": 403, "granted_confirm_chat_status": 200,
                "replayed_grant_status": 403}
    ok = all(report["probes"].get(k) == v for k, v in expected.items()) \
        and report["secret_fingerprints_match"] is True
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
