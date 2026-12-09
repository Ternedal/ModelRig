"""Actor-bound tool confirmations (P0 #2265, slice 1).

The worker has no authentication of its own: it is reachable on loopback only,
so any local process could call ``/tools/confirm`` directly, and a pending
confirmation was not bound to the device that received the proposal.

In ``bound`` mode (``KALIV_TOOL_ACTOR_MODE=bound``) every tool turn and every
confirmation must carry a backend-minted HMAC grant (``X-Kaliv-Tool-Actor-Grant``,
see backend/internal/httpapi/tool_actor_grants.go). The grant is short-lived and
bound to the paired device, the action (propose/confirm), request id, method,
path, raw query and body digest. Each nonce is consumed once in a durable
ledger, so a restart does not reopen a replay window. The verified device
becomes the pending confirmation's actor, and only that actor may answer it.

``legacy`` (the default) changes nothing for callers without a grant.
Independent of this module, the gate binds each confirmation to the tool's
policy at proposal time.

Mode coordination (#2508 P2.3): backend and worker must both be ``bound``.
Protection against a local process calling the worker directly exists ONLY
when the worker itself is in bound mode; a bound backend in front of a legacy
worker protects nothing. A mismatch therefore fails closed in both directions:
a legacy worker refuses any request that carries a grant (reason ``mode``)
instead of silently running it unbound, and a bound worker refuses a request
without one (reason ``required``). Neither side downgrades.

Clock assumption (#2508 P2.2): see :class:`ReplayLedger`. A clock rollback is
refused until the clock passes the ledger's high-water mark again.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths as _paths

MODE_ENV = "KALIV_TOOL_ACTOR_MODE"
SECRET_ENV = "KALIV_TOOL_ACTOR_SECRET"
LEDGER_ENV = "KALIV_TOOL_ACTOR_GRANT_DB"
GRANT_HEADER = "X-Kaliv-Tool-Actor-Grant"
GRANT_SCHEMA = "kaliv-tool-actor-grant/v1"
REQUEST_MAX_BYTES = 2 << 20
_DOMAIN = GRANT_SCHEMA.encode("ascii") + b"\x00"
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_KEYS = {"schema", "nonce", "device_id", "action", "request_id", "method", "path",
         "query", "body_sha256", "issued_at", "expires_at"}

#: Worker paths a grant may authorize, and the action each one is.
GRANTED_PATHS = {
    "/tools/chat": "propose",
    "/tools/chat/stream": "propose",
    "/tools/confirm/chat": "confirm",
}
#: Direct gate endpoints the backend never calls. In bound mode they are closed:
#: they would let a local process propose or confirm without any actor.
CLOSED_IN_BOUND_MODE = {"/tools/propose", "/tools/confirm"}

Clock = Callable[[], float]


class ToolActorError(Exception):
    """A grant is missing, malformed, mismatched, expired or replayed.

    ``reason`` is a short code from :data:`REFUSALS`. The HTTP boundary answers
    with the fixed text for that code only -- never the exception message -- so
    a refusal can not echo request data or internals back to the caller.
    """

    def __init__(self, message: str, reason: str = "invalid"):
        super().__init__(message)
        self.reason = reason if reason in REFUSALS else "invalid"


#: The only refusal texts the worker boundary ever sends.
REFUSALS = {
    "required": "tool actor grant is required",
    "invalid": "tool actor grant is invalid",
    "binding": "tool actor grant does not match this request",
    "expired": "tool actor grant is expired or not yet valid",
    "replayed": "tool actor grant has already been used",
    "clock": "tool actor grant refused: the clock is behind the replay ledger",
    "unavailable": "tool actor authorization is unavailable",
    "mode": "tool actor grant presented to a worker in legacy mode",
}


def refusal(exc: ToolActorError) -> str:
    """Fixed text for ``exc``'s reason code (never the exception message)."""
    return REFUSALS.get(getattr(exc, "reason", "invalid"), REFUSALS["invalid"])


def mode(value: str | None = None) -> str:
    raw = os.getenv(MODE_ENV, "") if value is None else value
    if raw == "":
        return "legacy"
    if raw.strip() != raw or raw not in {"legacy", "bound"}:
        raise ToolActorError(f"{MODE_ENV} must be legacy or bound")
    return raw


