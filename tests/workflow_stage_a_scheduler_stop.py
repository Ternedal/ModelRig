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
STACK = ROOT / "scripts" / "start-stage-a-validation-stack.ps1"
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

def proc(pid: int, parent: int, second: int, *, ours: bool = True, **more) -> dict:
    """A process. ``now_parent``: the parent once the id is held (another owner).
    ``from_look``: the first look it is in. ``stubborn``: it cannot be stopped."""
    return {"Id": pid, "Parent": parent, "Second": second, "Ours": ours,
            "NowParent": more.get("now_parent", parent), "FromLook": more.get("from_look", 1),
            "Stubborn": more.get("stubborn", False), "Gone": more.get("gone", False)}


def cleanup(consoles: list[int], processes: list[dict], *, unreadable: bool = False):
    """(stopped, left, output) after the real Stop-LaunchedStack."""
    command = f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. '{LAUNCH}'
$epoch = [datetime]'2026-12-26T12:00:00'
$script:look = 0
$all = @{{}}
foreach ($item in ('{json.dumps(processes)}' | ConvertFrom-Json)) {{
    $p = [pscustomobject]@{{ Id = [int]$item.Id; StartTime = $epoch.AddSeconds($item.Second); HasExited = [bool]$item.Gone; Spec = $item }}
    $p | Add-Member ScriptMethod Kill {{
        if ($this.Spec.Stubborn) {{ throw 'access denied' }}
        $this.HasExited = $true
        [Console]::Out.WriteLine("STOPPED $($this.Id)")
    }}
    $p | Add-Member ScriptMethod WaitForExit {{ param($ms) return $true }}
    $p | Add-Member ScriptMethod Dispose {{ }}
    $all[$p.Id] = $p
}}
function Get-HeldProcess {{ param([int]$ProcessId) if ($all[$ProcessId].HasExited) {{ return $null }}; return $all[$ProcessId] }}
function Get-CimInstance {{
    [CmdletBinding()] param([Parameter(Position=0)]$ClassName, $Filter)
    if ({'$true' if unreadable else '$false'}) {{ throw 'access denied' }}
    if ($Filter) {{
        $p = $all[[int]($Filter -replace '[^0-9]', '')]
        return [pscustomobject]@{{ ProcessId = $p.Id; ParentProcessId = $p.Spec.NowParent }}
    }}
    $script:look++
    foreach ($p in $all.Values) {{
        if (-not $p.HasExited -and $p.Spec.FromLook -le $script:look) {{
            [pscustomobject]@{{ ProcessId = $p.Id; ParentProcessId = $p.Spec.Parent }}
        }}
    }}
}}
$consoles = New-Object System.Collections.ArrayList
foreach ($id in @({",".join(map(str, consoles))})) {{ [void]$consoles.Add($all[$id]) }}
try {{
    foreach ($id in @(Stop-LaunchedStack -Consoles $consoles -TimeoutSeconds 4 -IsOurs {{ param($id) [bool]$all[$id].Spec.Ours }})) {{
        [Console]::Out.WriteLine("LEFT $id")
    }}
    [Console]::Out.WriteLine('FINISHED')
}}
catch {{ [Console]::Out.WriteLine('RAISED ' + $_.Exception.Message) }}
"""
    run = pwsh(command)
    out = run.stdout + run.stderr
    ids = lambda word: sorted(int(v) for v in re.findall(rf"^{word} (\d+)", run.stdout, re.M))  # noqa: E731
    if "FINISHED" not in out and "RAISED" not in out:
        print(out)
    return ids("STOPPED"), ids("LEFT"), out


def cleanup_cases() -> None:
    gone, left, _ = cleanup([10, 20], [
        proc(10, 1, 5), proc(11, 10, 6), proc(20, 1, 4), proc(21, 20, 5), proc(22, 20, 4, ours=False)])
    check((gone, left) == ([11, 21], []), f"both programs are stopped, consoles and strangers are not ({gone}, {left})")

    gone, left, _ = cleanup([10], [proc(10, 1, 5), proc(11, 10, 6), proc(30, 1, 6), proc(31, 30, 7)])
    check((gone, left) == ([11], []), f"another run started later from the same checkout is left alone ({gone})")

    chain = [proc(10 + n, 9 + n, 5 + n, ours=n == 5) for n in range(6)]
    gone, _, _ = cleanup([10], chain)
    check(gone == [15], f"a program far down is found ({gone})")

    gone, _, _ = cleanup([10], [proc(10, 1, 5, gone=True), proc(11, 10, 6)])
    check(gone == [11], f"a worker whose console has closed is found ({gone})")

    gone, _, _ = cleanup([10], [proc(10, 1, 5), proc(11, 10, 6, now_parent=77)])
    check(gone == [], f"an id that passed to another process after the look is left alone ({gone})")

    gone, _, _ = cleanup([10], [proc(10, 1, 5), proc(11, 10, -500)])
    check(gone == [], f"a process older than its supposed parent is left alone ({gone})")

    gone, _, _ = cleanup([10], [proc(10, 1, 5), proc(11, 10, 6, from_look=3)])
    check(gone == [11], f"a program that appears after the first look is found ({gone})")

    gone, _, _ = cleanup([10, 20], [proc(10, 1, 5), proc(11, 10, 6), proc(20, 1, 5), proc(21, 20, 7, from_look=4)])
    check(gone == [11, 21], f"stopping one starts the count again ({gone})")

    gone, left, out = cleanup([10], [proc(10, 1, 5), proc(11, 10, 6, stubborn=True), proc(12, 10, 6)])
    check((gone, left) == ([12], [11]) and out.count("Proces 11 kunne ikke stoppes") == 1,
          f"one that will not stop is returned and named once, and the rest are stopped ({gone}, {left})")

    gone, left, _ = cleanup([], [proc(10, 1, 5), proc(11, 10, 6)])
    check((gone, left) == ([], []), "a start that opened nothing stops nothing")

    gone, _, out = cleanup([10], [proc(10, 1, 5), proc(11, 10, 6)], unreadable=True)
    check(gone == [] and "RAISED" in out, "an unreadable process table stops nothing and is not silent")


def failed_start(*, raises: bool, left: str, owner: str) -> str:
    """The real Stop-FailedStart around a stand-in cleanup and port."""
    run = pwsh(f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ast = [Management.Automation.Language.Parser]::ParseFile('{PHONE}', [ref]$null, [ref]$null)
$found = @($ast.FindAll({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Stop-FailedStart' }}, $true))
Invoke-Expression $found[0].Extent.Text
function Stop-LaunchedStack {{ param($Consoles, $IsOurs) {"throw 'no table'" if raises else f"return @({left})"} }}
function Get-ListenerPid {{ param([int]$Port) if ($Port -eq 8099) {{ return {owner} }}; return $null }}
Stop-FailedStart -Consoles (New-Object System.Collections.ArrayList) 3>&1 | ForEach-Object {{ [Console]::Out.WriteLine("$_") }}
[Console]::Out.WriteLine('FINISHED')
""")
    return run.stdout + run.stderr


