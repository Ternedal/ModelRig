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
- a PID from a state file is stopped only through scripts/DevApplianceLauncher.ps1: one native
  OpenProcess handle is held from before the first check through the stop and its wait; the
  command line is exactly one of the two launcher forms and the recorded one, the image is
  %ComSpec%, the creation time is the recorded one to the tick. Only "no such PID" (error 87)
  or an exited / non-cmd process is "gone"; anything else is "unresolved", which keeps the
  state file and fails -Stop (exit 1) and a start (reviews 6390409546, 6390662329,
  6391484491, 6391710635). The deciding functions and the start's record block are pinned
  whole, each function is defined once, and the shared lists are set once.
- What they do on Windows: tests/dev_appliance_launcher_windows.ps1
  runs those functions against dummy launchers, under PowerShell 5.1 and 7, in
  .github/workflows/dev-appliance-launcher-windows.yml. This file checks that it exists.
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
LIB = SCRIPT.with_name("DevApplianceLauncher.ps1")
WINDOWS_TEST = Path(__file__).resolve().parent / "dev_appliance_launcher_windows.ps1"
WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "dev-appliance-launcher-windows.yml"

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
lib = code_of(LIB)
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
check("Stop-RecordedLaunchers -Directories @($runtimeDir, $legacyRuntimeDir)" in stop,
      "-Stop reads the old location's state.json too")
check("New-Item" not in stop and "Set-Content" not in stop, "-Stop writes nothing")
writes = re.findall(r"(?:New-Item|Set-Content|Out-File)[^\n]*", code)
check(all("$legacyRuntimeDir" not in w for w in writes), "nothing is written to the old location")

backend = code[code.find('$backendCmd = Join-Path $runtimeDir "backend.cmd"'):]
backend = backend[: backend.find('Set-Content -LiteralPath $backendCmd') + 40]
check('"%~dp0modelrig-server-dev.exe"' in backend, "the backend launcher runs %~dp0modelrig-server-dev.exe")
check("$backendExe" not in backend, "the backend launcher does not carry the exe's absolute path")
check("Substring(0, 16)" in code, "the checkout tag uses 16 hex characters of the hash")

def body_of(source: str, name: str) -> str:
    start = source.find(f"function {name}")
    if start < 0:
        return ""
    rest = source[start:]
    return rest[: rest.find("\n}\n") + 3]


def statements(text: str) -> list[str]:
    """The code lines without comments and blank lines, stripped."""
    return [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]


def pinned(source: str, name: str, expected: list[str]) -> None:
    """Review 6391484491: checking that the right lines are present let a mutation ADD a line
    that undoes one and stay green. These functions decide whether a process tree is killed, so
    their whole body is pinned: a change here has to come with this test and its review. What
    they DO on Windows is tested by tests/dev_appliance_launcher_windows.ps1 (below)."""
    got = statements(body_of(source, name))
    check(got == expected, f"{name} is exactly the reviewed code ({len(got)} lines)")
    if got != expected:
        for i, (g, e) in enumerate(zip(got + [""] * 99, expected + [""] * 99)):
            if g != e:
                print(f"    line {i}: got {g!r}\n    expected {e!r}")
                break


# Each function is defined once across both files: a second definition later would replace a
# pinned one at run time (review 6391710635: "force the stop function to return success").
both = code + "\n" + lib
for fn in sorted(set(re.findall(r"(?im)^\s*function\s+([\w-]+)", both))):
    n = len(re.findall(r"(?im)^\s*function\s+" + re.escape(fn) + r"\b", both))
    check(n == 1, f"function {fn} is defined once ({n})")
check(not re.search(r"(?i)\b(Set-Item|New-Item)\s+(-Path\s+)?function:", both)
      and "Set-Alias" not in both and "New-Alias" not in both, "no function or alias replaced indirectly")
check(statements(lib).count('. (Join-Path $PSScriptRoot "DevApplianceLauncher.ps1")') == 0
      and statements(code).count('. (Join-Path $PSScriptRoot "DevApplianceLauncher.ps1")') == 1,
      "start-dev-appliance.ps1 dot-sources DevApplianceLauncher.ps1 once")
check(not re.search(r"(?m)^\.\s", lib), "DevApplianceLauncher.ps1 dot-sources nothing")

