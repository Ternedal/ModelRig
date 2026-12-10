"""Real-Windows contract for scripts/ollama-egress-lock.ps1 (#2545, decision F option A).

Run on the Windows gate (the runner is elevated):
``python tests/support/windows_ollama_egress_lock_contract.py``.

The fake Ollama directory holds:
  * ``ollama.exe``  - a copy of this Python interpreter, used as a fake daemon that listens;
  * ``ollama app.exe`` and ``lib/ollama/ollama_llama_server.exe`` - copies of the system curl.exe.
Every "blocked" assertion has a positive control: the unmodified system curl.exe (or this
Python) reaches the same URL in the same moment, so the block is attributable to the rule.

A tamper that Windows itself refuses to apply is printed as SKIP with the error and is NOT
counted as a pass. The watchdog (InstallWatch/Watch/RemoveWatch) runs as a real SYSTEM
scheduled task. Not covered here (physical rig gate): a real Ollama daemon and runners, Group
Policy, IPv6 when the runner has no route.
"""
from __future__ import annotations

import glob
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ollama-egress-lock.ps1"
GROUP = f"Kaliv Ollama egress lock CI {uuid.uuid4().hex[:8]}"
passed = failed = 0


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


def rule_names() -> list[str]:
    _, out = ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.Name }}")
    return [n for n in out.splitlines() if n.strip()]


def reach(exe: Path, url: str, *flags: str) -> bool:
    proc = subprocess.run([str(exe), "-s", "-o", "NUL", "-w", "%{http_code}", "--max-time", "8",
                           "--noproxy", "*", *flags, url], capture_output=True, text=True, timeout=30)
    return proc.returncode == 0 and proc.stdout.strip() not in ("", "000")


def blocked_with_control(exe: Path, url: str, *flags: str, attempts: int = 3) -> tuple[bool, bool]:
    """(blocked in EVERY attempt, control reached before and after in at least one attempt).

    The internet can flake; a flaky control is retried, but the fake is never allowed through."""
    blocked_all, control_ok = True, False
    for _ in range(attempts):
        control_a = reach(CURL, url, *flags)
        blocked_all = blocked_all and not reach(exe, url, *flags)
        control_b = reach(CURL, url, *flags)
        control_ok = control_ok or (control_a and control_b)
        if control_ok:
            break
    return blocked_all, control_ok


PY_ENV = {**os.environ, "PYTHONHOME": sys.base_prefix, "NO_PROXY": "*"}
PROBE = ("import sys,urllib.request\n"
         "try:\n urllib.request.urlopen(sys.argv[1],timeout=8); print('REACHED')\n"
         "except Exception as e: print('FAILED', type(e).__name__)")


def py_reach(exe: Path, url: str) -> bool:
    out = subprocess.run([str(exe), "-c", PROBE, url], capture_output=True, text=True, timeout=30, env=PY_ENV)
    return "REACHED" in out.stdout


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
background: list[subprocess.Popen] = []
profile_touched = False
override_rule = f"KalivCI-override-{uuid.uuid4().hex[:8]}"
watch_state: dict = {}


def start_daemon(host: str, dport: int) -> subprocess.Popen:
    code = (f"import http.server as h; h.ThreadingHTTPServer(({host!r},{dport}),"
            "h.SimpleHTTPRequestHandler).serve_forever()")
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


