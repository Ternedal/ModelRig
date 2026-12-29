#!/usr/bin/env python3
"""A stopped scheduler pilot can be read, and leaves no worker on port 8099.

On the 2.0.23 rig day RUN_STAGE_A_SCHEDULER_PILOT.cmd closed its administrator
window together with the error, and the worker from the failed start stayed on
8099. Both are run here, not read: the entrypoint against a stand-in python, and
the cleanup against a made-up process table.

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

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts" / "run-stage-a-scheduler-pilot.ps1"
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

def run_entry(*, python_exit: int | None, elevated: bool, dirty: bool = False):
    """Run the real entrypoint with only the administrator check replaced."""
    with tempfile.TemporaryDirectory(prefix="pilot-stop-") as name:
        repo = Path(name)
        (repo / "scripts").mkdir()
        tools = repo / "bin"
        tools.mkdir()
        source = ENTRY.read_text(encoding="utf-8-sig")
        source, count = re.subn(
            r"function Test-IsAdministrator \{.*?\n\}",
            "function Test-IsAdministrator { return $true }", source, flags=re.S,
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
            "function global:Read-Host { param($Prompt) [Console]::Out.WriteLine('PAUSED ' + $Prompt) }; "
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
    check(run.returncode == 7 and run.stdout.find("PILOT-RAN") < run.stdout.find("PAUSED"),
          "a stopped pilot keeps its own window open after the error and keeps the exit code")

    run = run_entry(python_exit=7, elevated=False)
    check(run.returncode == 7 and "PAUSED" not in run.stdout,
          "without a window of its own it leaves the pause to the launcher")

    run = run_entry(python_exit=0, elevated=True, dirty=True)
    check(run.returncode == 1 and "PILOT-RAN" not in run.stdout
          and 0 <= run.stdout.find("Tracked working tree") < run.stdout.find("PAUSED"),
          "a refusal before the pilot is shown and waited for, and nothing runs")

    run = run_entry(python_exit=None, elevated=True)
    check(run.returncode == 1 and 0 <= run.stdout.find("Python blev ikke") < run.stdout.find("PAUSED"),
          "a missing tool is shown and waited for")


# --- the cleanup ------------------------------------------------------------

RUNTIME = r"C:\Rig\repo\validation\stage-a-runtime"
WORKER = "python -u -m uvicorn app.entrypoint:app --host 127.0.0.1 --port 8099"


def row(pid: int, parent: int, name: str, line: str, second: int, path: str = "") -> dict:
    return {"ProcessId": pid, "ParentProcessId": parent, "Name": name,
            "CommandLine": line, "ExecutablePath": path, "Second": second}


def stopped(rows: list[dict], *, unreadable: bool = False) -> tuple[list[int], str]:
    """Which processes the real cleanup stops, given this process table."""
    with tempfile.TemporaryDirectory(prefix="pilot-table-") as name:
        table = Path(name) / "table.json"
        table.write_text(json.dumps(rows), encoding="utf-8")
        command = f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$runtimeDir = '{RUNTIME}'
$backendExe = '{RUNTIME}\\modelrig-server-stage-a.exe'
$ast = [Management.Automation.Language.Parser]::ParseFile('{PHONE}', [ref]$null, [ref]$null)
foreach ($name in 'Get-ProcessInfo', 'Test-RecordedProcess', 'Stop-UnrecordedLaunch') {{
    $found = @($ast.FindAll({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }}, $true))
    if ($found.Count -ne 1) {{ throw "function $name moved" }}
    Invoke-Expression $found[0].Extent.Text
}}
# Join-Path on this machine writes '/', the rig writes '\\'.
function Join-Path {{ param($Path, $ChildPath) return $Path + '\\' + $ChildPath }}
$epoch = [datetime]'2026-12-26T12:00:00'
$rows = @(Get-Content -Raw '{table}' | ConvertFrom-Json | ForEach-Object {{ $_ }} | ForEach-Object {{
    $when = if ($null -eq $_.Second) {{ $null }} else {{ $epoch.AddSeconds($_.Second) }}
    $_ | Add-Member -NotePropertyName CreationDate -NotePropertyValue $when -PassThru }})
function Get-CimInstance {{
    [CmdletBinding()] param([Parameter(Position=0)]$ClassName, $Filter)
    if ({'$true' if unreadable else '$false'}) {{ throw 'access denied' }}
    if ($Filter) {{ $id = [int]($Filter -replace '\\D', ''); return $rows | Where-Object {{ $_.ProcessId -eq $id }} }}
    return $rows
}}
function Stop-Process {{ [CmdletBinding()] param($Id, [switch]$Force) [Console]::Out.WriteLine("STOPPED $Id") }}
Stop-UnrecordedLaunch -Since $epoch
[Console]::Out.WriteLine('FINISHED')
"""
        run = pwsh(command)
        if run.returncode != 0 or "FINISHED" not in run.stdout:
            return [-1], run.stdout + run.stderr
        return sorted(int(v) for v in re.findall(r"^STOPPED (\d+)", run.stdout, re.M)), run.stdout + run.stderr


