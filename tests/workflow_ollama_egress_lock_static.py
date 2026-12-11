"""Static guards on scripts/ollama-egress-lock.ps1 that a Windows run cannot see (#2562).

The Windows contract proves Pull aborts when the connection inspection fails, but
it injects the failure (-FailTcpInspection) before the real call. If the real call
were later switched back to -ErrorAction SilentlyContinue, a failing inspection
would return nothing and read as "quiet" while that injected test still passed.
These checks pin the real inspection's fail-closed shape and the single deadline.

Run: python3 tests/workflow_ollama_egress_lock_static.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "scripts" / "ollama-egress-lock.ps1").read_text(encoding="utf-8")
FAILS = 0


def check(cond: bool, label: str) -> None:
    global FAILS
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS += 1


def body(name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\b.*?^}", SRC, re.S | re.M)
    return m.group(0) if m else ""


inspect = body("Get-ForeignOllamaClients")
check(bool(inspect), "Get-ForeignOllamaClients exists")
calls = re.findall(r"Get-NetTCPConnection[^\n|)]*", inspect)
check(len(calls) == 1 and "-ErrorAction Stop" in calls[0],
      f"the one real inspection call fails with an exception, not silently ({calls})")
check("SilentlyContinue" not in calls[0] if calls else False, "...and never with SilentlyContinue")
check("-RemotePort" not in (calls[0] if calls else ""),
      "the port is filtered in PowerShell: a port filter with no match is itself an error")
check(re.search(r"if \(\$FailTcpInspection\) \{ throw", inspect) is not None,
      "the test switch can only make it throw")
pull = SRC[SRC.index("    'Pull' {"):]
drain = pull[pull.index("while ($true)"):pull.index("Start-Sleep -Milliseconds 500", pull.index("while ($true)"))]
check("Get-ForeignOllamaClients" in drain and "Get-NetTCPConnection" not in drain,
      "the drain loop only uses the fail-closed inspection")
check("try" not in drain, "the drain loop does not swallow the inspection's exception")
renew = pull.index("$lease.expires_at = (Get-UtcStamp (Get-Date).AddMinutes($WindowMinutes + 2))")
last_wait = pull.rindex("while ((Get-ScheduledTask -TaskName $TaskName).State -eq 'Running')", 0, renew)
opened = pull.index("$result.opened = $true")
check(last_wait < renew < opened, "the lease is renewed after the last wait and before the window opens")
check("$clientDeadline = $leaseEnd.AddSeconds(-$relockBudget)" in pull,
      "the client deadline is an absolute instant: lease end minus the re-lock budget")
start = pull.index("[Diagnostics.Process]::Start($pi)")
wait = pull.index("$proc.WaitForExit(", start)
between = pull[start:wait]
check("$remainingMs = " in between and "$clientDeadline - (Get-Date)" in between,
      "the wait is re-measured from the absolute deadline AFTER the client starts")
check("WaitForExit($WindowMinutes" not in pull and "clientLimit" not in pull,
      "no relative limit counted from the client's start remains")
before_start = pull[pull.index("Remove-NetFirewallRule", pull.index("$result.opened = $true")):start]
check("$remainingMs -le 0" in before_start and "throw" in before_start,
      "past the deadline before the start, the client never starts")

print(f"\n===== OLLAMA EGRESS LOCK STATIC: {'FAILED ' + str(FAILS) if FAILS else 'all passed'} =====")
sys.exit(1 if FAILS else 0)
