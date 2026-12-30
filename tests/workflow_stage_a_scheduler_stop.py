#!/usr/bin/env python3
"""A stopped scheduler pilot can be read, and leaves no worker on port 8099.

On the 2.0.23 rig day RUN_STAGE_A_SCHEDULER_PILOT.cmd closed its administrator
window together with the error, and the worker from the failed start stayed on
8099. Both are run here, not read: the entrypoint against a stand-in python, and
the cleanup against made-up processes, for what real ones cannot be made to do on
demand. tests/stage_a_launch_windows.ps1 runs both against real processes in
Windows PowerShell 5.1.

Needs pwsh, like the other PowerShell gates; without it the test fails.

Run: python3 tests/workflow_stage_a_scheduler_stop.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts" / "run-stage-a-scheduler-pilot.ps1"
LAUNCH = ROOT / "scripts" / "StageALaunch.ps1"
PHONE = ROOT / "scripts" / "stage-a-phone-test.ps1"

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


def pwsh(command: str, **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
        text=True, encoding="utf-8", capture_output=True, timeout=120, check=False, **kwargs,
    )


def executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


# --- the entrypoint ---------------------------------------------------------

def in_order(text: str, first: str, second: str) -> bool:
    return first in text and second in text and text.index(first) < text.index(second)


def run_entry(*, python_exit: int | None, elevated: bool, dirty: bool = False,
              admin: bool = True, answer: bool = True):
    """Run the real entrypoint with only the administrator check replaced."""
    with tempfile.TemporaryDirectory(prefix="pilot-stop-") as name:
        repo = Path(name)
        (repo / "scripts").mkdir()
        tools = repo / "bin"
        tools.mkdir()
        source = ENTRY.read_text(encoding="utf-8-sig")
        source, count = re.subn(
            r"function Test-IsAdministrator \{.*?\n\}",
            f"function Test-IsAdministrator {{ return ${str(admin).lower()} }}", source, flags=re.S,
        )
        assert count == 1, "the administrator check moved"
        script = repo / "scripts" / ENTRY.name
        script.write_text(source, encoding="utf-8-sig")
        executable(tools / "git", "#!/bin/sh\n"
                   'if [ "$1" = status ]; then ' + ("echo ' M VERSION'" if dirty else ":")
                   + "; else echo " + "a" * 40 + "; fi\n")
        if python_exit is not None:
            executable(tools / "python", f"#!/bin/sh\necho PILOT-RAN\nexit {python_exit}\n")
        shell = shutil.which("pwsh")
        env = {**os.environ, "OS": "Windows_NT", "PATH": str(tools)}
        flag = "-Elevated" if elevated else ""
        command = (
            "function global:Read-Host { param($Prompt) "
            + ("[Console]::Out.WriteLine('PAUSED')" if answer else "throw 'no console'")
            + " }; function global:Start-Sleep { param($Seconds) [Console]::Out.WriteLine(\"WAITED $Seconds\") }; "
            f"& '{script}' {flag}; exit $LASTEXITCODE"
        )
        return subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-Command", command],
            text=True, encoding="utf-8", capture_output=True, timeout=120, check=False, env=env,
        )


def entry_cases() -> None:
    run = run_entry(python_exit=0, elevated=True)
    check(run.returncode == 0 and "PILOT-RAN" in run.stdout and "PAUSED" not in run.stdout,
          "a passed pilot ends with 0 and does not wait")

    run = run_entry(python_exit=7, elevated=True)
    check(run.returncode == 7 and in_order(run.stdout, "PILOT-RAN", "Tryk Enter")
          and in_order(run.stdout, "Tryk Enter", "PAUSED"),
          "a stopped pilot keeps its own window open after the error and keeps the exit code")

    run = run_entry(python_exit=7, elevated=False)
    check(run.returncode == 7 and "PAUSED" not in run.stdout,
          "without a window of its own it leaves the pause to the launcher")

    run = run_entry(python_exit=0, elevated=True, dirty=True)
    check(run.returncode == 1 and "PILOT-RAN" not in run.stdout
          and in_order(run.stdout, "Tracked working tree", "PAUSED"),
          "a refusal before the pilot is shown and waited for, and nothing runs")

    run = run_entry(python_exit=None, elevated=True)
    check(run.returncode == 1 and in_order(run.stdout, "Python blev ikke", "PAUSED"),
          "a missing tool is shown and waited for")

    run = run_entry(python_exit=0, elevated=True, admin=False)
    check(run.returncode == 1 and "PILOT-RAN" not in run.stdout
          and in_order(run.stdout, "ikke administratoradgang", "PAUSED"),
          "an elevated copy without administrator rights shows it and waits")

    run = run_entry(python_exit=7, elevated=True, answer=False)
    check(run.returncode == 7 and in_order(run.stdout, "PILOT-RAN", "WAITED 60"),
          "without a console to answer in, the window waits a minute and keeps the exit code")


# --- the cleanup ------------------------------------------------------------

def proc(pid: int, name: str = "python", **more) -> dict:
    """A process in the job. ``stubborn``: cannot be stopped. ``closed``: cannot be
    opened. ``gone``: ended between the list and the look.
    ``passed_on``: its id has gone to a process outside the job. ``immortal``:
    not even ending the job stops it. ``odd``: asking the job about it fails. ``slow``: it is gone by the fourth list.
    ``lingers``: told to stop, it does not end. ``from_list``, ``until_list``: it is there from, and until, that question to the job."""
    return {"Id": pid, "Name": name, **{key: bool(more.get(key)) for key in
                                        ("stubborn", "closed", "gone", "passed_on", "immortal", "odd", "slow", "lingers")},
            "from_list": more.get("from_list", 1), "until_list": more.get("until_list", 99)}


def cleanup(consoles: list[int], processes: list[dict], *, broken: str = ""):
    """``broken``: the calls to the job that fail, by name; ``Members1`` the first time only.

    (stopped, still running programs, output) after the real Stop-LaunchedStack over a stand-in job."""
    command = f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ast = [Management.Automation.Language.Parser]::ParseFile('{LAUNCH}', [ref]$null, [ref]$null)
foreach ($name in 'Read-LaunchMembers', 'Stop-LaunchedProgram', 'Stop-LaunchedStack') {{
    $found = @($ast.FindAll({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }}, $true))
    if ($found.Count -ne 1) {{ throw "function $name moved" }}
    Invoke-Expression $found[0].Extent.Text
}}
# By id, so that the job always lists its members in the same order.
$script:all = New-Object 'Collections.Generic.SortedDictionary[int,object]'
foreach ($item in ('{json.dumps(processes)}' | ConvertFrom-Json)) {{
    $p = [pscustomobject]@{{ Id = [int]$item.Id; Handle = [int]$item.Id; ProcessName = $item.Name; Spec = $item; Ended = $false }}
    $p | Add-Member ScriptMethod Kill {{
        if ($this.Spec.stubborn) {{ throw 'access denied' }}
        $this.Ended = -not $this.Spec.lingers
        [Console]::Out.WriteLine("STOPPED $($this.Id)")
    }}
    $p | Add-Member ScriptMethod WaitForExit {{ param($ms) return $this.Ended }}
    $p | Add-Member ScriptMethod Dispose {{ }}
    $all[$p.Id] = $p
}}
function Get-HeldProcess {{
    param([int]$ProcessId)
    $p = $all[$ProcessId]
    if ($p.Spec.gone) {{ $p.Ended = $true }}
    if ($p.Ended -or $p.Spec.closed) {{ return $null }}
    return $p
}}
$broken = '{broken}' -split ' '
$script:lists = 0
$job = [pscustomobject]@{{ Opened = @({",".join(map(str, consoles))}) }}
$job | Add-Member ScriptMethod Freeze {{ if ($broken -contains 'Freeze') {{ throw 'no freeze' }}; [Console]::Out.WriteLine('FROZEN') }}
$job | Add-Member ScriptMethod Members {{
    $script:lists++
    foreach ($p in $all.Values) {{ if (($p.Spec.slow -and $lists -ge 4) -or $lists -gt $p.Spec.until_list) {{ $p.Ended = $true }} }}
    if ($broken -contains 'Members' -or $broken -contains "Members$lists") {{ throw 'no list' }}
    [Console]::Out.WriteLine('LISTED'); foreach ($p in $all.Values) {{ if (-not $p.Ended -and $lists -ge $p.Spec.from_list) {{ $p.Id }} }} }}
$job | Add-Member ScriptMethod Consoles {{ return [int[]]$this.Opened }}
$job | Add-Member ScriptMethod IsConsole {{ param($id) return $this.Opened -contains $id }}
$job | Add-Member ScriptMethod Terminate {{
    if ($broken -contains 'Terminate') {{ throw 'no end' }}
    [Console]::Out.WriteLine('JOB-ENDED')
    foreach ($p in $all.Values) {{ if (-not $p.Spec.immortal) {{ $p.Ended = $true }} }}
}}
$job | Add-Member ScriptMethod Contains {{ param($handle) if ($all[[int]$handle].Spec.odd) {{ throw 'no answer' }}; return -not $all[[int]$handle].Spec.passed_on }}
try {{
    Stop-LaunchedStack -Launch $job 3>&1 | ForEach-Object {{ [Console]::Out.WriteLine("$_") }}
    [Console]::Out.WriteLine('FINISHED')
}}
catch {{ [Console]::Out.WriteLine('RAISED ' + $_.Exception.Message) }}
foreach ($p in $all.Values) {{ if (-not $p.Ended -and $job.Opened -notcontains $p.Id) {{ [Console]::Out.WriteLine("LEFT $($p.Id)") }} }}
"""
    run = pwsh(command)
    out = run.stdout + run.stderr
    ids = lambda word: sorted(int(v) for v in re.findall(rf"^{word} (\d+)", run.stdout, re.M))  # noqa: E731
    if "FINISHED" not in out and "RAISED" not in out:
        print(out)
    return ids("STOPPED"), ids("LEFT"), out


