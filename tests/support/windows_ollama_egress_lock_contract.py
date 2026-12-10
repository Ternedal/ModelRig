"""Real-Windows contract for scripts/ollama-egress-lock.ps1 (#2545, decision F option A).

Run on the Windows gate (the runner is elevated):
``python tests/support/windows_ollama_egress_lock_contract.py``.

A fake Ollama directory holds copies of the system curl.exe under Ollama's names, including a
runner in a subdirectory. Every "blocked" assertion has a positive control: the unmodified
system curl.exe reaches the same URL in the same moment, so a block is attributable to the rule
and not to the network. Covered: Apply/Check, IPv4 and (when the runner has it) IPv6, the runner
executable, idempotency (old rules replaced, count stable), every rule restriction Check must
refuse, reparse points (refused, existing rules untouched), binding to running processes and to
the listening port, Pull refusing without a lock, and verified cleanup.

Not covered here (physical rig gate, docs/security/OLLAMA_EGRESS_LOCK.md): a real Ollama daemon
and runners, Pull end to end, Group Policy, and a failure in the middle of rule creation.
"""
from __future__ import annotations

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


IDLE_PORT = free_port()  # nothing listens here: the listener binding is tested explicitly below


def lock(mode: str, ollama_dir: Path, port: int = IDLE_PORT, *extra: str) -> tuple[int, dict]:
    proc = subprocess.run(["pwsh", "-NoProfile", "-File", str(SCRIPT), "-Mode", mode,
                           "-OllamaDir", str(ollama_dir), "-Group", GROUP, "-Port", str(port), *extra],
                          capture_output=True, text=True, timeout=300)
    line = (proc.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        out = json.loads(line)
    except json.JSONDecodeError:
        out = {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, out


def ps(command: str) -> str:
    return subprocess.run(["pwsh", "-NoProfile", "-Command", command],
                          capture_output=True, text=True, timeout=120).stdout.strip()


def rule_names() -> list[str]:
    out = ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.Name }}")
    return [n for n in out.splitlines() if n.strip()]


def reach(exe: Path, url: str, *flags: str) -> bool:
    """Run curl (or a copy of it) against url; True when it got any HTTP answer."""
    proc = subprocess.run([str(exe), "-s", "-o", "NUL", "-w", "%{http_code}", "--max-time", "8",
                           "--noproxy", "*", *flags, url], capture_output=True, text=True, timeout=30)
    return proc.returncode == 0 and proc.stdout.strip() not in ("", "000")


def blocked_with_control(exe: Path, url: str, *flags: str) -> tuple[bool, bool]:
    """(exe blocked, control reached) measured back to back, both orders."""
    control_a = reach(CURL, url, *flags)
    blocked = not reach(exe, url, *flags)
    control_b = reach(CURL, url, *flags)
    return blocked, control_a and control_b


def outside_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # no packet is sent for UDP connect
        return s.getsockname()[0]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/slow":
            time.sleep(90)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