pinned(lib, "Test-LauncherCommandLine", [
    'function Test-LauncherCommandLine {',
    'param([string]$CommandLine, [string]$Target)',
    'foreach ($form in $launcherCommandForms) {',
    'foreach ($exe in $launcherExeNames) {',
    'if ($CommandLine.Trim() -ieq [string]::Format($form, $exe, $Target)) { return $true }',
    '}',
    '}',
    'return $false',
    '}',
])

pinned(lib, "Get-OpenFailureVerdict", [
    'function Get-OpenFailureVerdict {',
    'param([int]$ErrorCode)',
    'if ($ErrorCode -eq 87) { return "gone" }',
    'return "unresolved"',
    '}',
])

pinned(lib, "Get-LauncherIdentity", [
    'function Get-LauncherIdentity {',
    'param([int]$ProcessId, [string]$Target)',
    '$handle = [ModelRig.DevLauncherHandle]::Open($ProcessId)',
    'try {',
    'if (-not $handle.IsOpen) { return $null }',
    '$ticks = [string]$handle.CreationTicksUtc()',
    '$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue',
    'if ($null -eq $proc -or -not $proc.CommandLine) { return $null }',
    '$line = [string]$proc.CommandLine',
    'if (-not (Test-LauncherCommandLine -CommandLine $line -Target $Target)) { return $null }',
    'if ($handle.ImagePath() -ine $cmdExe) { return $null }',
    'if ($handle.HasExited()) { return $null }',
    'return @{ command_line = $line; created = $ticks }',
    '} catch {',
    'return $null',
    '} finally {',
    '$handle.Dispose()',
    '}',
    '}',
])

pinned(lib, "Resolve-DevLauncher", [
    'function Resolve-DevLauncher {',
    'param([int]$ProcessId, [string]$RuntimeDir, [string]$Leaf, [string]$CommandLine, [string]$Created)',
    'if ($ProcessId -le 0) { return @{ verdict = "gone"; handle = $null } }',
    '$handle = [ModelRig.DevLauncherHandle]::Open($ProcessId)',
    '$handOver = $false',
    'try {',
    'if (-not $handle.IsOpen) { return @{ verdict = (Get-OpenFailureVerdict -ErrorCode $handle.OpenError); handle = $null } }',
    'if ($handle.HasExited()) { return @{ verdict = "gone"; handle = $null } }',
    '$image = $handle.ImagePath()',
    'if ((Split-Path -Leaf $image) -ine "cmd.exe") { return @{ verdict = "gone"; handle = $null } }',
    '$unresolved = @{ verdict = "unresolved"; handle = $null }',
    'if ($image -ine $cmdExe) { return $unresolved }',
    'if (-not $CommandLine -or -not $Created) { return $unresolved }',
    'if (-not (Test-LauncherCommandLine -CommandLine $CommandLine -Target (Join-Path $RuntimeDir $Leaf))) { return $unresolved }',
    '$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue',
    'if ($null -eq $proc -or [string]$proc.CommandLine -cne $CommandLine) { return $unresolved }',
    '$recordedTicks = [long]0',
    'if (-not [long]::TryParse($Created, [ref]$recordedTicks)) { return $unresolved }',
    'if ($handle.CreationTicksUtc() -ne $recordedTicks) { return $unresolved }',
    '$handOver = $true',
    'return @{ verdict = "verified"; handle = $handle }',
    '} catch {',
    'return @{ verdict = "unresolved"; handle = $null }',
    '} finally {',
    'if (-not $handOver) { $handle.Dispose() }',
    '}',
    '}',
])

pinned(lib, "Stop-DevLauncher", [
    'function Stop-DevLauncher {',
    'param([ModelRig.DevLauncherHandle]$Launcher)',
    '$ErrorActionPreference = "Continue"',
    '$processId = $Launcher.ProcessId',
    '& taskkill.exe /PID $processId /T /F 2>$null | Out-Null',
    '$code = $LASTEXITCODE',
    '$exited = $Launcher.WaitForExit(5000)',
    'if ($code -ne 0 -or -not $exited) {',
    'Write-Host "  Kunne IKKE stoppe launcher pid $processId (taskkill exit $code, afsluttet: $exited)." -ForegroundColor Red',
    'return $false',
    '}',
    'return $true',
    '}',
])

