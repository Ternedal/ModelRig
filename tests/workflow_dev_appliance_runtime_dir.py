"""#2578: the dev appliance keeps its runtime directory outside the checkout.

    python3 tests/workflow_dev_appliance_runtime_dir.py

The same checkout is the candidate for the freeze gate (RIGDAG_SIMPEL Blok 0,
candidate_freeze_check.py). A runtime directory inside it (validation/dev-appliance, with a
12 MB exe, .cmd launchers and state.json) made Blok 0 stop with "Working tree er ikke ren" /
NOT FROZEN after every dev-channel run. This checks the script's structure:

- $runtimeDir is under %LOCALAPPDATA%\\Kaliv\\dev-appliance\\<leaf>-<hash>, never under $repoRoot;
- everything the script writes (the exe, the .cmd files, state.json) is under $runtimeDir;
- -Stop also reads the old location's state.json (an appliance an older copy started) and
  names the old directory, without writing there;
- the backend launcher finds the exe next to itself (%~dp0), not by an absolute path written
  into an ASCII file (review 6390409546 P2.1: a non-ASCII profile path);
- a PID from a state file is acted on only through Test-DevLauncher (still a cmd.exe running
  one of that directory's .cmd files, started no earlier than the state says), never by a
  bare Stop-Process (P2.2); the rig-wide clean-ups are named as such.

PowerShell does not run here; CI's PowerShell syntax gate parses the script.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support.source_code import code_of  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "start-dev-appliance.ps1"

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


code = code_of(SCRIPT)
assignments = re.findall(r"^\$runtimeDir\s*=\s*(.+)$", code, re.M)
check(len(assignments) == 1, f"$runtimeDir is assigned once ({len(assignments)})")
rhs = assignments[0] if assignments else ""
check("$repoRoot" not in rhs, "$runtimeDir is not built from $repoRoot")
check("$runtimeBase" in rhs and '"Kaliv"' in rhs and '"dev-appliance"' in rhs and "$checkoutTag" in rhs,
      "$runtimeDir is <base>\\Kaliv\\dev-appliance\\<checkout tag>")
check(re.search(r"^\$runtimeBase\s*=.*\$env:LOCALAPPDATA", code, re.M) is not None, "the base is %LOCALAPPDATA%")
check(re.search(r"^\$checkoutTag\s*=.*Split-Path -Leaf \$repoRoot", code, re.M | re.S) is not None
      and "SHA256" in code, "the tag is the checkout's leaf name and a hash of its path")
check(re.search(r"^\$stateFile\s*=\s*Join-Path \$runtimeDir ", code, re.M) is not None, "state.json is in $runtimeDir")

for name in ("modelrig-server-dev.exe", "backend.cmd", "worker.cmd", "visionrig.cmd"):
    m = re.search(r"Join-Path\s+(\$\w+)\s+\"" + re.escape(name) + r"\"", code)
    check(m is not None and m.group(1) == "$runtimeDir", f"{name} is written under $runtimeDir")

check(code.count("validation\\dev-appliance") == 1, "the old in-checkout path appears once (the legacy reader)")
legacy = re.search(r"^\$legacyRuntimeDir\s*=\s*Join-Path \$repoRoot \"validation\\dev-appliance\"", code, re.M)
check(legacy is not None, "the old location is named $legacyRuntimeDir")
stop = code[code.find("function Stop-DevProcesses"):]
stop = stop[: stop.find("\n}\n") + 3]
check("foreach ($dir in @($runtimeDir, $legacyRuntimeDir))" in stop and 'Join-Path $dir "state.json"' in stop,
      "-Stop reads the old location's state.json too")
check("New-Item" not in stop and "Set-Content" not in stop, "-Stop writes nothing")
writes = re.findall(r"(?:New-Item|Set-Content|Out-File)[^\n]*", code)
check(all("$legacyRuntimeDir" not in w for w in writes), "nothing is written to the old location")

backend = code[code.find('$backendCmd = Join-Path $runtimeDir "backend.cmd"'):]
backend = backend[: backend.find('Set-Content -LiteralPath $backendCmd') + 40]
check('"%~dp0modelrig-server-dev.exe"' in backend, "the backend launcher runs %~dp0modelrig-server-dev.exe")
check("$backendExe" not in backend, "the backend launcher does not carry the exe's absolute path")
check("Substring(0, 16)" in code, "the checkout tag uses 16 hex characters of the hash")

check("function Test-DevLauncher" in code, "Test-DevLauncher exists")
launcher = code[code.find("function Test-DevLauncher"):]
launcher = launcher[: launcher.find("\n}\n") + 3]
check("Name -ne 'cmd.exe'" in launcher and "CreationDate" in launcher and "backend.cmd" in launcher,
      "Test-DevLauncher checks the process name, its .cmd and its start time")
check("Test-DevLauncher -ProcessId $processId -RuntimeDir $dir -StartedAt $startedAt" in stop,
      "every state PID goes through Test-DevLauncher")
check(not re.search(r"Stop-Process -Id \(\[int\]\$property\.Value\)", stop), "no bare Stop-Process of a state PID")
check("rig-wide overtagelse" in stop and "rig-wide oprydning" in code,
      "the rig-wide clean-ups say what they stop")

print(f"\n===== DEV APPLIANCE RUNTIME DIR: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
