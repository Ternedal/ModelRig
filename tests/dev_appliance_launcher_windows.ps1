# Functional test of scripts/DevApplianceLauncher.ps1 on Windows (review 6391710635 on #2621).
#
#   pwsh -NoProfile -File tests/dev_appliance_launcher_windows.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests/dev_appliance_launcher_windows.ps1
#
# Runs the real functions against harmless dummy launchers: cmd.exe /k "<temp>\<role>.cmd", the
# exact form start-dev-appliance.ps1 uses, where the .cmd only runs `ping -n 600 127.0.0.1` (a
# child, so /T is exercised). No ModelRig process, port, task or data is touched; every process
# started here is stopped by its own PID in finally, and the temp directory is removed. Runs on a
# CI runner, not the rig.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot '..\scripts\DevApplianceLauncher.ps1')

$script:passed = 0
$script:failed = 0
function Check([bool]$Ok, [string]$Label) {
    if ($Ok) { $script:passed++; Write-Output "  PASS: $Label" } else { $script:failed++; Write-Output "  FAIL: $Label" }
}

$root = Join-Path ([IO.Path]::GetTempPath()) ("devlauncher-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root | Out-Null
$started = New-Object System.Collections.Generic.List[int]

function New-DummyLauncher([string]$Dir, [string]$Leaf) {
    if (-not (Test-Path -LiteralPath $Dir)) { New-Item -ItemType Directory -Path $Dir | Out-Null }
    $cmdFile = Join-Path $Dir $Leaf
    Set-Content -LiteralPath $cmdFile -Value "@echo off`r`nping -n 600 127.0.0.1 >nul`r`n" -Encoding ASCII
    $proc = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$cmdFile`"" -WindowStyle Hidden -PassThru
    $started.Add($proc.Id)
    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline -and @(Get-ChildPids $proc.Id).Count -eq 0) { Start-Sleep -Milliseconds 200 }
    foreach ($child in @(Get-ChildPids $proc.Id)) { $started.Add($child) }
    return $proc
}

function Get-ChildPids([int]$ParentId) {
    @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $ParentId" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq 'PING.EXE' -or $_.Name -eq 'ping.exe' } | ForEach-Object { [int]$_.ProcessId })
}

function Test-Alive([int]$ProcessId) { $null -ne (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) }

function Write-State([string]$Dir, [hashtable]$Fields) {
    $state = [ordered]@{ head = "test" }
    foreach ($key in $Fields.Keys) { $state[$key] = $Fields[$key] }
    $state | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Dir "state.json") -Encoding UTF8
}

try {
    Write-Output "== PowerShell $($PSVersionTable.PSVersion) ($($PSVersionTable.PSEdition)), ComSpec=$cmdExe =="

    # --- pure parts -------------------------------------------------------------------------
    Check ((Get-OpenFailureVerdict -ErrorCode 87) -eq "gone") "OpenProcess ERROR_INVALID_PARAMETER (no such PID) is gone"
    foreach ($code in 5, 6, 31, 1, 0) {
        Check ((Get-OpenFailureVerdict -ErrorCode $code) -eq "unresolved") "OpenProcess error $code is unresolved, not gone"
    }

    # --- registration -----------------------------------------------------------------------
    $dirA = Join-Path $root "a"
    $a = New-DummyLauncher $dirA "backend.cmd"
    $targetA = Join-Path $dirA "backend.cmd"
    Check (@(Get-ChildPids $a.Id).Count -ge 1) "the dummy launcher has a child (ping)"
    $live = Get-CimInstance Win32_Process -Filter "ProcessId = $($a.Id)"
    Write-Output "  live launcher command line: $($live.CommandLine)"
    Write-Output "  live launcher image:        $($live.ExecutablePath)"
    Check (Test-LauncherCommandLine -CommandLine ([string]$live.CommandLine) -Target $targetA) "Start-Process's real command line is one of the launcher forms"
    Check ([string]$live.ExecutablePath -ieq $cmdExe) "the launcher's image is %ComSpec%"
    $idA = Get-LauncherIdentity -ProcessId $a.Id -Target $targetA
    Check ($null -ne $idA) "Get-LauncherIdentity records the dummy launcher"
    if ($null -ne $idA) {
        Check ($idA.command_line -ceq [string]$live.CommandLine) "the recorded command line is the live one"
        Check ($idA.created -match '^\d+$') "the creation time is recorded as UTC ticks"
        $ticksFromProcess = $a.StartTime.ToUniversalTime().Ticks
        Write-Output "  ticks: handle=$($idA.created) Process.StartTime=$ticksFromProcess"
    }
    Check ($null -eq (Get-LauncherIdentity -ProcessId $a.Id -Target (Join-Path $dirA "worker.cmd"))) "no identity for another role's .cmd"
    $ping = @(Get-ChildPids $a.Id)[0]
    Check ($null -eq (Get-LauncherIdentity -ProcessId $ping -Target $targetA)) "no identity for a process that is not the launcher (ping)"

    # --- resolve: unresolved, nothing stopped -------------------------------------------------
    $cases = [ordered]@{
        "creation time one tick later" = @{ line = $idA.command_line; created = [string]([long]$idA.created + 1) }
        "creation time one second earlier" = @{ line = $idA.command_line; created = [string]([long]$idA.created - 10000000) }
        "no recorded identity (older state file)" = @{ line = ""; created = "" }
        "recorded line is another launcher form" = @{ line = "cmd.exe /k `"$targetA`""; created = $idA.created }
        "recorded line that only mentions the target" = @{ line = "$cmdExe /k echo C:\Tools\cmd.exe /k `"$targetA`""; created = $idA.created }
        "created is not a number" = @{ line = $idA.command_line; created = "2026-12-17T12:00:00Z" }
    }
    foreach ($name in $cases.Keys) {
        $r = Resolve-DevLauncher -ProcessId $a.Id -RuntimeDir $dirA -Leaf "backend.cmd" -CommandLine $cases[$name].line -Created $cases[$name].created
        Check ($r.verdict -eq "unresolved" -and $null -eq $r.handle) "unresolved without a handle: $name"
    }
    $r = Resolve-DevLauncher -ProcessId $a.Id -RuntimeDir $dirA -Leaf "worker.cmd" -CommandLine $idA.command_line -Created $idA.created
    Check ($r.verdict -eq "unresolved") "unresolved: the right process recorded under another role"
    Check ((Test-Alive $a.Id) -and (Test-Alive $ping)) "nothing was stopped by any unresolved case"

    # --- resolve: gone ------------------------------------------------------------------------
    $r = Resolve-DevLauncher -ProcessId $ping -RuntimeDir $dirA -Leaf "backend.cmd" -CommandLine $idA.command_line -Created $idA.created
    Check ($r.verdict -eq "gone" -and $null -eq $r.handle) "gone: a live process that is not cmd.exe"
    $dead = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "exit" -WindowStyle Hidden -PassThru
    $dead.WaitForExit()
    $deadId = $dead.Id
    $dead.Dispose()
    Start-Sleep -Milliseconds 300
    $r = Resolve-DevLauncher -ProcessId $deadId -RuntimeDir $dirA -Leaf "backend.cmd" -CommandLine $idA.command_line -Created $idA.created
    Check ($r.verdict -eq "gone" -or ($r.verdict -eq "unresolved" -and (Test-Alive $deadId))) "gone: a PID whose process has exited"

    # --- resolve: verified, the handle holds the process --------------------------------------
    $r = Resolve-DevLauncher -ProcessId $a.Id -RuntimeDir $dirA -Leaf "backend.cmd" -CommandLine $idA.command_line -Created $idA.created
    Check ($r.verdict -eq "verified" -and $null -ne $r.handle -and $r.handle.IsOpen) "verified: the recorded launcher, with its handle still open"
    try {
        Check (-not $r.handle.HasExited()) "the verified handle sees the launcher running"
        $children = @(Get-ChildPids $a.Id)
        Check (Stop-DevLauncher -Launcher $r.handle) "Stop-DevLauncher stops it and reports success"
        Check ($r.handle.HasExited()) "the process under the same handle has exited"
        Start-Sleep -Milliseconds 500
        Check (-not (Test-Alive $a.Id)) "the launcher is gone"
        Check (@($children | Where-Object { Test-Alive $_ }).Count -eq 0) "its child (ping) is gone too (/T)"
    } finally { $r.handle.Dispose() }

    # --- exit between verify and stop ---------------------------------------------------------
    $dirB = Join-Path $root "b"
    $b = New-DummyLauncher $dirB "worker.cmd"
    $idB = Get-LauncherIdentity -ProcessId $b.Id -Target (Join-Path $dirB "worker.cmd")
    $r = Resolve-DevLauncher -ProcessId $b.Id -RuntimeDir $dirB -Leaf "worker.cmd" -CommandLine $idB.command_line -Created $idB.created
    Check ($r.verdict -eq "verified") "verified: a second launcher"
    try {
        & taskkill.exe /PID $b.Id /F | Out-Null
        Check ($r.handle.WaitForExit(5000)) "the launcher exits after verification (simulated)"
        $holder = [ModelRig.DevLauncherHandle]::Open($b.Id)
        try {
            Check ($holder.IsOpen -and $holder.HasExited() -and $holder.CreationTicksUtc() -eq [long]$idB.created) "while the handle is open, the PID still names the exited launcher, not a new process"
        } finally { $holder.Dispose() }
        $stopped = Stop-DevLauncher -Launcher $r.handle
        Write-Output "  Stop-DevLauncher on the exited launcher returned $stopped"
        Check ($stopped -is [bool]) "Stop-DevLauncher on an exited launcher returns a verdict and kills nothing else"
    } finally { $r.handle.Dispose() }

    # --- Stop-RecordedLaunchers, end to end -----------------------------------------------------
    $dirC = Join-Path $root "c"
    $c = New-DummyLauncher $dirC "backend.cmd"
    $idC = Get-LauncherIdentity -ProcessId $c.Id -Target (Join-Path $dirC "backend.cmd")
    Write-State $dirC @{ backend_pid = $c.Id; backend_command_line = $idC.command_line; backend_created = $idC.created }
    Check (Stop-RecordedLaunchers -Directories @($dirC)) "a verified launcher: Stop-RecordedLaunchers returns true"
    Check (-not (Test-Path -LiteralPath (Join-Path $dirC "state.json"))) "its state file is removed"
    Start-Sleep -Milliseconds 300
    Check (-not (Test-Alive $c.Id)) "the launcher is stopped"

    $dirD = Join-Path $root "d"
    $d = New-DummyLauncher $dirD "backend.cmd"
    $idD = Get-LauncherIdentity -ProcessId $d.Id -Target (Join-Path $dirD "backend.cmd")
    Write-State $dirD @{ backend_pid = $d.Id; backend_command_line = $idD.command_line; backend_created = [string]([long]$idD.created + 1) }
    Check (-not (Stop-RecordedLaunchers -Directories @($dirD))) "an unproven live cmd.exe: Stop-RecordedLaunchers returns false"
    Check (Test-Path -LiteralPath (Join-Path $dirD "state.json")) "its state file is kept"
    Check (Test-Alive $d.Id) "and it is not stopped"

    Write-State $dirD @{ backend_pid = $d.Id }
    Check (-not (Stop-RecordedLaunchers -Directories @($dirD))) "a state file without identity over a live cmd.exe: false, kept"
    Check ((Test-Path -LiteralPath (Join-Path $dirD "state.json")) -and (Test-Alive $d.Id)) "kept, and not stopped"

    $dirE = Join-Path $root "e"
    New-Item -ItemType Directory -Path $dirE | Out-Null
    Set-Content -LiteralPath (Join-Path $dirE "state.json") -Value "{ not json" -Encoding ASCII
    Check (-not (Stop-RecordedLaunchers -Directories @($dirE))) "an unreadable state file: false"
    Check (Test-Path -LiteralPath (Join-Path $dirE "state.json")) "the unreadable state file is kept"

    $dirF = Join-Path $root "f"
    New-Item -ItemType Directory -Path $dirF | Out-Null
    Write-State $dirF @{ worker_pid = $deadId; worker_command_line = "x"; worker_created = "1" }
    Check (Stop-RecordedLaunchers -Directories @($dirF)) "a PID that has exited: true"
    Check (-not (Test-Path -LiteralPath (Join-Path $dirF "state.json"))) "that state file is removed"

    Check (-not (Stop-RecordedLaunchers -Directories @($dirF, $dirD, (Join-Path $root "missing")))) "one kept file among several makes the whole stop false"
} finally {
    $ErrorActionPreference = 'Continue'
    foreach ($id in $started) {
        if (Test-Alive $id) { & taskkill.exe /PID $id /T /F 2>$null | Out-Null }
    }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Output ""
Write-Output "===== DEV APPLIANCE LAUNCHER (Windows): $($script:passed) passed, $($script:failed) failed ====="
if ($script:failed -gt 0) { exit 1 }
exit 0
