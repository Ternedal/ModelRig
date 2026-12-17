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
- a PID from a state file is acted on only through Test-DevLauncher: the recorded command
  line is exactly `cmd.exe /k "<dir>\\<role>.cmd"`, the live process is cmd.exe with exactly
  that line, and its creation time is the recorded one (a reused PID is not); a state file
  without that identity is refused. taskkill's exit code and the process being gone are
  checked, and a launcher that is still there keeps its state file and fails -Stop (P2.2,
  reviews 6390409546 and 6390662329). The rig-wide clean-ups are named as such.

PowerShell does not run here; CI's PowerShell syntax gate parses the script. The
command-line pattern itself is run here, against real and hostile command lines.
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

def body_of(name: str) -> str:
    start = code.find(f"function {name}")
    if start < 0:
        return ""
    rest = code[start:]
    return rest[: rest.find("\n}\n") + 3]


def statements(text: str) -> list[str]:
    """The function's code lines without comments, stripped."""
    out = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip() if not line.strip().startswith("#") else ""
        if line:
            out.append(line)
    return out


launcher = body_of("Test-DevLauncher")
lines = statements(launcher)[:-1]  # without the closing brace
check(launcher != "", "Test-DevLauncher exists")
# Review 6390662329: every refusal is pinned line by line, so bypassing one (always owned, no
# time check, a missing timestamp accepted) fails here.
required = [
    "param([int]$ProcessId, [string]$RuntimeDir, [string]$Leaf, [string]$CommandLine, [string]$Created)",
    "if ($ProcessId -le 0 -or -not $Leaf -or -not $CommandLine -or -not $Created) { return $false }",
    "$target = Join-Path $RuntimeDir $Leaf",
    "if ($CommandLine -notmatch $expected) { return $false }",
    "$recordedTicks = [long]0",
    "if (-not [long]::TryParse($Created, [ref]$recordedTicks) -or $recordedTicks -le 0) { return $false }",
    '$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue',
    "if ($null -eq $proc -or $proc.Name -ne 'cmd.exe' -or $null -eq $proc.CreationDate) { return $false }",
    "if ([string]$proc.CommandLine -cne $CommandLine) { return $false }",
    "$driftTicks = [Math]::Abs($proc.CreationDate.ToUniversalTime().Ticks - $recordedTicks)",
    "if ($driftTicks -ge [TimeSpan]::TicksPerSecond) { return $false }",
    "return $true",
]
positions = [lines.index(r) if r in lines else -1 for r in required]
check(all(p >= 0 for p in positions), "every refusal in Test-DevLauncher is there, verbatim: "
      + ", ".join(r[:40] for r, p in zip(required, positions) if p < 0))
check(positions == sorted(positions), "the refusals come in order, before the one acceptance")
check(lines[-1] == "return $true" and sum(1 for l in lines if "return $true" in l) == 1,
      "the only acceptance is the last line, after every check")
check(sum(1 for l in lines if l.endswith("{ return $false }")) == 6, "six refusals, no more and no fewer")
check(not any(re.search(r"\$\w+\s*=\s*\$true", l) for l in lines), "no flag that could be forced true")
check(".Contains(" not in launcher and "-like" not in launcher, "no substring match of the launcher path")

