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
MAX_FUTURE_SECONDS = 5     # same machine, same clock: only rounding is tolerated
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


def watchdog_installed() -> bool:
    """The machine marker exists -- or cannot be read, which counts as installed (fail closed)."""
    return read_marker()[0] != "absent"


def mode() -> str:
    """'required', 'off' or 'invalid' (a misconfiguration, which refuses).

    "required" when the env says so OR when the machine marker exists (or cannot be
    read): an installed lock cannot be switched off by a process's own environment,
    so the backend and the worker agree. "off" only with the env unset/"off" and the
    marker genuinely absent -- i.e. never installed, or removed by RemoveWatch, the
    administrator's explicit off switch."""
    return _mode_for(read_marker())


MARKER_KEY = r"SOFTWARE\Kaliv\OllamaEgressLock"   # HKLM; only administrators can write HKLM\SOFTWARE


def read_marker() -> tuple[str, str | None]:
    """The machine marker InstallWatch writes: ("absent", None), ("installed", path) or ("error", None).

    A fixed HKLM key (64-bit view), not a configurable path, so no process's own
    environment decides whether the lock is installed. Only a genuine "not found"
    is absence; any other failure is "error" and the caller fails closed."""
    if sys.platform != "win32":
        return "absent", None
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, MARKER_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "error", None
    try:
        value, kind = winreg.QueryValueEx(key, "AttestationPath")
        if kind != winreg.REG_SZ or not isinstance(value, str) or not value.strip():
            return "error", None
        return "installed", value.strip()
    except OSError:
        return "error", None
    finally:
        winreg.CloseKey(key)


def _path_for(marker: tuple[str, str | None]) -> str | None:
    """The attestation path for ONE marker snapshot; None when the marker is unreadable.

    Installed: the marker's path. Absent: the override (tests, dev) or the default.
    Error: no path at all -- an unreadable marker never falls back to a default
    location (P1.15); the caller refuses."""
    state, path = marker
    if state == "installed" and path:
        return path
    if state != "absent":
        return None
    explicit = os.environ.get(PATH_ENV, "").strip()
    if explicit:
        return explicit
    base = os.environ.get("ProgramData") or r"C:\ProgramData"
    return os.path.join(base, "Kaliv", "ollama-egress-lock", "attestation.json")


def _mode_for(marker: tuple[str, str | None]) -> str:
    value = os.environ.get(MODE_ENV, "").strip().lower()
    if value not in ("", "off", "required"):
        return "invalid"
    if value == "required" or marker[0] != "absent":
        return "required"
    return "off"


def attestation_path() -> str | None:
    """See _path_for (one fresh marker read)."""
    return _path_for(read_marker())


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
    host, _, port_text = parts.netloc.partition(":")
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or host != "127.0.0.1":
        return None
    if not port_text or not port_text.isascii() or not port_text.isdigit() or port_text[0] == "0" or len(port_text) > 5:
        return None  # no leading zeros, no empty port: the same text Go accepts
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


def _is_reparse(path: str) -> bool:
    st = os.lstat(path)  # raises if it cannot be read: fail closed
    attributes = getattr(st, "st_file_attributes", 0)
    return bool(attributes & 0x400) or os.path.islink(path)  # FILE_ATTRIBUTE_REPARSE_POINT


def installation_fingerprint(directory: str) -> tuple[str, int]:
    """(sha256 hex, count) over every *.exe below ``directory``: 'relpath|size|ticks' lines.

    Same algorithm as Get-InstallationFingerprint in the script: relative path with
    backslashes, lower-cased; size in bytes; last-write time in .NET ticks (UTC).
    Any reparse point refuses (raises), as it does in the script."""
    root = os.path.abspath(directory)
    probe = root
    while True:  # the root and every ancestor
        if _is_reparse(probe):
            raise ValueError(f"reparse point at or above the installation: {probe}")
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    lines = []

    def fail(error: OSError) -> None:
        raise error

    for current, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in list(dirs) + list(files):
            full = os.path.join(current, name)
            if _is_reparse(full):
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


LOOPBACK_ADDRESSES = ("127.0.0.1", "::1")


def _key(path: str) -> str:
    """Comparison key for an executable path: absolute, case-folded (NTFS is case-insensitive)."""
    return os.path.normcase(os.path.abspath(path)).lower()


def daemon_family(table, daemon: int, generation: dict[int, tuple[int, int]]) -> set[int]:
    """The daemon and its descendants by parent number, in one list of (pid, ppid, name).

    Windows keeps a process's parent number after the parent has ended, and gives the number
    out again: a daemon that got a dead parent's number would inherit that parent's whole tree
    (seen in CI 24/12: lsass.exe and svchost.exe). ``generation`` holds two numbers per process
    that Windows only counts up until a restart: which process it was, and when it was made by a
    clock nobody can set. Whatever the daemon started, directly or through others that have ended,
    was made after it. So a process that BOTH numbers put before the daemon itself is no
    descendant of it. That is the only ground for leaving one out: no wall clock, no path, no
    name, and no guess about who held a number in between. All others under the daemon count in.
    Same rule as Get-DaemonFamily in scripts/ollama-egress-lock.ps1."""
    first = generation.get(daemon)
    older = {p for p, g in generation.items() if first and g[0] < first[0] and g[1] < first[1]}
    family = {daemon}
    grew = True
    while grew:
        grew = False
        for p, parent, _name in table:
            if parent in family and p not in family and p not in older:
                family.add(p)
                grew = True
    return family


