"""The Windows egress contract's Python probe, run on any OS against a local server.

    python3 tests/workflow_egress_probe_semantics.py

The contract (tests/support/windows_ollama_egress_lock_contract.py) only runs on Windows and
exits on import elsewhere, so PROBE and probe_verdict are lifted out of its source with ast
and run here. What must hold (#2599, review 6345369869; review 6368716884 on #2607):

- a 200 is REACHED;
- a 403 and a 503 are REACHED too: the server answered over the network, which is exactly
  what the lock must stop. The old probe called an HTTP error FAILED;
- a closed port is FAILED;
- verdict lines are matched exactly, not as substrings, so a failure whose message contains
  the word REACHED is still a failure;
- output before the verdict does not hide it: startup noise and then REACHED is reached;
- output that is neither, or both, is 'unknown', and unknown is never taken for a block
  (the contract's blocked checks need a clear 'failed').
"""

from __future__ import annotations

import ast
import http.server
import socket
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support.source_code import code_of  # noqa: E402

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
    tree = ast.parse(code_of(CONTRACT))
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
    ns = lift({"PROBE", "probe_verdict", "probe_result"})
    probe, verdict, result = ns["PROBE"], ns["probe_verdict"], ns["probe_result"]

    def reached(out: str) -> bool:
        return verdict(out) == "reached"

    print("== probe_verdict reads the verdict lines exactly ==")
    check(verdict("REACHED\n") == "reached", "'REACHED' is reached")
    check(verdict("REACHED http 403\n") == "reached", "'REACHED http 403' is reached")
    check(verdict("FAILED URLError <urlopen error REACHED nothing>\n") == "failed", "a failure that mentions REACHED is a failure")
    check(verdict("FAILED TimeoutError timed out\n") == "failed", "a failure is a failure")
    check(verdict("") == "unknown", "no output is unknown, not a block")
    check(verdict("REACHED http\n") == "unknown", "'REACHED http' without a code is unknown")
    check(verdict("REACHEDX\n") == "unknown", "a longer word is unknown")
    check(verdict("Python startup notice\nREACHED\n") == "reached", "startup output before REACHED does not hide it (review 6368716884)")
    check(verdict("Python startup notice\n") == "unknown", "only startup output is unknown, not a block")
    check(verdict("REACHED\nFAILED OSError x\n") == "unknown", "both kinds of verdict is unknown")
    check(verdict("FAILED\n") == "unknown", "FAILED without a type is unknown")

    print("== an abnormal end is unknown, whatever was printed (review 6369245070) ==")
    check(result(0, "FAILED OSError x\n") == "failed", "exit 0 + FAILED is failed")
    check(result(0, "REACHED\n") == "reached", "exit 0 + REACHED is reached")
    check(result(7, "FAILED OSError x\n") == "unknown", "exit 7 + FAILED is unknown, not a block")
    check(result(1, "REACHED\n") == "unknown", "exit 1 + REACHED is unknown")
    check(result(-9, "") == "unknown", "killed is unknown")

    print("== the contract's blocked checks need a clear FAILED (structure, not text) ==")
    tree = ast.parse(code_of(CONTRACT))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    negated_reach = [n for n in ast.walk(tree)
                     if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not)
                     and isinstance(n.operand, ast.Call) and isinstance(n.operand.func, ast.Name)
                     and n.operand.func.id == "py_reach"]
    check(not negated_reach, "no blocked check is 'not py_reach(...)' (unknown would count as blocked)")
    blocked_on_daemon = [ast.unparse(c) for c in calls if c.func.id == "py_blocked_with_control"]
    check(blocked_on_daemon == ["py_blocked_with_control(daemon_exe, NET_URLS)"] * 2,
          f"both daemon-blocked checks go through py_blocked_with_control ({blocked_on_daemon})")
    check([ast.unparse(c) for c in calls if c.func.id == "py_blocked"] == ["py_blocked(exe, url)"],
          "py_blocked is called there and nowhere else")
    fn = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    def returns_probe_equals(name: str, value: str) -> bool:
        body = fn.get(name)
        ret = [n for n in ast.walk(body) if isinstance(n, ast.Return)] if body else []
        return (len(ret) == 1 and isinstance(ret[0].value, ast.Compare)
                and isinstance(ret[0].value.left, ast.Call) and getattr(ret[0].value.left.func, "id", "") == "_probe"
                and isinstance(ret[0].value.ops[0], ast.Eq)
                and isinstance(ret[0].value.comparators[0], ast.Constant) and ret[0].value.comparators[0].value == value)
    check(returns_probe_equals("py_blocked", "failed"), "py_blocked is true only on 'failed'")
    check(returns_probe_equals("py_reach", "reached"), "py_reach is true only on 'reached'")
    probe_calls = [n for n in ast.walk(fn["_probe"]) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "probe_result"] if "_probe" in fn else []
    check(len(probe_calls) == 1, "_probe takes its verdict from probe_result (exit code and output)")

    print("== blocked_with_control (curl): every round, one site for both sides ==")
    curl_helper = lift({"blocked_with_control", "reach_any"})
    curl_sites = ("a", "b", "c")

    def curl_run(app: dict, control: dict, attempts: int = 6) -> tuple:
        asked = []

        def fake_reach(exe, url, *_flags) -> bool:
            asked.append((exe, url))
            return (control if exe == "curl" else app)[url]

        curl_helper.update(Path=Path, CURL="curl", NET_URLS=curl_sites, reach=fake_reach,
                           time=type("T", (), {"sleep": staticmethod(lambda _s: None)}))
        return curl_helper["blocked_with_control"]("app", curl_sites, attempts=attempts), asked

    shut, open_ = dict.fromkeys(curl_sites, False), dict.fromkeys(curl_sites, True)
    out, asked = curl_run(shut, open_)
    check(out == (True, True) and asked == [("curl", "a"), ("app", "a"), ("curl", "a")], f"one good round is enough ({out})")
    out, asked = curl_run(shut, {**open_, "a": False})
    check(out == (True, True) and asked[3:] == [("curl", "b"), ("app", "b"), ("curl", "b")],
          f"a site that turns the control away: the next one, for both sides ({out})")
    out, asked = curl_run(shut, shut)
    check(out == (True, False) and len(asked) == 18, f"no site answers the control: six rounds, not proven ({out})")
    out, _ = curl_run({**shut, "a": True}, {**open_, "a": False})
    check(out == (False, True), f"the app got through in an earlier round: not blocked ({out})")
    check(curl_helper["reach_any"]("app") is True, "reach_any: one site that answers is enough")
    curl_run(shut, open_)
    check(curl_helper["reach_any"]("app") is False, "reach_any: no site answers -> not reached")

    print("== py_blocked_with_control: every round, one site for both sides (#2676) ==")
    helper = lift({"py_blocked_with_control"})
    sites = ("a", "b", "c")

    def run(daemon: dict, control: dict, attempts: int = 6) -> tuple:
        asked = []

        def answer(side: str, table: dict, url: str) -> str:
            asked.append((side, url))
            replies = table[url]
            return replies.pop(0) if isinstance(replies, list) else replies

        helper.update(Path=Path, sys=sys, time=type("T", (), {"sleep": staticmethod(lambda _s: None)}),
                      py_blocked=lambda _exe, url: answer("daemon", daemon, url) == "failed",
                      py_reach=lambda _exe, url: answer("control", control, url) == "reached")
        return helper["py_blocked_with_control"]("daemon.exe", sites, attempts), asked

    blocked, down, up = dict.fromkeys(sites, "failed"), dict.fromkeys(sites, "failed"), dict.fromkeys(sites, "reached")
    out, asked = run(blocked, up)
    check(out == (True, True) and asked == [("daemon", "a"), ("control", "a")], f"one good round is enough ({out}, {asked})")
    out, asked = run(blocked, {**up, "a": "failed"})
    check(out == (True, True) and asked == [("daemon", "a"), ("control", "a"), ("daemon", "b"), ("control", "b")],
          f"a site that turns the control away: the next one, for both sides ({out}, {asked})")
    out, asked = run(blocked, down)
    check(out == (True, False) and len(asked) == 12, f"no site answers the control: six rounds, not proven ({out}, {len(asked)})")
    out, _ = run({**blocked, "a": "reached"}, {**up, "a": "failed"})
    check(out == (False, True), f"the daemon got through in an earlier round: not blocked ({out})")
    out, _ = run({**blocked, "a": "unknown"}, up)
    check(out == (False, True), f"an unknown answer is not a block ({out})")

    print("== PROBE against a local server ==")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Status)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for code in (200, 403, 503):
            out = run_probe(probe, f"{base}/{code}")
            check(reached(out), f"HTTP {code} -> reached ({out.strip()!r})")
        out = run_probe(probe, f"http://127.0.0.1:{closed_port()}/")
        check(verdict(out) == "failed", f"closed port -> failed ({out.strip()[:60]!r})")

        print("== the old probe called an HTTP error FAILED (why this changed) ==")
        old = ("import sys,urllib.request\n"
               "try:\n urllib.request.urlopen(sys.argv[1],timeout=8); print('REACHED')\n"
               "except Exception as e: print('FAILED', type(e).__name__)")
        out = run_probe(old, f"{base}/403")
        check(out.startswith("FAILED HTTPError"), f"old probe on HTTP 403 -> {out.strip()!r}")

        print("== startup output before the verdict, through the real probe ==")
        noisy = "print('startup notice')\n" + probe
        out = run_probe(noisy, f"{base}/200")
        check(verdict(out) == "reached", f"noise then a real connection -> reached, so not blocked ({out.strip()!r})")

        print("== a probe that connected and then died, through a real process ==")
        dying = probe.replace("print('REACHED')", "print('FAILED OSError faked'); sys.exit(7)")
        assert dying != probe
        done = subprocess.run([sys.executable, "-I", "-c", dying, f"{base}/200"], capture_output=True, text=True,
                              timeout=30, env={"NO_PROXY": "*", "no_proxy": "*"})
        check(done.returncode == 7 and result(done.returncode, done.stdout) == "unknown",
              f"connected, printed FAILED, exit 7 -> unknown ({done.returncode}, {done.stdout.strip()!r})")
    finally:
        server.shutdown()

    print(f"===== EGRESS PROBE SEMANTICS: {passed} passed, {failed} failed =====")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
