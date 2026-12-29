"""Real-Windows contract for scripts/ollama-egress-lock.ps1 (#2545, decision F option A).

Run on the Windows gate (the runner is elevated):
``python tests/support/windows_ollama_egress_lock_contract.py``.

The fake Ollama directory holds:
  * ``ollama.exe``  - a copy of this Python interpreter, used as a fake daemon that listens;
  * ``ollama app.exe`` and ``lib/ollama/ollama_llama_server.exe`` - copies of the system curl.exe.
Every "blocked" assertion has a positive control: the unmodified system curl.exe (or this
Python) reaches the same URL in the same moment, so the block is attributable to the rule.

With ``KALIV_FROZEN_WORKER_EXE`` set (the windows-worker-package job), the FROZEN worker --
the binary a release ships -- is started against the same attested daemon and must give the
same admission over HTTP, from the HKLM marker alone. The port that answers is bound to the
started process tree, and the tree and its working directory must be gone afterwards.

The restart check is deterministic: the watchdog is paused across the restart, so the
attestation in force when the worker decides is the one read before it -- fresh, and still
naming the old daemon. A pass that attests the new daemon in between is not possible, and
nothing but an observed refusal counts. ``KALIV_EGRESS_CONTRACT_ONLY_FROZEN=1``
stops the run after those checks (the full contract runs in the Windows tool-isolation job)
and skips the public-internet controls, which the admission does not depend on: they are
neither run nor counted there.

A tamper that Windows itself refuses to apply is printed as SKIP with the error and is NOT
counted as a pass. The watchdog (InstallWatch/Watch/RemoveWatch) runs as a real SYSTEM
scheduled task. Not covered here (physical rig gate): a real Ollama daemon and runners, Group
Policy, IPv6 when the runner has no route.
"""
from __future__ import annotations

import glob
import importlib.util
import http.server
import json
import re
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ollama-egress-lock.ps1"
GROUP = f"Kaliv Ollama egress lock CI {uuid.uuid4().hex[:8]}"
passed = failed = 0
FROZEN_WORKER = os.environ.get("KALIV_FROZEN_WORKER_EXE", "").strip()
ONLY_FROZEN = os.environ.get("KALIV_EGRESS_CONTRACT_ONLY_FROZEN", "") == "1"
FROZEN_CHECKS = 6  # every frozen check below; the run fails unless exactly these executed
frozen_state: dict = {"checks": 0}


class _FrozenOnlyDone(Exception):
    """The frozen-worker checks are done and only they were asked for."""


_QUIESCE_SPEC = importlib.util.spec_from_file_location(
    "egress_lease_quiesce", Path(__file__).resolve().parent / "egress_lease_quiesce.py")
lease_quiesce = importlib.util.module_from_spec(_QUIESCE_SPEC)
_QUIESCE_SPEC.loader.exec_module(lease_quiesce)
_TREE_SPEC = importlib.util.spec_from_file_location(
    "process_tree", Path(__file__).resolve().parent / "process_tree.py")
process_tree = importlib.util.module_from_spec(_TREE_SPEC)
_TREE_SPEC.loader.exec_module(process_tree)