# The command-line pattern, run against real and hostile command lines. PowerShell's -notmatch
# is .NET regex and case-insensitive; this pattern uses nothing Python's re treats otherwise.
m = re.search(r"^\s*\$expected = '(.+)' \+ \[regex\]::Escape\(\$target\) \+ '(.+)'$", launcher, re.M)
check(m is not None, "the command line is matched against one anchored pattern built from the target")
if m:
    head, tail = m.group(1), m.group(2)
    target = "C:\\Users\\Anders\\AppData\\Local\\Kaliv\\dev-appliance\\ModelRig-0123456789abcdef\\backend.cmd"

    def matches(line: str) -> bool:
        return re.search(head + re.escape(target) + tail, line, re.I) is not None

    good = [
        f'"C:\\WINDOWS\\system32\\cmd.exe" /k "{target}"',
        f'cmd.exe /k "{target}"',
        f'"C:\\Windows\\System32\\cmd.exe"  /k "{target}" ',
    ]
    bad = [
        f'"C:\\WINDOWS\\system32\\cmd.exe" /c type "{target}"',
        f'"C:\\WINDOWS\\system32\\cmd.exe" /k "{target}" & calc.exe',
        f'"C:\\WINDOWS\\system32\\cmd.exe" /k "{target}.bak"',
        f'"C:\\WINDOWS\\system32\\cmd.exe" /k "{target[:-11]}worker.cmd"',
        f'"C:\\Tools\\notcmd.exe" /k "{target}"',
        f'powershell.exe -c "{target}"',
        f'"C:\\WINDOWS\\system32\\cmd.exe" /k "C:\\other{target[2:]}"',
        f'echo "{target}"',
    ]
    for line in good:
        check(matches(line), f"the pattern accepts the launcher: {line[:60]}")
    for line in bad:
        check(not matches(line), f"the pattern refuses a line that only mentions it: {line[:70]}")

identity = body_of("Get-LauncherIdentity")
check("command_line = [string]$proc.CommandLine" in identity
      and "created = [string]$proc.CreationDate.ToUniversalTime().Ticks" in identity,
      "the start records each launcher's exact command line and UTC creation ticks")
start_block = code[code.find("$launchState = [ordered]@{"):]
start_block = start_block[: start_block.find("Set-Content -LiteralPath $stateFile") + 60]
check('$launchState["${role}_command_line"] = $identity.command_line' in start_block
      and '$launchState["${role}_created"] = $identity.created' in start_block
      and "Get-LauncherIdentity -ProcessId $proc.Id" in start_block,
      "state.json carries the identity of every launcher it names")

kill = body_of("Stop-DevLauncher")
kill_lines = statements(kill)
kill_order = [
    "& taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null",
    "$code = $LASTEXITCODE",
    "$still = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue",
    "if ($code -ne 0 -or $null -ne $still) {",
    "return $false",
    "return $true",
]
kill_pos = [kill_lines.index(k) if k in kill_lines else -1 for k in kill_order]
check(all(p >= 0 for p in kill_pos) and kill_pos == sorted(kill_pos) and kill_lines[-2] == "return $true",
      "taskkill's exit code and the process being gone are both checked, in that order")
check(kill.count("return $false") == 1 and kill.count("return $true") == 1,
      "a failed taskkill is reported as not stopped")

stop_lines = statements(stop)
check('if (Test-DevLauncher -ProcessId $processId -RuntimeDir $dir -Leaf "$role.cmd" -CommandLine $line -Created $created) {'
      in stop_lines, "every state PID goes through Test-DevLauncher with its recorded identity")
check("if (-not (Stop-DevLauncher -ProcessId $processId)) { $keep = $true }" in stop_lines
      and "if ($keep) { $allStopped = $false } else { Remove-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue }"
      in stop_lines and stop_lines[-2] == "return $allStopped" and "$allStopped = $true" in stop_lines,
      "a launcher that did not stop keeps its state file and fails the stop")
check(stop.count("taskkill") == 0 and not re.search(r"Stop-Process -Id \$processId", stop),
      "-Stop kills a state PID only through Stop-DevLauncher")
check("StartedAt" not in code, "the old started_at lower bound is gone")
check("if (-not (Stop-DevProcesses)) {" in code and "exit 1" in code[code.find("if ($Stop) {"):code.find("# --- preflight")],
      "-Stop exits 1 when a launcher is still running")
check('if (-not (Stop-DevProcesses)) { throw ' in code, "a start refuses when a previous launcher is still running")
check("rig-wide overtagelse" in stop and "rig-wide oprydning" in code,
      "the rig-wide clean-ups say what they stop")

print(f"\n===== DEV APPLIANCE RUNTIME DIR: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
