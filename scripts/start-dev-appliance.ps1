# start-dev-appliance.ps1 -- run the appliance straight from this checkout.
#
# THE DEVELOPMENT CHANNEL. Decided 02/09: as long as nothing is in
# production, the rig develops as fast as possible. That means the code on
# the appliance is whatever this checkout holds -- `git pull` + this script
# = new code running, with the operator's own data and env -- instead of a
# multi-session physical promotion for every change.
#
# What this deliberately does NOT do:
#   * It does not touch production_activation. Every PRODUCTION_ACTIVATION
#     constant stays False (the flip guard would fail CI if it did not), and
#     the physical promotion path (Stage A, the proof campaign, Stage B)
#     stays the bar for the day production becomes real.
#   * It does not produce evidence. Nothing it runs is candidate-bound, and
#     no gate reads its output. Do not cite a dev-appliance run in an issue
#     as proof of anything.
#   * It does not replace the release appliance permanently: -Stop restores
#     the KalivBootstrap task, so the signed release comes back.
#
# Usage (elevated PowerShell on the rig):
#   .\scripts\start-dev-appliance.ps1                 # build + run from HEAD
#   .\scripts\start-dev-appliance.ps1 -Stop           # back to the release appliance
#   .\scripts\start-dev-appliance.ps1 -ApplianceDir D:\ModelRig-appliance

[CmdletBinding()]
param(
    [switch]$Stop,
    [string]$ApplianceDir = "",
    [string]$BackendHost = "0.0.0.0",
    [int]$BackendPort = 8080,
    [int]$WorkerPort = 8099,
    [int]$VisionRigPort = 8110,
    [string]$VisionRigDir = "",
    [switch]$SkipVisionRig
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "Read-KalivEnvFile.ps1")

if ([string]::IsNullOrWhiteSpace($ApplianceDir)) {
    $ApplianceDir = Join-Path (Split-Path -Parent $repoRoot) "ModelRig-appliance"
}
if ([string]::IsNullOrWhiteSpace($VisionRigDir)) {
    $VisionRigDir = Join-Path (Split-Path -Parent $repoRoot) "VisionRig"
}
# The runtime directory (the built exe, the .cmd launchers, state.json) lives OUTSIDE the
# checkout (#2578): the same checkout is the candidate for the freeze gate, and a directory
# left inside it made Blok 0 stop with "Working tree er ikke ren" / NOT FROZEN. One directory
# per checkout, named by the checkout's leaf name and a hash of its full path, so two checkouts
# never share a state file. That is not process isolation: the stray-worker and port clean-up in
# Stop-DevProcesses is rig-wide on purpose (see there). The appliance's data file is not here; it
# stays in -ApplianceDir (MODELRIG_DATA).
$runtimeBase = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { [IO.Path]::GetTempPath() }
$checkoutTag = (Split-Path -Leaf $repoRoot) + "-" + (
    [BitConverter]::ToString(
        [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($repoRoot.ToLowerInvariant()))
    ).Replace("-", "").Substring(0, 16).ToLowerInvariant())
$runtimeDir = Join-Path (Join-Path (Join-Path $runtimeBase "Kaliv") "dev-appliance") $checkoutTag
$stateFile = Join-Path $runtimeDir "state.json"
# Where it used to be. Read once by -Stop (a dev appliance started by an older copy of this
# script) and named, never written to.
$legacyRuntimeDir = Join-Path $repoRoot "validation\dev-appliance"

function Escape-CmdValue {
    param([string]$Value)
    if ($Value -match '[\r\n"]') { throw "En env-værdi indeholder ugyldige tegn: $Value" }
    return $Value.Replace('%', '%%')
}

function Get-ListenerPid {
    param([int]$Port)
    try {
        $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($c) { return [int]$c.OwningProcess }
    } catch { }
    return $null
}

function Stop-ReleaseAppliance {
    foreach ($task in "KalivSupervisor", "KalivBootstrap") {
        try { Stop-ScheduledTask -TaskName $task -ErrorAction Stop | Out-Null } catch { }
    }
    Get-Process modelrig-server-windows-x64, modelrig-worker-windows-x64, modelrig-supervisor-windows-x64 -ErrorAction SilentlyContinue |
        Stop-Process -Force -ErrorAction SilentlyContinue
}