def check(condition: bool, name: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


if os.name != "nt":
    print("SKIP: Windows only")
    sys.exit(0)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


IDLE_PORT = free_port()


def lock(mode: str, ollama_dir: Path, *extra: str, port: int = IDLE_PORT, offline: bool = True) -> tuple[int, dict]:
    args = ["pwsh", "-NoProfile", "-File", str(SCRIPT), "-Mode", mode, "-OllamaDir", str(ollama_dir),
            "-Group", GROUP, *(["-Port", str(port)] if port else []), *extra]
    if mode == "Check" and offline:
        args.append("-Offline")
    proc = subprocess.run(args, capture_output=True, text=True, timeout=300)
    line = (proc.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        out = json.loads(line)
    except json.JSONDecodeError:
        out = {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, out


def ps(command: str) -> tuple[bool, str]:
    proc = subprocess.run(["pwsh", "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; {command}"],
                          capture_output=True, text=True, timeout=120)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def _profile_line(command: str) -> tuple[str, str] | None:
    """(local, effective) state of the Public profile after `command`, or None if unreadable."""
    try:
        ok, out = ps(command)
    except (OSError, subprocess.SubprocessError) as exc:
        ok, out = False, repr(exc)
    parts = (out.splitlines() or [""])[-1].split(" ")
    if ok and len(parts) == 2 and parts[0].startswith("local=") and parts[1].startswith("effective="):
        return parts[0][len("local="):], parts[1][len("effective="):]
    print(f"  INFO: the Public firewall profile could not be read ({out[-200:]})")
    return None


READ_PROFILE = ("$l = (Get-NetFirewallProfile -Profile Public).Enabled; "
                "$e = (Get-NetFirewallProfile -Profile Public -PolicyStore ActiveStore).Enabled; ")
SAY_PROFILE = '"local=$l effective=$e"'


def public_profile(on: bool) -> bool:
    """Switch the Public firewall profile and read it back. True only when it is verified.

    Both stores are read: the local one that is changed, and ActiveStore, the effective one the
    product's own check reads; a group policy can make them differ (#2703 review 6496564930).
    On means the local value the machine had before the first change. `profile_touched` is set
    before the attempt and cleared only by a verified switch back on (review 6496111454, P2.3)."""
    global profile_touched, profile_original
    if profile_original is None:
        first = _profile_line(READ_PROFILE + SAY_PROFILE)
        # Nothing is changed that could not be put back, or not be verified as put back: a
        # command that succeeds can still answer with an empty value (review 6496870121, P2.3a).
        if first is None or first[0] not in ("True", "False", "NotConfigured") or first[1] != "True":
            print(f"  INFO: the Public firewall profile is left alone: no usable value to restore ({first})")
            return False
        profile_original = first[0]
    local, effective = (profile_original, "True") if on else ("False", "False")
    profile_touched = True
    seen = _profile_line(
        f"Set-NetFirewallProfile -Profile Public -Enabled {local}; "
        f"foreach ($i in 1..20) {{ {READ_PROFILE}"
        f"if (\"$l\" -eq '{local}' -and \"$e\" -eq '{effective}') {{ break }}; Start-Sleep -Milliseconds 500 }}; {SAY_PROFILE}")
    if seen != (local, effective):
        print(f"  INFO: the Public firewall profile is not verified: wanted {(local, effective)}, read {seen}")
        return False
    if on:
        profile_touched = False
    return True


def task_registered(name: str) -> bool:
    """Whether the task exists. Raises when that cannot be read: unknown is not 'gone'."""
    ok, out = ps(f"\"count=$(@(Get-ScheduledTask | Where-Object {{ $_.TaskName -eq '{name}' }}).Count)\"")
    last = (out.splitlines() or [""])[-1]
    if not ok or last not in ("count=0", "count=1"):
        raise RuntimeError(f"whether the task '{name}' exists could not be read ({out[-200:]})")
    return last == "count=1"


def rule_names() -> list[str]:
    _, out = ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.Name }}")
    return [n for n in out.splitlines() if n.strip()]


def reach(exe: Path, url: str, *flags: str) -> bool:
    proc = subprocess.run([str(exe), "-s", "-o", "NUL", "-w", "%{http_code}", "--max-time", "8",
                           "--noproxy", "*", *flags, url], capture_output=True, text=True, timeout=30)
    return proc.returncode == 0 and proc.stdout.strip() not in ("", "000")


def sites_reached(probe, urls: tuple[str, ...], attempts: int = 6) -> tuple[str, ...]:
    """The sites `probe(url)` reaches now, before the lock. One site that does not answer the
    runner is not a missing network, so all are tried twice, and again only while none answers.

    A later "blocked" counts only for these sites: that an executable cannot reach a site it
    never reached says nothing about the lock (#2703 review 6496111454, P2.1)."""
    got: list[str] = []
    for attempt in range(attempts):
        got += [url for url in urls if url not in got and probe(url)]
        if len(got) == len(urls) or (got and attempt >= 1):
            break
        time.sleep(3)
    return tuple(url for url in urls if url in got)


def blocked_with_control(exe: Path, urls: tuple[str, ...], *flags: str, attempts: int = 6) -> tuple[bool, bool]:
    """(blocked in EVERY attempt, control reached before and after in at least one attempt).

    The internet can flake; a flaky control is retried on the next site, but the fake is never
    allowed through. Both sides are asked for the same site in the same round. `urls` are the
    sites `exe` reached before the lock (sites_reached); with none, nothing can be proven."""
    if not urls:
        return False, False
    blocked_all, control_ok = True, False
    for attempt in range(attempts):
        url = urls[attempt % len(urls)]
        control_a = reach(CURL, url, *flags)
        still_blocked = not reach(exe, url, *flags)  # P2.12: probed in EVERY round, no short-circuit
        blocked_all = blocked_all and still_blocked
        control_b = reach(CURL, url, *flags)
        control_ok = control_ok or (control_a and control_b)
        if control_ok:
            break
        time.sleep(3)  # the runner's internet flakes now and then; the blocked side is checked every round
    return blocked_all, control_ok


PY_ENV = {**os.environ, "PYTHONHOME": sys.base_prefix, "NO_PROXY": "*"}
# An HTTP error status is still an answer from the server: the connection went out and came
# back, exactly what the lock must stop. curl's reach() already counts any status as reached;
# the Python probe used to call it FAILED. On #2597 test-windows-tool-isolation failed three
# times: twice on this Python probe, never on curl, and once on the watchdog's attestation
# (fixed in #2598). Counting an HTTP error as REACHED makes the blocked side stricter, not
# weaker. tests/workflow_egress_probe_semantics.py runs PROBE and probe_verdict against a
# local server (200, 403, 503, a closed port) on Linux.
# A blocked check needs a clear FAILED (py_blocked); output that is neither is never taken for
# a block (review 6368716884: startup output before REACHED made a real escape look blocked).
PROBE = ("import sys,urllib.request,urllib.error\n"
         "try:\n urllib.request.urlopen(sys.argv[1],timeout=8); print('REACHED')\n"
         "except urllib.error.HTTPError as e: print('REACHED http', e.code)\n"
         "except Exception as e: print('FAILED', type(e).__name__, str(e)[:120])")


def probe_verdict(stdout: str) -> str:
    """'reached', 'failed' or 'unknown', from the probe's own verdict line.

    Every line is looked at, so startup output before the verdict does not hide it. A verdict
    line is exactly 'REACHED', 'REACHED http <digits>' or 'FAILED <type> ...'. Exactly one kind
    of verdict line must be there; none, or both kinds, is 'unknown' (review 6368716884).
    """
    reached = failed = False
    for line in stdout.splitlines():
        line = line.strip()
        parts = line.split(" ")
        if line == "REACHED" or (len(parts) == 3 and parts[:2] == ["REACHED", "http"] and parts[2].isdigit()):
            reached = True
        elif len(parts) >= 2 and parts[0] == "FAILED" and parts[1].isidentifier():
            failed = True
    if reached and not failed:
        return "reached"
    if failed and not reached:
        return "failed"
    return "unknown"


def probe_result(returncode: int, stdout: str) -> str:
    """The verdict of a finished probe. It ends with 0 after printing either verdict; any other
    end is 'unknown', whatever it printed (review 6369245070: a process that connected and then
    died must not read as blocked)."""
    return probe_verdict(stdout) if returncode == 0 else "unknown"


def _probe(exe: Path, url: str) -> str:
    out = subprocess.run([str(exe), "-c", PROBE, url], capture_output=True, text=True, timeout=30, env=PY_ENV)
    verdict = probe_result(out.returncode, out.stdout)
    if verdict != "reached":  # say why, so the next miss is a diagnosis and not a guess
        print(f"  INFO: python probe {Path(exe).name} -> {url}: {verdict}: {(out.stdout or out.stderr).strip()[:200]!r}")
    return verdict


def py_reach(exe: Path, url: str) -> bool:
    """True only on a clear REACHED. For the positive controls and the control interpreter."""
    return _probe(exe, url) == "reached"


def py_blocked(exe: Path, url: str) -> bool:
    """True only on a clear FAILED. Unknown output is never evidence that the lock blocked."""
    return _probe(exe, url) == "failed"


def py_blocked_with_control(exe: Path, urls: tuple[str, ...], attempts: int = 6) -> tuple[bool, bool]:
    """(blocked in EVERY attempt, the control interpreter reached the same site in the last one).

    As blocked_with_control, for the Python probe. Each round asks one site, the next round the
    next: on #2676 www.microsoft.com let curl through and timed out for Python three times in a
    row, so the control failed with the lock intact. Both sides of a round ask the SAME site, so
    a block is only ever proven against a site that answers the control in that round."""
    if not urls:  # reached nothing before the lock: nothing can be proven
        return False, False
    blocked_all = True
    for attempt in range(attempts):
        url = urls[attempt % len(urls)]
        still_blocked = py_blocked(exe, url)  # probed in EVERY round, no short-circuit; unknown is not blocked
        blocked_all = blocked_all and still_blocked
        if py_reach(Path(sys.executable), url):
            return blocked_all, True
        if attempt < attempts - 1:
            time.sleep(3)
    return blocked_all, False


# An IPv4-mapped IPv6 connection (#2545, condition 3 before activation): a real dual-stack
# socket, AF_INET6 with IPV6_V6ONLY off, connected to ::ffff:<IPv4>. The address is IPv6 on
# the socket and IPv4 on the wire, so it is the case where a rule written as separate IPv4
# and IPv6 ranges could miss. An IPv6 socket on Windows is v6-only unless the program
# switches that off, so the probe does it itself: it is the interpreter, which is also the
# fake daemon.
MAPPED_PROBE = ("import socket,sys\n"
                "s=None\n"
                "try:\n"
                " s=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)\n"
                " s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,0)\n"
                " s.settimeout(8)\n"
                " s.connect(('::ffff:'+sys.argv[1],int(sys.argv[2])))\n"
                " print('CONNECTED',s.getpeername()[0])\n"
                "except Exception as e:\n"
                " print('FAILED',type(e).__name__,getattr(e,'winerror',None) or getattr(e,'errno',None))\n"
                "finally:\n"
                " if s is not None: s.close()")


def mapped_connect(exe: Path, ipv4: str, port: int) -> tuple[bool, str]:
    """(connected, what the probe printed). Connected means the TCP handshake completed on an
    AF_INET6 socket that was asked for ::ffff:<ipv4>; the printed peer goes in the log."""
    out = subprocess.run([str(exe), "-c", MAPPED_PROBE, ipv4, str(port)],
                         capture_output=True, text=True, timeout=30, env=PY_ENV)
    line = out.stdout.strip() or f"no output ({out.stderr.strip()[-160:]})"
    return line.startswith("CONNECTED "), line


def public_ipv4(host: str) -> str | None:
    """One IPv4 address of host, resolved here so that both sides connect to the same address."""
    try:
        infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return None
    return infos[0][4][0] if infos else None


def outside_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body: bytes, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path
        if p == "/slow":
            time.sleep(90)
        self.send(b"ok")


CURL = Path(shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe")
base = Path(tempfile.mkdtemp(prefix="kaliv-egress-ct-"))
work = base / "Ollama"
(work / "lib" / "ollama").mkdir(parents=True)
daemon_exe = work / "ollama.exe"
shutil.copy2(sys.executable, daemon_exe)
for dll in glob.glob(os.path.join(os.path.dirname(sys.executable), "*.dll")):
    shutil.copy2(dll, work)
fake = work / "ollama app.exe"
runner = work / "lib" / "ollama" / "ollama_llama_server.exe"
shutil.copy2(CURL, fake)
shutil.copy2(CURL, runner)

server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
loop_url = f"http://127.0.0.1:{port}/"
lan_url = f"http://{outside_address()}:{port}/"
NET_URL = "https://www.microsoft.com/"
# One site can turn a probe away while it answers another (#2676; 159401599933: the app did
# not reach it before the lock was applied, the runner did).
NET_URLS = (NET_URL, "https://github.com/", "https://www.cloudflare.com/")
background: list[subprocess.Popen] = []
profile_touched = False
profile_original: str | None = None
override_rule = f"KalivCI-override-{uuid.uuid4().hex[:8]}"
watch_state: dict = {}


DAEMON = """
import http.server as h, socket
keep = []
class H(h.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path == "/bindwild":  # the SAME process adds an IPv6 wildcard listener
            s = socket.socket(socket.AF_INET6)
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind(("::", PORT))
            s.listen()
            keep.append(s)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")
h.ThreadingHTTPServer((HOST, PORT), H).serve_forever()
"""


def start_daemon(host: str, dport: int) -> subprocess.Popen:
    code = DAEMON.replace("HOST", repr(host)).replace("PORT", str(dport))
    p = subprocess.Popen([str(daemon_exe), "-c", code], env=PY_ENV, cwd=str(base),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    background.append(p)
    for _ in range(40):
        try:
            socket.create_connection(("127.0.0.1", dport), timeout=0.5).close()
            return p
        except OSError:
            time.sleep(0.25)
    return p


def stop(p: subprocess.Popen) -> None:
    p.kill()
    p.wait()


def daemon_with_reused_number(dport: int, orphans: int = 40, seconds: int = 90) -> tuple[subprocess.Popen | None, int, list[int]]:
    """(the daemon, an older process whose dead parent had the daemon's number, all such processes).

    Windows chooses the numbers, so this makes many processes whose parents have ended and then
    starts daemons until one is given a dead parent's number. (None, 0, ...) if none was."""
    sleeper = "import time; time.sleep(1800)"
    launch = ("import subprocess, sys; "
              f"print(subprocess.Popen([sys.executable, '-c', {sleeper!r}], stdin=subprocess.DEVNULL, "
              "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)")
    child_of: dict[int, int] = {}
    for _ in range(orphans):
        parent = subprocess.Popen([sys.executable, "-c", launch], stdout=subprocess.PIPE, text=True)
        child_of[parent.pid] = int(parent.communicate(timeout=60)[0])
        del parent  # the last handle: Windows may give the number out again
    code = DAEMON.replace("HOST", repr("127.0.0.1")).replace("PORT", str(dport))
    until = time.time() + seconds
    while time.time() < until:
        d = subprocess.Popen([str(daemon_exe), "-c", code], env=PY_ENV, cwd=str(base),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if d.pid in child_of:
            background.append(d)
            for _ in range(80):
                try:
                    socket.create_connection(("127.0.0.1", dport), timeout=0.5).close()
                    break
                except OSError:
                    time.sleep(0.25)
            return d, child_of[d.pid], list(child_of.values())
        stop(d)
        del d
    return None, 0, list(child_of.values())


def process_snapshot() -> tuple[dict[int, int], set[int], dict[int, int]] | None:
    """({pid: parent pid} of every process, {pids whose image is the frozen exe},
    {pid: creation time in ticks}), asked of Windows itself -- not of the worker's own probe.
    None when Windows could not be asked. The creation times let process_tree tell a real
    child from a process that names a reused PID as its parent (#2662, job 157076394915)."""
    exe = FROZEN_WORKER.replace("'", "''")
    ok, out = ps("$all = Get-CimInstance Win32_Process; "
                 "$pairs = @($all | ForEach-Object { [string]$_.ProcessId + ':' + [string]$_.ParentProcessId + ':' + "
                 "$(if ($_.CreationDate) { [string]$_.CreationDate.ToUniversalTime().Ticks } else { '' }) }) -join ','; "
                 f"$same = @($all | Where-Object {{ $_.ExecutablePath -eq '{exe}' }} | ForEach-Object {{ $_.ProcessId }}) -join ','; "
                 "$pairs + '|' + $same")
    if not ok or "|" not in out:
        return None
    return process_tree.parse_snapshot(out.strip().splitlines()[-1])


def listening_pids(port: int) -> set[int] | None:
    """The PIDs that own a listening socket on ``port``, per Windows; None if it could not be asked."""
    ok, out = ps(f"@(Get-NetTCPConnection -LocalPort {port} -State Listen | "
                 "Select-Object -ExpandProperty OwningProcess -Unique) -join ','")
    if not ok:
        return None
    try:
        return {int(x) for x in out.strip().split(",") if x.strip()}
    except ValueError:
        return None


def start_frozen_worker(ollama_url: str) -> str | None:
    """Start the frozen worker (#2554) with NO lock configuration of its own: no KALIV_* or
    MODELRIG_* from this process, only its endpoint. The installed HKLM marker alone must
    make it require the lock. Returns its base URL, or None if it never answered."""
    before = process_snapshot()
    frozen_state["baseline"] = before[1] if before else None
    cwd = Path(tempfile.mkdtemp(prefix="kaliv-frozen-worker-"))
    fport = free_port()
    frozen_state["port"] = fport
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("KALIV_", "MODELRIG_", "PYTHON"))}
    env.update(MODELRIG_WORKER_HOST="127.0.0.1", MODELRIG_WORKER_PORT=str(fport), MODELRIG_OLLAMA_URL=ollama_url)
    out = open(cwd / "stdout.log", "wb")
    err = open(cwd / "stderr.log", "wb")
    proc = subprocess.Popen([FROZEN_WORKER], cwd=str(cwd), env=env, stdout=out, stderr=err)
    frozen_state.update(proc=proc, cwd=cwd, logs=(out, err))
    base_url = f"http://127.0.0.1:{fport}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(180):
        if proc.poll() is not None:
            return None
        try:
            with opener.open(base_url + "/healthz", timeout=2) as r:
                if json.loads(r.read()).get("service") == "modelrig-worker":
                    return base_url
        except (OSError, ValueError):
            time.sleep(1)
    return None


def frozen_verdict(base_url: str, endpoint: str) -> tuple[object, str, str]:
    """(admitted, mode, reason) as the frozen worker itself answers the backend's question."""
    url = base_url + "/internal/ollama-egress/admission?backend_endpoint=" + urllib.parse.quote(endpoint, safe="")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=20) as r:
            body = json.loads(r.read())
        return body.get("admitted"), str(body.get("mode")), str(body.get("reason"))
    except (OSError, ValueError) as exc:
        return None, "", f"{type(exc).__name__}: {exc}"


def frozen_check(condition: bool, name: str) -> None:
    frozen_state["checks"] += 1
    check(condition, name)


def frozen_tree_binding() -> tuple[bool, str]:
    """The port that answered /healthz is owned by the tree this test started, running the frozen
    exe -- not by something else that happened to listen there. Records the tree for cleanup."""
    snap = process_snapshot()
    owners = listening_pids(frozen_state["port"])
    if snap is None or owners is None:
        return False, "Windows could not be asked for the process table or the listener"
    parents, same, created = snap
    tree = process_tree.tree_of(frozen_state["proc"].pid, parents, created)
    if tree is None:
        return False, "the tree could not be determined: a process in it has no known creation time"
    frozen_state["tree"] = tree
    frozen_state["tree_created"] = {pid: created[pid] for pid in tree}
    return bool(owners) and owners <= tree and owners <= same, f"listener {sorted(owners)}, tree {sorted(tree)}"


def frozen_survivors() -> list[int] | None:
    """Processes of the started tree, or running the frozen exe, that are still there; None if
    Windows could not be asked or the answer depends on an unknown creation time.
    tests/support/process_tree.py says how a reused PID is told apart."""
    snap = process_snapshot()
    if snap is None:
        return None
    parents, same, created = snap
    baseline = frozen_state.get("baseline") or set()
    # No recorded tree (the binding could not determine it) is not a clean exit: None (P2.1a).
    return process_tree.survivors(frozen_state.get("tree_created"), parents, created, same, baseline)


def stop_frozen_worker() -> None:
    """Stop the frozen worker and PROVE it: a tree or a working directory left behind is a
    failure, not a shrug. Never raises -- the firewall and watchdog cleanup must still run."""
    proc = frozen_state.pop("proc", None)
    if proc is None:
        return
    try:
        was_running = proc.poll() is None
        # A onefile binary is a bootloader plus a child: kill the whole tree, as ci.yml does.
        kill = subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, text=True)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        survivors = frozen_survivors()
        for _ in range(20):
            if survivors == []:
                break
            time.sleep(1)
            survivors = frozen_survivors()
        # The verdict is what Windows shows afterwards, not taskkill's exit code: that is non-zero
        # whenever one process of the tree exits on its own between enumeration and kill.
        check(frozen_state.get("baseline") is not None and survivors == [] and proc.poll() is not None,
              f"cleanup: the frozen worker's process tree is gone, per Windows (survivors {survivors}, "
              f"root exited {proc.poll() is not None}, was running {was_running}, taskkill {kill.returncode}: "
              f"{' '.join((kill.stdout + kill.stderr).split())[:300]})")
    except Exception as exc:  # noqa: BLE001 - cleanup must go on
        check(False, f"cleanup: stopping the frozen worker raised {type(exc).__name__}: {exc}")
    for handle in frozen_state.pop("logs", ()):
        try:
            handle.close()
        except OSError:
            pass
    cwd = frozen_state.pop("cwd", None)
    if cwd is not None:
        if failed:
            for name in ("stdout.log", "stderr.log"):
                try:
                    tail = (cwd / name).read_text(encoding="utf-8", errors="replace")[-3000:]
                    print(f"  frozen worker {name} (tail):\n{tail}")
                except OSError:
                    pass
        for _ in range(10):
            shutil.rmtree(cwd, ignore_errors=True)
            if not cwd.exists():
                break
            time.sleep(1)
        check(not cwd.exists(), "cleanup: the frozen worker's working directory is removed")


