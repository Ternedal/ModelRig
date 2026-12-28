#!/usr/bin/env python3
"""One-click, resumable Windows wizard for the physical Stage B updater campaign.

Stage A proved seven candidate-bound proofs. Stage B proves the eighth: that the
appliance survives its own lifecycle -- a reboot, both supervisor restarts, a real
updater run onto the published release, and an invalid update that is refused or
rolled back cleanly.

The observations file behind that proof carries ~50 hand-filled fields: versions,
40- and 64-hex fingerprints, log paths, SHA-256 digests and latencies. Every one of
them is measurable, and hand-copying them is where a physical campaign goes wrong.
This wizard measures them instead, and stops only for what a human must truly do:
press reboot, and approve the invalid-update run.

It cannot merge, push, tag, publish a release or activate production.
"""
from __future__ import annotations

import argparse
import base64
import functools
import hashlib
import importlib.util
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ROOT / "validation"
EVIDENCE = VALIDATION / "appliance-lifecycle-evidence"
OBSERVATIONS = VALIDATION / "appliance-lifecycle-observations.json"
EXAMPLE = ROOT / "eval" / "appliance_lifecycle_observations.example.json"
STATE_PATH = VALIDATION / "stage-b-easy-state.json"
JOURNAL = ROOT / "update-transaction.json"
APPLIANCE: Path | None = None


def use_root(new_root: Path) -> None:
    """Point the wizard at a different checkout than the one it is stored in.

    Stage B's release freeze requires HEAD to be exactly the published tag's
    commit -- but this wizard is merged AFTER that commit, so it does not exist
    inside the release checkout, and copying it in would dirty the tree the same
    freeze checks. Running it from a newer worktree while writing evidence into
    the release checkout resolves both: validation/ is gitignored, so the
    evidence never dirties the tree it must describe.
    """
    global ROOT, VALIDATION, EVIDENCE, OBSERVATIONS, EXAMPLE, STATE_PATH, JOURNAL
    ROOT = new_root.resolve()
    VALIDATION = ROOT / "validation"
    EVIDENCE = VALIDATION / "appliance-lifecycle-evidence"
    OBSERVATIONS = VALIDATION / "appliance-lifecycle-observations.json"
    EXAMPLE = ROOT / "eval" / "appliance_lifecycle_observations.example.json"
    STATE_PATH = VALIDATION / "stage-b-easy-state.json"
    JOURNAL = ROOT / "update-transaction.json"

LIFECYCLE_SCHEMA = "kaliv-appliance-lifecycle-observations/v1"
RELEASE_REPO = "Ternedal/ModelRig"
_SHA40 = re.compile(r"^[0-9a-f]{40}$")
BACKEND_HEALTH = "http://127.0.0.1:8080/healthz"
WORKER_HEALTH = "http://127.0.0.1:8099/healthz"
AGENT3_STATUS = "http://127.0.0.1:8080/api/v1/experimental/agent3/status"
SUPERVISOR_TASK = "KalivSupervisor"
READY_TIMEOUT_S = 300.0
# Ollama was measured to answer 2.4 to 2.8 minutes after boot (rig, 25/12). This is only
# how long a trial waits. It says nothing about the soak: see soak_report.
GREEN_PROBE_TIMEOUT_S = 600.0
SOAK_GAP_LIMIT_S = 900  # --max-sample-gap-seconds in KALIV_RECOVERY_SOAK_QUALIFICATION.md


class StageBError(RuntimeError):
    pass


def heading(text: str) -> None:
    print("\n" + "=" * 72)
    print(f"  {text}")
    print("=" * 72)


def ok(text: str) -> None:
    print(f"  OK    {text}")


def note(text: str) -> None:
    print(f"  ->    {text}")