pinned(lib, "Test-LauncherStateShape", [
    'function Test-LauncherStateShape {',
    'param($State)',
    'if ($null -eq $State -or $State -isnot [System.Management.Automation.PSCustomObject]) { return $false }',
    'foreach ($role in "backend", "worker", "visionrig") {',
    '$property = $State.PSObject.Properties["${role}_pid"]',
    'if ($null -eq $property) { return $false }',
    '$value = $property.Value',
    'if ($null -eq $value -and $role -eq "visionrig") { continue }',
    'if (-not ($value -is [int] -or $value -is [long])) { return $false }',
    'if ($value -le 0 -or $value -gt [int]::MaxValue) { return $false }',
    '}',
    'return $true',
    '}',
])
pinned(lib, "Stop-RecordedLaunchers", [
    'function Stop-RecordedLaunchers {',
    'param([string[]]$Directories)',
    '$allStopped = $true',
    'foreach ($dir in $Directories) {',
    '$candidate = Join-Path $dir "state.json"',
    'if (-not (Test-Path -LiteralPath $candidate)) { continue }',
    '$keep = $false',
    'try {',
    '$state = Get-Content -LiteralPath $candidate -Raw | ConvertFrom-Json',
    'if (-not (Test-LauncherStateShape -State $state)) { throw "state.json har ikke den form, start-dev-appliance.ps1 skriver" }',
    'foreach ($role in "backend", "worker", "visionrig") {',
    '$pidProperty = $state.PSObject.Properties["${role}_pid"]',
    'if ($null -eq $pidProperty.Value) { continue }',
    '$processId = [int]$pidProperty.Value',
    '$lineProperty = $state.PSObject.Properties["${role}_command_line"]',
    '$createdProperty = $state.PSObject.Properties["${role}_created"]',
    '$line = if ($null -ne $lineProperty) { [string]$lineProperty.Value } else { "" }',
    '$created = if ($null -ne $createdProperty) { [string]$createdProperty.Value } else { "" }',
    '$found = Resolve-DevLauncher -ProcessId $processId -RuntimeDir $dir -Leaf "$role.cmd" -CommandLine $line -Created $created',
    'try {',
    'if ($found.verdict -eq "verified") {',
    'if (-not (Stop-DevLauncher -Launcher $found.handle)) { $keep = $true }',
    '} elseif ($found.verdict -eq "gone") {',
    'Write-Host "  pid $processId (${role}) koerer ikke laengere som launcher." -ForegroundColor DarkGray',
    '} else {',
    '$keep = $true',
    'Write-Host "  pid $processId (${role} i $candidate) kan ikke bevises at vaere launcheren; den stoppes ikke." -ForegroundColor Red',
    '}',
    '} finally {',
    'if ($null -ne $found.handle) { $found.handle.Dispose() }',
    '}',
    '}',
    '} catch {',
    '$keep = $true',
    'Write-Host "  Kunne ikke laese eller behandle $candidate ($($_.Exception.Message)); intet mere derfra stoppes." -ForegroundColor Red',
    '}',
    'if ($keep) {',
    '$allStopped = $false',
    'Write-Host "  $candidate bevares. Luk launcher-vinduet selv, og slet filen, naar intet fra den koerer." -ForegroundColor Yellow',
    '} else {',
    'Remove-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue',
    '}',
    '}',
    'return $allStopped',
    '}',
])

pinned(code, "Stop-DevProcesses", [
    'function Stop-DevProcesses {',
    'Stop-StrayWorkers',
    '$allStopped = Stop-RecordedLaunchers -Directories @($runtimeDir, $legacyRuntimeDir)',
    'if (Test-Path -LiteralPath $legacyRuntimeDir) {',
    'Write-Host "  NB: $legacyRuntimeDir er en rest fra en aeldre dev-appliance og goer checkoutet urent" -ForegroundColor Yellow',
    'Write-Host "      for fryse-tjekket. Den bruges ikke laengere; flyt eller slet den." -ForegroundColor Yellow',
    '}',
    'foreach ($port in $BackendPort, $WorkerPort, $VisionRigPort) {',
    '$owner = Get-ListenerPid -Port $port',
    'if ($owner) {',
    '$proc = Get-Process -Id $owner -ErrorAction SilentlyContinue',
    "if ($proc -and ($proc.ProcessName -match '^(python|modelrig-server-dev)$')) {",
    'Write-Host "  Stopper $($proc.ProcessName) $owner paa port $port (rig-wide overtagelse)." -ForegroundColor DarkGray',
    'Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue',
    '}',
    '}',
    '}',
    'return $allStopped',
    '}',
])