CURL = Path(shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe")
base = Path(tempfile.mkdtemp(prefix="kaliv-egress-ct-"))
work = base / "Ollama"
(work / "lib" / "ollama").mkdir(parents=True)
fake = work / "ollama.exe"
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

try:
    print("\n-- before the lock (positive controls)")
    check(reach(fake, loop_url) and reach(fake, NET_URL) and reach(runner, NET_URL),
          "the fake ollama and runner reach loopback and the internet (not vacuous)")
    code, out = lock("Check", work)
    check(code == 1 and out.get("ok") is False, "Check reports not locked before Apply")
    code, out = lock("Pull", work, IDLE_PORT, "-Model", "x")
    check(code == 1 and "Apply" in str(out.get("error")), f"Pull refuses while the lock is not in place ({out.get('error')})")
    check(not list(Path(tempfile.gettempdir()).glob("kaliv-ollama-pull-*")), "the refused Pull created no temporary daemon")

    print("\n-- Apply")
    code, out = lock("Apply", work)
    check(code == 0 and out.get("rules") == 2 and len(rule_names()) == 2, f"Apply creates one rule per executable ({out})")
    code, out = lock("Check", work)
    check(code == 0 and out.get("ok") is True, f"Check reports locked ({out})")
    check(reach(fake, loop_url), "locked: loopback still works (Kaliv -> Ollama)")
    blocked, control = blocked_with_control(fake, NET_URL)
    check(blocked and control, f"locked: ollama.exe -> internet blocked while the control curl gets through (blocked={blocked}, control={control})")
    blocked, control = blocked_with_control(runner, NET_URL)
    check(blocked and control, f"locked: the runner -> internet blocked, control gets through (blocked={blocked}, control={control})")
    if reach(CURL, NET_URL, "-6"):
        blocked, control = blocked_with_control(fake, NET_URL, "-6")
        check(blocked and control, "locked: IPv6 internet blocked, IPv6 control gets through")
    else:
        print("  SKIP (not counted): the runner has no IPv6 route; IPv6 is a rig-gate item")
    # Measured, not asserted: traffic to the machine's own NIC address never leaves the host and
    # Windows does not filter it like egress. Same residual class as a loopback proxy (see doc).
    print(f"  INFO: own NIC address reachable while locked: {reach(fake, lan_url)} (control: {reach(CURL, lan_url)})")

    print("\n-- idempotency")
    before = set(rule_names())
    code, out = lock("Apply", work)
    after = set(rule_names())
    check(code == 0 and len(after) == 2 and not (before & after) and out.get("removed_old_rules") == 2,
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
    }
    for label, args in tampers.items():
        name = rule_names()[0]
        ps(f"Set-NetFirewallRule -Name '{name}' {args}")
        code, out = lock("Check", work)
        check(code == 1 and out.get("restricted_rules"), f"{label}: Check reports not locked ({out.get('restricted_rules')})")
        code, _ = lock("Apply", work)
        code2, _ = lock("Check", work)
        check(code == 0 and code2 == 0 and len(rule_names()) == 2, f"{label}: Apply restores a verified lock")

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

    print("\n-- binding to what actually runs")
    alt = base / "OtherInstall"
    alt.mkdir()
    alt_exe = alt / "ollama.exe"
    shutil.copy2(CURL, alt_exe)
    background.append(subprocess.Popen([str(alt_exe), "-s", "--max-time", "80", "--noproxy", "*",
                                        f"http://127.0.0.1:{port}/slow"], stdout=subprocess.DEVNULL))
    time.sleep(2)
    code, out = lock("Check", work)
    check(code == 1 and any("OtherInstall" in u for u in out.get("uncovered", [])),
          f"a running ollama.exe outside the directory is reported uncovered ({out.get('uncovered')})")
    code, out = lock("Apply", work)
    code2, out2 = lock("Check", work)
    check(code == 0 and out.get("rules") == 3 and code2 == 0, f"Apply covers the running process too ({code} {out} / {code2} {out2})")
    background[-1].kill()
    background[-1].wait()
    code, out = lock("Check", work, port)
    check(code == 1 and any(Path(sys.executable).name.lower() in u.lower() for u in out.get("uncovered", [])),
          f"the process listening on -Port must be covered ({out.get('uncovered')})")

    print("\n-- missing directory")
    code, out = lock("Check", work / "nope")
    check(code == 2 and out.get("ok") is False, "a missing Ollama directory is an error, not 'locked'")
finally:
    for p in background:
        if p.poll() is None:
            p.kill()
    ps(f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule")
    server.shutdown()
    leftover = rule_names()
    shutil.rmtree(base, ignore_errors=True)
    check(not leftover, f"cleanup: all test rules removed ({leftover})")
    check(not base.exists(), "cleanup: the temporary directory is removed")

print(f"\n===== OLLAMA EGRESS LOCK (Windows): {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
