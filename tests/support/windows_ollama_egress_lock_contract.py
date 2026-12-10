"""Real-Windows contract for scripts/ollama-egress-lock.ps1 (#2545, decision F option A).

Run on the Windows gate (the runner is elevated):
``python tests/support/windows_ollama_egress_lock_contract.py``.

A fake Ollama directory holds copies of the system curl.exe under Ollama's names, including
a runner in a subdirectory. The contract checks real Windows Firewall behaviour, not only the
rules: with the lock applied, "ollama.exe" cannot reach a non-loopback address but still
reaches a loopback server; Open lets it out; Close blocks it again; a new executable is
reported as uncovered. The rules use a unique group and are removed at the end.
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


def lock(mode: str, ollama_dir: Path) -> tuple[int, dict]:
    proc = subprocess.run(["pwsh", "-NoProfile", "-File", str(SCRIPT), "-Mode", mode,
                           "-OllamaDir", str(ollama_dir), "-Group", GROUP],
                          capture_output=True, text=True, timeout=120)
    line = (proc.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        out = json.loads(line)
    except json.JSONDecodeError:
        out = {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, out


def reach(exe: Path, url: str) -> bool:
    """Run the fake 'ollama' (curl) against url; True when it got any HTTP answer."""
    proc = subprocess.run([str(exe), "-s", "-o", "NUL", "-w", "%{http_code}", "--max-time", "8",
                           "--noproxy", "*", url], capture_output=True, text=True, timeout=30)
    return proc.returncode == 0 and proc.stdout.strip() not in ("", "000")


def outside_address() -> str:
    """A non-loopback IPv4 address of this machine (the runner's own NIC)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # no packet is sent for UDP connect
        return s.getsockname()[0]


class Ok(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


curl = Path(shutil.which("curl.exe") or r"C:\Windows\System32\curl.exe")
work = Path(tempfile.mkdtemp(prefix="fake-ollama-"))
(work / "lib" / "ollama").mkdir(parents=True)
fake = work / "ollama.exe"
shutil.copy2(curl, fake)
shutil.copy2(curl, work / "lib" / "ollama" / "ollama_llama_server.exe")

server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Ok)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
loop_url = f"http://127.0.0.1:{port}/"
lan_url = f"http://{outside_address()}:{port}/"
NET_URL = "https://www.microsoft.com/"  # the runner has internet access

try:
    print("\n-- before the lock")
    check(reach(fake, loop_url) and reach(fake, NET_URL), "the fake ollama reaches loopback and the internet (not vacuous)")
    code, out = lock("Check", work)
    check(code == 1 and out.get("ok") is False, "Check reports not locked before Apply")

    print("\n-- Apply")
    code, out = lock("Apply", work)
    check(code == 0 and out.get("rules") == 2, f"Apply creates one rule per executable ({out})")
    code, out = lock("Check", work)
    check(code == 0 and out.get("ok") is True and out.get("uncovered") in ([], None),
          f"Check reports locked ({out})")
    check(reach(fake, loop_url), "locked: loopback still works (Kaliv -> Ollama)")
    check(not reach(fake, NET_URL), "locked: the internet is blocked")
    check(not reach(fake, lan_url), "locked: the machine's own NIC address is blocked too")
    code, out = lock("Apply", work)
    check(code == 0 and out.get("rules") == 2, "Apply is idempotent")

    print("\n-- maintenance")
    code, _ = lock("Open", work)
    check(code == 0 and reach(fake, NET_URL), "Open: the internet is reachable again")
    code, _ = lock("Check", work)
    check(code == 1, "Check reports NOT locked while open")
    code, _ = lock("Close", work)
    check(code == 0 and not reach(fake, NET_URL), "Close: blocked again")

    print("\n-- a new executable (an Ollama update) is not silently uncovered")
    shutil.copy2(curl, work / "lib" / "ollama" / "new_runner.exe")
    code, out = lock("Check", work)
    check(code == 1 and any("new_runner.exe" in u for u in out.get("uncovered", [])),
          f"Check names the uncovered executable ({out})")
    code, _ = lock("Apply", work)
    code2, _ = lock("Check", work)
    check(code == 0 and code2 == 0, "re-Apply covers it")

    print("\n-- missing directory")
    code, out = lock("Check", work / "nope")
    check(code == 2 and out.get("ok") is False, "a missing Ollama directory is an error, not 'locked'")
finally:
    subprocess.run(["pwsh", "-NoProfile", "-Command",
                    f"Get-NetFirewallRule -Group '{GROUP}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule"],
                   capture_output=True, timeout=60)
    server.shutdown()

print(f"\n===== OLLAMA EGRESS LOCK (Windows): {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