def known_generations(before: dict, after: dict) -> dict[int, tuple[int, int]]:
    """The generations that hold for a process list taken between the two readings: a number
    whose generation is the same before and after belonged to one process all along."""
    return {p: g for p, g in before.items() if g is not None and after.get(p) == g}


def assess(raw: bytes | None, ollama_url: str, now: datetime, *,
           listeners: Probe | None = None, created: Probe | None = None,
           fingerprint: Probe | None = None, processes: Probe | None = None,
           image: Probe | None = None, console_host_path: str | None = None,
           generation: Probe | None = None) -> str | None:
    """None when inference to ``ollama_url`` may proceed now; otherwise why not.

    The live checks (Windows probes; injected in tests) enforce the same runtime
    invariant as the script's Check, at the call:
      ``listeners(port) -> [(pid, address)]`` over IPv4 AND IPv6: every listener on
      the port is the attested PID, on 127.0.0.1 or ::1 only (no wildcard);
      ``created(pid)``: the attested creation time;
      ``fingerprint(dir)``: the installation is unchanged;
      ``processes() -> [(pid, ppid, name)]`` and ``image(pid) -> path``: every
      ollama* process and every descendant of the daemon runs an image that is IN
      the attestation's ``covered`` list -- the executables the verified rules
      cover -- whatever its extension (not mere containment in the directory).
      ``generation(pid)`` is asked only when that would refuse. It can show that a
      process is older than the daemon and only carries its reused number
      (daemon_family). The refusal is then lifted only by a complete new look: every
      check above, before and after a new process list. What is not shown stays refused.

    Threat model: the barrier stops Ollama's own cloud forwarding. A local program
    running with the user's rights can read Kaliv's conversations directly and is
    out of scope; the live checks catch the benign changes that would otherwise
    weaken the barrier while admitted (restart, update, new runner, rebinding).
    A probe that raises, or a path that cannot be read, refuses."""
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
    covered_list = doc.get("covered")
    if not isinstance(covered_list, list) or not covered_list or not all(isinstance(c, str) and c for c in covered_list):
        return "attestation does not list the executables its rules cover"
    covered = {_key(c) for c in covered_list}
    if None in (listeners, created, fingerprint, processes, image):
        return "no live probes on this platform"
    console_host = _key(console_host_path) if console_host_path else None
    try:
        def changed() -> str | None:
            """The attested daemon, alone on the port, on loopback only, from the attested installation."""
            live = list(listeners(port))
            if not any(address == "127.0.0.1" for _owner, address in live):
                return f"nothing listens on 127.0.0.1:{port} (Kaliv's endpoint is IPv4)"
            for owner, address in live:
                if owner != pid:
                    return f"pid {owner} listens on port {port}, not the attested daemon {pid}"
                if address not in LOOPBACK_ADDRESSES:
                    return f"the daemon listens on {address}, not on loopback only"
            if created(pid) != born:
                return "the attested daemon has been replaced (PID reused or restarted)"
            if tuple(fingerprint(directory)) != (digest, count):
                return "the Ollama installation changed since the attestation (new or updated executable)"
            return None

        def uncovered(table, known: dict[int, tuple[int, int]]) -> str | None:
            # The daemon's descendants (runners) and every ollama* process. Not the tray
            # app's children: it may open a browser, which never talks to Ollama Cloud.
            family = daemon_family(table, pid, known)
            named = {p for p, _parent, name in table if str(name).lower().startswith("ollama")}
            for p in sorted(family | named):
                path = image(p)
                if not path:
                    return f"the image of process {p} cannot be read"
                if p in family and p not in named and console_host and _key(path) == console_host:
                    continue  # Windows' console host for the daemon; not a network client
                if _key(path) not in covered:
                    return f"process {p} runs {path}, which no attested firewall rule covers"
            return None

        problem = changed()
        if problem is not None:
            return problem
        table = list(processes())
        problem = uncovered(table, {})
        if problem is not None and generation is not None:
            before = {row[0]: generation(row[0]) for row in table}
            problem = changed()
            if problem is not None:
                return problem
            table = list(processes())
            known = known_generations(before, {p: generation(p) for p in before})
            problem = uncovered(table, known) or changed()
        if problem is not None:
            return problem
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
    marker = read_marker()  # ONE snapshot decides both the mode and the path (P1.15)
    current = _mode_for(marker)
    own = canonical_endpoint(ollama_url)
    result = {"mode": current, "endpoint": own}
    if current == "invalid":
        return {**result, "admitted": False, "reason": f"{MODE_ENV} must be 'required' or 'off'"}
    if current == "off":
        return {**result, "admitted": True, "reason": "egress lock not required"}
    if backend_endpoint is not None and canonical_endpoint(backend_endpoint) != own:
        return {**result, "admitted": False, "reason": "the backend and the worker use different Ollama endpoints"}
    if marker[0] == "error":
        return {**result, "admitted": False,
                "reason": "the egress-lock marker (HKLM) cannot be read; nothing is admitted"}
    path = _path_for(marker)
    if path is None:
        return {**result, "admitted": False, "reason": "no attestation path for this marker state"}
    try:
        raw = read_attestation(path)
        if sys.platform == "win32":
            from . import ollama_egress_probe_windows as probe
            reason = assess(raw, ollama_url, now or datetime.now(timezone.utc), listeners=probe.listeners,
                            created=probe.process_created, fingerprint=installation_fingerprint,
                            processes=probe.processes, image=probe.image_path,
                            console_host_path=probe.console_host_path(), generation=probe.process_generation)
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
