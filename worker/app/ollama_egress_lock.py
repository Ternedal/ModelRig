"""Inference admission for the Ollama egress lock (#2545 decision F option A, #2554).

The firewall lock (scripts/ollama-egress-lock.ps1) is the network barrier. Its
watchdog runs as SYSTEM every minute, verifies the barrier against Kaliv's own
MODELRIG_OLLAMA_URL and writes an attestation into a directory only SYSTEM and
Administrators can change. This module is the admission half: when the lock is
required (KALIV_OLLAMA_EGRESS_LOCK=required), Kaliv sends nothing to Ollama
unless, AT THE MOMENT OF THE CALL:

  * the attestation is protected (owner SYSTEM/Administrators, nobody else can
    change it), at most 150 s old, says "locked" with a running daemon, and is
    for exactly Kaliv's canonical endpoint (http://127.0.0.1:<port>);
  * the process listening on that endpoint is the attested daemon (same PID and
    the same creation time), and no other process listens on the port;
  * the Ollama installation is unchanged since the attestation (fingerprint of
    every executable: relative path, size, last-write time) -- a new or updated
    runner the firewall rules do not yet cover is refused.

What remains between two watchdog passes is documented (docs/security/
OLLAMA_EGRESS_LOCK.md): only an administrator can change the firewall policy
itself. Fail closed throughout: any error, any unknown mode, refuses.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from typing import Callable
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

SCHEMA = "kaliv-ollama-egress-attestation/v2"
MODE_ENV = "KALIV_OLLAMA_EGRESS_LOCK"
PATH_ENV = "KALIV_OLLAMA_EGRESS_ATTESTATION"
MAX_AGE_SECONDS = 150      # the watchdog writes every 60 s; two missed passes refuse
MAX_FUTURE_SECONDS = 30    # clock skew tolerated between SYSTEM task and worker
MAX_BYTES = 64 * 1024
FILE_READ_EA = 0x0000_0008
# Other principals may read the attestation, never change it.
READ_ONLY_RIGHTS = BENIGN_RIGHTS | FILE_READ_DATA | FILE_READ_EA | FILE_EXECUTE
# 100-ns intervals between 0001-01-01 (.NET ticks) and 1970-01-01.
_DOTNET_EPOCH_TICKS = 621_355_968_000_000_000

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


def canonical_endpoint(url: object) -> str | None:
    """'http://127.0.0.1:<port>' for exactly that shape (explicit port 1-65535), else None.

    The barrier covers one IPv4 loopback endpoint; 'localhost' or '::1' could resolve
    elsewhere and are refused rather than guessed. The Go backend has the same rule."""
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or parts.netloc.split(":")[0] != "127.0.0.1":
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return None
    if port is None or not 1 <= port <= 65535:
        return None
    return f"http://127.0.0.1:{port}"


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


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def installation_fingerprint(directory: str) -> tuple[str, int]:
    """(sha256 hex, count) over every *.exe below ``directory``: 'relpath|size|ticks' lines.

    Same algorithm as Get-InstallationFingerprint in the script: relative path with
    backslashes, lower-cased; size in bytes; last-write time in .NET ticks (UTC).
    Any reparse point refuses (raises), as it does in the script."""
    root = os.path.abspath(directory)
    lines = []
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in list(dirs) + list(files):
            full = os.path.join(current, name)
            if os.path.islink(full) or getattr(os.path, "isjunction", lambda _p: False)(full):
                raise ValueError(f"reparse point in the installation: {full}")
        for name in files:
            if not name.lower().endswith(".exe"):
                continue
            full = os.path.join(current, name)
            st = os.stat(full, follow_symlinks=False)
            ticks = st.st_mtime_ns // 100 + _DOTNET_EPOCH_TICKS
            rel = os.path.relpath(full, root).replace("/", "\\").lower()
            lines.append(f"{rel}|{st.st_size}|{ticks}")
    lines.sort()
    digest = hashlib.sha256("".join(line + "\n" for line in lines).encode("utf-8")).hexdigest()
    return digest, len(lines)


Probe = Callable[..., object]


def assess(raw: bytes | None, ollama_url: str, now: datetime, *,
           listeners: Probe | None = None, created: Probe | None = None,
           fingerprint: Probe | None = None) -> str | None:
    """None when inference to ``ollama_url`` may proceed now; otherwise why not.

    ``listeners(port) -> set[int]`` (PIDs listening on 127.0.0.1/0.0.0.0:port),
    ``created(pid) -> int | None`` (process creation FILETIME) and
    ``fingerprint(dir) -> (hex, count)`` are the live checks; on Windows they read
    the system, in tests they are injected. A probe that raises refuses."""
    if raw is None:
        return "no attestation"
    if len(raw) > MAX_BYTES:
        return "attestation is too large"
    try:
        doc = _strict(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return "attestation is not one strict JSON object"
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return "attestation schema is not " + SCHEMA
    if doc.get("locked") is not True or doc.get("state") != "locked":
        return f"barrier not verified with a running daemon (state {doc.get('state')!r})"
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
    own = canonical_endpoint(ollama_url)
    if own is None:
        return "Kaliv's Ollama endpoint is not http://127.0.0.1:<port>; the barrier cannot cover it"
    if doc.get("endpoint") != own:
        return f"attestation is for {doc.get('endpoint')!r}, Kaliv uses {own}"
    port = int(own.rsplit(":", 1)[1])
    daemon = doc.get("daemon")
    install = doc.get("installation")
    if not isinstance(daemon, dict) or not isinstance(install, dict):
        return "attestation does not name the daemon and the installation"
    pid, born = _int(daemon.get("pid")), _int(daemon.get("created"))
    digest, count, directory = install.get("fingerprint"), _int(install.get("count")), install.get("dir")
    if not pid or not born or not isinstance(digest, str) or count is None or not isinstance(directory, str):
        return "attestation daemon or installation identity is malformed"
    if listeners is None or created is None or fingerprint is None:
        return "no live probes on this platform"
    try:
        live = set(listeners(port))
        if live != {pid}:
            return f"the process on port {port} is not the attested daemon (listening: {sorted(live)}, attested: {pid})"
        if created(pid) != born:
            return "the attested daemon has been replaced (PID reused or restarted)"
        if tuple(fingerprint(directory)) != (digest, count):
            return "the Ollama installation changed since the attestation (new or updated executable)"
    except Exception as exc:  # any probe failure refuses
        return f"live verification failed ({type(exc).__name__})"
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


def admission(ollama_url: str, *, now: datetime | None = None, backend_endpoint: str | None = None) -> dict:
    """{"admitted", "mode", "reason", "endpoint"}. Never raises.

    ``backend_endpoint`` is the endpoint the backend itself forwards to; it must be
    the same canonical endpoint as the worker's, or nothing is admitted."""
    current = mode()
    own = canonical_endpoint(ollama_url)
    result = {"mode": current, "endpoint": own}
    if current == "invalid":
        return {**result, "admitted": False, "reason": f"{MODE_ENV} must be 'required' or 'off'"}
    if current == "off":
        return {**result, "admitted": True, "reason": "egress lock not required"}
    if backend_endpoint is not None and canonical_endpoint(backend_endpoint) != own:
        return {**result, "admitted": False, "reason": "the backend and the worker use different Ollama endpoints"}
    try:
        raw = read_attestation(attestation_path())
        if sys.platform == "win32":
            from .ollama_egress_probe_windows import listening_pids, process_created
            reason = assess(raw, ollama_url, now or datetime.now(timezone.utc), listeners=listening_pids,
                            created=process_created, fingerprint=installation_fingerprint)
        else:
            reason = "the egress lock exists only on Windows"
    except EgressLockUnverified as exc:
        reason = exc.reason
    except Exception as exc:  # any failure refuses, never admits
        reason = f"attestation could not be verified ({type(exc).__name__})"
    return {**result, "admitted": reason is None, "reason": reason or "barrier verified for the running daemon"}


def require(ollama_url: str) -> None:
    verdict = admission(ollama_url)
    if not verdict["admitted"]:
        raise EgressLockUnverified(verdict["reason"])
