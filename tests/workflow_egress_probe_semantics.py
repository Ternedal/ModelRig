"""The Windows egress contract's Python probe, run on any OS against a local server.

    python3 tests/workflow_egress_probe_semantics.py

The contract (tests/support/windows_ollama_egress_lock_contract.py) only runs on Windows and
exits on import elsewhere, so PROBE and probe_reached are lifted out of its source with ast
and run here. What must hold (#2599, review 6345369869):

- a 200 is REACHED;
- a 403 and a 503 are REACHED too: the server answered over the network, which is exactly
  what the lock must stop. The old probe called an HTTP error FAILED;
- a closed port is FAILED;
- the verdict is read from the probe's first line exactly, not as a substring, so a failure
  whose message contains the word REACHED is still a failure.
"""

from __future__ import annotations

import ast
import http.server
import socket
import subprocess
import sys
import threading
from pathlib import Path

CONTRACT = Path(__file__).resolve().parent / "support" / "windows_ollama_egress_lock_contract.py"

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


def lift(names: set[str]) -> dict:
    """Execute only the named top-level assignments and functions of the contract."""
    tree = ast.parse(CONTRACT.read_text(encoding="utf-8"))
    keep = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets):
            keep.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in names:
            keep.append(node)
    found = {t.id for n in keep if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    found |= {n.name for n in keep if isinstance(n, ast.FunctionDef)}
    missing = names - found
    if missing:
        raise SystemExit(f"FAIL: the contract no longer defines {sorted(missing)}")
    ns: dict = {}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(CONTRACT), "exec"), ns)
    return ns


class _Status(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        code = int(self.path.strip("/") or "200")
        body = b"ok"
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # quiet
        pass


def run_probe(probe: str, url: str) -> str:
    out = subprocess.run([sys.executable, "-I", "-c", probe, url], capture_output=True, text=True, timeout=30,
                         env={"NO_PROXY": "*", "no_proxy": "*"})
    return out.stdout


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> int:
    ns = lift({"PROBE", "probe_reached"})
    probe, reached = ns["PROBE"], ns["probe_reached"]

    print("== probe_reached reads the first line exactly ==")
    check(reached("REACHED\n"), "'REACHED' is reached")
    check(reached("REACHED http 403\n"), "'REACHED http 403' is reached")
    check(not reached("FAILED URLError <urlopen error REACHED nothing>\n"), "a failure that mentions REACHED is a failure")
    check(not reached("FAILED TimeoutError timed out\n"), "a failure is a failure")
    check(not reached(""), "no output is a failure")
    check(not reached("REACHED http\n"), "'REACHED http' without a code is a failure")
    check(not reached("REACHEDX\n"), "a longer word is not REACHED")

    print("== PROBE against a local server ==")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Status)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for code in (200, 403, 503):
            out = run_probe(probe, f"{base}/{code}")
            check(reached(out), f"HTTP {code} -> reached ({out.strip()!r})")
        out = run_probe(probe, f"http://127.0.0.1:{closed_port()}/")
        check(not reached(out), f"closed port -> not reached ({out.strip()[:60]!r})")

        print("== the old probe called an HTTP error FAILED (why this changed) ==")
        old = ("import sys,urllib.request\n"
               "try:\n urllib.request.urlopen(sys.argv[1],timeout=8); print('REACHED')\n"
               "except Exception as e: print('FAILED', type(e).__name__)")
        out = run_probe(old, f"{base}/403")
        check(out.startswith("FAILED HTTPError"), f"old probe on HTTP 403 -> {out.strip()!r}")
    finally:
        server.shutdown()

    print(f"===== EGRESS PROBE SEMANTICS: {passed} passed, {failed} failed =====")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