START_BLOCK = [
    '$worker = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$workerCmd`"" -PassThru',
    '$backend = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$backendCmd`"" -PassThru',
    '$visionRig = $null',
    'if ($visionRigCmd) {',
    '$visionRig = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$visionRigCmd`"" -PassThru',
    '}',
    '$launchState = [ordered]@{ head = $head; started_at = (Get-Date).ToString("o") }',
    'foreach ($launched in @(@("backend", $backend), @("worker", $worker), @("visionrig", $visionRig))) {',
    '$role = $launched[0]; $proc = $launched[1]',
    '$launchState["${role}_pid"] = $null',
    'if ($null -eq $proc) { continue }',
    '$launchState["${role}_pid"] = $proc.Id',
    '$identity = Get-LauncherIdentity -ProcessId $proc.Id -Target (Join-Path $runtimeDir "$role.cmd")',
    'if ($null -ne $identity) {',
    '$launchState["${role}_command_line"] = $identity.command_line',
    '$launchState["${role}_created"] = $identity.created',
    '} else {',
    'Write-Host "  Kunne ikke registrere launcher-identitet for $role (pid $($proc.Id)); -Stop vil afvise den og fejle, til vinduet er lukket." -ForegroundColor Yellow',
    '}',
    '}',
    '$launchState | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding UTF8',
]

check("$allStopped = $true" not in stop, "Stop-DevProcesses takes the verdict of Stop-RecordedLaunchers, unchanged")

# The start, from Start-Process to the state file, is pinned whole: a line that resets the
# recorded identity after registration fails here (review 6391710635).
start_block = code[code.find("$worker = Start-Process"):]
start_block = start_block[: start_block.find("\n", start_block.find("Set-Content -LiteralPath $stateFile"))]
check(statements(start_block) == START_BLOCK, "the start's launch-and-record block is exactly the reviewed code")
check(code.count("$launchState") == sum(l.count("$launchState") for l in START_BLOCK),
      "$launchState is used only inside that block")
check(code.count("$stateFile") == 2, "state.json is written once, by that block ($stateFile: defined + written)")

# The callers of Stop-DevProcesses: -Stop exits 1 on false before KalivBootstrap, a start throws.
calls = [l for l in statements(code) if "Stop-DevProcesses" in l and not l.startswith("function ")]
check(calls == ["if (-not (Stop-DevProcesses)) {",
                'if (-not (Stop-DevProcesses)) { throw "En tidligere dev-appliance-launcher kunne ikke stoppes; se ovenfor." }'],
      f"Stop-DevProcesses is called exactly twice, each time on its verdict ({len(calls)})")
stop_mode = code[code.find("if ($Stop) {"):code.find("# --- preflight")]
check(statements(stop_mode)[:4] == ["if ($Stop) {", "if (-not (Stop-DevProcesses)) {",
      'Write-Host "Dev-appliancen er IKKE stoppet helt; state-filen er bevaret. Koer -Stop igen, eller luk vinduet." -ForegroundColor Red',
      "exit 1"], "-Stop exits 1 before KalivBootstrap when a launcher is still there")
throw_at = code.find('if (-not (Stop-DevProcesses)) { throw ')


def depth_at(source: str, index: int) -> int:
    """Brace depth at index, outside comments, '...' and "..." (backtick escapes) and here-strings."""
    depth, i, n = 0, 0, min(index, len(source))
    while i < n:
        ch = source[i]
        if ch == "#" and (i == 0 or source[i - 1] in " \t\n;"):
            i = source.find("\n", i)
            i = n if i < 0 else i
            continue
        if source.startswith("@'", i) or source.startswith('@"', i):
            end = source.find("\n" + source[i + 1] + "@", i)
            i = n if end < 0 else end + 3
            continue
        if ch in "'\"":
            j = i + 1
            while j < len(source) and source[j] != ch:
                j += 2 if (ch == '"' and source[j] == "`") else 1
            i = j + 1
            continue
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
    return depth