def report_cases() -> None:
    out = failed_start(raises=False, left="", owner="$null")
    check(out.strip() == "FINISHED", f"a clean result says nothing ({out.strip()[:200]})")
    out = failed_start(raises=False, left="11", owner="11")
    check("Proces 11" in out and "Port 8099" in out and "FINISHED" in out,
          "a process that is left and a busy port are both named")
    out = failed_start(raises=True, left="", owner="42")
    check("no table" in out and "proces 42" in out and "FINISHED" in out,
          "a cleanup that breaks is reported, and the ports are still looked at")


def wiring() -> None:
    text = code_of(PHONE)
    tail = text[text.rindex("\ncatch {"):]
    check(re.fullmatch(r"\ncatch \{\n    \$failure = \$_\n    Stop-TestStack\n"
                       r"    Stop-FailedStart -Consoles \$launched\n    throw \$failure\n\}\s*", tail) is not None,
          "a failed start removes the firewall rule, runs the cleanup and still fails")
    check('"start-stage-a-validation-stack.ps1") @stackArgs -Launched $launched\n' in text,
          "the stack script gets the list to fill")
    stack = code_of(STACK)
    check(len(re.findall(r"^\s*(?:\$\w+ = )?Start-Process\b", stack, re.M)) == 1,
          "the stack opens consoles in one place, which records them")


if shutil.which("pwsh") is None:
    check(False, "pwsh is needed to run the entrypoint and the cleanup")
else:
    entry_cases()
    cleanup_cases()
    report_cases()
wiring()

print(f"===== SCHEDULER PILOT STOP: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