try:
    print("\n-- before the lock (positive controls)")
    check(reach(fake, loop_url) and reach(fake, NET_URL) and reach(runner, NET_URL) and py_reach(daemon_exe, NET_URL),
          "the fake daemon, app and runner reach loopback and the internet (not vacuous)")
    code, out = lock("Check", work)
    check(code == 1 and out.get("ok") is False, "Check reports not locked before Apply")

    print("\n-- Apply")
    code, out = lock("Apply", work)
    check(code == 0 and out.get("rules") == 3 and len(rule_names()) == 3, f"Apply creates one rule per executable ({out})")
    code, out = lock("Check", work)
    check(code == 0 and out.get("installation_locked") is True and "offline" in out.get("scope", ""),
          f"Check -Offline: installation locked, and the output says it is offline only ({out})")
    check(reach(fake, loop_url), "locked: loopback still works (Kaliv -> Ollama)")
    for label, exe in (("ollama app.exe", fake), ("the runner", runner)):
        blocked, control = blocked_with_control(exe, NET_URL)
        check(blocked and control, f"locked: {label} -> internet blocked while the control gets through ({blocked}, {control})")
    blocked, control = True, False
    for _ in range(3):
        blocked = blocked and not py_reach(daemon_exe, NET_URL)
        control = py_reach(Path(sys.executable), NET_URL)
        if control:
            break
    check(blocked and control, f"locked: the daemon executable -> internet blocked, control interpreter gets through ({blocked}, {control})")
    if reach(CURL, NET_URL, "-6"):
        blocked, control = blocked_with_control(fake, NET_URL, "-6")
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
    applied, err = ps("Set-NetFirewallProfile -Profile Public -Enabled False")
    profile_touched = True
    if applied:
        code, out = lock("Check", work)
        check(code == 1 and any("Public" in p for p in out.get("profile_problems", [])),
              f"a firewall profile switched off -> not locked ({out.get('profile_problems')})")
    else:
        print(f"  SKIP (not counted): cannot switch a profile off ({err[:160]})")
    ps("Set-NetFirewallProfile -Profile Public -Enabled True")
    profile_touched = False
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
    code2, out2 = lock("Check", work)
    check(code == 0 and out.get("rules") == 4 and code2 == 0, f"Apply covers the running process too ({code} {out} / {code2})")
    stop(p)

    print("\n-- Check is bound to Kaliv's own endpoint (-EnvFile)")
    env_file = base / "modelrig.env"
    wport = free_port()
    env_file.write_text(f"MODELRIG_OLLAMA_URL=http://127.0.0.1:{wport}  # comment, as on the rig\n")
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

    print("\n-- Apply fails closed in the middle of rule creation")
    names = set(rule_names())
    code, out = lock("Apply", work, "-FailAfterRules", "1")
    check(code == 1 and "existing rules kept" in str(out.get("error")) and set(rule_names()) == names,
          f"a failure after the first new rule leaves exactly the old rules ({out.get('error')})")
    check(not reach(fake, NET_URL), "and the block still holds")

    print("\n-- watchdog: a real SYSTEM task enforces the lifecycle gate")
    task = f"Kaliv egress CI {uuid.uuid4().hex[:8]}"
    watch_dir = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / f"Kaliv-CI-{uuid.uuid4().hex[:8]}"
    watch_state["task"], watch_state["dir"] = task, watch_dir
    last = watch_dir / "last.json"

    def last_run() -> dict:
        try:
            return json.loads(last.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def run_task(previous: str | None) -> dict:
        ps(f"Start-ScheduledTask -TaskName '{task}'")
        for _ in range(120):
            now = last_run()
            if now.get("at") and now.get("at") != previous:
                return now
            time.sleep(1)
        return {}

    code, out = lock("InstallWatch", work, "-EnvFile", str(env_file), "-TaskName", task, "-WatchDir", str(watch_dir), port=0)
    check(code == 0 and out.get("ok") is True, f"InstallWatch registers the task ({out})")
    ok_acl, acl = ps(f"(Get-Acl -LiteralPath '{watch_dir}').Access | Where-Object {{ $_.IdentityReference -notmatch 'SYSTEM|Administrators' "
                     f"-and $_.FileSystemRights -match 'Write|Modify|FullControl|Delete|ChangePermissions|TakeOwnership' }} | "
                     f"ForEach-Object {{ $_.IdentityReference }}")
    check(ok_acl and acl == "", f"only SYSTEM and Administrators can change the script the SYSTEM task runs ({acl!r})")
    first = {}
    for _ in range(120):
        first = last_run()
        if first.get("at"):
            break
        time.sleep(1)
    check(first.get("state") == "locked-idle" and first.get("ok") is True,
          f"first run as SYSTEM: locked, no daemon yet ({first})")
    d = start_daemon("127.0.0.1", wport)
    r = run_task(first.get("at"))
    check(r.get("state") == "locked" and r.get("action") == "none" and d.poll() is None,
          f"the locked daemon on Kaliv's endpoint is left running ({r})")
    ps(f"Set-NetFirewallRule -Name '{rule_names()[0]}' -Enabled False")
    r = run_task(r.get("at"))
    code, _ = lock("Check", work)
    check(r.get("action") == "reapplied" and r.get("state") == "locked" and code == 0 and d.poll() is None,
          f"a disabled rule is repaired by re-Apply, the daemon keeps running ({r})")
    ps("Set-NetFirewallProfile -Profile Public -Enabled False")
    profile_touched = True
    r = run_task(r.get("at"))
    time.sleep(2)
    check("stopped-ollama" in str(r.get("action")) and r.get("state") == "not-locked" and d.poll() is not None,
          f"an unrepairable policy (profile off) stops Ollama ({r})")
    ps("Set-NetFirewallProfile -Profile Public -Enabled True")
    profile_touched = False
    d = start_daemon("127.0.0.1", wport)
    env_file.write_text("MODELRIG_OLLAMA_URL=http://10.0.0.5:11434\n")
    r = run_task(r.get("at"))
    time.sleep(2)
    check(r.get("state") == "endpoint-not-covered" and d.poll() is not None,
          f"Kaliv configured for a non-loopback endpoint -> Ollama is stopped ({r})")
    env_file.write_text(f"MODELRIG_OLLAMA_URL=http://127.0.0.1:{wport}\n")
    log_file = watch_dir / "watch.jsonl"
    log = log_file.read_text(encoding="utf-8-sig") if log_file.exists() else ""
    check(len([x for x in log.splitlines() if x.strip()]) >= 3, "every action is appended to watch.jsonl")
    code, out = lock("RemoveWatch", work, "-TaskName", task, "-WatchDir", str(watch_dir))
    present, _ = ps(f"Get-ScheduledTask -TaskName '{task}' | Out-Null")
    check(code == 0 and not present and not watch_dir.exists(), "RemoveWatch removes the task and its directory")

    print("\n-- missing directory")
    code, out = lock("Check", work / "nope")
    check(code == 2 and out.get("ok") is False, "a missing Ollama directory is an error, not 'locked'")
finally:
    for p in background:
        if p.poll() is None:
            p.kill()
    if profile_touched:
        ps("Set-NetFirewallProfile -Profile Public -Enabled True")
    ps(f"Remove-NetFirewallRule -Name '{override_rule}' -ErrorAction SilentlyContinue")
    if watch_state:
        ps(f"Unregister-ScheduledTask -TaskName '{watch_state['task']}' -Confirm:$false -ErrorAction SilentlyContinue")
        shutil.rmtree(watch_state["dir"], ignore_errors=True)
    ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule")
    server.shutdown()
    leftover = rule_names()
    time.sleep(1)
    shutil.rmtree(base, ignore_errors=True)
    check(not leftover, f"cleanup: all test rules removed ({leftover})")
    check(not base.exists(), "cleanup: the temporary directory is removed")

print(f"\n===== OLLAMA EGRESS LOCK (Windows): {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