# Review 6392067166: wrapping the start guard in a multi-line `if ($false) { ... }` kept the
# line and the call count. The guard must stand at the top level of the script, unconditioned.
check(throw_at >= 0 and depth_at(code, throw_at) == 0 and code[throw_at - 1] == "\n",
      "the start guard is a top-level statement, inside no block")
stop_at = code.find("if ($Stop) {")
check(stop_at >= 0 and depth_at(code, stop_at) == 0 and code[stop_at - 1] == "\n"
      and depth_at(code, code.find("if (-not (Stop-DevProcesses)) {", stop_at)) == 1,
      "-Stop's check stands directly inside the top-level if ($Stop) block")
check(depth_at(code, len(code)) == 0, "the brace count of the script closes (the depth check reads it right)")
check(0 <= throw_at < code.find("$worker = Start-Process"), "a start refuses before it launches anything")
check("taskkill" not in stop and "taskkill" not in code.replace(lib, ""), "no taskkill in start-dev-appliance.ps1 itself")

# The shared lists and the cmd.exe path are set once and only read after.
for var, uses in (("launcherCommandForms", 2), ("launcherExeNames", 2), ("cmdExe", 4)):
    found = re.findall(r"\$(?:script:|global:)?" + var + r"\b", both, re.I)
    check(len(found) == uses, f"${var} appears exactly {uses} times: set once, then only read ({len(found)})")
    check(len(re.findall(r"^\$" + var + r" = ", lib, re.M)) == 1, f"${var} is assigned once, at top level of the library")
check("Set-Variable" not in both and "New-Variable" not in both, "no variable set indirectly")

# The launcher forms, run against real and hostile command lines: the same strings and
# comparison as Test-LauncherCommandLine (Format with {0}/{1}, trim, case-insensitive equality).
forms_line = re.search(r"^\$launcherCommandForms = @\((.+)\)$", lib, re.M)
names_line = re.search(r"^\$launcherExeNames = @\((.+)\)$", lib, re.M)
check(forms_line is not None and names_line is not None, "the launcher forms and exe names are one literal list each")
check(re.search(r'^\$cmdExe = if \(\$env:ComSpec\) \{ \$env:ComSpec \} else \{ Join-Path \$env:SystemRoot "System32\\cmd\.exe" \}$',
                lib, re.M) is not None, "cmd.exe is %ComSpec% (System32 as fallback)")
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


CSHARP = [
    'using System;',
    'using System.ComponentModel;',
    'using System.Runtime.InteropServices;',
    'using System.Text;',
    'namespace ModelRig {',
    'public sealed class DevLauncherHandle : IDisposable {',
    '[DllImport("kernel32.dll", SetLastError = true)]',
    'static extern IntPtr OpenProcess(uint access, bool inherit, int processId);',
    '[DllImport("kernel32.dll", SetLastError = true)]',
    'static extern bool CloseHandle(IntPtr handle);',
    '[DllImport("kernel32.dll", SetLastError = true)]',
    'static extern bool GetProcessTimes(IntPtr handle, out long creation, out long exit, out long kernel, out long user);',
    '[DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]',
    'static extern bool QueryFullProcessImageNameW(IntPtr handle, int flags, StringBuilder name, ref int size);',
    '[DllImport("kernel32.dll", SetLastError = true)]',
    'static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);',
    'const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;',
    'const uint SYNCHRONIZE = 0x00100000;',
    'const uint WAIT_OBJECT_0 = 0;',
    'const uint WAIT_TIMEOUT = 0x102;',
    'IntPtr handle;',
    'int processId;',
    'int openError;',
    'DevLauncherHandle() { }',
    'public static DevLauncherHandle Open(int processId) {',
    'DevLauncherHandle result = new DevLauncherHandle();',
    'result.processId = processId;',
    'result.handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, false, processId);',
    'if (result.handle == IntPtr.Zero) { result.openError = Marshal.GetLastWin32Error(); }',
    'return result;',
    '}',
    'public int ProcessId { get { return processId; } }',
    'public int OpenError { get { return openError; } }',
    'public bool IsOpen { get { return handle != IntPtr.Zero; } }',
    'void RequireOpen() {',
    'if (handle == IntPtr.Zero) { throw new InvalidOperationException("no process handle"); }',
    '}',
    'public long CreationTicksUtc() {',
    'RequireOpen();',
    'long creation, exit, kernel, user;',
    'if (!GetProcessTimes(handle, out creation, out exit, out kernel, out user)) {',
    'throw new Win32Exception(Marshal.GetLastWin32Error());',
    '}',
    'return DateTime.FromFileTimeUtc(creation).Ticks;',
    '}',
    'public string ImagePath() {',
    'RequireOpen();',
    'StringBuilder name = new StringBuilder(32768);',
    'int size = name.Capacity;',
    'if (!QueryFullProcessImageNameW(handle, 0, name, ref size)) {',
    'throw new Win32Exception(Marshal.GetLastWin32Error());',
    '}',
    'return name.ToString(0, size);',
    '}',
    'public bool WaitForExit(int milliseconds) {',
    'RequireOpen();',
    'uint result = WaitForSingleObject(handle, (uint)milliseconds);',
    'if (result == WAIT_OBJECT_0) { return true; }',
    'if (result == WAIT_TIMEOUT) { return false; }',
    'throw new Win32Exception(Marshal.GetLastWin32Error());',
    '}',
    'public bool HasExited() { return WaitForExit(0); }',
    'public void Dispose() {',
    'if (handle != IntPtr.Zero) {',
    'CloseHandle(handle);',
    'handle = IntPtr.Zero;',
    '}',
    '}',
    '}',
    '}',
]