function Stop-StrayWorkers {
    # Workers that lost their port but not their life: uvicorn parent/child
    # pairs from earlier runs keep the scheduler lease through the DB and the
    # new worker then skips every tick ("lease MISTET til en anden ejer" --
    # seen on the rig 3/9, four of them). RIG-WIDE ON PURPOSE (review 6390409546 on #2621):
    # the dev appliance is the rig's single dev/release switch, and a worker app from ANY
    # checkout holds that lease. Its command line does not name its checkout (cmd /d cd's
    # there first), so this cannot be narrowed to one checkout; it says what it stops instead.
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'app\.entrypoint:app' -or $_.CommandLine -match 'app\.main:app' } |
        ForEach-Object {
            Write-Host "  Stopper worker-proces $($_.ProcessId) (rig-wide oprydning): $($_.CommandLine)" -ForegroundColor DarkGray
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
}

# The only command lines a launcher of this script can have: Start-Process runs cmd.exe with
# /k and the quoted .cmd path (see "start" below). Compared whole and case-insensitively, never
# as a pattern or a substring (review 6391484491 on #2621: a looser pattern let
# `cmd.exe /k echo C:\x\cmd.exe /k "<target>"` through).
$launcherCommandForms = @('"{0}" /k "{1}"', '{0} /k "{1}"')
$cmdExe = if ($env:ComSpec) { $env:ComSpec } else { Join-Path $env:SystemRoot "System32\cmd.exe" }
$launcherExeNames = @($cmdExe, "cmd.exe", "cmd")

function Get-LauncherIdentity {
    # What the state file records for a launcher it started: its exact command line and its
    # start time in UTC ticks, read through a handle to the process (the same source -Stop
    # compares against, to the tick). Ticks as a string of digits: ConvertFrom-Json in
    # PowerShell 7 turns an ISO date string into a local DateTime.
    param([int]$ProcessId)
    try {
        $handle = [System.Diagnostics.Process]::GetProcessById($ProcessId)
        $ticks = [string]$handle.StartTime.ToUniversalTime().Ticks
    } catch { return $null }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if ($null -eq $proc -or -not $proc.CommandLine) { return $null }
    return @{ command_line = [string]$proc.CommandLine; created = $ticks }
}

function Test-LauncherCommandLine {
    param([string]$CommandLine, [string]$Target)
    foreach ($form in $launcherCommandForms) {
        foreach ($exe in $launcherExeNames) {
            if ($CommandLine.Trim() -ieq [string]::Format($form, $exe, $Target)) { return $true }
        }
    }
    return $false
}

function Resolve-DevLauncher {
    # Whether a PID from a state file is still the very launcher that file recorded
    # (reviews 6390409546, 6390662329 and 6391484491 on #2621). Returns a verdict:
    # - "gone":       no process under that PID, or one that is not cmd.exe, so not a launcher;
    # - "verified":   a handle is open on it (Windows does not reuse a PID while a handle is
    #                 open, so what is stopped below is the process checked here), its command
    #                 line is exactly one of the launcher forms for <dir>\<leaf> and exactly the
    #                 recorded one, it runs cmd.exe, and its start time is the recorded one to
    #                 the tick;
    # - "unresolved": a live cmd.exe that is not proven to be it (another start time, another
    #                 line, a state file without the identity). Never stopped, never forgotten.
    param([int]$ProcessId, [string]$RuntimeDir, [string]$Leaf, [string]$CommandLine, [string]$Created)
    if ($ProcessId -le 0) { return @{ verdict = "gone"; process = $null } }
    try { $handle = [System.Diagnostics.Process]::GetProcessById($ProcessId) } catch { return @{ verdict = "gone"; process = $null } }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if ($null -ne $proc -and $proc.Name -ne 'cmd.exe') { $handle.Dispose(); return @{ verdict = "gone"; process = $null } }
    $unresolved = @{ verdict = "unresolved"; process = $null }
    if ($null -eq $proc -or -not $CommandLine -or -not $Created) { $handle.Dispose(); return $unresolved }
    if (-not (Test-LauncherCommandLine -CommandLine $CommandLine -Target (Join-Path $RuntimeDir $Leaf))) { $handle.Dispose(); return $unresolved }
    if ([string]$proc.CommandLine -cne $CommandLine) { $handle.Dispose(); return $unresolved }
    if ([string]$proc.ExecutablePath -ine $cmdExe) { $handle.Dispose(); return $unresolved }
    $recordedTicks = [long]0
    if (-not [long]::TryParse($Created, [ref]$recordedTicks)) { $handle.Dispose(); return $unresolved }
    try { $startTicks = $handle.StartTime.ToUniversalTime().Ticks } catch { $handle.Dispose(); return $unresolved }
    if ($startTicks -ne $recordedTicks) { $handle.Dispose(); return $unresolved }
    return @{ verdict = "verified"; process = $handle }
}