try:
    print("\n-- before the lock (positive controls)")
    def retry(probe, attempts: int = 6) -> bool:  # a positive control may flake on the internet; retry it
        for attempt in range(attempts):
            if probe():
                return True
            if attempt < attempts - 1:
                time.sleep(3)
        return False

    if ONLY_FROZEN:
        # The frozen-only run proves the packaged binary's admission, which never touches the
        # internet: the watchdog attests from the firewall policy, and the binary probes local
        # sockets and processes. The egress block and its internet controls are proven by the
        # full run of this contract (tool-isolation job); a flaky public endpoint must not fail
        # the package job, and must not be counted as a pass here either.
        print("  INFO (not counted): internet controls are skipped in the frozen-only run; "
              "the full contract proves the egress block with its controls")
        check(reach(fake, loop_url), "the fake app reaches loopback")
    else:
        sites_before = {fake: sites_reached(lambda url: reach(fake, url), NET_URLS),
                        runner: sites_reached(lambda url: reach(runner, url), NET_URLS),
                        daemon_exe: sites_reached(lambda url: py_reach(daemon_exe, url), NET_URLS)}
        pre = {"app -> loopback": reach(fake, loop_url),
               "app -> internet": sites_before[fake], "runner -> internet": sites_before[runner],
               "daemon executable -> internet": sites_before[daemon_exe]}
        check(all(pre.values()),
              f"the fake daemon, app and runner reach loopback and the internet (not vacuous) ({pre})")
        mapped_ip = public_ipv4(urllib.parse.urlsplit(NET_URL).hostname or "")
        mapped_pre = {"resolved": mapped_ip is not None,
                      "daemon executable -> loopback": mapped_connect(daemon_exe, "127.0.0.1", port)[0],
                      "daemon executable -> internet": mapped_ip is not None
                      and retry(lambda: mapped_connect(daemon_exe, mapped_ip, 443)[0])}
        check(all(mapped_pre.values()),
              f"IPv4-mapped IPv6 socket: the daemon executable connects to loopback and to ::ffff:{mapped_ip} "
              f"before the lock (not vacuous) ({mapped_pre})")
    code, out = lock("Check", work)
    check(code == 1 and out.get("ok") is False, "Check reports not locked before Apply")

    print("\n-- Apply")
    code, out = lock("Apply", work)
    check(code == 0 and out.get("rules") == 3 and len(rule_names()) == 3, f"Apply creates one rule per executable ({out})")
    code, out = lock("Check", work)
    check(code == 0 and out.get("installation_locked") is True and "offline" in out.get("scope", ""),
          f"Check -Offline: installation locked, and the output says it is offline only ({out})")
    check(reach(fake, loop_url), "locked: loopback still works (Kaliv -> Ollama)")
    if not ONLY_FROZEN:
        for label, exe in (("ollama app.exe", fake), ("the runner", runner)):
            blocked, control = blocked_with_control(exe, sites_before[exe])
            check(blocked and control, f"locked: {label} -> internet blocked while the control gets through ({blocked}, {control})")
        blocked, control = py_blocked_with_control(daemon_exe, sites_before[daemon_exe])
        check(blocked and control, f"locked: the daemon executable -> internet blocked, control interpreter gets through ({blocked}, {control})")
        # The same executable, the same kind of socket, two targets. The public one must be
        # refused in every round while the unblocked interpreter connects to the same address
        # before and after; the loopback one must still connect, which shows that the refusal
        # comes from the remote address and not from the socket type or the copied interpreter.
        blocked, control, seen = mapped_ip is not None, False, []
        for _ in range(3 if mapped_ip else 0):
            control_a = mapped_connect(Path(sys.executable), mapped_ip, 443)[0]
            connected, line = mapped_connect(daemon_exe, mapped_ip, 443)
            seen.append(line)
            blocked = blocked and not connected  # probed in every round, no short-circuit
            control_b = mapped_connect(Path(sys.executable), mapped_ip, 443)[0]
            control = control or (control_a and control_b)
            if control:
                break
            time.sleep(3)
        check(blocked and control,
              f"locked: an IPv4-mapped IPv6 socket from the daemon executable to ::ffff:{mapped_ip} is blocked "
              f"while the control interpreter connects ({blocked}, {control}, {seen})")
        connected, line = mapped_connect(daemon_exe, "127.0.0.1", port)
        check(connected, f"locked: the same socket from the daemon executable still reaches loopback ({line})")
        if reach(CURL, NET_URL, "-6"):
            blocked, control = blocked_with_control(fake, (NET_URL,), "-6")
            check(blocked and control, "locked: IPv6 internet blocked, IPv6 control gets through")
        else:
            print("  SKIP (not counted): the runner has no IPv6 route; IPv6 is a rig-gate item")
    print(f"  INFO: own NIC address reachable while locked: {reach(fake, lan_url)} (control: {reach(CURL, lan_url)})")

    print("\n-- runtime: Check (no -Offline) binds to the daemon that actually listens")
    dport = free_port()
    code, out = lock("Check", work, port=dport, offline=False)
    check(code == 1 and any("no daemon" in p for p in out.get("runtime_problems", [])),
          f"no daemon listening -> not ok, even though the installation is locked ({out.get('runtime_problems')})")
    d = start_daemon("127.0.0.1", dport)
    code, out = lock("Check", work, port=dport, offline=False)
    check(code == 0 and out.get("runtime_problems") == [], f"the expected daemon on loopback -> ok ({out})")
    check(reach(CURL, f"http://127.0.0.1:{dport}/"), "and it serves on loopback while locked")
    stop(d)

    # Windows gives a dead parent's number out again. A daemon that gets it must not inherit the
    # processes that parent left behind (job 159722480231: lsass.exe and svchost.exe).
    sys.path.insert(0, str(ROOT / "worker"))
    from app import ollama_egress_lock as egress, ollama_egress_probe_windows as live
    first, second = (subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) for _ in range(2))
    order = [live.process_generation(p) for p in (os.getpid(), first.pid, second.pid)]
    check(None not in order and all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(order, order[1:])) and order[1] == live.process_generation(first.pid),
          f"Windows counts every new process up, and keeps the number it gave ({order})")
    _, asked = ps(f"$t = [regex]::Match((Get-Content -Raw -LiteralPath '{SCRIPT}'), \"(?s)Add-Type -Namespace Kaliv -Name Path -MemberDefinition @'\\r?\\n(.*?)\\r?\\n'@\").Groups[1].Value; "
                  f"Add-Type -Namespace Kaliv -Name Path -MemberDefinition $t; [Kaliv.Path]::Generation({first.pid}) -join ','")
    check(asked == "{},{}".format(*(order[1] or (0, 0))), f"and the watchdog's own reading is the same ({asked})")
    # Do the two numbers tell the same story on this Windows? The time moves in ticks, so
    # processes made side by side can share one. System (4) is made before the clock is ready
    # and gets a later time than its own first children, Registry and Secure System (seen 25/12);
    # it is never the daemon. For every other process and the holder of its parent's number the
    # two must agree, since that is what the rule rests on.
    rows = live.processes()
    pairs = {row[0]: live.process_generation(row[0]) for row in rows}
    names = {row[0]: row[2] for row in rows}
    every = sorted((pair, p) for p, pair in pairs.items() if pair and p != 4)
    swapped = [(names[p], a, names[q], b) for n, (a, p) in enumerate(every) for b, q in every[n + 1:] if b[1] < a[1]]
    print(f"  INFO: {len(every)} processes, {len(swapped)} pairs swapped: "
          f"{[(p, q, f'{(a[1] - b[1]) / 1e4:.1f} ms') for p, a, q, b in swapped[:12]]}")
    check(len(every) > 50 and all(a[1] - b[1] < 10_000_000 for _p, a, _q, b in swapped),
          f"both numbers put all {len(every)} processes in the same order, but for some made within a second of each other")
    edges = [(row[0], row[1]) for row in rows if row[1] != 4 and pairs.get(row[0]) and pairs.get(row[1])]
    odd = [(names[c], names[p]) for c, p in edges if (pairs[c][0] < pairs[p][0] and pairs[c][1] > pairs[p][1]) or (pairs[c][0] > pairs[p][0] and pairs[c][1] < pairs[p][1])]
    check(len(edges) > 20 and not odd, f"and never disagree about a process and the holder of its parent's number ({len(edges)}, {odd})")
    stop(first)
    stop(second)
    check(live.process_generation(0) is None, "no number for a process that cannot be asked")
    d, orphan, orphans = daemon_with_reused_number(dport)
    if d is None:
        print(f"  INFO: Windows did not give a daemon the number of a dead parent ({len(orphans)} candidates); "
              "the rule itself is tested in workflow_ollama_egress_family.py")
    else:
        _, parent_now = ps(f"(Get-CimInstance Win32_Process -Filter 'ProcessId={orphan}').ParentProcessId")
        check(parent_now == str(d.pid), f"Windows names the new daemon {d.pid} as the parent of the older process {orphan}")
        code, out = lock("Check", work, port=dport, offline=False)
        check(code == 0 and out.get("uncovered") == [] and orphan not in out.get("pids", []),
              f"a daemon with a reused number does not inherit older processes -> ok ({out.get('uncovered')}, {out.get('unknown_processes')})")
        numbers = lambda rows: {row[0]: live.process_generation(row[0]) for row in rows}
        table = live.processes()
        before = numbers(table)
        table = live.processes()
        known = egress.known_generations(before, numbers(table))
        young, old = known.get(d.pid, (0, 0)), known.get(orphan, (0, 0))
        check(0 < old[0] < young[0] and 0 < old[1] < young[1] and orphan in egress.daemon_family(table, d.pid, {}),
              f"the older process has the lower number, and the parent numbers alone would have counted it in ({old}, {young})")
        family = egress.daemon_family(table, d.pid, known)
        check(d.pid in family and orphan not in family, f"and Kaliv's own probe agrees ({sorted(family)})")
        stop(d)
    for pid in orphans:
        subprocess.run(["taskkill.exe", "/PID", str(pid), "/F"], capture_output=True)

    d = start_daemon("0.0.0.0", dport)
    code, out = lock("Check", work, port=dport, offline=False)
    check(code == 1 and any("non-loopback" in p for p in out.get("runtime_problems", [])),
          f"the daemon listening on 0.0.0.0 -> not ok ({out.get('runtime_problems')})")
    stop(d)
    code, out = lock("Check", work, port=port, offline=False)
    check(code == 1 and any("held by" in p for p in out.get("runtime_problems", []))
          and any(Path(sys.executable).name.lower() in u.lower() for u in out.get("uncovered", [])),
          f"another process on the port -> wrong identity and uncovered ({out.get('runtime_problems')})")

    print("\n-- idempotency")
    before = set(rule_names())
    code, out = lock("Apply", work)
    after = set(rule_names())
    check(code == 0 and len(after) == 3 and not (before & after) and out.get("removed_old_rules") == 3,
          "re-Apply replaces the old rules with a verified new set (count stable)")
    check(not reach(fake, NET_URL), "and the lock still holds")

    print("\n-- Check refuses every restricted rule (and Apply repairs it)")
    tampers = {
        "RemotePort 443 only": "-Protocol TCP -RemotePort 443",
        "Private profile only": "-Profile Private",
        "disabled": "-Enabled False",
        "one remote range only": "-RemoteAddress '0.0.0.0-126.255.255.255'",
        "local address restricted": "-LocalAddress 10.1.2.3",
        "wireless interfaces only": "-InterfaceType Wireless",
        "one service only": "-Service wuauserv",
        "one local user only": "-LocalUser 'D:(A;;CC;;;S-1-5-18)'",
        "platform restricted": "-Platform '6.2+'",
        "ICMP type": "-Protocol ICMPv4 -IcmpType 8",
    }
    for label, args in tampers.items():
        name = rule_names()[0]
        applied, err = ps(f"Set-NetFirewallRule -Name '{name}' {args}")
        if not applied:
            print(f"  SKIP (not counted): {label}: Windows refuses this tamper ({err[:160]})")
            continue
        code, out = lock("Check", work)
        check(code == 1 and out.get("restricted_rules"), f"{label}: Check reports not locked ({out.get('restricted_rules')})")
        code, _ = lock("Apply", work)
        code2, _ = lock("Check", work)
        check(code == 0 and code2 == 0 and len(rule_names()) == 3, f"{label}: Apply restores a verified lock")

    print("\n-- the policy around the rules")
    if public_profile(False):
        code, out = lock("Check", work)
        check(code == 1 and any("Public" in p for p in out.get("profile_problems", [])),
              f"a firewall profile switched off -> not locked ({out.get('profile_problems')})")
    else:
        print("  SKIP (not counted): cannot switch a profile off")
    check(public_profile(True), "the firewall profile is verified on again")
    applied, err = False, ""
    for variant in ("-Authentication Required -Encryption Required",
                    "-Authentication Required -Encryption Dynamic",
                    "-Authentication Required"):
        applied, err = ps(f"New-NetFirewallRule -Name '{override_rule}' -DisplayName '{override_rule}' -Direction Outbound "
                          f"-Action Allow -Program '{fake}' {variant} -OverrideBlockRules $true "
                          f"-RemoteMachine 'D:(A;;CC;;;S-1-5-11)' | Out-Null")
        if applied:
            break
    if applied:
        code, out = lock("Check", work)
        check(code == 1 and override_rule in out.get("override_block_rules", []),
              f"an enabled outbound allow rule that overrides block rules -> not locked ({out.get('override_block_rules')})")
    else:
        print(f"  SKIP (not counted): Windows refuses the override rule ({err[:160]})")
    ps(f"Remove-NetFirewallRule -Name '{override_rule}' -ErrorAction SilentlyContinue")

    print("\n-- reparse points are refused and existing rules stay")
    real = base / "elsewhere"
    real.mkdir()
    junction = work / "lib" / "jn"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(real)], capture_output=True, check=True)
    names = set(rule_names())
    code, out = lock("Apply", work)
    check(code == 2 and "reparse" in str(out.get("error")), "Apply refuses a junction inside the Ollama directory")
    check(set(rule_names()) == names and not reach(fake, NET_URL), "the refused Apply left the existing rules and the block intact")
    code, _ = lock("Check", work)
    check(code == 2, "Check refuses it too (exit 2, not 'locked')")
    os.rmdir(junction)
    alt_j = base / "AltJ"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(alt_j), str(real)], capture_output=True, check=True)
    shutil.copy2(CURL, real / "ollama.exe")
    p = subprocess.Popen([str(alt_j / "ollama.exe"), "-s", "--max-time", "60", "--noproxy", "*",
                          f"http://127.0.0.1:{port}/slow"], stdout=subprocess.DEVNULL)
    background.append(p)
    time.sleep(2)
    code, out = lock("Check", work)
    print(f"  INFO: process started through a junction reported as: {out.get('unknown_processes') or out.get('uncovered')}")
    check(code == 1, "a running ollama.exe outside the directory (started via a junction) -> not locked")
    stop(p)
    os.rmdir(alt_j)

    print("\n-- binding to what actually runs")
    alt = base / "OtherInstall"
    alt.mkdir()
    alt_exe = alt / "ollama.exe"
    shutil.copy2(CURL, alt_exe)
    p = subprocess.Popen([str(alt_exe), "-s", "--max-time", "80", "--noproxy", "*",
                          f"http://127.0.0.1:{port}/slow"], stdout=subprocess.DEVNULL)
    background.append(p)
    time.sleep(2)
    code, out = lock("Check", work)
    check(code == 1 and any("OtherInstall" in u for u in out.get("uncovered", [])),
          f"a running ollama.exe outside the directory is reported uncovered ({out.get('uncovered')})")
    code, out = lock("Apply", work)
    check(code == 1 and out.get("rules") == 3 and any("OtherInstall" in u for u in out.get("not_covered_outside_installation", [])),
          f"Apply gives rules only inside the installation; the outside process stays uncovered, so not locked ({code} {out.get('rules')})")
    code2, out2 = lock("Check", work)
    check(code2 == 1, "Check stays not locked while it runs")
    stop(p)

    print("\n-- Check is bound to Kaliv's own endpoint (-EnvFile)")
    env_file = base / "modelrig.env"
    wport = free_port()
    env_file.write_text(f"MODELRIG_OLLAMA_URL=http://127.0.0.1:{wport}  # comment, as on the rig\n")
    code, out = lock("Check", work, "-EnvFile", str(env_file), port=0, offline=False)
    check(code == 1 and any("does not enforce" in p for p in out.get("runtime_problems", [])),
          "an env file without KALIV_OLLAMA_EGRESS_LOCK=required is not a passing release gate")
    env_file.write_text(f"MODELRIG_OLLAMA_URL=http://127.0.0.1:{wport}  # comment, as on the rig\n"
                        "KALIV_OLLAMA_EGRESS_LOCK=required\n")
    code, out = lock("Check", work, "-EnvFile", str(env_file), port=0, offline=False)
    check(code == 1 and out.get("port") == wport and any("no daemon" in p for p in out.get("runtime_problems", [])),
          f"the port comes from MODELRIG_OLLAMA_URL ({out.get('port')} == {wport}, {out.get('runtime_problems')})")
    check(isinstance(out.get("inventory"), list) and len(out["inventory"]) == out.get("executables"),
          "Check lists the full inventory, not only a count")
    code, out = lock("Check", work, "-EnvFile", str(env_file), port=wport + 1, offline=False)
    check(code == 2 and "disagrees" in str(out.get("error")), "an explicit -Port that disagrees with the env file is refused")
    bad_env = base / "bad.env"
    bad_env.write_text("MODELRIG_OLLAMA_URL=http://10.0.0.5:11434\n")
    code, out = lock("Check", work, "-EnvFile", str(bad_env), port=0, offline=False)
    check(code == 2 and "not a loopback" in str(out.get("error")), "a non-loopback Ollama endpoint in the env file is refused")
    bad_env.write_text(f"MODELRIG_OLLAMA_URL=http://localhost:{wport}\n")
    code, out = lock("Check", work, "-EnvFile", str(bad_env), port=0, offline=False)
    check(code == 2, "'localhost' is refused too: the barrier binds exactly http://127.0.0.1:<port>")

    print("\n-- Apply fails closed in the middle of rule creation")
    names = set(rule_names())
    code, out = lock("Apply", work, "-FailAfterRules", "1")
    check(code == 1 and "existing rules kept" in str(out.get("error")) and set(rule_names()) == names,
          f"a failure after the first new rule leaves exactly the old rules ({out.get('error')})")
    check(not reach(fake, NET_URL), "and the block still holds")

    print("\n-- watchdog: a real SYSTEM task attests; Kaliv's admission binds it live (never a kill)")
    sys.path.insert(0, str(ROOT / "worker"))
    from app import ollama_egress_lock as EL  # noqa: E402

    task = f"Kaliv egress CI {uuid.uuid4().hex[:8]}"
    watch_parent = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / f"Kaliv-CI-{uuid.uuid4().hex[:8]}"
    watch_dir = watch_parent / "ollama-egress-lock"
    watch_state["task"], watch_state["dir"] = task, watch_parent
    attestation = watch_dir / "attestation.json"
    kaliv_url = f"http://127.0.0.1:{wport}"

    def last_run() -> dict:
        try:
            return json.loads(attestation.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def run_task(previous: str | None) -> dict:
        """The next attestation newer than `previous`. It can come from a pass that began before
        the call, so use it only where nothing the pass looks at has changed since `previous`,
        or where `previous` was read while the task was paused. After a change: one_pass_after."""
        ps(f"Start-ScheduledTask -TaskName '{task}'")
        for _ in range(120):
            now = last_run()
            if now.get("checked_at") and now.get("checked_at") != previous:
                return now
            time.sleep(1)
        return {}

    def until_state(state: str, seconds: int = 150) -> dict:
        """Run passes until one attests `state`. The task also fires every minute on its
        own, so 'the next new attestation' may be an older pass; poll the outcome."""
        deadline = time.time() + seconds
        now = last_run()
        while time.time() < deadline:
            now = run_task(now.get("checked_at"))
            if now.get("state") == state:
                return now
        return now

    def task_state() -> str:
        ok, st = ps(f"(Get-ScheduledTask -TaskName '{task}').State")
        return st.strip() if ok else ""

    def quiesced(change) -> str | None:
        """Make `change` with no watchdog pass in flight (tests/support/egress_lease_quiesce.py
        says why). Returns the baseline checked_at, read while paused, or None when a
        precondition failed: then nothing was changed (or the error says it was), the case
        is counted as failed, and its pass must not be run."""
        try:
            baseline = lease_quiesce.quiesce(
                disable=lambda: ps(f"Disable-ScheduledTask -TaskName '{task}' | Out-Null")[0],
                state=task_state,
                read_checked_at=lambda: last_run().get("checked_at"),
                enable=lambda: ps(f"Enable-ScheduledTask -TaskName '{task}' | Out-Null")[0]
                and task_state() in ("Ready", "Running", "Queued"),
                change=change,
                sleep=time.sleep,
            )
        except Exception as exc:  # noqa: BLE001 - QuiesceError, or a PowerShell timeout/OS error
            check(False, f"the lease situation changes with the task paused and a baseline read ({exc!r})")
            return None
        check(True, "the lease situation changes with the task paused and a baseline read")
        return baseline

    def run_task_past(seen: str | None) -> dict:
        """The first pass that started after the change: an attestation newer than `seen`."""
        if seen is None:
            return {}
        ps(f"Start-ScheduledTask -TaskName '{task}'")
        return lease_quiesce.wait_past(seen, read=last_run, sleep=time.sleep) or {}

    def must(ok: bool, why: str) -> None:
        if not ok:
            raise RuntimeError(why)

    once = f"{task} once"

    def once_status() -> tuple[str, int]:
        ok, out = ps(f"\"$((Get-ScheduledTask -TaskName '{once}').State) $((Get-ScheduledTaskInfo -TaskName '{once}').LastTaskResult)\"")
        state, _, code = (out.splitlines() or [""])[-1].partition(" ")
        must(ok and code.isdigit(), f"the status of the single pass could not be read ({out[-200:]})")
        return state, int(code)

    def attestation_stamp() -> int | None:
        try:
            return attestation.stat().st_mtime_ns
        except OSError:
            return None

    def attestation_snapshot() -> tuple[bytes, int] | None:
        try:
            return attestation.read_bytes(), attestation.stat().st_mtime_ns
        except OSError:
            return None

    def start_once() -> bool:
        return ps(f"Start-ScheduledTask -TaskName '{once}'")[0]

    def isolated_pass(change, run):
        """What `run` says about ONE identified pass after `change`; None (and a failed check)
        if the change failed or that pass gave no result. No other pass is ever used instead.

        The scheduled task stays disabled from before the change until the pass has ended. The
        pass is a second task without a trigger: the same action, as SYSTEM, started once. So
        nothing else can write the attestation, and an older pass cannot attest late
        (test-windows-tool-isolation 159052206538; #2703 review 6496111454, P2.2)."""
        got: list = []

        def register() -> bool:
            ok, out = ps(
                f"$w = Get-ScheduledTask -TaskName '{task}'; "
                "$p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest; "
                "$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) "
                "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
                f"Register-ScheduledTask -TaskName '{once}' -Action $w.Actions -Principal $p -Settings $s -Force | Out-Null")
            must(ok, f"the single pass could not be registered ({out[-300:]})")
            return True

        def change_and_run() -> None:
            change()
            got.append(lease_quiesce.run_isolated_pass(
                register=register,
                run=run,
                registered=lambda: task_registered(once),
                # Disabled is Task Scheduler's own word for: no instance queued or running.
                stop=lambda: ps(f"try {{ Stop-ScheduledTask -TaskName '{once}' }} catch {{ }}; Disable-ScheduledTask -TaskName '{once}' | Out-Null"),
                ended=lambda: once_status()[0] == "Disabled",
                remove=lambda: ps(f"Unregister-ScheduledTask -TaskName '{once}' -Confirm:$false"),
                sleep=time.sleep))

        return got[0] if quiesced(change_and_run) is not None and got else None

    def one_pass_after(change) -> dict:
        """What that one pass attested; {} if there is no result."""
        return isolated_pass(change, lambda: lease_quiesce.run_one_pass(
            stamp=attestation_stamp, start=start_once, status=once_status, read=last_run, sleep=time.sleep)) or {}

    def one_pass_refused(change) -> tuple[bool, str]:
        """Whether that one pass refused its own chain: exit 1, and it neither renews nor removes
        the attestation (review 6422318164, P1.1: no privileged write through a failed chain).

        Reading "the next finished run" of the scheduled task was not enough: a pass that had
        checked its chain before the change ended with 0 after it, and was taken for the
        refusal (jobs 159577966780 and 159602448009)."""
        return isolated_pass(change, lambda: lease_quiesce.refuse_one_pass(
            snapshot=attestation_snapshot, start=start_once, status=once_status, sleep=time.sleep)) or (False, "no result")

    def until_state_after(change, state: str, seconds: int = 150) -> dict:
        """Make `change` quiesced, then run passes until one that started after it attests
        `state`. Passes refused after a failed chain write nothing, so the attestation on file
        can be an old 'locked' one; only a newer checked_at counts (main 6e4eaa7c, 141/5)."""
        seen = quiesced(change)
        if seen is None:
            return {}
        deadline = time.time() + seconds
        got: dict = {}
        while time.time() < deadline:
            got = run_task_past(seen)
            if not got or got.get("state") == state:
                return got
            seen = got.get("checked_at")
        return got

    def admitted(url: str = kaliv_url) -> tuple[bool, str]:
        os.environ[EL.MODE_ENV] = "required"
        os.environ[EL.PATH_ENV] = str(attestation)
        v = EL.admission(url)
        return v["admitted"], v["reason"]

    # A pre-existing, user-writable chain with a planted file is REFUSED, and nothing is deleted.
    watch_dir.mkdir(parents=True)
    (watch_dir / "planted.txt").write_text("x")
    subprocess.run(["icacls", str(watch_dir), "/grant", "*S-1-5-32-545:(OI)(CI)M"], capture_output=True, check=True)
    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir), port=0)
    present, _ = ps(f"Get-ScheduledTask -TaskName '{task}' | Out-Null")
    check(code == 2 and "refused" in str(out.get("error")) and (watch_dir / "planted.txt").exists() and not present,
          f"an existing unprotected directory with a planted file is refused, nothing deleted, no task ({out.get('error')})")
    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(base / "x"), port=0)
    check(code == 2 and "ProgramData" in str(out.get("error")), "a watchdog directory outside <ProgramData>\\<name>\\<name> is refused")
    shutil.rmtree(watch_parent)  # the operator's cleanup, done here by the (administrator) test

    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir), port=0)
    check(code == 0 and out.get("ok") is True, f"InstallWatch creates the protected chain and registers the task ({out})")
    watch_state["marker"] = True
    state, marker_path = EL.read_marker()
    check(state == "installed" and Path(marker_path) == attestation, f"the HKLM marker names the attestation ({state}, {marker_path})")
    os.environ[EL.MODE_ENV] = "off"
    os.environ[EL.PATH_ENV] = str(base / "nowhere" / "attestation.json")
    check(EL.mode() == "required" and Path(EL.attestation_path()) == attestation,
          "P1.13: env 'off' and a divergent path override cannot hide the installed lock (mode required, marker path)")
    for target in (watch_parent, watch_dir):
        ok_acl, acl = ps(f"(Get-Acl -LiteralPath '{target}').Access | Where-Object {{ $_.IdentityReference -notmatch 'SYSTEM|Administrators' "
                         f"-and $_.FileSystemRights -match 'Write|Modify|FullControl|Delete|ChangePermissions|TakeOwnership|CreateFiles|AppendData' }} | "
                         f"ForEach-Object {{ $_.IdentityReference }}")
        check(ok_acl and acl == "", f"only SYSTEM and Administrators can change {target.name} ({acl!r})")
    first = {}
    for _ in range(120):
        first = last_run()
        if first.get("checked_at"):
            break
        time.sleep(1)
    ok, reason = admitted()
    check(first.get("state") == "locked-idle" and first.get("locked") is False and not ok,
          f"no daemon yet: 'locked-idle' does NOT admit (P1.10) ({first.get('state')}, {reason})")
    started_now: list[subprocess.Popen] = []
    r = one_pass_after(lambda: started_now.append(start_daemon("127.0.0.1", wport)))
    d = started_now[0] if started_now else start_daemon("127.0.0.1", wport)  # not started: already a failed check
    ok, reason = admitted()
    check(r.get("state") == "locked" and (r.get("daemon") or {}).get("pid") == d.pid and ok,
          f"the locked daemon is attested by PID and admitted -- the script's fingerprint equals Kaliv's ({reason})")
    frozen_url = None
    if FROZEN_WORKER:
        print("\n-- #2554: the FROZEN worker (what a release ships) answers the same admission")
        frozen_url = start_frozen_worker(kaliv_url)
        frozen_check(frozen_url is not None, "the frozen worker starts with no lock configuration of its own and answers /healthz")
        bound, detail = frozen_tree_binding() if frozen_url else (False, "it never answered")
        frozen_check(bound, f"FROZEN: the port that answered is owned by the started process tree, running the frozen exe ({detail})")
    if frozen_url:
        r = run_task(r.get("checked_at"))  # a fresh attestation: the binary may have taken a while to start
        f_ok, f_mode, f_reason = frozen_verdict(frozen_url, kaliv_url)
        frozen_check(f_ok is True and f_mode == "required" and admitted()[0],
                     f"FROZEN: the HKLM marker alone makes the lock required, and the attested daemon is admitted "
                     f"({f_ok}, {f_mode}, {f_reason})")
        f_ok, _, f_reason = frozen_verdict(frozen_url, f"http://127.0.0.1:{wport + 1}")
        frozen_check(f_ok is False and "different Ollama endpoints" in f_reason,
                     f"FROZEN: a backend on another endpoint is not admitted ({f_reason})")
    ok, reason = admitted(f"http://127.0.0.1:{wport + 1}")
    check(not ok, f"Kaliv on another endpoint is not admitted ({reason})")
    ok, reason = admitted(f"http://localhost:{wport}")
    check(not ok, f"Kaliv on 'localhost' (not the canonical endpoint) is not admitted ({reason})")
    # The restart check must OBSERVE the refusal. The watchdog is paused across it, so no pass can
    # attest the new daemon in between: the attestation in force when the worker decides is `held`,
    # read after the pause took effect -- fresh, and naming the old daemon. It is compared again
    # afterwards; a changed attestation, or any answer but the PID refusal, fails.
    r = run_task(r.get("checked_at"))
    paused, _ = ps(f"Disable-ScheduledTask -TaskName '{task}' | Out-Null")
    for _ in range(90):
        idle, state = ps(f"(Get-ScheduledTask -TaskName '{task}').State")
        if idle and state.strip() == "Disabled":
            break
        time.sleep(1)
    paused = paused and idle and state.strip() == "Disabled"
    held, old_pid = last_run(), d.pid
    stop(d)
    d = start_daemon("127.0.0.1", wport)
    ok, reason = admitted()
    pinned = (paused and bool(held.get("checked_at")) and (held.get("daemon") or {}).get("pid") == old_pid
              and old_pid != d.pid)
    check(pinned and not ok and ("attested daemon" in reason or "replaced" in reason) and last_run() == held,
          f"a restarted daemon (new PID) is refused within the attestation's lifetime, with the watchdog paused "
          f"and the attestation unchanged ({reason})")
    if frozen_url:
        f_ok, _, f_reason = frozen_verdict(frozen_url, kaliv_url)
        frozen_check(pinned and f_ok is False and ("attested daemon" in f_reason or "replaced" in f_reason)
                     and last_run() == held,
                     f"FROZEN: the binary's own live probe refuses a restarted daemon (new PID {d.pid}, attested "
                     f"{old_pid}), observed with the watchdog paused and the attestation unchanged ({f_ok}, {f_reason})")
    resumed, _ = ps(f"Enable-ScheduledTask -TaskName '{task}' | Out-Null")
    check(resumed, "the watchdog is resumed after the restart check")
    r = run_task(held.get("checked_at"))
    check(r.get("state") == "locked" and admitted()[0], "the next pass attests the new daemon -> admitted again")
    if frozen_url:
        f_ok, _, f_reason = frozen_verdict(frozen_url, kaliv_url)
        frozen_check(f_ok is True, f"FROZEN: admitted again after the next pass ({f_reason})")
    if FROZEN_WORKER:
        stop_frozen_worker()
        if ONLY_FROZEN:
            raise _FrozenOnlyDone
    stray_dir = base / "Stray"
    stray_dir.mkdir()
    shutil.copy2(CURL, stray_dir / "ollama.exe")
    p = subprocess.Popen([str(stray_dir / "ollama.exe"), "-s", "--max-time", "60", "--noproxy", "*",
                          f"http://127.0.0.1:{port}/slow"], stdout=subprocess.DEVNULL)
    background.append(p)
    time.sleep(2)
    ok, reason = admitted()
    check(not ok and "no attested firewall rule covers" in reason,
          f"an ollama.exe running from outside the installation is refused at once, before any pass ({reason})")
    stop(p)
    check(admitted()[0], "and admitted again once it is gone")
    at_once: list[tuple[bool, str]] = []

    def add_runner() -> None:  # asked while the task is paused: no pass can cover it first
        shutil.copy2(CURL, work / "lib" / "ollama" / "new_runner.exe")
        at_once.append(admitted())

    r = one_pass_after(add_runner)
    ok, reason = at_once[0] if at_once else (True, "the runner was not added")
    check(not ok and "installation changed" in reason, f"a new runner executable is refused at once, before any pass ({reason})")
    check(r.get("action") == "reapplied" and r.get("state") == "locked" and admitted()[0],
          f"the next pass covers it (re-Apply) and attests the new installation ({r.get('action')})")
    r = one_pass_after(lambda: must(ps(f"Set-NetFirewallRule -Name '{rule_names()[0]}' -Enabled False")[0],
                                      "the rule could not be disabled"))
    code, _ = lock("Check", work)
    check(r.get("action") == "reapplied" and r.get("state") == "locked" and code == 0 and admitted()[0],
          f"a disabled rule is repaired by re-Apply ({r.get('action')}, {r.get('state')})")
    r = one_pass_after(lambda: must(public_profile(False), "the Public profile is not off"))
    ok, reason = admitted()
    check(r.get("state") == "not-locked" and r.get("locked") is False and not ok,
          f"an unrepairable policy (profile off) -> not locked, Kaliv refuses ({reason})")
    check(d.poll() is None, "and the watchdog killed nothing (refusal is Kaliv's admission, not termination)")
    r = one_pass_after(lambda: must(public_profile(True), "the Public profile is not on again"))
    check(r.get("state") == "locked" and admitted()[0], "profile back on -> locked and admitted again")
    reach(CURL, f"http://127.0.0.1:{wport}/bindwild")
    ok, reason = admitted()
    check(not ok and "not on loopback only" in reason,
          f"the SAME attested PID adding an IPv6 wildcard listener is refused at once (no PID change) ({reason})")
    daemon = [d]
    at_once.clear()

    def restart_on_wildcard() -> None:
        stop(daemon[0])
        daemon[0] = start_daemon("0.0.0.0", wport)
        must(daemon[0].poll() is None and reach(CURL, f"http://127.0.0.1:{wport}/"), "the daemon does not answer on 0.0.0.0")
        at_once.append(admitted())

    r = one_pass_after(restart_on_wildcard)
    ok, reason = at_once[0] if at_once else (True, "the daemon was not restarted")
    check(not ok, f"the daemon restarted on 0.0.0.0 (wildcard, not loopback only) is refused at once ({reason})")
    check(r.get("state") == "wrong-daemon" and not admitted()[0], f"and the next pass does not attest it ({r.get('state')})")

    def back_on_loopback() -> None:
        stop(daemon[0])
        daemon[0] = start_daemon("127.0.0.1", wport)

    r = until_state_after(back_on_loopback, "locked")
    d = daemon[0]
    check(r.get("state") == "locked" and admitted()[0], "back on loopback -> locked and admitted")
    for bad in ("http://10.0.0.5:11434", f"http://localhost:{wport}"):
        r = one_pass_after(lambda bad=bad: env_file.write_text(f"MODELRIG_OLLAMA_URL={bad}\nKALIV_OLLAMA_EGRESS_LOCK=required\n"))
        check(r.get("state") == "endpoint-not-covered" and not admitted()[0],
              f"Kaliv configured for {bad} -> endpoint-not-covered, refused")
    r = until_state_after(lambda: env_file.write_text(
        f"MODELRIG_OLLAMA_URL=http://127.0.0.1:{wport}\nKALIV_OLLAMA_EGRESS_LOCK=required\n"), "locked")
    check(r.get("state") == "locked", "restored")

    print("\n-- #2584: the dedicated parent and the task are verified on every pass, not only at install")

    def kaliv_refuses_once_stale(seconds: int = 210) -> tuple[bool, str]:
        deadline = time.time() + seconds
        reason = ""
        while time.time() < deadline:
            ok, reason = admitted()
            if not ok:
                return True, reason
            time.sleep(5)
        return False, reason

    def read_task_sddl() -> tuple[bool, str]:
        return ps(f"$s = New-Object -ComObject Schedule.Service; $s.Connect(); "
                  f"$s.GetFolder('\\').GetTask('{task}').GetSecurityDescriptor(5)")

    def task_sddl() -> str:
        return read_task_sddl()[1].strip()  # for messages; a decision goes through read_task_sddl

    def set_task_sddl(sddl: str) -> tuple[bool, str]:
        return ps(f"$s = New-Object -ComObject Schedule.Service; $s.Connect(); "
                  f"$s.GetFolder('\\').GetTask('{task}').SetSecurityDescriptor('{sddl}', 0)")

    sddl = task_sddl()
    sids = set(re.findall(r"\(A;[^;]*;[^;]*;[^;]*;[^;]*;([^)]+)\)", sddl))
    owner = (re.match(r"O:([^D]+)D:", sddl) or [None, ""])[1]
    check(owner in {"SY", "BA", "S-1-5-18", "S-1-5-32-544"} and sids <= {"SY", "BA", "S-1-5-18", "S-1-5-32-544"} and sids,
          f"InstallWatch sets the task's owner and DACL: SYSTEM and Administrators only ({sddl})")

    # 1. The dedicated parent made changeable by Users after the install.
    gone, how = one_pass_refused(lambda: subprocess.run(
        ["icacls", str(watch_parent), "/grant", "*S-1-5-32-545:(M)"], capture_output=True, check=True))
    check(gone, f"a parent changeable by Users after the install: the next pass refuses and writes nothing ({how})")
    stale, reason = kaliv_refuses_once_stale()
    check(stale and attestation.exists(), f"and Kaliv refuses the unrenewed attestation once it is stale, the file left where it was ({reason})")
    r = until_state_after(lambda: (
        subprocess.run(["icacls", str(watch_parent), "/remove:g", "*S-1-5-32-545"], capture_output=True, check=True),
        subprocess.run(["icacls", str(watch_parent), "/grant", "*S-1-5-32-545:(OI)(CI)(RX)"], capture_output=True, check=True)),
        "locked")
    check(r.get("state") == "locked" and admitted()[0], "parent protected again -> locked and admitted")

    # 2. Foreign content in the dedicated parent.
    gone, how = one_pass_refused(lambda: (watch_parent / "planted.txt").write_text("x"))
    check(gone, f"foreign content in the dedicated parent: refused on the next pass, not only at install ({how})")
    r = until_state_after(lambda: (watch_parent / "planted.txt").unlink(), "locked")
    check(r.get("state") == "locked" and admitted()[0], "foreign content gone -> locked and admitted")

    # 3. The task made changeable by Users.
    gone, how = one_pass_refused(lambda: must(
        set_task_sddl("O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;BU)")[0], "the task's DACL could not be changed"))
    check(gone, f"a task Users may change: refused on the next pass ({task_sddl()}; {how})")
    good_sddl, users_own_it = "O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)", "O:BUD:P(A;;FA;;;SY)(A;;FA;;;BA)"

    def protect_the_task() -> None:
        must(set_task_sddl(good_sddl)[0], "the task's owner and DACL could not be put back")
        lease_quiesce.protected(read_task_sddl())

    r = until_state_after(protect_the_task, "locked")
    check(r.get("state") == "locked" and admitted()[0], "task DACL restored -> locked and admitted")

    # 3b. An untrusted owner with an otherwise accepted DACL (P1.2): the owner can rewrite it.
    # Not every Windows keeps such an owner. That is found out first, in a pause of its own and
    # put back in it, so that the case itself makes its change as the other four do: with the
    # scheduled task paused, right before the one pass (review 6501464523, P2.1).
    # Only a known "no" from Windows skips the case; an attempt that went wrong is a failed check.
    owner_tried: list[tuple[bool, str]] = []

    def change_the_owner() -> tuple[bool, str]:
        """One line: ok, or the HRESULT of the innermost exception, not its text."""
        return ps("try { $s = New-Object -ComObject Schedule.Service; $s.Connect(); "
                  f"$t = $s.GetFolder('\\').GetTask('{task}') }} catch {{ throw 'the task could not be opened' }}; "
                  f"try {{ $t.SetSecurityDescriptor('{users_own_it}', 0); 'owner-change=ok' }} "
                  "catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; "
                  "'owner-change=0x{0:X8}' -f $e.HResult }")

    def try_the_owner() -> None:
        owner_tried.append(lease_quiesce.try_users_as_owner(
            change=change_the_owner, read=read_task_sddl, restore=lambda: set_task_sddl(good_sddl)))

    def users_own_the_task() -> None:
        must(set_task_sddl(users_own_it)[0] and lease_quiesce.read_sddl(read_task_sddl())[0] in lease_quiesce.USERS,
             "the task's owner could not be changed")

    if quiesced(try_the_owner) is not None:  # otherwise already a failed check
        supported, answer = owner_tried[0]
        if supported:
            gone, how = one_pass_refused(users_own_the_task)
            check(gone, f"a task owned by Users (DACL otherwise SYSTEM/Administrators): refused on the next pass ({task_sddl()}; {how})")
        else:
            print(f"  INFO: this Windows does not let Users own the task ({answer}); an untrusted owner cannot be "
                  f"produced on this runner, so that branch of the owner check is not exercised here")
    r = until_state_after(protect_the_task, "locked")
    check(r.get("state") == "locked" and admitted()[0], "task owner restored -> locked and admitted")

    # 4. The task's arguments changed to ANOTHER valid set: Watch then runs with the changed
    # parameters and would agree with itself; the reference is what InstallWatch recorded.
    change_group = (
        f"$t = Get-ScheduledTask -TaskName '{task}'; $a = $t.Actions[0]; "
        f"$new = $a.Arguments.Replace('-Group \"{GROUP}\"', '-Group \"{GROUP} changed\"'); "
        f"if ($new -eq $a.Arguments) {{ throw 'no -Group to change' }}; "
        f"Set-ScheduledTask -TaskName '{task}' -Action (New-ScheduledTaskAction -Execute $a.Execute -Argument $new) | Out-Null")
    changed: list[tuple[bool, str]] = []

    def other_arguments() -> None:
        changed.append(ps(change_group))
        must(changed[0][0], "the task's -Group argument could not be changed")

    gone, how = one_pass_refused(other_arguments)
    check(bool(changed) and changed[0][0], f"the test changes the task's -Group argument ({changed[0][1][-200:] if changed else 'not tried'})")
    check(gone, f"a task whose arguments changed after the install: refused on the next pass ({how})")
    _, under_changed = ps(f"@(Get-NetFirewallRule -ErrorAction SilentlyContinue | "
                          f"Where-Object {{ $_.Group -eq '{GROUP} changed' }}).Count")
    _, lock_rules = ps("Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'KalivOllamaLock-*' } | "
                       "ForEach-Object { \"$($_.DisplayName) [$($_.Group)] $($_.Action) $($_.Enabled)\" }")
    print(f"  INFO: lock rules right after the changed-arguments pass: {lock_rules[-1500:]}")
    check(under_changed.strip().splitlines()[-1:] == ["0"],
          f"and that pass created nothing under the changed group (the chain is checked before any Apply) ({under_changed[-200:]})")
    # Whatever the outcome, nothing under the changed group may outlive this case.
    ps(f"Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object {{ $_.Group -eq '{GROUP} changed' }} | Remove-NetFirewallRule")
    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir), port=0)
    check(code == 0 and out.get("ok") is True, f"InstallWatch again restores the task ({out})")
    r = until_state("locked")
    check(r.get("state") == "locked" and admitted()[0], "task restored -> locked and admitted")

    print("\n-- #2555: Pull opens a watchdog-coordinated maintenance window")
    # The fake ollama.exe is a Python interpreter, so `ollama.exe pull <model>` runs the
    # file "pull" in the working directory the script sets (the installation). It proves
    # that the daemon's executable reaches the internet INSIDE the window, then waits for
    # the test so the window can be inspected while it is open.
    (work / "pull").write_text(
        "import sys, time, urllib.request\n"
        f"d = {str(work)!r}\n"
        "open(d + '/pull-started', 'w').write(sys.argv[1])\n"
        "ok, errors = False, []\n"
        # One site that does not answer the runner is not a closed window (159297544094: three
        # tries at one site, all inside the window). The errors are kept: WinError 10013 would
        # be the block rules, not the network.
        f"for url in {NET_URLS!r} * 2:\n"
        "    try:\n"
        "        urllib.request.urlopen(url, timeout=8); ok = True; break\n"
        "    except Exception as exc:\n"
        "        errors.append(f'{url} {exc!r}'); time.sleep(2)\n"
        "open(d + '/pull-result', 'w', encoding='utf-8').write('REACHED' if ok else 'FAILED ' + '; '.join(errors))\n"
        "for _ in range(240):\n"
        "    try:\n"
        "        open(d + '/pull-release'); break\n"
        "    except OSError:\n"
        "        time.sleep(0.5)\n"
        "sys.exit(0 if ok else 3)\n")
    pull_args = ["-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir)]
    rules_before = sorted(rule_names())
    code, out = lock("Pull", work, *pull_args, "-Model", "--insecure", port=0)
    check(code == 2 and "plain model reference" in str(out.get("error")) and sorted(rule_names()) == rules_before,
          f"an option as -Model is refused and nothing is opened ({out.get('error')})")
    code, out = lock("Pull", work, "-EnvFile", str(env_file), "-TaskName", "no such task", "-WatchDir", str(watch_dir),
                     "-Model", "qwen3:8b", port=0)
    check(code == 2 and "watchdog" in str(out.get("error")) and sorted(rule_names()) == rules_before,
          f"without the installed watchdog Pull refuses and opens nothing ({out.get('error')})")
    saved_home = os.environ.get("PYTHONHOME")
    os.environ["PYTHONHOME"] = sys.base_prefix  # the fake ollama.exe is a copied interpreter
    # A pass started just before the Pull: Pull must wait it out. This EXERCISES the race;
    # it cannot force the interleaving, so the in-window poll below checks the outcome.
    ps(f"Start-ScheduledTask -TaskName '{task}'")
    pull = subprocess.Popen(["pwsh", "-NoProfile", "-File", str(SCRIPT), "-Mode", "Pull", "-OllamaDir", str(work),
                             "-Group", GROUP, *pull_args, "-Model", "qwen3:8b", "-WindowMinutes", "5"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    background.append(pull)
    for _ in range(240):
        if (work / "pull-result").exists() or pull.poll() is not None:
            break
        time.sleep(0.5)
    in_window = last_run()
    ok, reason = admitted()
    check(in_window.get("state") == "maintenance" and in_window.get("locked") is False
          and (in_window.get("maintenance") or {}).get("model") == "qwen3:8b" and not ok,
          f"inside the window: attested 'maintenance', Kaliv refuses ({in_window.get('state')}, {reason})")
    check(rule_names() == [], f"inside the window: the block rules are gone ({rule_names()})")
    seen = set()
    for _ in range(10):  # never 'locked' while the rules are gone
        seen.add(last_run().get("state"))
        time.sleep(1)
    check(seen == {"maintenance"}, f"inside the window the attestation stays 'maintenance' ({seen})")
    lease_now = json.loads((watch_dir / "maintenance.json").read_text(encoding="utf-8-sig"))
    lease_owner = lease_now.get("owner")
    left = time.mktime(time.strptime(lease_now.get("expires_at", "1970-01-01T00:00:00Z"), "%Y-%m-%dT%H:%M:%SZ")) - time.mktime(time.gmtime())
    check(left >= 5 * 60, f"P1.3: once open, the (renewed) lease outlives the pull's own 5 min limit ({left:.0f} s left)")
    code2, out2 = lock("Pull", work, *pull_args, "-Model", "other:1b", port=0)
    owner_after = json.loads((watch_dir / "maintenance.json").read_text(encoding="utf-8-sig")).get("owner")
    check(code2 == 2 and "another Pull" in str(out2.get("error")) and owner_after == lease_owner and rule_names() == [],
          f"P1.1: a second, concurrent Pull is refused and leaves the first window's lease alone ({out2.get('error')})")
    result = (work / "pull-result").read_text(encoding="utf-8") if (work / "pull-result").exists() else "missing"
    check(result == "REACHED", f"inside the window: the daemon executable reaches the internet ({result})")
    r = run_task(in_window.get("checked_at"))
    check(r.get("state") == "maintenance" and r.get("action") == "none" and rule_names() == [] and not admitted()[0],
          f"a watchdog pass inside the window attests 'maintenance' and does NOT re-lock ({r.get('state')}, {r.get('action')})")
    (work / "pull-release").write_text("go")
    stdout, stderr = pull.communicate(timeout=600)
    if saved_home is None:
        os.environ.pop("PYTHONHOME", None)
    else:
        os.environ["PYTHONHOME"] = saved_home
    try:
        out = json.loads((stdout.strip().splitlines() or ["{}"])[-1])
    except json.JSONDecodeError:
        out = {"raw": stdout, "stderr": stderr}
    check(pull.returncode == 0 and out.get("ok") is True and out.get("relocked") is True and out.get("pull_exit") == 0,
          f"Pull reports the pull and the re-lock ({pull.returncode}, {out})")
    def _t(stamp: str | None) -> float:
        return time.mktime(time.strptime(stamp or "1970-01-01T00:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
    budget = out.get("relock_budget_seconds") or 0
    check(budget >= 120 and _t(out.get("lease_expires_at")) - _t(out.get("client_deadline")) >= budget
          and _t(out.get("client_deadline")) - _t(out.get("opened_at")) <= 5 * 60
          and _t(out.get("client_ended_at")) <= _t(out.get("client_deadline")),
          f"P1.3: one absolute deadline -- the client ended by it, and the lease outlives it by the re-lock budget "
          f"({out.get('client_ended_at')} <= {out.get('client_deadline')} = {out.get('lease_expires_at')} - {budget} s)")
    check(not (watch_dir / "maintenance.json").exists(), "the lease is gone after the window")
    # The runner's internet flakes now and then (#2597: control unreachable three times in a
    # row). As in blocked_with_control: the daemon executable is probed in EVERY round and must
    # be refused in every one; only the control is allowed to need another round.
    blocked, control = py_blocked_with_control(daemon_exe, sites_before[daemon_exe])
    check(len(rule_names()) > 0 and blocked and control,
          f"after the window the daemon executable is blocked again, control gets through ({blocked}, {control})")
    # The task also fires every minute on its own, so the first new attestation can be a pass
    # that started inside the window and still says 'maintenance' (#2597). Poll until a pass
    # attests 'locked', as everywhere else here, then require admission.
    r = until_state("locked")
    check(r.get("state") == "locked" and admitted()[0], f"a pass after the window attests 'locked' -> admitted again ({r.get('state')})")
    for name in ("pull", "pull-started", "pull-result", "pull-release"):
        (work / name).unlink(missing_ok=True)

    print("\n-- #2555: Pull refuses a disabled watchdog and an undrained Ollama port")
    ok_act, original = ps(f"$a = @((Get-ScheduledTask -TaskName '{task}').Actions)[0]; $a.Execute + '|' + $a.Arguments")
    exe_orig, args_orig = original.split("|", 1)
    for label, execute, arguments in (
            ("a task that runs cmd.exe with the exact watchdog arguments", r"C:\Windows\System32\cmd.exe", args_orig),
            ("a task whose arguments carry one more switch", exe_orig, args_orig + " -Offline")):
        ps(f"Set-ScheduledTask -TaskName '{task}' -Action (New-ScheduledTaskAction -Execute '{execute}' "
           f"-Argument '{arguments.replace(chr(39), chr(39) * 2)}') | Out-Null")
        code, out = lock("Pull", work, *pull_args, "-Model", "qwen3:8b", port=0)
        check(code == 2 and any("watchdog task" in e for e in out.get("errors", [])) and len(rule_names()) > 0,
              f"P1.2: {label} does not satisfy Pull ({out.get('errors')})")
    ps(f"Set-ScheduledTask -TaskName '{task}' -Action (New-ScheduledTaskAction -Execute '{exe_orig}' "
       f"-Argument '{args_orig.replace(chr(39), chr(39) * 2)}') | Out-Null")
    r = until_state("locked")
    code, out = lock("Pull", work, *pull_args, "-Model", "qwen3:8b", "-FailTcpInspection", port=0)
    check(code == 2 and "inspection failed" in str(out.get("error")) and out.get("opened") is False and len(rule_names()) > 0
          and not (watch_dir / "maintenance.json").exists(),
          f"P1.1: a FAILED connection inspection is not 'quiet': nothing opened, lease removed ({out.get('error')})")
    r = until_state("locked")
    ps(f"Disable-ScheduledTask -TaskName '{task}' | Out-Null")
    code, out = lock("Pull", work, *pull_args, "-Model", "qwen3:8b", port=0)
    check(code == 2 and any("disabled" in e for e in out.get("errors", [])) and len(rule_names()) > 0,
          f"P1.2: a DISABLED watchdog task does not satisfy Pull; nothing opened ({out.get('errors')})")
    ps(f"Enable-ScheduledTask -TaskName '{task}' | Out-Null")
    r = run_task(r.get("checked_at"))
    held = socket.create_connection(("127.0.0.1", wport), timeout=5)  # a Kaliv call still talking to Ollama
    try:
        code, out = lock("Pull", work, *pull_args, "-Model", "qwen3:8b", "-DrainTimeoutSeconds", "8", port=0)
    finally:
        held.close()
    check(code == 2 and "did not drain" in str(out.get("error")) and out.get("opened") is False and len(rule_names()) > 0
          and not (watch_dir / "maintenance.json").exists(),
          f"P1.3: an open connection to the Ollama port blocks the window; nothing opened, lease removed ({out.get('error')})")
    r = until_state("locked")
    check(r.get("state") == "locked" and admitted()[0], "and the next pass attests 'locked' again")

    print("\n-- #2555: a Pull killed inside the window re-locks after the lease expires")
    (work / "pull").write_text(
        "import os, time\n"
        f"open({str(work / 'pull-started')!r}, 'w').write('x')\n"
        "for _ in range(1200):\n"
        f"    if os.path.exists({str(work / 'pull-release')!r}):\n"
        "        break\n"
        "    time.sleep(0.5)\n")
    os.environ["PYTHONHOME"] = sys.base_prefix
    crashed = subprocess.Popen(["pwsh", "-NoProfile", "-File", str(SCRIPT), "-Mode", "Pull", "-OllamaDir", str(work),
                                "-Group", GROUP, *pull_args, "-Model", "qwen3:8b", "-WindowMinutes", "4"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    background.append(crashed)
    for _ in range(240):
        if (work / "pull-started").exists():
            break
        time.sleep(0.5)
    crashed.kill()  # the test's own Pull: a power cut in the middle of the window
    crashed.wait()
    crashed_at = time.time()
    if saved_home is None:
        os.environ.pop("PYTHONHOME", None)
    else:
        os.environ["PYTHONHOME"] = saved_home
    check((watch_dir / "maintenance.json").exists() and rule_names() == [] and not admitted()[0],
          "after the crash: lease left, rules gone, Kaliv refuses")
    left_behind = json.loads((watch_dir / "maintenance.json").read_text(encoding="utf-8-sig"))
    runs_out = lease_quiesce.utc(left_behind.get("expires_at"))
    check(runs_out - time.time() >= 4 * 60,
          f"the lease the crash left has time for a slow pass too ({runs_out - time.time():.0f} s; window 4 + 2 min)")
    r = one_pass_after(lambda: None)  # it must begin after the crash; one from before it proves nothing
    wrong = lease_quiesce.saw_the_live_lease(r, left_behind, crashed_at)
    check(wrong is None and rule_names() == [],
          f"a pass before the expiry sees that lease, keeps 'maintenance' and does not re-lock "
          f"({wrong or r.get('checked_at', '') + ' < ' + left_behind['expires_at']})")
    time.sleep(max(0, runs_out + 5 - time.time()))  # the lease's own expiry, not an estimate
    r = until_state("locked")
    relock = lease_quiesce.logged_since(  # the line comes after the attestation that until_state saw
        lambda: (watch_dir / "watch.jsonl").read_text(encoding="utf-8-sig"),
        '"reapplied"', "lease expired", since=runs_out, sleep=time.sleep)
    check(r.get("state") == "locked" and relock and len(rule_names()) > 0 and admitted()[0]
          and not (watch_dir / "maintenance.json").exists(),
          f"after the expiry a pass removes the lease and re-locks (logged {len(relock)}), Kaliv is admitted ({r.get('state')})")
    (work / "pull-release").write_text("go")  # lets the test's own orphaned fake pull client exit
    for _ in range(20):
        if not any("pull" in x for x in ps(f"Get-CimInstance Win32_Process -Filter \"Name='ollama.exe'\" | "
                                           f"ForEach-Object {{ $_.CommandLine }}")[1].splitlines()):
            break
        time.sleep(0.5)
    for name in ("pull", "pull-started", "pull-release"):
        (work / name).unlink(missing_ok=True)

    print("\n-- #2562 P1.3: a delay before the client starts is taken from the client, not from the re-lock budget")
    (work / "pull").write_text(  # a pull that never finishes on its own
        "import os, time\n"
        f"open({str(work / 'pull-started')!r}, 'w').write('x')\n"
        "for _ in range(1200):\n"
        f"    if os.path.exists({str(work / 'pull-release')!r}):\n"
        "        break\n"
        "    time.sleep(0.5)\n")
    r = until_state("locked")
    os.environ["PYTHONHOME"] = sys.base_prefix
    code, out = lock("Pull", work, *pull_args, "-Model", "qwen3:8b", "-WindowMinutes", "1",
                     "-TestDelayBeforeClientSeconds", "20", port=0)
    if saved_home is None:
        os.environ.pop("PYTHONHOME", None)
    else:
        os.environ["PYTHONHOME"] = saved_home
    started_late = _t(out.get("client_started_at")) - _t(out.get("opened_at"))
    check(out.get("opened") is True and started_late >= 20 and out.get("pull_exit") is None
          and "client deadline" in str(out.get("pull_error")),
          f"the client started {started_late:.0f} s after the window opened and was stopped AT the deadline ({out.get('pull_error')})")
    check(_t(out.get("client_ended_at")) <= _t(out.get("client_deadline")) + 2
          and _t(out.get("lease_expires_at")) - _t(out.get("client_ended_at")) >= 120 - 2,
          f"...so the full re-lock budget is still left ({out.get('client_ended_at')} vs deadline {out.get('client_deadline')}, "
          f"lease {out.get('lease_expires_at')})")
    check(out.get("relocked") is True and len(rule_names()) > 0 and not (watch_dir / "maintenance.json").exists(),
          "and the window is re-locked and the lease removed")
    def process_gone(pid, wql: str = "ProcessId={pid}") -> tuple[bool, str]:
        """(gone, detail). Gone only if the inspection itself SUCCEEDED and found nothing:
        a failed inspection with empty output is never read as 'terminated' (#2565 review)."""
        if not isinstance(pid, int) or pid <= 0:
            return False, f"no client pid reported ({pid!r})"
        rc_ok, text = ps(f"$p = @(Get-CimInstance Win32_Process -Filter \"{wql.format(pid=pid)}\" -ErrorAction Stop); "
                         f"'count=' + $p.Count")
        return rc_ok and text.strip().endswith("count=0"), f"rc_ok={rc_ok} {text.strip()[-80:]!r}"

    pid = out.get("client_pid")
    gone, detail = process_gone(pid)
    check(gone, f"the client (pid {pid}) is really gone after the deadline, by a successful inspection ({detail})")
    broken, bdetail = process_gone(pid, wql="ProcessId={pid} AND NoSuchProperty=1")
    check(not broken, f"a FAILED inspection is not read as 'gone' ({bdetail})")
    (work / "pull-release").write_text("go")
    time.sleep(1)
    for name in ("pull", "pull-started", "pull-release"):
        (work / name).unlink(missing_ok=True)
    r = until_state("locked")
    code, out = lock("Check", work, "-TestDelayBeforeClientSeconds", "5")
    check(code == 2 and "Pull only" in str(out.get("error")), "-TestDelayBeforeClientSeconds is refused outside Pull")

    print("\n-- #2555: the lease is honoured only while it is valid (a crash re-locks)")

    def stamp(offset_minutes: float) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset_minutes * 60))

    def write_lease(expires: str) -> None:  # written by the elevated test: inherits the protected ACL
        (watch_dir / "maintenance.json").write_text(json.dumps({
            "schema": "kaliv-ollama-egress-maintenance/v1", "model": "crashed", "started_at": stamp(-30), "expires_at": expires}))

    def plant_lease(expires: str, then=None) -> str | None:
        return quiesced(lambda: (write_lease(expires), then and then()))

    seen = plant_lease(stamp(-1), then=lambda: ps(f"Get-NetFirewallRule -Group '{GROUP}' | Remove-NetFirewallRule"))  # the crash left the window open
    r = run_task_past(seen)
    check(r.get("action") == "reapplied" and r.get("state") == "locked" and len(rule_names()) > 0
          and not (watch_dir / "maintenance.json").exists() and any("expired" in e for e in r.get("errors", [])),
          f"an EXPIRED lease is removed and the pass re-locks ({r.get('action')}, {r.get('errors')})")
    seen = plant_lease(stamp(600))
    r = run_task_past(seen)
    check(r.get("state") == "locked" and admitted()[0] and any("too far ahead" in e for e in r.get("errors", [])),
          f"a lease reaching implausibly far ahead is not honoured ({r.get('errors')})")
    seen = plant_lease(stamp(10), then=lambda: subprocess.run(
        ["icacls", str(watch_dir / "maintenance.json"), "/grant", "*S-1-5-32-545:(M)"], capture_output=True, check=True))
    r = run_task_past(seen)
    check(r.get("state") == "locked" and admitted()[0] and any("unprotected" in e for e in r.get("errors", [])),
          f"a lease that Users can change is not honoured ({r.get('errors')})")
    seen = plant_lease(stamp(10))
    r = run_task_past(seen)
    check(r.get("state") == "maintenance" and not admitted()[0], "a valid lease: 'maintenance', Kaliv refuses")
    seen = quiesced(lambda: (watch_dir / "maintenance.json").unlink())
    r = run_task_past(seen)
    check(r.get("state") == "locked" and admitted()[0], "lease gone -> locked and admitted")

    print("\n-- the rig's real tree (measured 10/12): the tray app's children are not Ollama")
    tray = work / "ollama tray.exe"  # stands in for "ollama app.exe", which hosts WebView2 children
    shutil.copy2(sys.executable, tray)
    helper_dir = base / "TrayChild"
    helper_dir.mkdir()
    helper = helper_dir / "msedgewebview2.exe"
    shutil.copy2(CURL, helper)
    spawn = (f"import subprocess; p = subprocess.Popen([{str(helper)!r}, '-s', '--max-time', '170', '--noproxy', '*', "
             f"'http://127.0.0.1:{port}/slow']); p.wait()")
    trays: list[subprocess.Popen] = []

    child: list[tuple[int, int]] = []  # (pid, start time in ticks) of the one process this test started

    def tray_child() -> tuple[int, int] | None:
        """The tray app's child: its number, its start time, and the test's own helper as its image.
        Windows may name the path in 8.3 form, so both are resolved before they are compared."""
        if not trays:
            return None
        found, line = ps(f"$c = @(Get-CimInstance Win32_Process -Filter \"ParentProcessId={trays[0].pid}\" -ErrorAction Stop | "
                         "Where-Object Name -eq 'msedgewebview2.exe'); if ($c.Count -ne 1) { throw \"$($c.Count) children\" }; "
                         "$p = Get-Process -Id $c[0].ProcessId -ErrorAction Stop; "
                         "\"$($p.Id)|$($p.StartTime.ToUniversalTime().Ticks)|$($c[0].ExecutablePath)\"")
        parts = line.strip().split("|")
        if not found or len(parts) != 3 or os.path.realpath(parts[2]).lower() != os.path.realpath(helper).lower():
            return None
        return int(parts[0]), int(parts[1])

    def stop_the_child(pid: int, ticks: int) -> bool:
        """Stops that process and no other: the open handle keeps its number from being reused
        between the look at its start time and the stop. True when it is known to be gone."""
        ok, said = ps(f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; if (-not $p) {{ 'gone'; exit 0 }}; "
                      f"$null = $p.Handle; if ($p.StartTime.ToUniversalTime().Ticks -ne {ticks}) {{ 'gone'; exit 0 }}; "
                      "$p.Kill(); if ($p.WaitForExit(15000)) { 'gone' } else { 'still there' }")
        return ok and said.strip() == "gone"

    def open_the_tray() -> None:
        trays.append(subprocess.Popen([str(tray), "-c", spawn], env=PY_ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        background.append(trays[0])
        time.sleep(3)
        one = tray_child()
        must(one is not None, "the tray app has no child to look at")
        child.append(one)

    r = one_pass_after(open_the_tray)  # an older pass would say 'locked' without having seen the child
    ok, reason = admitted()
    code, out = lock("Check", work)
    check(bool(child) and tray_child() == child[0], "the same child of the tray app was there for the pass, Kaliv's own probe and Check")
    check(r.get("state") == "locked" and ok and code == 0
          and not any("TrayChild" in x for x in out.get("inventory", []) + out.get("uncovered", [])),
          f"a tray process with a child OUTSIDE the installation: locked, admitted, child not inventoried ({r.get('state')}, {reason})")
    for tp in trays:
        stop(tp)
    check(bool(child) and stop_the_child(*child[0]), f"cleanup: exactly the child this test started is gone ({child})")

    print("\n-- a stale attestation and removal")
    stale = dict(r, checked_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - EL.MAX_AGE_SECONDS - 60)))
    # Unregistering does not stop a pass already running (the per-minute trigger may
    # have just fired it); let it finish so it cannot rewrite the attestation below.
    for _ in range(240):
        _, st = ps(f"(Get-ScheduledTask -TaskName '{task}').State")
        if st.strip() != "Running":
            break
        time.sleep(0.5)
    ps(f"Disable-ScheduledTask -TaskName '{task}' | Out-Null")
    for _ in range(240):
        _, st = ps(f"(Get-ScheduledTask -TaskName '{task}').State")
        if st.strip() != "Running":
            break
        time.sleep(0.5)
    ps(f"Unregister-ScheduledTask -TaskName '{task}' -Confirm:$false")  # the watchdog is gone
    (watch_dir / "attestation.json").write_text(json.dumps(stale))  # in the protected directory, inherits its ACL
    ok, reason = admitted()
    check(not ok and "stale" in reason, f"a protected but stale attestation (watchdog removed) is refused ({reason})")
    stop(d)
    (watch_dir / "other.txt").write_text("not the watchdog's")
    code, out = lock("RemoveWatch", work, "-TaskName", task, "-WatchDir", str(watch_dir))
    check(code == 1 and (watch_dir / "other.txt").exists() and any("other.txt" in x for x in out.get("left_in_place", []))
          and not attestation.exists(),
          f"RemoveWatch deletes only its own files and leaves anything else in place ({code}, {out}, attestation left: {attestation.exists()})")
    check(out.get("marker_kept") is True and EL.read_marker()[0] == "installed",
          "an incomplete uninstall KEEPS the HKLM marker, so Kaliv stays required (refuses) instead of switching off")
    os.environ[EL.MODE_ENV] = "off"
    v = EL.admission(kaliv_url)
    check(not v["admitted"] and v["mode"] == "required", f"env off + marker kept -> still required, refused ({v['reason']})")
    os.remove(watch_dir / "other.txt")
    code, out = lock("RemoveWatch", work, "-TaskName", task, "-WatchDir", str(watch_dir))
    present, _ = ps(f"Get-ScheduledTask -TaskName '{task}' | Out-Null")
    check(code == 0 and not present and not watch_dir.exists(), f"then it removes the task and the directory ({out})")
    state, _ = EL.read_marker()
    check(state == "absent", "RemoveWatch removed the HKLM marker")
    ok, reason = admitted()
    check(not ok and "no attestation" in reason, f"no attestation at all -> refused ({reason})")
    print("\n-- with no marker: forged attestations on a real NTFS ACL")
    forged_dir = base / "forged"
    forged_dir.mkdir()
    forged = forged_dir / "attestation.json"
    fresh = dict(r, checked_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    forged.write_text(json.dumps(fresh))
    os.environ[EL.MODE_ENV] = "required"
    os.environ[EL.PATH_ENV] = str(forged)
    v = EL.admission(kaliv_url)
    # The runner is an elevated administrator: its file is owned by Administrators and, by
    # design, trusted (an administrator can change the firewall anyway; documented residual).
    print(f"  INFO: a file written by an elevated administrator: admitted={v['admitted']} ({v['reason']})")
    subprocess.run(["icacls", str(forged), "/grant", "*S-1-5-32-545:(M)"], capture_output=True, check=True)
    v = EL.admission(kaliv_url)
    check(not v["admitted"] and "refused" in v["reason"], f"the same fresh 'locked' attestation, changeable by Users (as a file "
                                                           f"Kaliv's own unelevated user could write), is refused ({v['reason']})")

    (watch_parent / "foreign.txt").write_text("x")
    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir), port=0)
    check(code == 2 and "unexpected content" in str(out.get("error")) and (watch_parent / "foreign.txt").exists(),
          f"the dedicated parent with foreign content is refused, nothing deleted ({out.get('error')})")
    os.environ.pop(EL.MODE_ENV, None)
    os.environ.pop(EL.PATH_ENV, None)

    code, out = lock("Check", work, "-FailTcpInspection")
    check(code == 2 and "Pull only" in str(out.get("error")), "-FailTcpInspection is refused outside Pull")
    code, out = lock("Check", work, "-FailAfterRules", "1")
    check(code == 2 and "Apply only" in str(out.get("error")), "-FailAfterRules is refused outside Apply")

    print("\n-- missing directory")
    code, out = lock("Check", work / "nope")
    check(code == 2 and out.get("ok") is False, "a missing Ollama directory is an error, not 'locked'")
except _FrozenOnlyDone:
    print("\n  INFO: stopped after the frozen-worker checks (KALIV_EGRESS_CONTRACT_ONLY_FROZEN=1); "
          "the full contract runs in the Windows tool-isolation job")
finally:
    # First, so that no other cleanup step can keep it from being tried.
    if profile_touched:
        restored = False
        for _ in range(3):
            restored = public_profile(True)
            if restored:
                break
            time.sleep(2)
        check(restored, "cleanup: the Public firewall profile is verified on again")
    stop_frozen_worker()
    for p in background:
        if p.poll() is None:
            p.kill()
    ps(f"Remove-NetFirewallRule -Name '{override_rule}' -ErrorAction SilentlyContinue")
    if watch_state.get("marker"):
        ps("Remove-Item -LiteralPath 'HKLM:\\SOFTWARE\\Kaliv\\OllamaEgressLock' -Recurse -Force -ErrorAction SilentlyContinue")
    if watch_state:
        for name in (watch_state["task"], f"{watch_state['task']} once"):
            try:
                if task_registered(name):
                    ps(f"try {{ Stop-ScheduledTask -TaskName '{name}' }} catch {{ }}; Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false")
                gone, why = not task_registered(name), "still registered"
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                gone, why = False, repr(exc)
            check(gone, f"cleanup: the test task '{name}' is gone" + ("" if gone else f" ({why})"))
        shutil.rmtree(watch_state["dir"], ignore_errors=True)
    ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule")
    server.shutdown()
    leftover = rule_names()
    time.sleep(1)
    shutil.rmtree(base, ignore_errors=True)
    check(not leftover, f"cleanup: all test rules removed ({leftover})")
    check(not base.exists(), "cleanup: the temporary directory is removed")

if FROZEN_WORKER:
    check(frozen_state["checks"] == FROZEN_CHECKS,
          f"the frozen-worker checks actually ran ({frozen_state['checks']} of {FROZEN_CHECKS})")
print(f"\n===== OLLAMA EGRESS LOCK (Windows): {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
