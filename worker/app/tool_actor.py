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
import secrets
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
# This worker process, as recorded next to every grant it consumes (#2542 review):
# the activation probe correlates the backend's grant with THIS process, not just
# with a ledger file two workers could share. Random per process; never a secret.
#
# PROCESS CORRELATION, NOT PROCESS IDENTITY (#2542 review 6296534739): INSTANCE is
# not a cryptographic attestation. Anyone who can write the replay ledger can write
# any INSTANCE -- and can equally defeat replay protection, so the ledger's
# integrity is already inside the worker's trust boundary (protected state, like
# the grant secret). It tells two honest worker processes apart; it proves nothing
# against an attacker who controls the ledger file.
INSTANCE = secrets.token_hex(16)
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


def _add_column(c: sqlite3.Connection, table: str, column: str) -> None:
    """Add a TEXT column if it is missing. Two processes migrating the same ledger at
    once can both see it missing; the loser's 'duplicate column' is success, not an
    error (#2542 review, non-blocking)."""
    if column in {row[1] for row in c.execute(f"PRAGMA table_info({table})")}:
        return
    try:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise
        # The other process won: confirm the column really exists now, rather than
        # trusting the error text alone.
        if column not in {row[1] for row in c.execute(f"PRAGMA table_info({table})")}:
            raise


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
            # Evidence columns (#2542 review): which request a use belonged to (a digest
            # of the granted request id) and which worker process consumed it. Added in
            # place to an older ledger; replay protection never depends on them.
            for column in ("request_sha256", "instance"):
                _add_column(c, "uses", column)

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        return c

    def consume(self, nonce: str, action: str, now: float, expires_at: float,
                request_id: str | None = None) -> None:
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
                    request_digest = (hashlib.sha256(request_id.encode("utf-8")).hexdigest()
                                      if request_id is not None else None)
                    c.execute("INSERT INTO uses (nonce_sha256, action, consumed_at, expires_at, request_sha256, instance)"
                              " VALUES (?,?,?,?,?,?)", (digest, action, now, expires_at, request_digest, INSTANCE))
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
        self._ledger.consume(nonce, action, now, expires_at, request_id=granted_request)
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
    # #2542 review: every probe is a deterministic deny of a confirmation id that does
    # not exist. 409 with the exact "unknown confirmation" reason means the request
    # passed the actor boundary and reached the gate; nothing can execute.
    for name, expected in (
        ("direct_propose_status", 403),
        ("direct_confirm_status", 403),
        ("grantless_confirm_chat_status", 403),
        ("granted_confirm_chat_status", 409),
        ("local_grant_first_use_status", 409),
        ("replayed_grant_status", 403),
    ):
        value = probes.get(name)
        if isinstance(value, bool) or value != expected:
            blockers.append(f"probe {name} is {value!r}, expected {expected}")
    reasons = report.get("probe_reasons") if isinstance(report.get("probe_reasons"), dict) else {}
    for name, expected in (("granted_confirm_chat", "unknown_confirmation"),
                           ("local_grant_first_use", "unknown_confirmation"),
                           ("grantless_confirm_chat", "required"),
                           ("replayed_grant", "replayed")):
        if reasons.get(name) != expected:
            blockers.append(f"probe reason {name} is {reasons.get(name)!r}, expected {expected!r}")
    # The live code must be the build named by evidence from OUTSIDE the checkout.
    if report.get("backend_version") != current_version:
        blockers.append(f"backend_version read from the live backend is {report.get('backend_version')!r}, "
                        f"not {current_version!r}")
    expected_sha = report.get("expected_commit_sha")
    if not (isinstance(expected_sha, str) and re.fullmatch(r"[0-9a-f]{40}", expected_sha)):
        blockers.append("no expected commit from release/build evidence is recorded")
    elif report.get("worker_commit_sha") != expected_sha or report.get("checkout_commit_sha") != expected_sha:
        blockers.append("the live worker's commit and the checkout are not both the expected commit")
    if report.get("backend_worker_url_matches") is not True:
        blockers.append("the backend's configured worker is not recorded as the probed worker")
    if report.get("backend_grant_correlated") is not True:
        blockers.append("the backend's grant is not recorded as consumed by the probed worker (#2542 P1.1)")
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