function Stop-DevLauncher {
    # The verified launcher and what it started (/T). Its handle is still open, so the PID is
    # the same process. Checked after: taskkill's exit code, and that process having exited.
    param([System.Diagnostics.Process]$Process)
    $processId = $Process.Id
    & taskkill.exe /PID $processId /T /F 2>$null | Out-Null
    $code = $LASTEXITCODE
    $exited = $Process.WaitForExit(5000)
    $Process.Dispose()
    if ($code -ne 0 -or -not $exited) {
        Write-Host "  Kunne IKKE stoppe launcher pid $processId (taskkill exit $code, afsluttet: $exited)." -ForegroundColor Red
        return $false
    }
    return $true
}

function Stop-DevProcesses {
    # Returns $false if a launcher this appliance may have started is still there: one that
    # could not be stopped, or a live cmd.exe under a recorded PID that is not proven to be
    # it. Its state file is then kept, and -Stop fails, so the release appliance is not
    # started over it (review 6391484491).
    $allStopped = $true
    Stop-StrayWorkers
    foreach ($dir in @($runtimeDir, $legacyRuntimeDir)) {
        $candidate = Join-Path $dir "state.json"
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $keep = $false
        try {
            $state = Get-Content -LiteralPath $candidate -Raw | ConvertFrom-Json
            foreach ($role in "backend", "worker", "visionrig") {
                $pidProperty = $state.PSObject.Properties["${role}_pid"]
                if ($null -eq $pidProperty -or -not $pidProperty.Value) { continue }
                $processId = [int]$pidProperty.Value
                $lineProperty = $state.PSObject.Properties["${role}_command_line"]
                $createdProperty = $state.PSObject.Properties["${role}_created"]
                $line = if ($null -ne $lineProperty) { [string]$lineProperty.Value } else { "" }
                $created = if ($null -ne $createdProperty) { [string]$createdProperty.Value } else { "" }
                $found = Resolve-DevLauncher -ProcessId $processId -RuntimeDir $dir -Leaf "$role.cmd" -CommandLine $line -Created $created
                if ($found.verdict -eq "verified") {
                    if (-not (Stop-DevLauncher -Process $found.process)) { $keep = $true }
                } elseif ($found.verdict -eq "unresolved") {
                    $keep = $true
                    Write-Host "  pid $processId (${role} i $candidate) er en koerende cmd.exe, der ikke kan bevises at vaere launcheren; den stoppes ikke." -ForegroundColor Red
                } else {
                    Write-Host "  pid $processId (${role}) koerer ikke laengere som launcher." -ForegroundColor DarkGray
                }
            }
        } catch {
            $keep = $true
            Write-Host "  Kunne ikke laese $candidate ($($_.Exception.Message)); intet derfra stoppes." -ForegroundColor Red
        }
        if ($keep) {
            $allStopped = $false
            Write-Host "  $candidate bevares. Luk launcher-vinduet selv, og slet filen, naar intet fra den koerer." -ForegroundColor Yellow
        } else {
            Remove-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue
        }
    }
    if (Test-Path -LiteralPath $legacyRuntimeDir) {
        Write-Host "  NB: $legacyRuntimeDir er en rest fra en aeldre dev-appliance og goer checkoutet urent" -ForegroundColor Yellow
        Write-Host "      for fryse-tjekket. Den bruges ikke laengere; flyt eller slet den." -ForegroundColor Yellow
    }
    # The chosen ports, RIG-WIDE ON PURPOSE: the dev appliance takes them over from whatever dev
    # process holds them, as before. Only a python or modelrig-server-dev process is stopped, and
    # it is named; anything else on the port makes the start fail closed further down.
    foreach ($port in $BackendPort, $WorkerPort, $VisionRigPort) {
        $owner = Get-ListenerPid -Port $port
        if ($owner) {
            $proc = Get-Process -Id $owner -ErrorAction SilentlyContinue
            if ($proc -and ($proc.ProcessName -match '^(python|modelrig-server-dev)$')) {
                Write-Host "  Stopper $($proc.ProcessName) $owner paa port $port (rig-wide overtagelse)." -ForegroundColor DarkGray
                Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
            }
        }
    }
    return $allStopped
}