def cleanup_cases() -> None:
    cmd = [proc(10, "cmd"), proc(20, "cmd")]
    gone, _, out = cleanup([10, 20], cmd + [proc(11), proc(21, "modelrig-server-stage-a")])
    check(gone == [11, 21] and "JOB-ENDED" not in out, f"every program is stopped, and the consoles are not ({gone})")
    check(in_order(out, "FROZEN", "LISTED"), "nothing new can start before the programs are listed")

    gone, _, out = cleanup([10], [proc(10, "cmd"), proc(12, "conhost"), proc(22, "OpenConsole")])
    check(gone == [] and "JOB-ENDED" not in out, "the consoles' own window hosts are left alone")

    gone, _, _ = cleanup([10], [proc(10, "cmd"), proc(11, "cmd"), proc(12, "ping")])
    check(gone == [11, 12], f"a launcher in between that has not come to its program is stopped ({gone})")

    gone, _, out = cleanup([10], [proc(10, "cmd"), proc(11, passed_on=True)])
    check(gone == [] and "JOB-ENDED" not in out, f"an id that passed to a process outside the job is left alone ({gone})")

    gone, _, out = cleanup([10], [proc(10, "cmd"), proc(11, gone=True), proc(12)])
    check(gone == [12] and "JOB-ENDED" not in out, f"one that ends by itself is no fault ({gone})")

    for label, more in (("will not stop", {"stubborn": True}), ("cannot be opened", {"closed": True}),
                        ("the job will not answer for", {"odd": True})):
        gone, left, out = cleanup([10], [proc(10, "cmd"), proc(11, **more), proc(12), proc(13)])
        check((gone, left) == ([12, 13], []) and in_order(out, "STOPPED 12", "JOB-ENDED"),
              f"one that {label} does not spare the others, and falls with the job ({gone}, {left})")

    for broken in ("Freeze", "Members1", "Freeze Members1"):
        _, left, out = cleanup([10], [proc(10, "cmd"), proc(11)], broken=broken)
        check(left == [] and "JOB-ENDED" in out and "FINISHED" in out, f"nothing is left when {broken} fails ({left})")
    gone, _, _ = cleanup([10], [proc(10, "cmd"), proc(11)], broken="Freeze")
    check(gone == [11], "the programs are still stopped one by one when the freeze fails")

    _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=True, immortal=True)])
    check(left == [11] and "Proces 11 fra den mislykkede start" in out, "one that survives even that is named")

    gone, left, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=True), proc(12)], broken="Terminate")
    check((gone, left) == ([12], [11]) and "Proces 11 fra den mislykkede start" in out and "FINISHED" in out,
          "when the job cannot be ended either, what still runs is named")
    for broken, stubborn in (("Members1 Terminate", False), ("Freeze Terminate", True), ("Freeze Members1 Terminate", False),
                             ("Members1 Terminate Members3", False)):
        _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=stubborn)], broken=broken)
        check(left == [11] and "Proces 11 fra den mislykkede start" in out and "no end" in out and "FINISHED" in out,
              f"what still runs is named when {broken} fail together ({left})")
    _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=True, immortal=True, slow=True)])
    check(left == [] and "Proces 11 fra den mislykkede start" not in out and "FINISHED" in out,
          f"one that takes a moment to end is waited for, and not named ({left})")
    # A process seen once is named, also when no later question is answered.
    _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, immortal=True)], broken="Members1 Members3")
    check(left == [11] and "Proces 11 fra den mislykkede start" in out and "RAISED" in out,
          f"a process on the second list is named when the third fails ({left})")
    for more, label in (({"stubborn": True}, "that would not stop"), ({"closed": True}, "that could not be opened")):
        _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, **more), proc(12)],
                               broken="Members2 Members3 Members4 Terminate")
        check(left == [11] and "Proces 11 fra den mislykkede start" in out and "Proces 12 fra" not in out and "RAISED" in out,
              f"one {label} is named when no later list can be had, and one that did stop is not ({left})")
    _, _, out = cleanup([10], [proc(10, "cmd"), proc(11)], broken="Members")
    check("JOB-ENDED" in out and "RAISED" in out, "a job that can never be listed is ended, and the caller told")
    _, _, out = cleanup([10, 20], [proc(10, "cmd"), proc(20, "cmd"), proc(11)], broken="Members Terminate")
    check("RAISED" in out and "Proces 10 fra" in out and "Proces 20 fra" in out,
          "with no list at all, the windows it opened are named")

    _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, lingers=True)])
    check(left == [] and "JOB-ENDED" in out, f"one that was told to stop and did not falls with the job ({left})")

    # The question asked about one process answers for all of them.
    _, left, out = cleanup([10], [proc(10, "cmd"), proc(11, closed=True), proc(12, from_list=2)],
                           broken="Freeze Terminate Members3")
    check(left == [11, 12] and "RAISED" in out and "Proces 11 fra" in out and "Proces 12 fra" in out,
          f"one that is first seen while another is looked at is named ({left})")
    gone, left, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=True, until_list=1), proc(12, closed=True)],
                              broken="Terminate Members3")
    check(left == [12] and "RAISED" in out and "Proces 11 fra" not in out and "Proces 12 fra" in out,
          f"one that is seen to be gone while another is looked at is not named ({left})")
    _, _, out = cleanup([10], [proc(10, "cmd"), proc(11, stubborn=True), proc(12, "conhost"), proc(13, "OpenConsole"), proc(14)],
                        broken="Terminate Members2")
    check(all(f"Proces {pid} fra" in out for pid in (10, 11, 12, 13)) and "Proces 14 fra" not in out,
          "windows and their hosts, passed over on purpose, are among those that may still run")


