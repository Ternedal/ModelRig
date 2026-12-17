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
- a PID from a state file is stopped only through Resolve-DevLauncher: a handle is opened on
  it first (Windows does not reuse a PID while a handle is open), its command line is exactly
  one of the two launcher forms for `<dir>\\<role>.cmd` and the recorded one, it runs
  %ComSpec%, and its start time is the recorded one to the tick. A live cmd.exe that is not
  proven to be it, an unreadable state file, or a launcher taskkill did not end keeps the
  state file and fails -Stop (exit 1) and a start (P2.2, reviews 6390409546, 6390662329,
  6391484491). The bodies of the functions that decide this are pinned whole.
  The rig-wide clean-ups are named as such.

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
    """The code lines without comments and blank lines, stripped."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        out.append(stripped)
    return out


def pinned(name: str, expected: list[str]) -> None:
    """Review 6391484491: checking that the right lines are present let a mutation ADD a line
    that undoes one (zero the drift, overwrite the pattern or the exit code) and stay green.
    These functions decide whether a process tree is killed, so their whole body is pinned:
    any line added, removed or changed fails here and has to be reviewed with this test."""
    got = statements(body_of(name))
    check(got == expected, f"{name} is exactly the reviewed code ({len(got)} lines)")
    if got != expected:
        for i, (g, e) in enumerate(zip(got + [""] * 99, expected + [""] * 99)):
            if g != e:
                print(f"    line {i}: got {g!r}\n    expected {e!r}")
                break


pinned("Test-LauncherCommandLine", [
    "function Test-LauncherCommandLine {",
    "param([string]$CommandLine, [string]$Target)",
    "foreach ($form in $launcherCommandForms) {",
    "foreach ($exe in $launcherExeNames) {",
    "if ($CommandLine.Trim() -ieq [string]::Format($form, $exe, $Target)) { return $true }",
    "}",
    "}",
    "return $false",
    "}",
])
pinned("Resolve-DevLauncher", [
    "function Resolve-DevLauncher {",
    "param([int]$ProcessId, [string]$RuntimeDir, [string]$Leaf, [string]$CommandLine, [string]$Created)",
    'if ($ProcessId -le 0) { return @{ verdict = "gone"; process = $null } }',
    'try { $handle = [System.Diagnostics.Process]::GetProcessById($ProcessId) } catch { return @{ verdict = "gone"; process = $null } }',
    '$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue',
    "if ($null -ne $proc -and $proc.Name -ne 'cmd.exe') { $handle.Dispose(); return @{ verdict = \"gone\"; process = $null } }",
    '$unresolved = @{ verdict = "unresolved"; process = $null }',
    "if ($null -eq $proc -or -not $CommandLine -or -not $Created) { $handle.Dispose(); return $unresolved }",
    "if (-not (Test-LauncherCommandLine -CommandLine $CommandLine -Target (Join-Path $RuntimeDir $Leaf))) { $handle.Dispose(); return $unresolved }",
    "if ([string]$proc.CommandLine -cne $CommandLine) { $handle.Dispose(); return $unresolved }",
    "if ([string]$proc.ExecutablePath -ine $cmdExe) { $handle.Dispose(); return $unresolved }",
    "$recordedTicks = [long]0",
    "if (-not [long]::TryParse($Created, [ref]$recordedTicks)) { $handle.Dispose(); return $unresolved }",
    "try { $startTicks = $handle.StartTime.ToUniversalTime().Ticks } catch { $handle.Dispose(); return $unresolved }",
    "if ($startTicks -ne $recordedTicks) { $handle.Dispose(); return $unresolved }",
    'return @{ verdict = "verified"; process = $handle }',
    "}",
])
pinned("Stop-DevLauncher", [
    "function Stop-DevLauncher {",
    "param([System.Diagnostics.Process]$Process)",
    "$processId = $Process.Id",
    "& taskkill.exe /PID $processId /T /F 2>$null | Out-Null",
    "$code = $LASTEXITCODE",
    "$exited = $Process.WaitForExit(5000)",
    "$Process.Dispose()",
    "if ($code -ne 0 -or -not $exited) {",
    'Write-Host "  Kunne IKKE stoppe launcher pid $processId (taskkill exit $code, afsluttet: $exited)." -ForegroundColor Red',
    "return $false",
    "}",
    "return $true",
    "}",
])
pinned("Get-LauncherIdentity", [
    "function Get-LauncherIdentity {",
    "param([int]$ProcessId)",
    "try {",
    "$handle = [System.Diagnostics.Process]::GetProcessById($ProcessId)",
    "$ticks = [string]$handle.StartTime.ToUniversalTime().Ticks",
    "} catch { return $null }",
    '$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue',
    "if ($null -eq $proc -or -not $proc.CommandLine) { return $null }",
    "return @{ command_line = [string]$proc.CommandLine; created = $ticks }",
    "}",
])
loop = stop[stop.find("    foreach ($dir in @($runtimeDir, $legacyRuntimeDir)) {"):stop.find("    if (Test-Path -LiteralPath $legacyRuntimeDir) {")]
check(statements(loop) == [
    "foreach ($dir in @($runtimeDir, $legacyRuntimeDir)) {",
    '$candidate = Join-Path $dir "state.json"',
    "if (-not (Test-Path -LiteralPath $candidate)) { continue }",
    "$keep = $false",
    "try {",
    "$state = Get-Content -LiteralPath $candidate -Raw | ConvertFrom-Json",
    'foreach ($role in "backend", "worker", "visionrig") {',
    '$pidProperty = $state.PSObject.Properties["${role}_pid"]',
    "if ($null -eq $pidProperty -or -not $pidProperty.Value) { continue }",
    "$processId = [int]$pidProperty.Value",
    '$lineProperty = $state.PSObject.Properties["${role}_command_line"]',
    '$createdProperty = $state.PSObject.Properties["${role}_created"]',
    '$line = if ($null -ne $lineProperty) { [string]$lineProperty.Value } else { "" }',
    '$created = if ($null -ne $createdProperty) { [string]$createdProperty.Value } else { "" }',
    '$found = Resolve-DevLauncher -ProcessId $processId -RuntimeDir $dir -Leaf "$role.cmd" -CommandLine $line -Created $created',
    'if ($found.verdict -eq "verified") {',
    "if (-not (Stop-DevLauncher -Process $found.process)) { $keep = $true }",
    '} elseif ($found.verdict -eq "unresolved") {',
    "$keep = $true",
    'Write-Host "  pid $processId (${role} i $candidate) er en koerende cmd.exe, der ikke kan bevises at vaere launcheren; den stoppes ikke." -ForegroundColor Red',
    "} else {",
    'Write-Host "  pid $processId (${role}) koerer ikke laengere som launcher." -ForegroundColor DarkGray',
    "}",
    "}",
    "} catch {",
    "$keep = $true",
    'Write-Host "  Kunne ikke laese $candidate ($($_.Exception.Message)); intet derfra stoppes." -ForegroundColor Red',
    "}",
    "if ($keep) {",
    "$allStopped = $false",
    'Write-Host "  $candidate bevares. Luk launcher-vinduet selv, og slet filen, naar intet fra den koerer." -ForegroundColor Yellow',
    "} else {",
    "Remove-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue",
    "}",
    "}",
], "-Stop's state loop is exactly the reviewed code: unresolved or unstopped keeps the file and fails")
stop_lines = statements(stop)
check(stop_lines[:3] == ["function Stop-DevProcesses {", "$allStopped = $true", "Stop-StrayWorkers"]
      and stop_lines[-2:] == ["return $allStopped", "}"]
      and sum(1 for l in stop_lines if "$allStopped" in l) == 3,
      "Stop-DevProcesses starts true, is set false only by a kept state file, and returns it")
check(stop.count("taskkill") == 0 and not re.search(r"Stop-Process -Id \$processId", stop),
      "-Stop kills a state PID only through Stop-DevLauncher")

# The launcher forms, run against real and hostile command lines: the same strings and
# comparison as Test-LauncherCommandLine (Format with {0}/{1}, trim, case-insensitive equality).
forms_line = re.search(r"^\$launcherCommandForms = @\((.+)\)$", code, re.M)
names_line = re.search(r"^\$launcherExeNames = @\((.+)\)$", code, re.M)
check(forms_line is not None and names_line is not None, "the launcher forms and exe names are one literal list each")
check(re.search(r'^\$cmdExe = if \(\$env:ComSpec\) \{ \$env:ComSpec \} else \{ Join-Path \$env:SystemRoot "System32\\cmd\.exe" \}$',
                code, re.M) is not None, "cmd.exe is %ComSpec% (System32 as fallback)")
if forms_line and names_line:
    forms = re.findall(r"'([^']*)'", forms_line.group(1))
    check(forms == ['"{0}" /k "{1}"', '{0} /k "{1}"'], f"exactly two launcher forms ({forms})")
    check(names_line.group(1) == '$cmdExe, "cmd.exe", "cmd"', "the exe is %ComSpec%, cmd.exe or cmd")
    comspec = "C:\\WINDOWS\\system32\\cmd.exe"
    exes = [comspec, "cmd.exe", "cmd"]
    target = "C:\\Users\\Anders\\AppData\\Local\\Kaliv\\dev-appliance\\ModelRig-0123456789abcdef\\backend.cmd"

    def accepted(line: str) -> bool:
        return any(line.strip().lower() == f.format(e, target).lower() for f in forms for e in exes)

    good = [
        f'"{comspec}" /k "{target}"',
        f'"C:\\Windows\\System32\\cmd.exe" /k "{target}" ',
        f'cmd.exe /k "{target}"',
    ]
    bad = [
        f'C:\\Windows\\System32\\cmd.exe /k echo C:\\Tools\\cmd.exe /k "{target}"',
        f'"{comspec}" /k echo "{comspec}" /k "{target}"',
        f'"{comspec}" /c type "{target}"',
        f'"{comspec}" /k "{target}" & calc.exe',
        f'"{comspec}" /k "{target}.bak"',
        f'"{comspec}" /k "{target[:-11]}worker.cmd"',
        f'"C:\\Tools\\notcmd.exe" /k "{target}"',
        f'"C:\\Tools\\cmd.exe" /k "{target}"',
        f'powershell.exe -c "{target}"',
        f'"{comspec}"  /k  "{target}"',
        f'echo "{target}"',
    ]
    for line in good:
        check(accepted(line), f"accepted: {line[:70]}")
    for line in bad:
        check(not accepted(line), f"refused: {line[:80]}")

# The lists and the cmd.exe path are set once and only read after: a later assignment (or a
# $script: one inside a function) would widen what is accepted without touching the pinned bodies.
for var, uses in (("launcherCommandForms", 2), ("launcherExeNames", 2), ("cmdExe", 3)):
    found = re.findall(r"\$(?:script:|global:)?" + var + r"\b", code, re.I)
    check(len(found) == uses, f"${var} appears exactly {uses} times: set once, then only read ({len(found)})")
    check(len(re.findall(r"^\$" + var + r" = ", code, re.M)) == 1, f"${var} is assigned once, at top level")
check("Set-Variable" not in code and "New-Variable" not in code, "no variable set indirectly")
start_block = code[code.find("$launchState = [ordered]@{"):]
start_block = start_block[: start_block.find("Set-Content -LiteralPath $stateFile") + 60]
check('$launchState["${role}_command_line"] = $identity.command_line' in start_block
      and '$launchState["${role}_created"] = $identity.created' in start_block
      and "Get-LauncherIdentity -ProcessId $proc.Id" in start_block,
      "state.json carries the identity of every launcher it names")
check("StartedAt" not in code and "Test-DevLauncher" not in code, "the old started_at lower bound is gone")
stop_mode = code[code.find("if ($Stop) {"):code.find("# --- preflight")]
check(statements(stop_mode)[:4] == ["if ($Stop) {", "if (-not (Stop-DevProcesses)) {",
      'Write-Host "Dev-appliancen er IKKE stoppet helt; state-filen er bevaret. Koer -Stop igen, eller luk vinduet." -ForegroundColor Red',
      "exit 1"], "-Stop exits 1 before KalivBootstrap when a launcher is still there")
check('if (-not (Stop-DevProcesses)) { throw ' in code, "a start refuses when a previous launcher is still there")
check("rig-wide overtagelse" in stop and "rig-wide oprydning" in code,
      "the rig-wide clean-ups say what they stop")

print(f"\n===== DEV APPLIANCE RUNTIME DIR: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