if ($Stop) {
    if (-not (Stop-DevProcesses)) {
        Write-Host "Dev-appliancen er IKKE stoppet helt; state-filen er bevaret. Koer -Stop igen, eller luk vinduet." -ForegroundColor Red
        exit 1
    }
    Start-Sleep -Seconds 2
    try { Start-ScheduledTask -TaskName KalivBootstrap -ErrorAction Stop } catch {
        Write-Host "KalivBootstrap kunne ikke startes: $($_.Exception.Message)" -ForegroundColor Yellow
    }
    Write-Host "Dev-appliance stoppet. Release-appliancen starter via KalivBootstrap." -ForegroundColor Green
    exit 0
}

# --- preflight ---------------------------------------------------------------
if (-not (Get-Command go -ErrorAction SilentlyContinue)) { throw "go mangler i PATH." }
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw "python mangler i PATH." }
if (-not $SkipVisionRig) {
    $visionMain = Join-Path $VisionRigDir "src\visionrig\__main__.py"
    if (-not (Test-Path -LiteralPath $visionMain -PathType Leaf)) {
        throw "VisionRig checkout mangler ved '$VisionRigDir'. Klon Ternedal/VisionRig som sibling til ModelRig, angiv -VisionRigDir, eller brug -SkipVisionRig."
    }
}
$envFile = Join-Path $ApplianceDir "modelrig.env"
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
    throw "Fandt ikke $envFile. Angiv -ApplianceDir, eller opret env-filen først."
}
$head = (& git -C $repoRoot rev-parse HEAD).Trim()
$dirty = @(& git -C $repoRoot status --porcelain)
$appEnv = Read-KalivEnvFile -Path $envFile
if ($appEnv['KALIV_AGENT4_OPERATOR_API'] -eq '1' -and [string]::IsNullOrWhiteSpace($appEnv['KALIV_AGENT4_DATA_ROOT'])) {
    # Said before anything starts, not after a 90 s wait for a worker that
    # exited at import (rig 3/9): the flag fails closed without its data root.
    throw "KALIV_AGENT4_OPERATOR_API=1 kraever KALIV_AGENT4_DATA_ROOT i $envFile -- workeren ville fejle lukket ved opstart."
}

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  KALIV DEV-APPLIANCE -- koerer direkte fra checkouten" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  HEAD:      $head" -ForegroundColor DarkGray
Write-Host "  tree:      $(if ($dirty.Count -eq 0) { 'rent' } else { "$($dirty.Count) aendrede filer (dev-mode tillader det)" })" -ForegroundColor DarkGray
Write-Host "  appliance: $ApplianceDir ($($appEnv.Count) env-noegler, kommentarer strippet)" -ForegroundColor DarkGray
Write-Host "  binding:   ${BackendHost}:$BackendPort / worker 127.0.0.1:$WorkerPort" -ForegroundColor DarkGray
Write-Host "  cognition: Core + lived continuity + bounded autonomous cognition + VisionRig ENABLED (dev only)" -ForegroundColor Green
Write-Host ""
Write-Host "  IKKE BEVIST: dette er udviklingskanalen. production_activation" -ForegroundColor Yellow
Write-Host "  forbliver false; intet herfra taeller som evidens." -ForegroundColor Yellow
Write-Host ""