def failed_start(*, raises: bool = False, launch: str = "'job'", owner: str = "$null", state: str | None = None):
    """The real Stop-FailedStart around a stand-in cleanup and port: (output, state left)."""
    with tempfile.TemporaryDirectory(prefix="pilot-state-") as name:
        path = Path(name) / "state.json"
        if state is not None:
            path.write_text(state, encoding="utf-8")
        run = pwsh(f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ast = [Management.Automation.Language.Parser]::ParseFile('{PHONE}', [ref]$null, [ref]$null)
$found = @($ast.FindAll({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Stop-FailedStart' }}, $true))
Invoke-Expression $found[0].Extent.Text
$statePath = '{path}'
function Stop-LaunchedStack {{ param($Launch) [Console]::Out.WriteLine('CLEANED'); {"throw 'no table'" if raises else ""} }}
function Get-ListenerPid {{ param([int]$Port) if ($Port -eq 8099) {{ return {owner} }}; return $null }}
function Remove-TestFirewall {{ [Console]::Out.WriteLine('RULE-REMOVED') }}
function Stop-Process {{ throw 'stopped by id' }}
Stop-FailedStart -Launch {launch} -LaunchId 'mine' 3>&1 | ForEach-Object {{ [Console]::Out.WriteLine("$_") }}
[Console]::Out.WriteLine('FINISHED')
""")
        return run.stdout + run.stderr, path.exists()


def report_cases() -> None:
    out, _ = failed_start()
    check(out.split() == ["CLEANED", "RULE-REMOVED", "FINISHED"], f"a clean result says nothing ({out.strip()[:200]})")
    out, _ = failed_start(launch="$null")
    check(out.split() == ["RULE-REMOVED", "FINISHED"], f"a start that got no job still removes its rule ({out.strip()[:200]})")
    out, _ = failed_start(raises=True, owner="42")
    check("no table" in out and "Port 8099" in out and "proces 42" in out and "RULE-REMOVED" in out,
          "a cleanup that breaks is reported, a busy port is named, and the rest is still done")
    out, kept = failed_start(state='{"launch_id": "mine", "worker_pid": 11}')
    check(not kept and "RULE-REMOVED" in out, "this start's own state file is removed")
    for label, text in (("another run's", '{"launch_id": "other", "worker_pid": 11}'),
                        ("an older", '{"worker_pid": 11}'), ("an unreadable", "{")):
        out, kept = failed_start(state=text)
        check(kept and "RULE-REMOVED" not in out and "En anden" in out and "FINISHED" in out,
              f"{label} state file is left with its firewall rule, and said so")


def turn_cases() -> None:
    """One start or stop at a time, with the real functions and real processes."""
    head = f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ast = [Management.Automation.Language.Parser]::ParseFile('{PHONE}', [ref]$null, [ref]$null)
foreach ($name in 'Enter-PhoneTestTurn', 'Exit-PhoneTestTurn') {{
    $found = @($ast.FindAll({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }}, $true))
    Invoke-Expression $found[0].Extent.Text
}}
"""
    take = head + "try { $t = Enter-PhoneTestTurn; 'TAKEN' } catch { 'REFUSED ' + $_.Exception.Message }"
    # With one more handle open, the turn outlives its owner and is not just forgotten.
    keeper = subprocess.Popen(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
         "$m = New-Object Threading.Mutex($false, 'Global\\ModelRigStageAPhoneTest'); "
         "[Console]::Out.WriteLine('OPEN'); [void][Console]::In.ReadLine()"],
        text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert keeper.stdout and keeper.stdout.readline().strip() == "OPEN"
    holder = subprocess.Popen(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
         head + "$t = Enter-PhoneTestTurn; [Console]::Out.WriteLine('HELD'); [void][Console]::In.ReadLine(); "
         "Exit-PhoneTestTurn -Turn $t; [Console]::Out.WriteLine('FREE'); [void][Console]::In.ReadLine(); "
         "$t = Enter-PhoneTestTurn; [Console]::Out.WriteLine('HELD'); [void][Console]::In.ReadLine()"],
        text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert holder.stdin and holder.stdout
        first = holder.stdout.readline().strip()
        refused = pwsh(take).stdout
        check(first == "HELD" and "REFUSED" in refused and "andet vindue" in refused, "a second start or stop is refused at once")
        holder.stdin.write("\n")
        holder.stdin.flush()
        freed = holder.stdout.readline().strip()
        check(freed == "FREE" and "TAKEN" in pwsh(take).stdout, "the next one may go when the first is done")
        holder.stdin.write("\n")
        holder.stdin.flush()
        again = holder.stdout.readline().strip()
        holder.kill()
        holder.wait(timeout=30)
        check(again == "HELD" and "TAKEN" in pwsh(take).stdout, "a start that was cut off does not lock the next one out")
    finally:
        holder.kill()
        keeper.kill()


def wiring() -> None:
    check(code_of(LAUNCH).count(".Members()") == 1, "every question to the job goes through the one place that keeps the answer")
    text = code_of(PHONE)
    outside, _, inside = text.partition("\n$turn = Enter-PhoneTestTurn\ntry {\n")
    check(inside.rstrip().endswith("\n}\nfinally {\n    Exit-PhoneTestTurn -Turn $turn\n}")
          and outside.rstrip().endswith("New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null")
          and not re.search(r"^[^\s\"@}f]", re.sub(r'@"\n.*?\n"@', "", inside, flags=re.S), re.M),
          "everything after the turn is taken is inside the try that gives it back")
    check(re.search(r"\n    catch \{\n        \$failure = \$_\n"
                    r"        Stop-FailedStart -Launch \$launch -LaunchId \$launchId\n        throw \$failure\n    \}"
                    r"\n    finally \{\n        if \(\$null -ne \$launch\) \{ \$launch.Dispose\(\) \}\n    \}\n", inside) is not None,
          "a failed start cleans up after itself and still fails")
    order = ["    if ($Stop) {\n        Stop-TestStack\n        return\n", "        Stop-TestStack\n    }\n    Assert-PortFree -Port 8080",
             "    $launch = $null\n", "\n    try {\n        $launch = New-Object Kaliv.StageALaunch\n        Remove-TestFirewall\n",
             "        New-NetFirewallRule", "@stackArgs -Launch $launch\n"]
    places = [inside.find(item) for item in order]
    check(-1 not in places and places == sorted(places),
          f"free ports come first, then the job, then the rule ({places})")
    check("            launch_id = $launchId\n" in text, "the state file says which start wrote it")


if shutil.which("pwsh") is None:
    check(False, "pwsh is needed to run the entrypoint and the cleanup")
else:
    entry_cases()
    cleanup_cases()
    report_cases()
    turn_cases()
wiring()

print(f"===== SCHEDULER PILOT STOP: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
