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
import re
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
    check(blocked_on_daemon == ["py_blocked_with_control(daemon_exe, sites_before[daemon_exe])"] * 2,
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
    curl_helper = lift({"blocked_with_control", "sites_reached"})
    curl_sites = ("a", "b", "c")

    def curl_run(app: dict, control: dict, attempts: int = 6) -> tuple:
        asked = []

        def fake_reach(exe, url, *_flags) -> bool:
            asked.append((exe, url))
            return (control if exe == "curl" else app)[url]

        curl_helper.update(Path=Path, CURL="curl", reach=fake_reach,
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

    print("== before and after the lock, together (#2703 review 6496111454, P2.1) ==")

    def before_after(app_before: dict, app_after: dict, control_after: dict) -> tuple:
        """The contract's own order: which sites the app reaches, then the lock, then the check."""
        before = curl_helper["sites_reached"](lambda url: app_before[url], curl_sites)
        world = {"curl": control_after, "app": app_after}
        asked = []
        curl_helper["reach"] = lambda exe, url, *_f: (asked.append((exe, url)), world[exe][url])[1]
        return before, curl_helper["blocked_with_control"]("app", before), {url for _exe, url in asked}

    only = lambda *names: {s: s in names for s in curl_sites}  # noqa: E731
    before, out, _ = before_after(open_, shut, open_)
    check(before == curl_sites and out == (True, True), f"reached before, blocked after, control through: proven ({out})")
    before, out, sites_asked = before_after(only("b"), shut, only("a", "c"))
    check(before == ("b",) and out == (True, False) and sites_asked == {"b"},
          f"the app reached only b, the control only a and c: not proven ({out})")
    before, out, _ = before_after(only("b"), shut, only("b"))
    check(out == (True, True), f"the same site before and after: proven ({out})")
    before, out, _ = before_after(shut, shut, open_)
    check(before == () and out == (False, False), f"the app reached nothing before the lock: nothing is proven ({out})")
    before, out, _ = before_after(only("a", "b"), only("b"), only("b"))
    check(out[0] is False, f"the app gets through in one round: not blocked ({out})")
    late = {s: [False, True] for s in curl_sites}
    check(curl_helper["sites_reached"](lambda url: late[url].pop(0), curl_sites) == curl_sites, "a site that answers the second time counts")
    source = code_of(CONTRACT)
    check("blocked_with_control(exe, sites_before[exe])" in source and "_with_control(exe, NET_URLS)" not in source,
          "the contract checks each executable only on the sites it reached before the lock")
    stores = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "sites_before" and isinstance(n.ctx, ast.Store)]
    check(len(stores) == 1, "what was reached before the lock is recorded once and never overwritten")

    print("== the Public firewall profile: restored only when read back (P2.3) ==")
    names = {"public_profile", "_profile_line", "READ_PROFILE", "SAY_PROFILE"}

    def switch(on: bool, *, original: str | None = "True", local: str = "True", policy: str | None = None,
               obeys: bool = True, raises: Exception | None = None, unreadable: bool = False,
               first: str | None = None) -> tuple:
        """One switch on a machine with a local value and, perhaps, a group policy on top.
        The answer is built only from the stores the command really reads."""
        world, commands = {"local": local}, []

        def fake_ps(command):
            commands.append(command)
            if raises and "Set-Net" in command:
                raise raises
            if unreadable:
                return False, "access denied"
            if first is not None and len(commands) == 1:
                return True, first
            asked = re.search(r"Set-NetFirewallProfile -Profile Public -Enabled (\w+)", command)
            if asked and obeys:
                world["local"] = asked.group(1)
            applied = policy or ("True" if world["local"] == "NotConfigured" else world["local"])
            effective = applied if "-PolicyStore ActiveStore" in command else world["local"]
            return True, f"local={world['local']} effective={effective}"

        profile = lift(names)
        profile.update(ps=fake_ps, subprocess=subprocess, profile_touched=on, profile_original=original)
        return profile["public_profile"](on), profile["profile_touched"], world["local"], commands

    check(switch(True, local="False")[:3] == (True, False, "True"), "on, and both stores read on: verified, nothing left to clean up")
    check(switch(True, local="False", policy="False")[:2] == (False, True),
          "local on, but a policy keeps the effective profile off: not restored, cleanup stays due (review 6496564930)")
    check(switch(False, policy="True")[:2] == (False, True), "local off, but the effective profile is still on: not switched off")
    check(switch(True, original="NotConfigured", local="False")[:3] == (True, False, "NotConfigured"),
          "the local value the machine had is put back, not a new one")
    check(switch(True, local="False", obeys=False)[:2] == (False, True), "the switch reports success but reads back off: cleanup stays due")
    check(switch(True, local="False", raises=subprocess.TimeoutExpired("pwsh", 120))[:2] == (False, True),
          "the switch hangs: cleanup stays due, no exception")
    check(switch(False)[:2] == (True, True), "off: cleanup is due")
    check(switch(False, raises=OSError("boom"))[:2] == (False, True), "switching off fails half-way: cleanup is due")
    ok, touched, _, commands = switch(False, original=None, unreadable=True)
    check((ok, touched) == (False, False) and not any("Set-Net" in c for c in commands),
          "the value before cannot be read: nothing is changed")
    for answer, why in [("local= effective=True", "an empty local value"), ("local=Maybe effective=True", "an unknown local value"),
                        ("local=true effective=True", "a value in another spelling"), ("local=True effective=", "an empty effective value"),
                        ("local=True effective=False", "the firewall already off"), ("", "no answer at all")]:
        ok, touched, local, commands = switch(False, original=None, first=answer)
        check((ok, touched, local) == (False, False, "True") and not any("Set-Net" in c for c in commands),
              f"the command succeeds with {why}: nothing is changed (review 6496870121)")
    for value in ("True", "NotConfigured"):
        check(switch(False, original=None, local=value)[:3] == (True, True, "False"), f"a usable value before ({value}): switched off")
    check(source.count("Set-NetFirewallProfile") == 1 and source.count("profile_touched = False") == 2,
          "every profile change goes through public_profile, and only it clears the flag")
    cleanup = source[source.index("\nfinally:"):]
    check(cleanup.index("if profile_touched:") < cleanup.index("stop_frozen_worker()") and "check(restored" in cleanup,
          "cleanup restores the profile before any other step, and says so when it is not verified")
    check("gone, why = not task_registered(name)" in cleanup and "check(gone," in cleanup and "once" in cleanup,
          "cleanup confirms that both test tasks are gone")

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
    check(helper["py_blocked_with_control"]("daemon.exe", ()) == (False, False), "no site reached before the lock: nothing is proven")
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
