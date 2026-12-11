#!/usr/bin/env python3
"""Collect the rig evidence for ``KALIV_TOOL_ACTOR_MODE=bound`` (#2265, G01).

The readiness gate (``worker/app/tool_actor.py:assess_activation``) only says
yes to a recorded, version-bound activation report. This tool runs the probes
against a live backend and worker on literal loopback and writes it.

It writes evidence. It never decides and never acts:

- It changes no mode, secret or configuration, and starts nothing. Running it
  with meaning needs both processes in ``bound`` mode: Anders' test window.
- It never writes ``security_review`` or ``owner_go``.
- **Deterministic and side-effect free (#2542 review P2.3):** there is no model
  turn and no proposal. Every confirm is a ``deny`` of a confirmation id that
  does not exist, so nothing can be executed and nothing can leave the rig.

Probes, with what bound mode answers:

- ``direct_propose_status`` / ``direct_confirm_status``: ``{}`` straight to the
  worker's closed routes -> 403 (legacy rejects the body with 422, creating nothing);
- ``grantless_confirm_chat_status``: a deny without a grant -> 403 ``required``;
- ``granted_confirm_chat_status``: the same deny through the backend, which
  mints the grant -> exactly 409 "unknown or already-used confirmation": the
  worker accepted the backend's grant and reached the gate;
- ``local_grant_first_use_status`` / ``replayed_grant_status``: one grant
  minted here with the env-file secret, used twice -> exactly 409, then 403
  ``replayed``.

Identity is bound to evidence from outside this checkout: ``--expected-commit``
(from the release/build record) must equal both this checkout's HEAD and the
live worker's build commit. The backend reports only its compiled version; its
build identity is not exposed, which the report states. Topology: the backend's
configured ``MODELRIG_WORKER_URL`` must be the very loopback socket probed here.

**Correlation (#2542 review P1.1):** a 409 through the backend alone proves
nothing about WHICH worker answered -- a legacy backend forwarding to a legacy
worker answers the same 409. Every grant a worker consumes is recorded in its
replay ledger with a digest of the granted request id and the consuming worker
PROCESS (``tool_actor.INSTANCE``). The probe reads the ledger read-only (the env
file's ``KALIV_TOOL_ACTOR_GRANT_DB`` or its default under the data root):

- the grant minted HERE and sent to the probed worker names that worker's
  process (the probed instance);
- the backend call carries a fresh, unguessable request id; the backend binds
  its grant to it. Exactly one use must carry that request id, be a
  ``confirm``, and name the probed instance.

So other traffic (other request ids) cannot be mistaken for the backend's grant,
and a second worker sharing the ledger and the secret is told apart by its
process. Only then is ``backend_grant_correlated`` true, and only then are
``backend_mode`` and ``secret_fingerprints_match`` recorded.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as _dt
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import tempfile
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
WORKER_URL_ENV = "MODELRIG_WORKER_URL"
LEDGER_ENV = "KALIV_TOOL_ACTOR_GRANT_DB"
LEDGER_DEFAULT = "./kaliv-tool-actor-grants.db"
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
    """http on a LITERAL numeric loopback address and a port, nothing else (#2542 review).

    No host names (``localhost`` is resolved by someone else at connect time), no
    path, user info, query or fragment. Errors never echo the value: a mistyped URL
    can carry credentials.
    """
    try:
        parsed = urllib.parse.urlsplit(value)
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        raise ProbeError("URL is malformed (not echoed)") from None
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
        raise ProbeError("URL must be http://<loopback ip>:<port> (not echoed)")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or port is None:
        raise ProbeError("URL must be http://<loopback ip>:<port> with no path (not echoed)")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise ProbeError("URL host must be a literal loopback IP, not a name (not echoed)") from None
    if not ip.is_loopback or (ip.version == 6 and ip.ipv4_mapped is not None):
        raise ProbeError("URL host is not a loopback IP (not echoed)")
    netloc = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
    return f"http://{netloc}"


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


def ledger_path_for(env: dict[str, str]) -> str | None:
    """The replay ledger the worker resolves from this env file, without creating anything."""
    explicit = env.get(LEDGER_ENV)
    if explicit:
        return explicit
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
    from app import paths as _paths  # noqa: PLC0415 - the worker's own resolution rule
    keys = [k for k in env if k.startswith(("MODELRIG_", "KALIV_"))]
    saved = {k: os.environ.get(k) for k in keys}
    try:
        os.environ.update({k: env[k] for k in keys})
        return _paths.peek_resolve(LEDGER_DEFAULT, env=LEDGER_ENV)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def ledger_uses(path: str | None) -> dict[str, tuple[str, str | None, str | None]] | None:
    """{nonce digest: (action, request digest, instance)} read-only; None if it cannot be
    read or predates the evidence columns (a worker too old to correlate)."""
    if not path or not os.path.isfile(path):
        return None
    import sqlite3  # noqa: PLC0415
    try:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as c:
            return {row[0]: (row[1], row[2], row[3]) for row in
                    c.execute("SELECT nonce_sha256, action, request_sha256, instance FROM uses")}
    except sqlite3.Error:
        return None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def nonce_digest(grant: str) -> str | None:
    try:
        payload = grant.split(".", 1)[0]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return hashlib.sha256(claims["nonce"].encode("utf-8")).hexdigest()
    except (ValueError, KeyError, TypeError):
        return None


def run_probes(*, backend: str, worker: str, token: str | None, secret: bytes | None,
               timeout: float, now=time.time, ledger: str | None = None) -> dict:
    """Six deterministic probes. No model turn, no proposal, nothing executed (#2542 P2.3):
    every confirm is a ``deny`` of a confirmation id that does not exist."""
    probes: dict[str, int | None] = {}
    reasons: dict[str, str | None] = {"granted_confirm_chat": None, "replayed_grant": None,
                                      "local_grant_first_use": None, "grantless_confirm_chat": None}
    notes: dict[str, str] = {}

    def unknown_deny() -> bytes:
        return _body({"confirmation_id": "activation-probe-" + secrets.token_hex(16), "decision": "deny"})

    def is_unknown(status: int | None, answer: dict | None) -> bool:
        return status == 409 and (answer or {}).get("detail") == UNKNOWN_CONFIRMATION

    def attempt(name, fn):
        try:
            return fn()
        except (OSError, urllib.error.URLError) as exc:
            notes[name] = f"could not run: {type(exc).__name__}"
            return None, None

    st, _ = attempt("direct_propose_status", lambda: post(worker + "/tools/propose", b"{}", {}, timeout))
    probes["direct_propose_status"] = st
    st, _ = attempt("direct_confirm_status", lambda: post(worker + "/tools/confirm", b"{}", {}, timeout))
    probes["direct_confirm_status"] = st
    st, ans = attempt("grantless_confirm_chat_status",
                      lambda: post(worker + "/tools/confirm/chat", unknown_deny(), {}, timeout))
    probes["grantless_confirm_chat_status"] = st
    reasons["grantless_confirm_chat"] = (ans or {}).get("reason") if st == 403 else None

    probes["local_grant_first_use_status"] = None
    probes["replayed_grant_status"] = None
    local_digest = None
    if secret is None:
        notes["replayed_grant_status"] = f"not run: {SECRET_ENV} is not available"
    else:
        deny = unknown_deny()
        rid = "activation-probe-" + secrets.token_hex(8)
        grant = mint_grant(secret, device_id="activation-probe", action="confirm", request_id=rid,
                           method="POST", path="/tools/confirm/chat", query="", body=deny, now=now())
        headers = {GRANT_HEADER: grant, "X-Request-ID": rid}
        local_digest = nonce_digest(grant)
        st, ans = attempt("local_grant_first_use_status",
                          lambda: post(worker + "/tools/confirm/chat", deny, headers, timeout))
        probes["local_grant_first_use_status"] = st
        if is_unknown(st, ans):
            reasons["local_grant_first_use"] = "unknown_confirmation"
            st2, ans2 = attempt("replayed_grant_status",
                                lambda: post(worker + "/tools/confirm/chat", deny, headers, timeout))
            probes["replayed_grant_status"] = st2
            reasons["replayed_grant"] = (ans2 or {}).get("reason") if st2 == 403 else None
        else:
            notes["replayed_grant_status"] = (
                f"not run: the first use answered {st}, not exactly 409 unknown confirmation")

    # The ledger is the probed worker's only if the grant minted HERE, used on the
    # worker probed HERE, was consumed into it.
    correlation = {"ledger_readable": False, "probed_worker_writes_ledger": False,
                   "backend_grant_consumed_by_probed_worker": False}
    before = ledger_uses(ledger)
    correlation["ledger_readable"] = before is not None
    probed_instance = None
    local_row = before.get(local_digest) if (before is not None and local_digest is not None) else None
    if before is None:
        notes["backend_grant_correlated"] = ("the probed worker's replay ledger could not be read "
                                             "(or has no request/instance evidence)")
    elif local_row and local_row[0] == "confirm" and local_row[1] == _sha(rid) and local_row[2]:
        correlation["probed_worker_writes_ledger"] = True
        probed_instance = local_row[2]
    else:
        notes["backend_grant_correlated"] = ("the locally minted grant is not in the ledger with its request "
                                             "and a worker instance: not the probed worker's")

    # Through the backend: the backend mints a grant, the worker must accept it and
    # reach the gate, which answers the unknown id with 409. A legacy backend in front
    # of a legacy worker answers the same 409, so the 409 alone proves nothing; the
    # backend's grant must show up as exactly one new use in the probed worker's ledger.
    probes["granted_confirm_chat_status"] = None
    if not token:
        notes["granted_confirm_chat_status"] = f"not run: {TOKEN_ENV} is not set"
    else:
        backend_rid = "activation-probe-" + secrets.token_hex(16)  # unguessable: only this call carries it
        st, ans = attempt("granted_confirm_chat_status", lambda: post(
            backend + "/api/v1/tools/confirm", unknown_deny(), {"Authorization": "Bearer " + token,
                                                                "X-Request-ID": backend_rid}, timeout))
        probes["granted_confirm_chat_status"] = st
        if is_unknown(st, ans):
            reasons["granted_confirm_chat"] = "unknown_confirmation"
        after = ledger_uses(ledger)
        if probed_instance and after is not None:
            mine = [row for row in after.values() if row[1] == _sha(backend_rid)]
            if len(mine) == 1 and mine[0][0] == "confirm" and mine[0][2] == probed_instance:
                correlation["backend_grant_consumed_by_probed_worker"] = True
            elif len(mine) == 1:
                notes["backend_grant_correlated"] = (
                    "the backend's grant was consumed by ANOTHER worker process sharing the ledger")
            else:
                notes["backend_grant_correlated"] = (
                    f"{len(mine)} uses carry the backend call's request id, expected exactly 1 on the probed worker")

    observed: dict = {"backend_version": None, "worker_commit_sha": None}
    try:
        st, health = get(backend + "/healthz", timeout)
        if st == 200 and isinstance((health or {}).get("version"), str):
            observed["backend_version"] = health["version"]
    except (OSError, urllib.error.URLError) as exc:
        notes["backend_version"] = f"could not read: {type(exc).__name__}"
    try:
        st, full = get(worker + "/health/full", timeout)
        build = (full or {}).get("build") if st == 200 else None
        sha = build.get("commit_sha") if isinstance(build, dict) else None
        if isinstance(sha, str):
            observed["worker_commit_sha"] = sha
    except (OSError, urllib.error.URLError) as exc:
        notes["worker_commit_sha"] = f"could not read: {type(exc).__name__}"

    direct_closed = probes["direct_propose_status"] == 403 and probes["direct_confirm_status"] == 403
    backend_accepted = reasons["granted_confirm_chat"] == "unknown_confirmation"
    local_accepted = reasons["local_grant_first_use"] == "unknown_confirmation"
    correlated = bool(correlation["probed_worker_writes_ledger"]
                      and correlation["backend_grant_consumed_by_probed_worker"])
    return {
        "probes": probes, "reasons": reasons, "notes": notes, "observed": observed,
        "correlation": correlation, "backend_grant_correlated": correlated,
        # Read off the probes and the probed worker's ledger, never off configuration.
        "worker_mode": "bound" if direct_closed else "not_proven",
        "backend_mode": "bound" if direct_closed and backend_accepted and correlated else "not_proven",
        "secret_fingerprints_match": bool(direct_closed and backend_accepted and local_accepted and correlated),
    }


def checkout_commit(root: Path) -> str | None:
    """HEAD of the checkout the probe runs from; None if git cannot say."""
    import subprocess  # noqa: PLC0415
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                             text=True, timeout=20, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out if SHA_RE.fullmatch(out) else None


SHA_RE = re.compile(r"[0-9a-f]{40}")


def build_report(result: dict, *, version: str, secret: bytes | None, collected_at: str,
                 expected_commit: str | None, checkout_sha: str | None,
                 backend_worker_url_matches: bool) -> dict:
    report = {
        "schema": ACTIVATION_SCHEMA,
        "version": version,
        "collected_at": collected_at,
        "collected_by": "scripts/tool_actor_activation_probe.py",
        "expected_commit_sha": expected_commit,
        "checkout_commit_sha": checkout_sha,
        **result["observed"],
        "backend_build_identity": "not_exposed: the backend reports only its compiled version",
        "backend_worker_url_matches": backend_worker_url_matches,
        "backend_mode": result["backend_mode"],
        "worker_mode": result["worker_mode"],
        "backend_grant_correlated": result["backend_grant_correlated"],
        "grant_correlation": result["correlation"],
        "secret_fingerprints_match": result["secret_fingerprints_match"],
        "secret_fingerprint": fingerprint(secret) if secret is not None else None,
        "probes": result["probes"],
        "probe_reasons": result["reasons"],
        "probe_notes": result["notes"],
    }
    for field in HUMAN_FIELDS:
        assert field not in report  # never written by this tool
    return report


def write_report(out: Path, report: dict) -> None:
    """Exclusive, unpredictable temp file in the target directory, then an atomic
    replace (#2542 review): never through a symlink, never a fixed .tmp name."""
    parent = out.parent
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or out.is_symlink():
        raise ProbeError("refusing to write through a symlink")
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".tool-actor-activation-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, out)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--backend-url", default="http://127.0.0.1:8080")
    ap.add_argument("--worker-url", default="http://127.0.0.1:8099")
    ap.add_argument("--env-file", type=Path, required=True,
                    help=f"the env file the rig runs with: {SECRET_ENV} and {WORKER_URL_ENV} are read from it")
    ap.add_argument("--expected-commit", required=True,
                    help="40-hex commit from the release/build evidence, NOT from this checkout")
    ap.add_argument("--version-file", type=Path, default=Path("VERSION"))
    ap.add_argument("--out", type=Path, default=Path("validation/tool-actor-activation-latest.json"))
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args(argv)
    try:
        backend = loopback_url(args.backend_url)
        worker = loopback_url(args.worker_url)
        if not SHA_RE.fullmatch(args.expected_commit):
            raise ProbeError("--expected-commit must be a 40-hex lowercase commit")
        version = args.version_file.read_text(encoding="utf-8").strip()
        if not version:
            raise ProbeError("the version file is empty")
        env = read_env_file(args.env_file)
        raw = env.get(SECRET_ENV)
        secret = raw.encode("utf-8") if raw else None
        if secret is not None and not 32 <= len(secret) <= 4096:
            raise ProbeError(f"{SECRET_ENV} must be 32-4096 bytes")
        # Which worker the backend talks to: its configured URL must be the very
        # loopback socket probed here (one listener per address and port).
        try:
            backend_worker = loopback_url(env.get(WORKER_URL_ENV, "http://127.0.0.1:8099"))
        except ProbeError:
            backend_worker = None
    except (OSError, ProbeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    result = run_probes(backend=backend, worker=worker, token=os.environ.get(TOKEN_ENV) or None,
                        secret=secret, timeout=args.timeout, ledger=ledger_path_for(env))
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = build_report(result, version=version, secret=secret, collected_at=stamp,
                          expected_commit=args.expected_commit,
                          checkout_sha=checkout_commit(Path(__file__).resolve().parents[1]),
                          backend_worker_url_matches=backend_worker == worker)
    try:
        write_report(args.out, report)
    except (OSError, ProbeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    print(json.dumps({key: report[key] for key in (
        "version", "expected_commit_sha", "checkout_commit_sha", "worker_commit_sha", "backend_version",
        "backend_worker_url_matches", "backend_mode", "worker_mode", "secret_fingerprints_match",
        "backend_grant_correlated", "grant_correlation",
        "probes", "probe_reasons", "probe_notes")}, indent=2, sort_keys=True))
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