# --- release appliance down, ports free -------------------------------------
Stop-ReleaseAppliance
if (-not (Stop-DevProcesses)) { throw "En tidligere dev-appliance-launcher kunne ikke stoppes; se ovenfor." }
Start-Sleep -Seconds 2
$requiredPorts = @($BackendPort, $WorkerPort)
if (-not $SkipVisionRig) { $requiredPorts += $VisionRigPort }
foreach ($port in $requiredPorts) {
    $owner = Get-ListenerPid -Port $port
    if ($owner) { throw "Port $port er stadig optaget af pid $owner. Luk den, og koer igen." }
}
New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null

# --- build backend from HEAD -------------------------------------------------
$backendExe = Join-Path $runtimeDir "modelrig-server-dev.exe"
Write-Host "  Bygger backend fra HEAD..." -ForegroundColor DarkGray
Push-Location (Join-Path $repoRoot "backend")
try {
    & go build -o $backendExe .\cmd\modelrig-server
    if ($LASTEXITCODE -ne 0) { throw "Backend-build fejlede." }
} finally { Pop-Location }

# --- explicit env for both processes -----------------------------------------
# The appliance env is the source of truth; a few keys are pinned for dev
# mode so the phone can reach the backend and the worker sees the checkout.
$dataPath = if ($appEnv.ContainsKey('MODELRIG_DATA') -and $appEnv['MODELRIG_DATA']) { $appEnv['MODELRIG_DATA'] } else { Join-Path $ApplianceDir "modelrig-data.json" }
$overrides = @{
    'MODELRIG_HOST'          = $BackendHost
    'MODELRIG_PORT'          = "$BackendPort"
    'MODELRIG_DATA'          = $dataPath
    'MODELRIG_WORKER_URL'    = "http://127.0.0.1:$WorkerPort"
    'PYTHONPATH'             = (Join-Path $repoRoot "worker")
    'PYTHONDONTWRITEBYTECODE' = '1'

    # Consciousness Core development channel.
    # These are explicit dev-appliance opt-ins. Source/release defaults remain
    # fail-closed and production_activation remains false.
    'KALIV_CONSCIOUSNESS_CORE_ENABLED'           = '1'
    'KALIV_CONSCIOUSNESS_SUPERVISOR_ENABLED'     = '1'
    'KALIV_CONSCIOUSNESS_CHAT_ENABLED'           = '1'
    'KALIV_CONSCIOUSNESS_TURN_COGNITION_ENABLED' = '1'
    'KALIV_CONSCIOUSNESS_EVENT_STEP_ENABLED'     = '1'
    'KALIV_CONSCIOUSNESS_GUIDANCE_ENABLED'       = '1'
    'KALIV_CONSCIOUSNESS_REPLY_GUIDANCE_ENABLED' = '1'
    'KALIV_CONSCIOUSNESS_VISIONRIG_ENABLED'      = '1'
    'KALIV_CONSCIOUSNESS_STEP_ENABLED'           = '1'
    'KALIV_CONSCIOUSNESS_PROFILE_FILE'           = (Join-Path $repoRoot "deploy\consciousness-dev-profile.json")

    # Lived-continuity / bounded autonomous cognition in dev.
    'KALIV_CONSCIOUSNESS_SLEEP_LIFECYCLE_ENABLED'        = '1'
    'KALIV_CONSCIOUSNESS_UNPLANNED_LIVENESS_ENABLED'     = '1'
    'KALIV_CONSCIOUSNESS_POLICY_CHECKPOINT_ENABLED'      = '1'
    'KALIV_CONSCIOUSNESS_CHECKPOINT_LIVENESS_ENABLED'    = '1'
    'KALIV_CONSCIOUSNESS_AUTONOMOUS_ENABLED'             = '1'
    'KALIV_CONSCIOUSNESS_AUTONOMOUS_SCHEDULER_ENABLED'   = '1'
    'KALIV_CONSCIOUSNESS_AUTONOMOUS_CHECKPOINT_ENABLED'  = '1'
    'KALIV_CONSCIOUSNESS_CONTINUOUS_LOOP_ENABLED'        = '1'
    'KALIV_SCHEDULER'                                    = '1'
}
$merged = @{}
foreach ($k in $appEnv.Keys) { $merged[$k] = $appEnv[$k] }
foreach ($k in $overrides.Keys) { $merged[$k] = $overrides[$k] }