def bound() -> bool:
    """True in bound mode. A malformed mode is treated as bound: fail closed."""
    try:
        return mode() == "bound"
    except ToolActorError:
        return True


def secret(value: str | bytes | None = None) -> bytes:
    raw: str | bytes = os.getenv(SECRET_ENV, "") if value is None else value
    data = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    if len(data) < 32 or len(data) > 4_096:
        raise ToolActorError(f"{SECRET_ENV} must contain 32-4096 bytes", "unavailable")
    return data


def ledger_path() -> str:
    return _paths.resolve("./kaliv-tool-actor-grants.db", env=LEDGER_ENV)


def _segment(value: Any, maximum: int, label: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > maximum or not _SEGMENT_RE.fullmatch(value):
        raise ToolActorError(f"tool actor grant {label} is malformed")
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as exc:
        raise ToolActorError(f"tool actor grant {label} is malformed") from exc
    if not hmac.compare_digest(base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii"), value):
        raise ToolActorError(f"tool actor grant {label} is not canonical")
    return decoded


def _text(name: str, value: Any, maximum: int, allow_empty: bool = False) -> str:
    if (not isinstance(value, str) or (not allow_empty and not value) or value != value.strip()
            or len(value) > maximum or any(c in value for c in "\x00\r\n")):
        raise ToolActorError(f"tool actor grant {name} is invalid")
    return value


def _timestamp(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value) or value < 0:
        raise ToolActorError(f"tool actor grant {name} is invalid")
    return float(value)


def _claims(payload: bytes) -> dict[str, Any]:
    duplicates: list[str] = []

    def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                duplicates.append(k)
            out[k] = v
        return out

    try:
        value = json.loads(payload.decode("utf-8"), object_pairs_hook=hook)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ToolActorError("tool actor grant payload is invalid") from exc
    if duplicates or not isinstance(value, dict) or set(value) != _KEYS:
        raise ToolActorError("tool actor grant payload shape is invalid")
    return value


class ReplayLedger:
    """Each nonce is consumed once, durably (survives a worker restart).

    Clock assumption: consumed nonces are pruned once they expire, which is
    only safe if time never runs backwards. The ledger therefore keeps the
    highest wall-clock time it has ever used (persisted, so it survives a
    restart) and judges expiry and pruning against that high-water mark, not
    the raw clock. After a clock rollback, a pruned grant is still expired
    relative to the mark, and every grant is refused (reason ``clock``) until
    the real clock passes the mark again: rollback fails closed, never open.
    Deleting the ledger file discards the mark and the consumed set together;
    it is protected state, like the grant secret.
    """

    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as c:
            c.execute("CREATE TABLE IF NOT EXISTS uses (nonce_sha256 TEXT PRIMARY KEY,"
                      " action TEXT NOT NULL, consumed_at REAL NOT NULL, expires_at REAL NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY CHECK (id = 1),"
                      " high_water REAL NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        return c

    def consume(self, nonce: str, action: str, now: float, expires_at: float) -> None:
        digest = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
        with self._lock:
            c = self._connect()
            try:
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT high_water FROM clock WHERE id = 1").fetchone()
                high_water = max(now, float(row[0])) if row else now
                if expires_at <= high_water:
                    c.execute("ROLLBACK")
                    raise ToolActorError("tool actor grant is behind the ledger clock", "clock")
                c.execute("INSERT INTO clock(id, high_water) VALUES (1, ?) "
                          "ON CONFLICT(id) DO UPDATE SET high_water = excluded.high_water",
                          (high_water,))
                c.execute("DELETE FROM uses WHERE expires_at <= ?", (high_water,))
                try:
                    c.execute("INSERT INTO uses VALUES (?,?,?,?)", (digest, action, now, expires_at))
                except sqlite3.IntegrityError as exc:
                    c.execute("ROLLBACK")
                    raise ToolActorError("tool actor grant has already been used", "replayed") from exc
                c.execute("COMMIT")
            except sqlite3.Error as exc:
                raise ToolActorError("tool actor grant could not be recorded durably", "unavailable") from exc
            finally:
                c.close()


@dataclass(frozen=True)
class Actor:
    """The verified principal behind one request."""
    principal: str          # "device:<id>"
    action: str             # propose | confirm
    request_id: str


class Verifier:
    def __init__(self, key: bytes, ledger: ReplayLedger, clock: Clock = time.time):
        self._key = secret(key)
        self._ledger = ledger
        self._clock = clock

    @classmethod
    def from_environment(cls, clock: Clock = time.time) -> Verifier:
        return cls(secret(), ReplayLedger(ledger_path()), clock)

    def verify(self, *, token: str, method: str, path: str, query: str,
               body_sha256: str, request_id: str) -> Actor:
        if not isinstance(token, str) or not token:
            raise ToolActorError("tool actor grant is required", "required")
        # Header values arrive latin-1 decoded, so a token can hold any code
        # point. Refuse non-ASCII before anything encodes it: an encode error
        # outside ToolActorError would surface as a 500, not a refusal.
        if len(token) > 8_192 or token != token.strip() or not token.isascii():
            raise ToolActorError("tool actor grant is malformed")
        parts = token.split(".")
        if len(parts) != 2:
            raise ToolActorError("tool actor grant is malformed")
        payload_part, signature_part = parts
        # Both segments are validated (base64url, canonical) before the MAC.
        payload = _segment(payload_part, 6_144, "payload")
        signature = _segment(signature_part, 128, "signature")
        expected = hmac.new(self._key, _DOMAIN + payload_part.encode("ascii"), hashlib.sha256).digest()
        if len(signature) != len(expected) or not hmac.compare_digest(expected, signature):
            raise ToolActorError("tool actor grant signature is invalid")
        claims = _claims(payload)
        if claims["schema"] != GRANT_SCHEMA:
            raise ToolActorError("tool actor grant schema is invalid")
        nonce = _text("nonce", claims["nonce"], 128)
        if len(_segment(nonce, 128, "nonce")) != 32:
            raise ToolActorError("tool actor grant nonce is invalid")
        device_id = _text("device id", claims["device_id"], 200)
        granted_request = _text("request id", claims["request_id"], 200)
        granted_method = _text("method", claims["method"], 16)
        granted_path = _text("path", claims["path"], 1_000)
        granted_query = _text("query", claims["query"], 4_096, allow_empty=True)
        granted_body = _text("body sha256", claims["body_sha256"], 64)
        if not _SHA256_RE.fullmatch(granted_body):
            raise ToolActorError("tool actor grant body digest is invalid")
        if granted_method != method.upper():
            raise ToolActorError("tool actor grant method mismatch", "binding")
        if granted_path != path:
            raise ToolActorError("tool actor grant path mismatch", "binding")
        if granted_query != query:
            raise ToolActorError("tool actor grant query mismatch", "binding")
        if not hmac.compare_digest(granted_body, body_sha256):
            raise ToolActorError("tool actor grant body mismatch", "binding")
        if granted_request != request_id:
            raise ToolActorError("tool actor grant request mismatch", "binding")
        action = claims["action"]
        if action not in {"propose", "confirm"} or GRANTED_PATHS.get(path) != action:
            raise ToolActorError("tool actor grant action mismatch", "binding")
        issued_at = _timestamp("issued_at", claims["issued_at"])
        expires_at = _timestamp("expires_at", claims["expires_at"])
        now = _timestamp("clock", self._clock())
        if issued_at > now + 5.0:
            raise ToolActorError("tool actor grant is future-dated", "expired")
        if issued_at < now - 120.0 or expires_at <= now:
            raise ToolActorError("tool actor grant is expired", "expired")
        if expires_at <= issued_at or expires_at - issued_at > 120.0:
            raise ToolActorError("tool actor grant lifetime is invalid")
        self._ledger.consume(nonce, action, now, expires_at)
        return Actor(principal=f"device:{device_id}", action=action, request_id=granted_request)


ACTIVATION_SCHEMA = "kaliv-tool-actor-activation/v1"
ACTIVATION_REPORT_ENV = "KALIV_TOOL_ACTOR_ACTIVATION_REPORT"
ACTIVATION_REPORT_DEFAULT = "validation/tool-actor-activation-latest.json"


def assess_activation(report: Any, *, current_version: str) -> dict[str, Any]:
    """The mandatory gate before ``KALIV_TOOL_ACTOR_MODE=bound`` (#2508 P2.3).

    Bound mode protects the worker only if BOTH sides are bound with the same
    secret: a bound backend in front of a legacy worker leaves the worker's
    direct routes open to any local process. That coordination is a rig fact,
    not something code in one process can prove about the other, so it is a
    recorded, version-bound activation report -- checked here, fail-closed:
    no report, a wrong version or any missing proof means not ready.
    """
    blockers: list[str] = []
    if not isinstance(report, dict):
        return {"ready": False, "blockers": ["the report is not a JSON object"]}
    if report.get("schema") != ACTIVATION_SCHEMA:
        blockers.append("unknown report schema")
    if report.get("version") != current_version:
        blockers.append(f"report is for version {report.get('version')!r}, main is {current_version!r}")
    if report.get("backend_mode") != "bound":
        blockers.append("backend is not recorded in bound mode")
    if report.get("worker_mode") != "bound":
        blockers.append("worker is not recorded in bound mode")
    if report.get("secret_fingerprints_match") is not True:
        blockers.append("backend and worker secret fingerprints are not recorded as matching")
    probes = report.get("probes") if isinstance(report.get("probes"), dict) else {}
    for name, expected in (
        ("direct_propose_status", 403),
        ("direct_confirm_status", 403),
        ("grantless_confirm_chat_status", 403),
        ("granted_confirm_chat_status", 200),
        ("replayed_grant_status", 403),
    ):
        value = probes.get(name)
        if isinstance(value, bool) or value != expected:
            blockers.append(f"probe {name} is {value!r}, expected {expected}")
    # #2542 review: the first use of the locally minted grant must reach the gate
    # (409 unknown confirmation) and the second must be refused AS a replay.
    first_use = probes.get("local_grant_first_use_status")
    if isinstance(first_use, bool) or first_use != 409:
        blockers.append(f"probe local_grant_first_use_status is {first_use!r}, expected 409")
    reasons = report.get("probe_reasons") if isinstance(report.get("probe_reasons"), dict) else {}
    if reasons.get("local_grant_first_use") != "unknown_confirmation":
        blockers.append("the first use of the local grant did not reach the gate as an unknown confirmation")
    if reasons.get("replayed_grant") != "replayed":
        blockers.append("the second use of the grant was not refused as a replay")
    # The live processes, not a file, must be the code under assessment: the
    # backend's compiled version, and the worker's commit equal to the checkout's.
    if report.get("backend_version") != current_version:
        blockers.append(f"backend_version read from the live backend is {report.get('backend_version')!r}, "
                        f"not {current_version!r}")
    worker_sha, checkout_sha = report.get("worker_commit_sha"), report.get("checkout_commit_sha")
    if not (isinstance(worker_sha, str) and re.fullmatch(r"[0-9a-f]{40}", worker_sha) and worker_sha == checkout_sha):
        blockers.append("the live worker's commit is not recorded as the probed checkout's commit")
    if report.get("backend_routes_to_probed_worker") is not True:
        blockers.append("the probed worker's audit does not show the backend-granted denial")
    if report.get("model_probe_executed_tools") != []:
        blockers.append("the model probe is not recorded as having executed nothing")
    if report.get("model_probe_other_audit") != []:
        blockers.append("the model probe left audit entries other than its own denial")
    for name in ("security_review", "owner_go"):
        value = report.get(name)
        if not isinstance(value, str) or not value.strip():
            blockers.append(f"{name} is not recorded")
    return {"ready": not blockers, "blockers": blockers}


_verifier: Verifier | None = None
_verifier_lock = threading.Lock()


def verifier() -> Verifier:
    """The process verifier, built on first use from the environment."""
    global _verifier
    with _verifier_lock:
        if _verifier is None:
            _verifier = Verifier.from_environment()
        return _verifier


def reset_for_tests() -> None:
    global _verifier
    with _verifier_lock:
        _verifier = None
