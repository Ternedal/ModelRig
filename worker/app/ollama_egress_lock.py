"""Inference admission for the Ollama egress lock (#2545 decision F option A, #2554).

The firewall lock (scripts/ollama-egress-lock.ps1) is the network barrier. Its
watchdog runs as SYSTEM every minute, verifies the barrier against Kaliv's own
MODELRIG_OLLAMA_URL and writes an attestation into a directory only SYSTEM and
Administrators can change. This module is the admission half: when the lock is
required (KALIV_OLLAMA_EGRESS_LOCK=required), Kaliv sends nothing to Ollama
unless a fresh, protected attestation says the barrier is verified for the very
endpoint Kaliv uses. A watchdog that stopped, hung or was removed leaves a stale
attestation, and inference is refused.

Fail closed: a missing, unreadable, user-writable, stale, future-dated,
malformed or mismatching attestation refuses, and so does any mode other than
"off"/unset and "required". The check reads one small file per request.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .credential_acl import (
    ACCESS_ALLOWED_ACE_TYPE,
    ACCESS_DENIED_ACE_TYPE,
    ADMINISTRATORS_SID,
    BENIGN_RIGHTS,
    FILE_EXECUTE,
    FILE_READ_DATA,
    OWNER_RIGHTS_SID,
    SYSTEM_SID,
    Ace,
    _sid,
)

SCHEMA = "kaliv-ollama-egress-attestation/v1"
MODE_ENV = "KALIV_OLLAMA_EGRESS_LOCK"
PATH_ENV = "KALIV_OLLAMA_EGRESS_ATTESTATION"
MAX_AGE_SECONDS = 150      # the watchdog writes every 60 s; two missed passes refuse
MAX_FUTURE_SECONDS = 30    # clock skew tolerated between SYSTEM task and worker
MAX_BYTES = 64 * 1024
FILE_READ_EA = 0x0000_0008
# Other principals may read the attestation, never change it.
READ_ONLY_RIGHTS = BENIGN_RIGHTS | FILE_READ_DATA | FILE_READ_EA | FILE_EXECUTE

UNVERIFIED = "egress_lock_unverified"


class EgressLockUnverified(Exception):
    def __init__(self, reason: str):
        super().__init__(f"{UNVERIFIED}: {reason}; nothing was sent to Ollama")
        self.code = UNVERIFIED
        self.reason = reason


def mode() -> str:
    """'off' (unset or "off") or 'required'; anything else is a misconfiguration -> 'invalid'."""
    value = os.environ.get(MODE_ENV, "").strip().lower()
    if value in ("", "off"):
        return "off"
    return "required" if value == "required" else "invalid"


def attestation_path() -> str:
    explicit = os.environ.get(PATH_ENV, "").strip()
    if explicit:
        return explicit
    base = os.environ.get("ProgramData") or r"C:\ProgramData"
    return os.path.join(base, "Kaliv", "ollama-egress-lock", "attestation.json")


def evaluate_attestation_acl(owner_sid: object, dacl, process_sid: object = None) -> tuple[bool, str]:
    """Only SYSTEM or Administrators may own or change the attestation.

    Unlike a credential file, the process user is NOT trusted: Kaliv must not be
    able to write its own admission. Other principals may hold read rights only.
    """
    trusted = {SYSTEM_SID, ADMINISTRATORS_SID}
    owner = _sid(owner_sid)
    if owner is None:
        return False, "attestation owner is unknown"
    if owner not in trusted:
        return False, "attestation is not owned by SYSTEM or Administrators"
    trusted.add(OWNER_RIGHTS_SID)
    if dacl is None:
        return False, "NULL DACL grants everyone full access"
    try:
        aces = list(dacl)
    except TypeError:
        return False, "DACL could not be read"
    for ace in aces:
        if not isinstance(ace, Ace):
            return False, "DACL entry could not be parsed"
        if ace.ace_type not in (ACCESS_ALLOWED_ACE_TYPE, ACCESS_DENIED_ACE_TYPE):
            return False, "DACL has an entry type this check does not understand"
        if isinstance(ace.mask, bool) or not isinstance(ace.mask, int) or not 0 <= ace.mask <= 0xFFFF_FFFF:
            return False, "DACL entry has an invalid access mask"
        sid = _sid(ace.sid)
        if sid is None:
            return False, "DACL entry names an unknown principal"
        if ace.ace_type == ACCESS_ALLOWED_ACE_TYPE and sid not in trusted and ace.mask & ~READ_ONLY_RIGHTS:
            return False, "a principal other than SYSTEM or Administrators can change the attestation"
    return True, "only SYSTEM and Administrators can change the attestation"


def _strict(raw: bytes) -> object:
    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(pairs)

    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_duplicates)


def _endpoint_port(url: str) -> int | None:
    """The port of a loopback http endpoint, else None."""
    try:
        parts = urlsplit(url.strip())
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            return None
        if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
            return None
        return parts.port or 80
    except ValueError:
        return None


def assess(raw: bytes | None, ollama_url: str, now: datetime) -> str | None:
    """None when the attestation admits inference to ``ollama_url``; otherwise why not."""
    if raw is None:
        return "no attestation"
    if len(raw) > MAX_BYTES:
        return "attestation is too large"
    try:
        doc = _strict(raw)
    except (ValueError, UnicodeDecodeError):
        return "attestation is not one strict JSON object"
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return "attestation schema is not " + SCHEMA
    if doc.get("locked") is not True:
        return f"barrier not verified (state {doc.get('state')!r})"
    state = doc.get("state")
    if state not in ("locked", "locked-idle"):
        return f"barrier state {state!r} does not admit inference"
    checked = doc.get("checked_at")
    if not isinstance(checked, str) or not checked.endswith("Z"):
        return "attestation time is missing or not UTC"
    try:
        at = datetime.fromisoformat(checked[:-1] + "+00:00")
    except ValueError:
        return "attestation time is not ISO 8601"
    age = (now - at).total_seconds()
    if age > MAX_AGE_SECONDS:
        return f"attestation is stale ({int(age)} s old; the watchdog has not verified the barrier)"
    if age < -MAX_FUTURE_SECONDS:
        return "attestation is dated in the future"
    own = _endpoint_port(ollama_url)
    if own is None:
        return "Kaliv's Ollama endpoint is not loopback; the barrier cannot cover it"
    port = doc.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or port != own:
        return f"attestation is for port {port!r}, Kaliv uses {own}"
    return None


def read_attestation(path: str) -> bytes | None:
    """The attestation bytes, read through one handle after its owner and DACL passed.

    Windows only; elsewhere there is no SYSTEM watchdog and nothing is admitted.
    Returns None when the file does not exist; raises EgressLockUnverified otherwise.
    """
    if sys.platform != "win32":
        raise EgressLockUnverified("the egress lock exists only on Windows")
    if not os.path.lexists(path):
        return None
    from .credential_acl_windows import read_private_credential_windows
    from .credential_file import CredentialFileRefused
    try:
        return read_private_credential_windows(path, MAX_BYTES, judge=evaluate_attestation_acl)
    except CredentialFileRefused as exc:
        raise EgressLockUnverified(f"attestation refused ({exc})") from None


def admission(ollama_url: str, *, now: datetime | None = None) -> tuple[bool, str, str]:
    """(admitted, mode, reason). Never raises."""
    current = mode()
    if current == "off":
        return True, current, "egress lock not required"
    if current == "invalid":
        return False, current, f"{MODE_ENV} must be 'required' or 'off'"
    try:
        raw = read_attestation(attestation_path())
    except EgressLockUnverified as exc:
        return False, current, exc.reason
    except Exception as exc:  # any reader failure refuses
        return False, current, f"attestation could not be read ({type(exc).__name__})"
    reason = assess(raw, ollama_url, now or datetime.now(timezone.utc))
    return (reason is None), current, (reason or "barrier verified by the watchdog")


def require(ollama_url: str) -> None:
    admitted, _mode, reason = admission(ollama_url)
    if not admitted:
        raise EgressLockUnverified(reason)