# --- Consciousness identity bootstrap ----------------------------------------
# The dev cognitive path needs an already-approved selected Person Revision and
# one durable SelfState. The Python authority layer performs the actual
# validation/write. It NEVER creates/selects/activates a Person and refuses an
# existing SelfState/Person mismatch.
$previousEnv = @{}
foreach ($k in $merged.Keys) {
    $previousEnv[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
    [Environment]::SetEnvironmentVariable($k, [string]$merged[$k], "Process")
}
try {
    Write-Host "  Validerer Consciousness SelfState / aktiv Person..." -ForegroundColor DarkGray
    Push-Location $repoRoot
    try {
        & python -m app.consciousness_core.dev_bootstrap
        if ($LASTEXITCODE -ne 0) {
            throw "Consciousness Core kunne ikke bootstrappe en live identitet. Aktivér/vælg en godkendt Person Revision eller udfør eksplicit SelfState rebind."
        }
    } finally {
        Pop-Location
    }
} finally {
    foreach ($k in $merged.Keys) {
        [Environment]::SetEnvironmentVariable($k, $previousEnv[$k], "Process")
    }
}

$setLines = ($merged.Keys | Sort-Object | ForEach-Object { 'set "' + $_ + '=' + (Escape-CmdValue ([string]$merged[$_])) + '"' }) -join "`r`n"
$escapedRepo = Escape-CmdValue $repoRoot

$backendCmd = Join-Path $runtimeDir "backend.cmd"
@"
@echo off
title Kaliv DEV backend ($($head.Substring(0,10)))
cd /d "$escapedRepo"
$setLines
REM The exe sits next to this file. %~dp0 instead of its absolute path (review 6390409546 on
REM #2621): the runtime directory is under %LOCALAPPDATA% now, which can hold letters this
REM ASCII file cannot carry (a profile named Joergen with an o-slash), and cmd would not find the exe.
"%~dp0modelrig-server-dev.exe"
"@ | Set-Content -LiteralPath $backendCmd -Encoding ASCII

$workerCmd = Join-Path $runtimeDir "worker.cmd"
@"
@echo off
title Kaliv DEV worker ($($head.Substring(0,10)))
cd /d "$escapedRepo"
$setLines
python -u -m uvicorn app.entrypoint:app --host 127.0.0.1 --port $WorkerPort
"@ | Set-Content -LiteralPath $workerCmd -Encoding ASCII

$visionRigCmd = $null
if (-not $SkipVisionRig) {
    $visionRigCmd = Join-Path $runtimeDir "visionrig.cmd"
    $escapedVisionRig = Escape-CmdValue $VisionRigDir
    @"
@echo off
title VisionRig DEV -> ModelRig
cd /d "$escapedVisionRig"
set "PYTHONPATH=$escapedVisionRig\src"
set "VISIONRIG_MODELRIG_BRIDGE=1"
set "VISIONRIG_MODELRIG_WORKER_URL=http://127.0.0.1:$WorkerPort"
python -u -m visionrig
"@ | Set-Content -LiteralPath $visionRigCmd -Encoding ASCII
}

# --- start ---------------------------------------------------------------------
$worker = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$workerCmd`"" -PassThru
$backend = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$backendCmd`"" -PassThru
$visionRig = $null
if ($visionRigCmd) {
    $visionRig = Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$visionRigCmd`"" -PassThru
}
$launchState = [ordered]@{ head = $head; started_at = (Get-Date).ToString("o") }
foreach ($launched in @(@("backend", $backend), @("worker", $worker), @("visionrig", $visionRig))) {
    $role = $launched[0]; $proc = $launched[1]
    $launchState["${role}_pid"] = $null
    if ($null -eq $proc) { continue }
    $launchState["${role}_pid"] = $proc.Id
    # What -Stop will compare against: without it a later -Stop refuses this PID.
    $identity = Get-LauncherIdentity -ProcessId $proc.Id
    if ($null -ne $identity) {
        $launchState["${role}_command_line"] = $identity.command_line
        $launchState["${role}_created"] = $identity.created
    } else {
        Write-Host "  Kunne ikke registrere launcher-identitet for $role (pid $($proc.Id)); -Stop vil springe den over." -ForegroundColor Yellow
    }
}
$launchState | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding UTF8

$deadline = (Get-Date).AddSeconds(90)
$backendOk = $false; $workerOk = $false; $visionRigOk = $SkipVisionRig.IsPresent; $version = $null
while ((Get-Date) -lt $deadline -and -not ($backendOk -and $workerOk -and $visionRigOk)) {
    Start-Sleep -Seconds 2
    if (-not $workerOk) { try { Invoke-RestMethod "http://127.0.0.1:$WorkerPort/healthz" -TimeoutSec 2 | Out-Null; $workerOk = $true } catch { } }
    if (-not $backendOk) { try { $h = Invoke-RestMethod "http://127.0.0.1:$BackendPort/healthz" -TimeoutSec 2; $version = $h.version; $backendOk = $true } catch { } }
    if (-not $visionRigOk) {
        try {
            $vh = Invoke-RestMethod "http://127.0.0.1:$VisionRigPort/health" -TimeoutSec 2
            $visionRigOk = (
                $vh.status -eq "ok" -and
                $vh.service -eq "visionrig" -and
                $vh.perception_schema -eq "visionrig/perception-event/v4" -and
                $vh.modelrig_bridge.enabled -eq $true
            )
        } catch { }
    }
}
if (-not ($backendOk -and $workerOk -and $visionRigOk)) {
    throw "Stacken kom ikke op inden 90 s (backend=$backendOk worker=$workerOk visionrig=$visionRigOk). Se konsolvinduerne."
}

# Prove that the flags resulted in a mounted live cognitive session rather than
# merely an environment that says "enabled".
try {
    $consciousness = Invoke-RestMethod "http://127.0.0.1:$WorkerPort/experimental/consciousness/status" -TimeoutSec 4
} catch {
    throw "Consciousness status kunne ikke laeses efter startup: $($_.Exception.Message)"
}
if (-not $consciousness.ready_for_user_driven_cognition) {
    $details = ($consciousness | ConvertTo-Json -Depth 6 -Compress)
    throw "Consciousness Core er aktiveret i env, men live cognition er ikke klar: $details"
}
if (-not $consciousness.ready_for_lived_continuity) {
    $details = ($consciousness | ConvertTo-Json -Depth 6 -Compress)
    throw "Lived continuity er aktiveret i env, men runtime-kæden er ikke klar: $details"
}

Write-Host ""
Write-Host "  Consciousness Core: LIVE SESSION READY" -ForegroundColor Green
Write-Host "  Lived continuity: ACTIVE + BOUNDED AUTONOMOUS COGNITION" -ForegroundColor Green
if (-not $SkipVisionRig) {
    Write-Host "  VisionRig: LIVE + MODELRIG BRIDGE ENABLED" -ForegroundColor Green
}
Write-Host "  DEV-APPLIANCE OPPE -- version $version fra HEAD $($head.Substring(0,10))" -ForegroundColor Green
Write-Host "  Telefonen naar backend paa http://<rig-LAN-ip>:$BackendPort (binding $BackendHost)." -ForegroundColor DarkGray
Write-Host "  Ny kode: git pull, og koer scriptet igen. Tilbage til release: -Stop." -ForegroundColor DarkGray
Write-Host ""