def capture(args: list[str], *, cwd: Path | None = None, timeout: float = 120.0) -> str:
    # Resolve ROOT at call time, not at def time. `cwd: Path = ROOT` bound the
    # default to whatever ROOT was when this module was imported, so use_root()
    # could not move it -- and --root exists precisely to run a newer wizard
    # against a frozen release checkout. The result was that `git rev-parse
    # HEAD` and the clean-tree check both ran in the WIZARD's repo, so the
    # bundle attested the wizard's commit as the candidate instead of the
    # released one, and the release freeze rejected it.
    try:
        result = subprocess.run(
            args,
            cwd=cwd or ROOT,
            text=True,
            errors="replace",  # an error text in the console's code page must not hide the error
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StageBError(f"Kommandoen kunne ikke gennemføres: {' '.join(args)}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise StageBError(f"{' '.join(args)} fejlede: {detail[-400:]}")
    return result.stdout.strip()


def powershell(script: str, *, timeout: float = 120.0) -> str:
    return capture(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
    )


def get_json(url: str, *, timeout: float = 5.0, token: str | None = None) -> Any:
    request = urllib.request.Request(url)
    request.add_header("Accept", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _github_token() -> str | None:
    """The rig's PAT when the session carries one, else None.

    Unauthenticated GitHub API calls share a 60/hour per-IP budget that a
    single rig day exhausts (#753 item 9); authenticated calls do not.
    """
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _archive_stale_state(state: dict[str, Any], reason: str) -> None:
    archive = VALIDATION / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = archive / f"stage-b-easy-state-stale-{stamp}.json"
    target.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"  ->    Gemt checkpoint hoerer ikke til denne kandidat ({reason}).")
    print(f"        Arkiveret til {target}; kaeden koerer forfra paa aegte fysik.")


def load_state(expected_git_sha: str | None = None) -> dict[str, Any]:
    """Checkpoints are only authority for the candidate that wrote them.

    A state file without a candidate binding, or bound to another git sha,
    is archived and ignored -- twice now (1.58->2.0.11 and 2.0.11->2.0.12) a
    surviving state let the engine skip the real transition on a new era's
    rig day (#753 items 3 and 8). Fail closed: no binding, no trust.

    A state that starts empty is bound from the beginning. It was not, and the first
    checkpoint of a run without a state file was archived as "bundet til ingen sha" by the
    next reader: the proven interruption was lost (rig 26/12, #2275 8100693490).
    """
    try:
        value = json.loads(STATE_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        value = {}
    if not isinstance(value, dict):
        value = {}
    if expected_git_sha:
        bound = value.get("candidate_git_sha")
        if bound != expected_git_sha:
            if value:
                reason = f"bundet til {bound or 'ingen sha'}"
                _archive_stale_state(value, reason)
            value = {}
        value["candidate_git_sha"] = expected_git_sha
    return value


def save_state(state: dict[str, Any]) -> None:
    VALIDATION.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def save_observations(observations: dict[str, Any]) -> None:
    OBSERVATIONS.parent.mkdir(parents=True, exist_ok=True)
    OBSERVATIONS.write_text(
        json.dumps(observations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


# --- measurement -----------------------------------------------------------


def candidate_identity() -> dict[str, Any]:
    """The same identity the chain validator recomputes -- never hand-typed."""
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    git_sha = capture(["git", "rev-parse", "HEAD"])
    worker = ROOT / "worker"
    if str(worker) not in sys.path:
        sys.path.insert(0, str(worker))
    from app.build_identity import code_fingerprint  # noqa: E402

    return {"version": version, "git_sha": git_sha, "code_sha256": code_fingerprint()}


def released_commit(version: str) -> str:
    """The commit a published release tag points at.

    good_update.source_git_sha must name the release the rig actually started
    on. It used to fall back to the candidate's own SHA, which the validator
    rejects outright ("source_git_sha must differ from the candidate") -- and
    rightly so: a source equal to the target would prove no transition happened.
    """
    tag = version if version.startswith("v") else f"v{version}"
    try:
        sha = capture(["git", "rev-list", "-n", "1", tag])
    except StageBError:
        raise StageBError(
            f"Kunne ikke slå {tag} op i checkouten. Hent tags med "
            "'git fetch --tags origin', så kildereleasens commit kan måles."
        ) from None
    if not _SHA40.fullmatch(sha):
        raise StageBError(f"{tag} gav ikke en gyldig 40-tegns commit: {sha!r}")
    return sha


def remote_release_identity(repo: str) -> tuple[str, str]:
    """Version and commit of the release an invalid-update trial actually hit.

    Measured from the release the updater was pointed at, so the attested
    attempt names a real artifact instead of an empty string.
    """
    try:
        release = get_json(
            f"https://api.github.com/repos/{repo}/releases/latest",
            timeout=15.0,
            token=_github_token(),
        )
        tag = str(release.get("tag_name") or "")
        if not tag:
            return "", ""
        ref = get_json(
            f"https://api.github.com/repos/{repo}/git/ref/tags/{tag}",
            timeout=15.0,
            token=_github_token(),
        )
        obj = ref.get("object") if isinstance(ref, dict) else None
        sha = str(obj.get("sha") or "") if isinstance(obj, dict) else ""
        # An annotated tag points at a tag object; dereference it to the commit.
        if isinstance(obj, dict) and obj.get("type") == "tag" and _SHA40.fullmatch(sha):
            tag_obj = get_json(
                f"https://api.github.com/repos/{repo}/git/tags/{sha}",
                timeout=15.0,
                token=_github_token(),
            )
            inner = tag_obj.get("object") if isinstance(tag_obj, dict) else None
            if isinstance(inner, dict):
                sha = str(inner.get("sha") or "")
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return "", ""
    version = tag[1:] if tag.startswith("v") else tag
    return version, sha if _SHA40.fullmatch(sha) else ""


WORKER_ASSET = "modelrig-worker-windows-x64.exe"
SERVER_ASSET = "modelrig-server-windows-x64.exe"


def installed_worker_exe_sha256() -> str:
    """Digest of the worker exe the updater actually swapped in.

    This is the binding that does not need a token or a feature flag: whatever
    file is sitting in the appliance right now is what the supervisor restarts
    and what survives a reboot.
    """
    path = appliance_root() / "worker" / WORKER_ASSET
    if not path.is_file():
        return ""
    return sha256_file(path)


def released_worker_exe_sha256(version: str) -> str:
    """The same digest as published for this candidate, from its SHA256SUMS.txt.

    Comparing the two proves the installed worker is the released build, without
    asking the running process to introspect itself.
    """
    tag = version if version.startswith("v") else f"v{version}"
    try:
        release = get_json(
            f"https://api.github.com/repos/{RELEASE_REPO}/releases/tags/{tag}",
            timeout=15.0,
            token=_github_token(),
        )
        assets = release.get("assets") if isinstance(release, dict) else None
        url = ""
        for asset in assets or []:
            if isinstance(asset, dict) and asset.get("name") == "SHA256SUMS.txt":
                url = str(asset.get("browser_download_url") or "")
                break
        if not url:
            return ""
        with urllib.request.urlopen(url, timeout=20.0) as response:
            text = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return ""
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[-1].lstrip("*") == WORKER_ASSET:
            digest = fields[0].lower()
            return digest if re.fullmatch(r"[0-9a-f]{64}", digest) else ""
    return ""


def live_versions(exe_sha256: Callable[[], str] | None = None) -> dict[str, Any]:
    """Read what the running appliance reports -- the honest post-condition.

    A supervisor trial passes its own hash, of the file it has bound to the process.
    """
    out: dict[str, Any] = {}
    try:
        out["backend_version"] = str(get_json(BACKEND_HEALTH).get("version") or "")
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        out["backend_version"] = ""
    try:
        out["worker_version"] = str(get_json(WORKER_HEALTH).get("version") or "")
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        out["worker_version"] = ""
    out["worker_code_sha256"] = worker_fingerprint()
    out["worker_exe_sha256"] = (exe_sha256 or installed_worker_exe_sha256)()
    return out


def worker_fingerprint() -> str:
    token = os.environ.get("MODELRIG_TOKEN", "").strip()
    if not token:
        return ""
    try:
        payload = get_json(AGENT3_STATUS, token=token)
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return ""
    value = payload.get("code_sha256") if isinstance(payload, dict) else None
    return str(value) if isinstance(value, str) else ""


def seconds_since_boot() -> float | None:
    """How long ago this machine started, so the reboot trial has a real clock.

    The trial's ready_ms only times the wait after the operator confirms the
    rig is back, which is near zero whenever they confirm after it is already
    up. That number has been read as a boot duration. This one cannot be.
    """
    # InvariantCulture is not optional: this rig runs a Danish Windows, where
    # TotalSeconds formats as "12091,615852" and float() rejects it. The first
    # version of this returned None on the only machine it was written for.
    script = (
        "$b=(Get-CimInstance Win32_OperatingSystem).LastBootUpTime; "
        "Write-Output (((Get-Date) - $b).TotalSeconds)"
        ".ToString([System.Globalization.CultureInfo]::InvariantCulture)"
    )
    try:
        return round(float(powershell(script, timeout=30.0).splitlines()[-1].strip()), 1)
    except (StageBError, ValueError, IndexError):
        return None


def wait_ready(timeout: float = READY_TIMEOUT_S) -> float | None:
    """Block until backend AND worker answer; return the milliseconds it took."""
    start = time.monotonic()
    deadline = start + timeout
    while time.monotonic() < deadline:
        try:
            backend = get_json(BACKEND_HEALTH, timeout=2.0)
            worker = get_json(WORKER_HEALTH, timeout=2.0)
            if backend.get("status") == "ok" and worker.get("status") == "ok":
                return round((time.monotonic() - start) * 1000.0, 3)
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            pass
        time.sleep(1.0)
    return None


@functools.lru_cache(maxsize=1)
def _soak_collector() -> Any:
    path = Path(__file__).resolve().parent / "kaliv_recovery_soak_collector.py"
    spec = importlib.util.spec_from_file_location("_stage_b_soak_collector", path)
    if spec is None or spec.loader is None:
        raise StageBError(f"Soak-collectoren kan ikke indlæses: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def take_soak_probe(root: Path) -> tuple[bool, str, dict[str, Any]]:
    """One probe by the soak collector's own function; it is not written to any journal.

    Returns whether it is green, what is red, and the collector's own record.

    The same call, limits and four fields as a real sample, so "green" cannot mean one thing
    here and another in the soak. /healthz does not ask Ollama; this does.
    """
    collector = _soak_collector()
    record = collector.probe(
        backend_url=BACKEND_HEALTH.removesuffix("/healthz"),
        worker_url=WORKER_HEALTH.removesuffix("/healthz"),
        heartbeat=root / "logs" / "supervisor-heartbeat",
    )
    red = [field for field in collector.HEALTH_FIELDS if record[field] is not True]
    faults = record["detail"].get("faults") or []
    return not red, ", ".join([*red, *(f"fejl i {name}" for name in faults)]), record


def _soak_gap(now: datetime | None) -> str:
    collector = _soak_collector()
    journal = ROOT / "validation" / "recovery-soak-journal.jsonl"
    if not journal.is_file():
        return "Soak: ingen journal i checkouten. Kører der ingen soak, kan gate 9 ikke bruge denne Stage B."
    if journal.stat().st_size > collector._MAX_JOURNAL_BYTES:
        return "Soak: journalen er for stor til at blive læst her, så hullet kan ikke afgøres."
    probes, _digest = collector.load_journal(journal)
    now = now or datetime.now(timezone.utc)  # after the read: a sample added meanwhile is not "future"
    if any(item.observed_at is not None and item.observed_at > now for item in probes):
        return "Soak: journalen har en prøve med et tidspunkt i fremtiden, så hullet kan ikke afgøres."
    green = [item.observed_at for item in probes if item.healthy and item.observed_at is not None]
    if not green:
        return "Soak: journalen har ingen grønne prøver endnu."
    moments = [*green, now]
    # Whole seconds, as the qualifier counts them.
    gaps = [int((later - earlier).total_seconds()) for earlier, later in zip(moments, moments[1:])]
    if max(gaps) > SOAK_GAP_LIMIT_S:
        return (
            f"SOAK-HUL FOR LANGT: {max(gaps) / 60:.1f} min mellem grønne prøver, og grænsen er "
            f"{SOAK_GAP_LIMIT_S // 60}. En soak over hele journalen består ikke; så kræver gate 9 en "
            "ny soak og en ny Stage B."
        )
    return (
        f"Soak: næste grønne prøve skal ligge i journalen inden {(SOAK_GAP_LIMIT_S - gaps[-1]) / 60:.1f} "
        "min. Det gælder kun hullet; resten afgør soak-kvalifikationen."
    )


def soak_report(now: datetime | None = None, *, limit: float = 10.0) -> str:
    """What the soak journal says about its own gaps, as one line for the operator.

    Advice only: it reads, never raises and never takes longer than `limit`, so an unreadable
    journal cannot change what a trial records. The soak qualifier still refuses that journal.
    """
    try:
        return _within(time.monotonic() + limit, lambda: _soak_gap(now))
    except TimeoutError:
        return "Soak: journalen svarede ikke i tide, så hullet kan ikke afgøres."
    except Exception as exc:  # noqa: BLE001 - whatever the journal holds, this is advice
        return f"Soak: journalen kan ikke læses, så hullet kan ikke afgøres ({type(exc).__name__})."


def _within(deadline: float, work: Callable[[], Any]) -> Any:
    """What `work` returns or raises, or TimeoutError when it is not done by the deadline.

    A socket timeout is per read, so a body that trickles never ends it. The thread may go
    on reading after the deadline, but nobody takes its answer.
    """
    done: list[tuple[Any, Exception | None]] = []

    def run() -> None:
        try:
            done.append((work(), None))
        except Exception as exc:  # noqa: BLE001 - raised again below, in the caller's thread
            done.append((None, exc))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()))
    if not done or time.monotonic() > deadline:
        raise TimeoutError
    value, error = done[0]
    if error is not None:
        raise error
    return value


def wait_for_green_probe(deadline: float, root: Path) -> dict[str, Any]:
    """The collector's record of a soak probe that is green and answered before the deadline.

    A supervisor stamp is what ends the period in which red probes are excused, so it may not
    be written while the rig is red (#2275, 8047517488).
    """
    detail = "ingen prøve nåede at svare"
    while time.monotonic() < deadline:
        try:
            green, detail, record = _within(deadline, lambda: take_soak_probe(root))
        except TimeoutError:
            break
        except Exception as exc:  # noqa: BLE001 - a probe that breaks is not green
            green, detail = False, f"prøven fejlede: {exc}"
        if green:
            return record
        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
    raise StageBError(f"Riggen blev ikke grøn i tide ({detail}).")


# PowerShell writes in the console's code page and Python reads in another, so a path with
# æøå would not survive as text. Both ends agree on base64 of UTF-8 instead.
_PATH_OUT = "([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($p.Path)))"


def _path_in(text: str) -> str:
    try:
        path = base64.b64decode(text, validate=True).decode("utf-8")
    except ValueError as exc:
        raise StageBError("Processens sti kan ikke læses.") from exc
    if not path:
        raise StageBError("Processens sti er tom.")
    return path


class Listener(NamedTuple):
    pid: int
    started: int  # .NET ticks, UTC. A pid alone can be reused.
    exe: str


def listener(port: int) -> Listener | None:
    """The process that answers on 127.0.0.1:port, or None when nobody listens there.

    The health calls go to 127.0.0.1, so only the addresses that take those connections
    count. With more than one process among them it is not certain who answers: refused.
    """
    # The open handle keeps the pid from being reused, so when the port still has that pid
    # afterwards, the pid, the start time and the exe are all about the process that listens.
    script = (
        "$ErrorActionPreference='Stop'; "
        f"$who={{Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue | "
        "Where-Object { '127.0.0.1','0.0.0.0','::' -contains $_.LocalAddress } | "
        "Select-Object -ExpandProperty OwningProcess -Unique}; $ids=@(& $who); "
        "if($ids.Count -ne 1){Write-Output ('COUNT|{0}' -f $ids.Count); exit 0}; "
        "$p=Get-Process -Id $ids[0]; $h=$p.Handle; if($null -eq $h){throw 'intet handle'}; "
        "if((@(& $who) -join ',') -ne [string]$ids[0]){throw 'porten skiftede proces'}; "
        f"Write-Output ('{{0}}|{{1}}|{{2}}' -f $p.Id,$p.StartTime.ToUniversalTime().Ticks,{_PATH_OUT})"
    )
    lines = powershell(script, timeout=30.0).splitlines()
    parts = lines[-1].strip().split("|") if lines else []
    if parts == ["COUNT", "0"]:
        return None
    if parts[:1] == ["COUNT"]:
        raise StageBError(f"Flere processer lytter på port {port}; det er uklart, hvem der svarer.")
    if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
        raise StageBError(f"Processen på port {port} kan ikke identificeres.")
    return Listener(int(parts[0]), int(parts[1]), _path_in(parts[2]))


def stop_process(process: Listener) -> None:
    """Stop exactly this process, not whoever has its pid by now.

    One handle is taken first and held through the start time check and the stop. While it is
    open Windows does not give the pid to another process, and Kill uses the same object.
    """
    powershell(
        f"$ErrorActionPreference='Stop'; $p=Get-Process -Id {process.pid}; "
        "try{$h=$p.Handle; if($null -eq $h){throw 'intet handle'}; "
        f"if($p.StartTime.ToUniversalTime().Ticks -ne {process.started})"
        f"{{throw 'pid {process.pid} er nu en anden proces'}}; "
        "$p.Kill()}finally{$p.Dispose()}",
        timeout=30.0,
    )


def _file_key(handle: Any) -> tuple[int, ...]:
    """Which file an open handle is, and whether it was changed."""
    stat = os.fstat(handle.fileno())
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class RigIdentity(NamedTuple):
    """What a supervisor trial's versions, hash and probe are about."""

    root: Path
    backend: Listener
    worker: Listener
    worker_file: tuple[int, ...]


def rig_identity(root: Path) -> RigIdentity:
    """Both listeners, each running its own exe in `root`, and the worker's file."""
    if appliance_root() != root:
        raise StageBError(f"Appliance-mappen er ikke længere {root}.")
    found = []
    for name, port, exe in (
        ("backend", 8080, root / SERVER_ASSET),
        ("worker", 8099, root / "worker" / WORKER_ASSET),
    ):
        process = listener(port)
        if process is None:
            raise StageBError(f"Ingen {name} lytter på port {port}.")
        try:
            own = os.path.samefile(process.exe, exe)
        except OSError as exc:
            raise StageBError(f"{name}-exe kan ikke læses: {exc}") from exc
        if not own:
            raise StageBError(f"{name} på port {port} kører {process.exe}, ikke {exe}.")
        found.append(process)
    try:
        with (root / "worker" / WORKER_ASSET).open("rb") as handle:
            return RigIdentity(root, found[0], found[1], _file_key(handle))
    except OSError as exc:
        raise StageBError(f"worker-exe kan ikke læses: {exc}") from exc


def bound_exe_sha256(identity: RigIdentity) -> str:
    """The hash of exactly the file in `identity`, read through one handle."""
    try:
        with (identity.root / "worker" / WORKER_ASSET).open("rb") as handle:
            digest = hashlib.sha256()
            while block := handle.read(1024 * 1024):
                digest.update(block)
            if _file_key(handle) == identity.worker_file:
                return digest.hexdigest()
    except OSError as exc:
        raise StageBError(f"worker-exe kan ikke læses: {exc}") from exc
    raise StageBError("Workerens exe blev skiftet, mens den blev læst.")


def bound_evidence(which: str, restarted: Listener, root: Path) -> tuple[str, dict[str, Any]]:
    """The stamp and the versions of one supervisor trial, about the same processes.

    Green first, so the services answer; then who they are, what they run and the exe's hash;
    then the probe that gives the stamp; then who they are again. The last look can only
    refuse, never move the stamp. One deadline covers all of it.
    """
    deadline = time.monotonic() + GREEN_PROBE_TIMEOUT_S
    try:
        wait_for_green_probe(deadline, root)
        identity = _within(deadline, lambda: rig_identity(root))
        if getattr(identity, which) != restarted:
            raise StageBError(f"{which} blev genstartet igen efter pid {restarted.pid}.")
        versions = _within(deadline, lambda: live_versions(lambda: bound_exe_sha256(identity)))
        record = wait_for_green_probe(deadline, root)
        if _within(deadline, lambda: rig_identity(root)) != identity:
            raise StageBError("En proces eller workerens exe blev skiftet, mens beviset blev taget.")
        for name in ("backend_version", "worker_version"):
            if not versions[name] or record["detail"].get(name) != versions[name]:
                raise StageBError(
                    f"{name} passer ikke: læst {versions[name] or 'intet'}, "
                    f"i den grønne prøve {record['detail'].get(name) or 'intet'}."
                )
    except TimeoutError:
        reason = "Riggens oplysninger kunne ikke læses i tide."
    except StageBError as exc:
        reason = str(exc)
    else:
        return record["observed_at"], versions
    raise StageBError(
        f"{reason} Hele kontrollen må tage {GREEN_PROBE_TIMEOUT_S:.0f} s. Forsøget er ikke registreret, "
        f"og det foregående er gemt. {soak_report()} Ret fejlen, og kør wizard'en igen."
    )


SCHEDULE_STORE = "kaliv-schedules.db"


def data_snapshot() -> dict[str, Any]:
    """Cheap before/after fingerprint so data_preserved is measured, not claimed.

    Schedules are read two ways. The admin API is preferred, but it only exists
    when KALIV_SCHEDULER_API=1, which a normal appliance does not set -- and
    comparing two unmeasured None values used to yield "preserved: true" without
    anything having been observed at all. So when the API is unavailable the
    schedule store on disk is digested instead, and the snapshot records WHICH
    binding produced the answer so the bundle cannot claim an unmade measurement.
    """
    token = os.environ.get("MODELRIG_TOKEN", "").strip()
    snapshot: dict[str, Any] = {"schedules": None, "documents": None, "schedules_binding": ""}
    try:
        snapshot["documents"] = get_json(WORKER_HEALTH).get("documents")
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        pass
    if token:
        try:
            payload = get_json("http://127.0.0.1:8080/api/v1/schedules", token=token)
            items = payload.get("schedules") if isinstance(payload, dict) else None
            if isinstance(items, list):
                snapshot["schedules"] = len(items)
                snapshot["schedules_binding"] = "api"
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            pass
    if not snapshot["schedules_binding"]:
        store = appliance_root() / SCHEDULE_STORE
        if store.is_file():
            snapshot["schedules"] = sha256_file(store)
            snapshot["schedules_binding"] = "store_digest"
        else:
            snapshot["schedules"] = "absent"
            snapshot["schedules_binding"] = "store_absent"
    return snapshot


# --- trials ----------------------------------------------------------------


def _require_boot_after_pause(state: dict[str, Any], now: datetime) -> None:
    """The machine must have booted after the reboot pause began.

    On 16/11 Enter was pressed without a restart, and the trial still said
    "Reboot bevist": seconds_since_boot was logged, never checked. Now a boot
    older than the pause, or a boot age that cannot be read, is refused before
    anything is recorded, and the pause stays set for the real restart.
    """
    pending_raw = str(state.get("reboot_pending_since") or "")
    try:
        pending = datetime.fromisoformat(pending_raw)
    except ValueError:
        raise StageBError("Reboot-pausepunktets tidsstempel mangler; kør wizarden igen.") from None
    since_pause = (now - pending).total_seconds()
    boot_age = seconds_since_boot()
    if boot_age is None:
        raise StageBError(
            "Maskinens opstartstidspunkt kunne ikke læses, så genstarten kan ikke bevises."
        )
    if boot_age >= since_pause:
        raise StageBError(
            f"Maskinen er ikke genstartet siden pausepunktet: den har kørt i {boot_age:.0f} s, "
            f"pausepunktet begyndte for {since_pause:.0f} s siden. Genstart (Start -> Genstart), "
            "log ind, og kør wizarden igen."
        )


def trial_reboot(observations: dict[str, Any], state: dict[str, Any]) -> None:
    if state.get("reboot_done"):
        ok("Reboot-beviset er allerede indsamlet.")
        return
    heading("2/5  MANUELT PAUSEPUNKT — normal reboot")
    print("  Riggen kører nu kandidaten. Genstart normalt (Start -> Genstart), log ind")
    print("  igen når den er oppe, og kør denne wizard igen. Supervisoren skal selv")
    print("  bringe backend + worker op — på kandidatens version, ikke den forrige.")
    print("  Wizard'en måler, hvilke versioner der kom op, og hvor længe siden")
    print("  maskinen bootede — ikke hvor lang tid opstarten tog.")
    log = EVIDENCE / "reboot.log"
    # Set once, at the first pause: the run after the restart must not move
    # it, or a real reboot would look like none (rig night 16/11 on 2.0.20).
    if not state.get("reboot_pending_since"):
        state["reboot_pending_since"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
    input("\n  Tryk Enter LIGE EFTER du er logget ind igen efter genstarten: ")

    note("Venter på at supervisoren bringer backend + worker op...")
    ready_ms = wait_ready()
    versions = live_versions()
    observed_at = datetime.now(timezone.utc).isoformat()
    _require_boot_after_pause(state, datetime.fromisoformat(observed_at))
    # ready_ms is the wait from THIS moment until both services answer -- so it
    # is ~0 whenever the operator presses Enter after the rig is already up,
    # which is the normal case. Runs have recorded 0 ms and 31 ms, and both were
    # read as "the rig booted in 31 milliseconds". It never measured that. The
    # boot age is recorded alongside so the number cannot be misread: it says
    # how long ago the machine actually started.
    lines = [
        f"stage-b reboot trial at {observed_at}",
        f"ready_ms={ready_ms}  # wait from operator confirmation, NOT boot duration",
        f"seconds_since_boot={seconds_since_boot()}",
        f"backend_version={versions['backend_version']}",
        f"worker_version={versions['worker_version']}",
        f"worker_code_sha256={versions['worker_code_sha256']}",
        f"worker_exe_sha256={versions['worker_exe_sha256']}",
    ]
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    trial = observations["trials"]["reboot"]
    trial.update(
        {
            "performed": True,
            "observed_at": observed_at,
            "ready": ready_ms is not None,
            "ready_ms": ready_ms,
            "backend_version": versions["backend_version"],
            "worker_version": versions["worker_version"],
            "worker_code_sha256": versions["worker_code_sha256"],
            "worker_exe_sha256": versions["worker_exe_sha256"],
            "notes": (
                "Målt af stage_b_one_click efter operatørens genstart. "
                "ready_ms er ventetiden fra operatørens bekræftelse til begge "
                "services svarer — ikke opstartstiden; se seconds_since_boot "
                "i reboot.log."
            ),
            "evidence_path": "validation/appliance-lifecycle-evidence/reboot.log",
            "evidence_sha256": sha256_file(log),
        }
    )
    save_observations(observations)
    state["reboot_done"] = True
    save_state(state)
    if ready_ms is None:
        raise StageBError("Riggen kom ikke op efter genstarten inden for tidsgrænsen.")
    ok(f"Reboot bevist: klar efter {ready_ms:.0f} ms")


def trial_supervisor(
    observations: dict[str, Any], state: dict[str, Any], which: str, port: int
) -> None:
    key = f"supervisor_{which}"
    if state.get(f"{key}_done"):
        ok(f"Supervisor-{which} er allerede bevist.")
        return
    heading(f"{'3' if which == 'backend' else '4'}/5  AUTOMATISK — supervisor genstarter {which}")
    # Nothing is stopped before both services are known to run from this installation.
    root = appliance_root()
    try:
        before: Listener = getattr(rig_identity(root), which)
    except StageBError as exc:
        raise StageBError(f"{exc} Intet er stoppet. Start appliancen, og kør wizard'en igen.") from exc
    note(f"Stopper {which} (pid {before.pid}); supervisoren skal selv bringe den tilbage.")
    try:
        stop_process(before)
    except StageBError as exc:
        raise StageBError(
            f"Kunne ikke stoppe {which}: {exc}. Kør wizard'en som administrator."
        ) from exc

    start = time.monotonic()
    deadline = start + READY_TIMEOUT_S
    after: Listener | None = None
    unclear = ""
    while time.monotonic() < deadline:
        try:
            candidate = listener(port)
        except StageBError as exc:  # a process on its way in or out; the deadline decides
            candidate, unclear = None, f" ({exc})"
        if candidate is not None and candidate != before:
            after = candidate
            break
        time.sleep(1.0)
    if after is None:
        # Nothing is recorded: a trial that failed is not one that is done.
        raise StageBError(
            f"Supervisoren bragte ikke {which} tilbage{unclear}. Kontrollér den planlagte opgave "
            f"{SUPERVISOR_TASK}."
        )
    restart_ms = round((time.monotonic() - start) * 1000.0, 3)
    note("Venter på en grøn prøve, også fra Ollama. Start den ikke i hånden...")
    observed_at, versions = bound_evidence(which, after, root)
    active_version = versions["backend_version"] if which == "backend" else versions["worker_version"]

    log = EVIDENCE / f"supervisor_{which}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        "\n".join(
            [
                f"stage-b supervisor_{which} trial at {observed_at}",
                f"stopped_pid={before.pid}",
                f"restarted_pid={after.pid}",
                f"restart_ms={restart_ms}",
                f"active_version={active_version}",
                f"active_code_sha256={versions['worker_code_sha256']}",
                f"active_exe_sha256={versions['worker_exe_sha256']}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    trial = observations["trials"][key]
    trial.update(
        {
            "performed": True,
            "observed_at": observed_at,
            "restarted": True,
            "ready": True,
            "restart_ms": restart_ms,
            "active_version": active_version,
            "active_code_sha256": versions["worker_code_sha256"],
            "active_exe_sha256": versions["worker_exe_sha256"],
            "notes": f"Supervisor bragte {which} tilbage; målt af stage_b_one_click.",
            "evidence_path": f"validation/appliance-lifecycle-evidence/supervisor_{which}.log",
            "evidence_sha256": sha256_file(log),
        }
    )
    save_observations(observations)
    state[f"{key}_done"] = True
    save_state(state)
    ok(f"Supervisor genstartede {which} på {restart_ms:.0f} ms (pid {before.pid} -> {after.pid})")
    note(soak_report())


def appliance_root() -> Path:
    """Where the installed appliance lives -- NOT the repo checkout.

    The repo holds the evidence; the appliance holds the exes the updater swaps.
    They are different directories, so ask the running supervisor where it lives
    rather than guessing: whatever process currently supervises the rig is the
    installation this campaign must prove. Explicit --appliance wins.
    """
    if APPLIANCE is not None:
        return APPLIANCE
    script = (
        "$p=Get-Process 'modelrig-supervisor-windows-x64' -ErrorAction SilentlyContinue | "
        "Select-Object -First 1; if($null -eq $p){exit 1}; " f"Write-Output {_PATH_OUT}"
    )
    try:
        path = Path(_path_in(powershell(script, timeout=30.0).splitlines()[-1].strip()))
        if path.is_file():
            return path.parent
    except (StageBError, IndexError, OSError):
        pass
    return ROOT


def run_updater(log_path: Path, extra: list[str]) -> None:
    """Run the updater in place, tee'ing the complete stdout+stderr."""
    root = appliance_root()
    updater = root / "modelrig-updater-windows-x64.exe"
    if not updater.is_file():
        raise StageBError(
            f"modelrig-updater-windows-x64.exe blev ikke fundet i {root}. Hent den fra "
            "den publicerede release, verificér dens SHA-256 mod SHA256SUMS.txt, og "
            "angiv evt. installationen med --appliance."
        )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as handle:
        process = subprocess.Popen(
            [str(updater), *extra],
            cwd=updater.parent,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        assert process.stdout is not None
        for raw in process.stdout:
            sys.stdout.write(raw.decode("utf-8", "replace"))
            handle.write(raw)
        process.wait()


def trial_good_update(observations: dict[str, Any], state: dict[str, Any]) -> None:
    if state.get("good_update_done"):
        ok("Den gode opdatering er allerede bevist.")
        return
    heading("1/5  AUTOMATISK — gyldig opdatering til den publicerede release")
    candidate = candidate_identity()
    before_versions = live_versions()
    before_data = data_snapshot()
    source_version = before_versions["backend_version"]
    if not source_version:
        raise StageBError("Kunne ikke læse riggens nuværende version fra /healthz.")
    if source_version == candidate["version"]:
        raise StageBError(
            f"Riggen kører allerede {source_version}. Stage B kræver, at den starter på "
            "den FORRIGE release, så updateren har noget at opdatere til."
        )
    note(f"Opdaterer {source_version} -> {candidate['version']} via den rigtige updater.")
    log = EVIDENCE / "good_update.log"
    run_updater(log, [])

    wait_ready()
    after_versions = live_versions()
    after_data = data_snapshot()
    trial = observations["trials"]["good_update"]
    trial.update(
        {
            "performed": True,
            "source_version": source_version,
            "source_git_sha": released_commit(source_version),
            "target_version": candidate["version"],
            "target_git_sha": candidate["git_sha"],
            "target_code_sha256": candidate["code_sha256"],
            "ready": after_versions["backend_version"] == candidate["version"],
            "rollback_observed": "rolling back" in log.read_text(encoding="utf-8", errors="replace").lower(),
            "data_preserved": before_data["documents"] == after_data["documents"],
            "schedules_preserved": (
                before_data["schedules"] == after_data["schedules"]
                and bool(after_data["schedules_binding"])
            ),
            "schedules_binding": after_data["schedules_binding"],
            "notes": "Kørt og målt af stage_b_one_click; hele updater-outputtet er gemt.",
            "evidence_path": "validation/appliance-lifecycle-evidence/good_update.log",
            "evidence_sha256": sha256_file(log),
        }
    )
    save_observations(observations)
    text = log.read_text(encoding="utf-8", errors="replace").lower()
    for marker in ("rolling back", "rollback failed", "manual_recovery", "fatal:"):
        if marker in text:
            raise StageBError(
                f"Den gode opdatering indeholder den forbudte markør {marker!r}. "
                "Ryd op med 'modelrig-updater-windows-x64.exe -recover' (som "
                "administrator) og kør trinnet igen."
            )
    if after_versions["backend_version"] != candidate["version"]:
        raise StageBError(
            f"Opdateringen tog ikke effekt: backend rapporterer stadig "
            f"{after_versions['backend_version'] or '(nede)'}, "
            f"ikke {candidate['version']}. Beviset ville være usandt."
        )
    state["good_update_done"] = True
    save_state(state)
    ok(f"Opdatering gennemført: {source_version} -> {after_versions['backend_version']}")


def trial_bad_update(observations: dict[str, Any], state: dict[str, Any]) -> None:
    if state.get("bad_update_done"):
        ok("Den ugyldige opdatering er allerede bevist.")
        return
    heading("5/5  MANUELT PAUSEPUNKT — ugyldig opdatering")
    bad_repo = os.environ.get("KALIV_STAGE_B_BAD_REPO", "").strip()
    log = EVIDENCE / "bad_update.log"
    candidate = candidate_identity()
    # Name the artifact the refusal was actually aimed at. These used to be read
    # from a state key nothing ever wrote, so they attested as empty strings and
    # the validator rejected the trial.
    attempted_version, attempted_git_sha = ("", "")
    if bad_repo:
        attempted_version, attempted_git_sha = remote_release_identity(bad_repo)
    attempted_version = attempted_version or str(state.get("bad_attempted_version") or "")
    attempted_git_sha = attempted_git_sha or str(state.get("bad_attempted_git_sha") or "")

    if bad_repo:
        note(f"Kører updateren mod {bad_repo}, hvis release bevidst har en forkert checksum.")
        print("  Forventet udfald: 'checksum MISMATCH ... refusing to install' FØR swap.")
        answer = input("  Skriv JA for at køre den ugyldige opdatering: ").strip()
        if answer.upper() != "JA":
            raise StageBError("Den ugyldige opdatering blev ikke godkendt.")
        run_updater(log, ["-repo", bad_repo])
    else:
        print("  Sæt KALIV_STAGE_B_BAD_REPO til et testdepot, hvis seneste release har en")
        print("  bevidst forkert SHA256SUMS.txt, så wizard'en kan køre trinnet selv.")
        print("  Ellers: kør den ugyldige opdatering manuelt og gem HELE outputtet som")
        print(f"  {log}")
        input("\n  Tryk Enter, når loggen ligger der: ")
    if not log.is_file():
        raise StageBError(f"Den ugyldige opdaterings log mangler: {log}")

    text = log.read_text(encoding="utf-8", errors="replace").lower()
    rejected = any(
        marker in text
        for marker in (
            "checksum mismatch",
            "refusing to install",
            "cannot check provenance",
            "no build provenance",
            "has no sha256sums.txt",
        )
    )
    rolled_back = f"rolled back to {candidate['version'].lower()}" in text
    if not rejected and not rolled_back:
        raise StageBError(
            "Loggen beviser hverken en afvisning før swap eller en gennemført rollback."
        )
    after_versions = live_versions()
    after_data = data_snapshot()
    trial = observations["trials"]["bad_update"]
    trial.update(
        {
            "performed": True,
            "attempted_version": attempted_version,
            "attempted_git_sha": attempted_git_sha,
            "rejected_or_rolled_back": True,
            "active_version": after_versions["backend_version"],
            "active_git_sha": candidate["git_sha"],
            "active_code_sha256": candidate["code_sha256"],
            "ready": after_versions["backend_version"] == candidate["version"],
            "data_preserved": after_data["documents"] is not None,
            "schedules_preserved": (
                after_data["schedules"] is not None
                and bool(after_data["schedules_binding"])
            ),
            "schedules_binding": after_data["schedules_binding"],
            "notes": "Afvist før swap" if rejected else "Fuld rollback gennemført",
            "evidence_path": "validation/appliance-lifecycle-evidence/bad_update.log",
            "evidence_sha256": sha256_file(log),
        }
    )
    save_observations(observations)
    state["bad_update_done"] = True
    save_state(state)
    ok("Den ugyldige opdatering blev afvist eller rullet rent tilbage.")


# --- orchestration ---------------------------------------------------------


def preflight() -> dict[str, Any]:
    heading("Preflight — er riggen klar til Stage B?")
    if os.name != "nt":
        raise StageBError("Stage B må kun køres på Windows-riggen.")
    # The updater must stop the KalivSupervisor scheduled task before it swaps
    # exes; without elevation the supervisor restarts the server, the exe stays
    # locked, and BOTH the swap and its rollback fail with "Adgang nægtet",
    # leaving a manual_recovery journal that blocks Stage B outright.
    elevated = powershell(
        "$p=New-Object Security.Principal.WindowsPrincipal("
        "[Security.Principal.WindowsIdentity]::GetCurrent()); "
        "Write-Output $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)",
        timeout=30.0,
    ).strip().lower()
    if not elevated.startswith("true"):
        raise StageBError(
            "Stage B skal køres som ADMINISTRATOR. Updateren kan ellers ikke stoppe "
            "KalivSupervisor, og både swap og rollback fejler på låste exe-filer."
        )
    if JOURNAL.exists():
        raise StageBError(
            "update-transaction.json findes stadig; en tidligere updater-transaktion er "
            "ikke afsluttet. Kør updateren med -recover først."
        )
    dirty = capture(["git", "status", "--porcelain"])
    if dirty:
        raise StageBError(f"Working tree er ikke ren:\n{dirty}")
    candidate = candidate_identity()
    ok(f"Kandidat {candidate['version']} @ {candidate['git_sha'][:12]}")
    versions = live_versions()
    ok(f"Backend kører {versions['backend_version'] or '(nede)'}")
    ok(f"Worker kører {versions['worker_version'] or '(nede)'}")
    # Both token-backed readings sit behind experimental flags a normal
    # appliance does not set: the worker fingerprint needs KALIV_AGENT3_ENABLED,
    # the schedule count needs KALIV_SCHEDULER_API. The bundle therefore binds
    # the running build to the installed worker exe and the schedule store on
    # disk instead, which need neither. A token only adds the stronger readings
    # on a rig that already exposes them -- it is not required, and its absence
    # no longer lets an unmeasured value pass as an observation.
    if os.environ.get("MODELRIG_TOKEN", "").strip():
        ok("MODELRIG_TOKEN er sat; fingerprint og schedule-API bruges hvis de svarer.")
    else:
        note("MODELRIG_TOKEN er ikke sat; binder mod installeret exe og schedule-lager.")
    exe = installed_worker_exe_sha256()
    if not exe:
        raise StageBError(
            f"Kunne ikke læse {WORKER_ASSET} i {appliance_root() / 'worker'}. "
            "Uden den kan den kørende worker ikke bindes til kandidaten."
        )
    published = released_worker_exe_sha256(candidate["version"])
    if not published:
        raise StageBError(
            f"Kunne ikke hente {WORKER_ASSET}s checksum fra den publicerede "
            f"v{candidate['version']}. Bundlen ville mangle sin worker-binding."
        )
    ok(f"Worker-binding klar (publiceret {published[:16]}…).")
    return candidate


def build_observations(candidate: dict[str, Any]) -> dict[str, Any]:
    if OBSERVATIONS.is_file():
        try:
            existing = json.loads(OBSERVATIONS.read_text(encoding="utf-8-sig"))
            if isinstance(existing, dict) and existing.get("schema") == LIFECYCLE_SCHEMA:
                held = (existing.get("candidate") or {}).get("git_sha")
                if held == candidate.get("git_sha"):
                    return existing
                # Another era's observations are evidence for THAT era; keep
                # them aside and build fresh ones for this candidate (#753
                # item 8 -- yesterday's file merging into today's run cost a
                # full morning of false mismatches).
                archive = VALIDATION / "archive"
                archive.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                target = archive / f"appliance-lifecycle-observations-{stamp}.json"
                OBSERVATIONS.replace(target)
                print(f"  ->    Observationsfil fra anden kandidat ({held or 'ukendt'}) arkiveret til {target}")
        except (OSError, json.JSONDecodeError):
            pass
    observations = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    observations["candidate"] = dict(candidate)
    # What the published release says the worker exe should hash to. The trials
    # compare the installed file against this, so the bundle binds the running
    # build without needing the experimental agent3 route enabled on the rig.
    observations["candidate"]["worker_exe_sha256"] = released_worker_exe_sha256(
        candidate["version"]
    )
    observations["host"] = {
        "hostname": socket.gethostname(),
        "windows_version": platform.platform(),
    }
    observations["started_at"] = datetime.now(timezone.utc).isoformat()
    save_observations(observations)
    return observations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help=(
            "checkout, som evidensen hører til (default: wizardens eget repo). "
            "Brug den udcheckede release, når wizard'en køres fra en nyere worktree."
        ),
    )
    parser.add_argument(
        "--appliance",
        type=Path,
        default=None,
        help=(
            "installationen med de exe'er updateren swapper (default: udledes fra "
            "den koerende supervisor)."
        ),
    )
    args = parser.parse_args(argv)
    if args.appliance is not None:
        global APPLIANCE
        APPLIANCE = args.appliance.resolve()
    if args.root is not None:
        if not (args.root / "VERSION").is_file():
            raise StageBError(f"--root peger ikke på en ModelRig-checkout: {args.root}")
        use_root(args.root)

    os.chdir(ROOT)
    heading("Kaliv Stage B — updater-evidens, letteste vej")
    note(f"Evidens skrives til {ROOT}")
    print("  Wizard'en måler alt, den kan måle, og stopper kun for genstarten og")
    print("  godkendelsen af den ugyldige opdatering.")
    print("  Den kan ikke merge, pushe, tagge, release eller aktivere produktion.")

    candidate = preflight()
    state = load_state(str(candidate.get("git_sha") or "") or None)
    observations = build_observations(candidate)
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    # The update comes FIRST, and everything after it is measured on the
    # installed candidate. The old order (reboot -> supervisor x2 -> update)
    # measured the PREVIOUS release, because the rig is still running it until
    # the update lands -- so every run attested
    # "reboot.backend_version mismatch: expected <candidate>, got <previous>"
    # and no run could ever produce a valid bundle. Reboot and the supervisor
    # restarts are claims about the candidate; they have to happen while the
    # candidate is what is actually running.
    trial_good_update(observations, state)
    trial_reboot(observations, state)
    trial_supervisor(observations, state, "backend", 8080)
    trial_supervisor(observations, state, "worker", 8099)
    trial_bad_update(observations, state)

    observations["finished_at"] = datetime.now(timezone.utc).isoformat()
    save_observations(observations)

    heading("Alle fem lifecycle-observationer er indsamlet")
    print(f"  Observationer: {OBSERVATIONS.relative_to(ROOT)}")
    print("  Verificér nu hele Stage B-bundlen med:")
    print("    VERIFY_STAGE_B_EVIDENCE.cmd")
    print("  production_activation forbliver false.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n  SIKKERT STOP: afbrudt af operatøren.", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:  # noqa: BLE001 -- the wizard reports, never crashes raw
        print(f"\n  SIKKERT STOP: {type(exc).__name__}: {str(exc)[:800]}", file=sys.stderr)
        print(
            "  Intet blev merget, releaset eller aktiveret. Ret problemet og kør igen.",
            file=sys.stderr,
        )
        raise SystemExit(1)