# The native class is pinned whole: its body is what holds the PID, reads the creation time and
# closes the handle (review 6392067166: `return 1L;` for the ticks, or a Dispose without
# CloseHandle, passed a check that only looked for the calls). Its behaviour is asserted on
# Windows against .NET's own reading and the process's handle count.
cs_start = lib.find("Add-Type -TypeDefinition @'")
cs_text = lib[cs_start:lib.find("'@", cs_start)] if cs_start >= 0 else ""
check([l.strip() for l in cs_text.splitlines()[1:] if l.strip()] == CSHARP, f"the native DevLauncherHandle class is exactly the reviewed code")
check(lib.count("Add-Type") == 1, "one Add-Type, the reviewed one")

# The native handle: opened before any check and kept through the stop (review 6391710635).
check("OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, false, processId)" in lib
      and "GetProcessTimes(handle" in lib and "QueryFullProcessImageNameW(handle" in lib
      and "WaitForSingleObject(handle" in lib, "creation time, image and exit all come through the one native handle")
check("GetProcessById" not in lib and "System.Diagnostics.Process]" not in lib and "Get-Process" not in lib,
      "no .NET Process object stands in for the handle")

# The Windows functional test exists, runs these functions, and CI runs it under 5.1 and 7.
wt = WINDOWS_TEST.read_text(encoding="utf-8") if WINDOWS_TEST.is_file() else ""
check(". (Join-Path $PSScriptRoot '..\\scripts\\DevApplianceLauncher.ps1')" in wt, "the Windows test dot-sources the library")
for need in ("Resolve-DevLauncher", "Stop-DevLauncher", "Stop-RecordedLaunchers", "Get-LauncherIdentity", "Get-OpenFailureVerdict",
             "exit between verify and stop", "if ($script:failed -gt 0) { exit 1 }",
             "Test-LauncherStateShape", "state of another shape", "an independent reading",
             "leave no native handles behind", "fails closed (taskkill finds no process: nonzero exit)",
             "a legacy state file over exited PIDs can still be cleaned up", "$proc.Dispose()"):
    check(need in wt, f"the Windows test covers {need}")
wf = WORKFLOW.read_text(encoding="utf-8") if WORKFLOW.is_file() else ""
check("runs-on: windows-latest" in wf and "shell: powershell" in wf and "shell: pwsh" in wf
      and wf.count("tests/dev_appliance_launcher_windows.ps1") == 3 and "scripts/DevApplianceLauncher.ps1" in wf,
      "the Windows workflow runs that test under Windows PowerShell 5.1 and PowerShell 7 on a path change")
check("rig-wide overtagelse" in stop and "rig-wide oprydning" in code,
      "the rig-wide clean-ups say what they stop")

print(f"\n===== DEV APPLIANCE RUNTIME DIR: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