def cleanup_cases() -> None:
    worker_cmd = f'"C:\\Windows\\cmd.exe" /c "{RUNTIME}\\worker.cmd"'
    backend_cmd = f'"C:\\Windows\\cmd.exe" /k "{RUNTIME}\\backend.cmd"'
    backend_exe = f"{RUNTIME}\\modelrig-server-stage-a.exe"
    started = [
        row(10, 1, "cmd.exe", worker_cmd, 5),
        row(11, 10, "python.exe", WORKER, 6),
        row(20, 1, "cmd.exe", backend_cmd, 4),
        row(21, 20, "modelrig-server-stage-a.exe", backend_exe, 5, backend_exe),
        row(22, 20, "conhost.exe", "conhost.exe 0x4", 4),
        row(0, 0, "System Idle Process", "", None),
    ]
    ids, log = stopped(started)
    check(ids == [11, 21], f"worker and backend from a failed start are stopped, the consoles are not ({ids}) {log if ids == [-1] else ''}")

    ids, _ = stopped([row(10, 1, "cmd.exe", worker_cmd.upper(), 5), row(11, 10, "python.exe", WORKER, 6),
                      row(12, 11, "python.exe", WORKER, 7)])
    check(ids == [11, 12], f"a virtual environment's second python is stopped too ({ids})")

    ids, _ = stopped([row(30, 1, "cmd.exe", r'cmd.exe /c "C:\Rig\ModelRig\run-worker.cmd"', 5),
                      row(31, 30, "python.exe", WORKER, 6), row(32, 1, "python.exe", WORKER, 6)])
    check(ids == [], f"the appliance's worker, or one with no known start, is left alone ({ids})")

    ids, _ = stopped([row(10, 1, "cmd.exe", worker_cmd, -60), row(11, 10, "python.exe", WORKER, -59)])
    check(ids == [], f"a worker this repo started before the run, such as a soak, is left alone ({ids})")

    ids, _ = stopped([row(10, 1, "cmd.exe", worker_cmd, 5), row(11, 10, "python.exe", WORKER, -500)])
    check(ids == [], f"an older process under a reused process id is left alone ({ids})")

    ids, _ = stopped([row(10, 1, "cmd.exe", worker_cmd, 5), row(11, 10, "python.exe", "python other.py", 6)])
    check(ids == [], f"another program below our console is left alone ({ids})")

    ids, _ = stopped([row(10, 1, "powershell.exe", f"powershell.exe notepad {RUNTIME}\\worker.cmd", 5),
                      row(11, 10, "python.exe", WORKER, 6)])
    check(ids == [], f"only cmd.exe counts as our console ({ids})")

    ids, _ = stopped([row(10, 1, "cmd.exe", worker_cmd, 5), row(11, 10, "python.exe", WORKER, None)])
    check(ids == [], f"a process without a start time is left alone ({ids})")

    ids, _ = stopped([row(10, 10, "cmd.exe", worker_cmd, 5), row(11, 10, "python.exe", WORKER, 6)])
    check(ids == [11], f"a process listed as its own parent does not hang the cleanup ({ids})")

    ids, log = stopped(started, unreadable=True)
    check(ids == [] and "8099" in log, "an unreadable process table stops nothing and says so")


def wiring() -> None:
    text = PHONE.read_text(encoding="utf-8-sig")
    tail = text[text.rindex("\ncatch {"):]
    check(re.fullmatch(r"\ncatch \{\n    Stop-UnrecordedLaunch -Since \$launchStartedAt\n    Stop-TestStack\n    throw\n\}\s*", tail) is not None,
          "a failed start runs the cleanup, removes the firewall rule and still fails")
    start = text.index("$launchStartedAt = Get-Date")
    check(text.index('Assert-PortFree -Port 8099 -Label "Worker"') < start
          < text.index('"start-stage-a-validation-stack.ps1") @stackArgs'),
          "the run's start is taken after the ports were free and before anything starts")


if shutil.which("pwsh") is None:
    check(False, "pwsh is needed to run the entrypoint and the cleanup")
else:
    entry_cases()
    cleanup_cases()
wiring()

print(f"===== SCHEDULER PILOT STOP: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
