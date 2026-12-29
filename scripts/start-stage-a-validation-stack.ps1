[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$PlannerModel,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ValidationReport,

    [ValidateNotNullOrEmpty()]
    [string]$BackendHost = $(if ($env:MODELRIG_HOST) { $env:MODELRIG_HOST } else { "127.0.0.1" }),

    [string]$PairingData,

    [switch]$EnableSchedulerApi,

    [switch]$EnableScheduler,

    [string]$SchedulerDataDir,

    [string]$SchedulerApprovalSecret,

    [ValidateRange(5, 3600)]
    [double]$SchedulerPollSeconds = 15,

    [string]$WorkerLog,

    [switch]$HeadlessWorker,

    # Filled with the consoles this call opens, so that the caller can clean up
    # after its own start and no other. See scripts/StageALaunch.ps1.
    [System.Collections.ArrayList]$Launched,

    [switch]$WorkerOnly,
    [switch]$EnableTaskUi,

    # V1 gate 2 (consciousness_live_lifecycle) only. Needs -EnableScheduler:
    # the autonomous scheduler, whose tick forms lived continuity after the
    # restart, is mounted only with KALIV_SCHEDULER=1.
    [switch]$EnableConsciousnessLifecycle,
    [string]$ConsciousnessProfileFile,

    # V1 gate 8 (end_to_end_latency): mounts the voice qualification routes
    # bound to this checkout's HEAD. V1 gate 3 (visionrig_physical_perception):
    # mounts VisionRig's admission route. Both need the live Consciousness
    # session; without -EnableConsciousnessLifecycle the live-cycle flags and
    # the profile are written for them.
    [switch]$EnableE2eLatency,
    [switch]$EnableVisionRigAdmission,

    # Dry run for the rig simulator (and for checking a rig-day command line):
    # write the worker cmd exactly as a real start would, print it between
    # markers and stop -- no port waits, no backend build, nothing started.
    [switch]$WriteWorkerCmdOnly
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$runtimeDir = Join-Path $repoRoot "validation\stage-a-runtime"
$backendExe = Join-Path $runtimeDir "modelrig-server-stage-a.exe"
$backendCmd = Join-Path $runtimeDir "backend.cmd"
$workerCmd = Join-Path $runtimeDir "worker.cmd"

function Resolve-RepoPath {
    param([string]$Value, [string]$Label, [switch]$CreateDirectory)
    if ([string]::IsNullOrWhiteSpace($Value)) { throw "$Label mangler." }
    $candidate = if ([IO.Path]::IsPathRooted($Value)) { $Value } else { Join-Path $repoRoot $Value }
    $resolved = [IO.Path]::GetFullPath($candidate)
    if ($CreateDirectory) {
        New-Item -ItemType Directory -Path $resolved -Force | Out-Null
    }
    else {
        $parent = Split-Path $resolved -Parent
        if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
    }
    return $resolved
}

function Escape-CmdValue {
    param([string]$Value)
    if ($Value -match '[\r\n"]') { throw "En runtime-værdi indeholder ugyldige tegn." }
    return $Value.Replace('%', '%%')
}

function Get-ListenerPid {
    param([int]$Port)
    try {
        $item = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop |
            Select-Object -First 1
        if ($null -ne $item) { return [int]$item.OwningProcess }
    }
    catch { }
    return $null
}

function Wait-PortFree {
    param([int]$Port, [string]$Label)
    $pidValue = Get-ListenerPid -Port $Port
    if ($null -eq $pidValue) { return }
    Write-Host ""
    Write-Host "  $Label bruger port $Port (proces $pidValue)." -ForegroundColor Yellow
    Write-Host "  Luk det gamle $Label-vindue. Scriptet fortsætter selv, når porten er fri."
    $deadline = (Get-Date).AddMinutes(5)
    while ($null -ne (Get-ListenerPid -Port $Port) -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
    }
    if ($null -ne (Get-ListenerPid -Port $Port)) { throw "Port $Port blev ikke frigivet inden for fem minutter." }
}

function Wait-Endpoint {
    param([string]$Url, [int]$Seconds = 90)
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 3
            if ($response.StatusCode -eq 200) { return }
        }
        catch { }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw "Tjenesten blev ikke klar: $Url"
}

function Start-Console {
    param([string]$Mode, [string]$Command, [string]$Directory)
    $console = Start-Process -FilePath "cmd.exe" -ArgumentList $Mode, ('"' + $Command + '"') `
        -WorkingDirectory $Directory -PassThru
    if ($null -ne $Launched) {
        # The open handle keeps Windows from giving the process id to another.
        $null = $console.Handle
        [void]$Launched.Add($console)
    }
}

function Start-WorkerCommand {
    $mode = if ($HeadlessWorker) { "/c" } else { "/k" }
    Start-Console -Mode $mode -Command $workerCmd -Directory $repoRoot
}

function Find-PairingData {
    if (-not [string]::IsNullOrWhiteSpace($PairingData)) {
        return Resolve-RepoPath -Value $PairingData -Label "PairingData"
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    if ($env:MODELRIG_DATA) { $candidates.Add($env:MODELRIG_DATA) }
    $candidates.Add((Join-Path $repoRoot "modelrig-data.json"))
    $candidates.Add((Join-Path $repoRoot "scripts\modelrig-data.json"))
    $candidates.Add((Join-Path $env:USERPROFILE "Desktop\modelrig-data.json"))

    $listener = Get-ListenerPid -Port 8080
    if ($null -ne $listener) {
        try {
            $process = Get-Process -Id $listener -ErrorAction Stop
            if ($process.Path) {
                $candidates.Insert(0, (Join-Path (Split-Path $process.Path -Parent) "modelrig-data.json"))
            }
        }
        catch { }
    }

    $existing = @(
        $candidates |
            Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
            ForEach-Object { (Resolve-Path -LiteralPath $_).Path } |
            Select-Object -Unique
    )
    if ($existing.Count -eq 0) {
        throw "Kunne ikke finde riggens modelrig-data.json med pairing-data. Start den sædvanlige backend, sæt MODELRIG_DATA eller angiv -PairingData og kør igen."
    }
    return $existing[0]
}

if ($env:OS -ne "Windows_NT") { throw "Validation-stacken må kun startes på Windows-riggen." }
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw "Python blev ikke fundet på PATH." }
if (-not $WorkerOnly -and -not (Get-Command go -ErrorAction SilentlyContinue)) {
    throw "Go blev ikke fundet på PATH; den eksakte backend kan derfor ikke bygges fra kandidatens checkout."
}

$parsedAddress = $null
if (-not [Net.IPAddress]::TryParse($BackendHost, [ref]$parsedAddress)) {
    throw "BackendHost skal være en gyldig IP-adresse."
}
if ($EnableScheduler -and [string]::IsNullOrWhiteSpace($SchedulerDataDir)) {
    throw "SchedulerDataDir er påkrævet, når scheduleren aktiveres."
}
if ($EnableConsciousnessLifecycle -and -not $EnableScheduler) {
    throw "-EnableConsciousnessLifecycle kræver -EnableScheduler: den autonome scheduler monteres kun med KALIV_SCHEDULER=1."
}
if (($EnableScheduler -or $EnableSchedulerApi) -and ([string]$SchedulerApprovalSecret).Length -lt 32) {
    throw "SchedulerApprovalSecret skal være mindst 32 tegn for scheduler-testen."
}

New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
$escapedRepo = Escape-CmdValue $repoRoot
$escapedReport = Escape-CmdValue ([IO.Path]::GetFullPath($ValidationReport))
$escapedSecret = Escape-CmdValue ([string]$SchedulerApprovalSecret)
$schedulerValue = if ($EnableScheduler) { "1" } else { "0" }
$schedulerApiValue = if ($EnableSchedulerApi) { "1" } else { "0" }
$schedulerEnv = ""
# T-023's task-UI qualification only: the flag is default-off by design, and
# what the generated cmd sets is the authority for it (#753 -- the campaign's
# T-023 died on operator_disabled). Note: the cmd still INHERITS everything
# else from this shell; only the variables it sets are overridden. Stray
# KALIV_* names are reported after the worker cmd is written.
# Defined HERE, outside both scheduler branches: an earlier version of this
# line was spliced into the middle of the scheduler here-string assignment,
# which silently dropped KALIV_SCHEDULER, the DB paths and the approval
# secret from the worker cmd whenever -EnableScheduler was set (#785).
$taskUiEnv = if ($EnableTaskUi) { 'set "KALIV_AGENT3_TASK_UI=1"' } else { '' }
# V1 gate 2: the lifecycle flags, the qualification snapshot and the profile
# file, written into the worker cmd like the task-ui flag (no inheritance).
function Resolve-ConsciousnessProfile {
    $path = if ([string]::IsNullOrWhiteSpace($ConsciousnessProfileFile)) {
        Join-Path $repoRoot "deploy\consciousness-dev-profile.json"
    } else {
        [IO.Path]::GetFullPath($ConsciousnessProfileFile)
    }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "ConsciousnessProfileFile findes ikke: $path"
    }
    return $path
}
$consciousnessEnv = ''
if ($EnableConsciousnessLifecycle) {
    $escapedProfile = Escape-CmdValue (Resolve-ConsciousnessProfile)
    $consciousnessEnv = @"
set "KALIV_CONSCIOUSNESS_CORE_ENABLED=1"
set "KALIV_CONSCIOUSNESS_SUPERVISOR_ENABLED=1"
set "KALIV_CONSCIOUSNESS_CHAT_ENABLED=1"
set "KALIV_CONSCIOUSNESS_TURN_COGNITION_ENABLED=1"
set "KALIV_CONSCIOUSNESS_EVENT_STEP_ENABLED=1"
set "KALIV_CONSCIOUSNESS_SLEEP_LIFECYCLE_ENABLED=1"
set "KALIV_CONSCIOUSNESS_UNPLANNED_LIVENESS_ENABLED=1"
set "KALIV_CONSCIOUSNESS_POLICY_CHECKPOINT_ENABLED=1"
set "KALIV_CONSCIOUSNESS_AUTONOMOUS_ENABLED=1"
set "KALIV_CONSCIOUSNESS_AUTONOMOUS_SCHEDULER_ENABLED=1"
set "KALIV_CONSCIOUSNESS_AUTONOMOUS_CHECKPOINT_ENABLED=1"
set "KALIV_CONSCIOUSNESS_CONTINUOUS_LOOP_ENABLED=1"
set "KALIV_CONSCIOUSNESS_QUALIFICATION_EVIDENCE_ENABLED=1"
set "KALIV_CONSCIOUSNESS_PROFILE_FILE=$escapedProfile"
"@
}
# V1 gates 8 and 3: written into the worker cmd like the gate 2 block, never
# inherited. The live session is docs/consciousness-core/LIVE_CYCLE_QUALIFICATION.md;
# with -EnableConsciousnessLifecycle it is already part of $consciousnessEnv.
$liveSessionEnv = ''
if (($EnableE2eLatency -or $EnableVisionRigAdmission) -and -not $EnableConsciousnessLifecycle) {
    $escapedLiveProfile = Escape-CmdValue (Resolve-ConsciousnessProfile)
    $liveSessionEnv = @"
set "KALIV_CONSCIOUSNESS_CORE_ENABLED=1"
set "KALIV_CONSCIOUSNESS_SUPERVISOR_ENABLED=1"
set "KALIV_CONSCIOUSNESS_CHAT_ENABLED=1"
set "KALIV_CONSCIOUSNESS_EVENT_STEP_ENABLED=1"
set "KALIV_CONSCIOUSNESS_PROFILE_FILE=$escapedLiveProfile"
"@
}
$e2eLatencyEnv = ''
if ($EnableE2eLatency) {
    $candidateSha = ([string](& git -C $repoRoot rev-parse HEAD)).Trim()
    if ($LASTEXITCODE -ne 0 -or $candidateSha -notmatch '^[0-9a-f]{40}$') {
        throw "-EnableE2eLatency: kunne ikke laese kandidatens HEAD-SHA."
    }
    $escapedE2eRoot = Escape-CmdValue (Join-Path $repoRoot "validation\e2e-latency")
    $e2eLatencyEnv = @"
set "KALIV_E2E_LATENCY_QUALIFICATION_ENABLED=1"
set "KALIV_E2E_LATENCY_CANDIDATE_GIT_SHA=$candidateSha"
set "KALIV_E2E_LATENCY_EVIDENCE_ROOT=$escapedE2eRoot"
"@
}
$visionRigEnv = if ($EnableVisionRigAdmission) { 'set "KALIV_CONSCIOUSNESS_VISIONRIG_ENABLED=1"' } else { '' }
$workerCommand = 'python -u -m uvicorn app.entrypoint:app --host 127.0.0.1 --port 8099'
$resolvedWorkerLog = $null
$resolvedSchedulerDir = $null

if ($EnableScheduler) {
    $resolvedSchedulerDir = Resolve-RepoPath -Value $SchedulerDataDir -Label "SchedulerDataDir" -CreateDirectory
    $escapedSchedulerDir = Escape-CmdValue $resolvedSchedulerDir
    $pollText = $SchedulerPollSeconds.ToString([Globalization.CultureInfo]::InvariantCulture)
    $schedulerEnv = @"
set "KALIV_SCHEDULER=$schedulerValue"
set "KALIV_SCHEDULER_POLL_S=$pollText"
set "KALIV_SCHEDULES_DB=$escapedSchedulerDir\kaliv-schedules.db"
set "MODELRIG_JOBS_DB=$escapedSchedulerDir\modelrig-jobs.db"
set "KALIV_AUDIT_DB=$escapedSchedulerDir\kaliv-audit.db"
set "KALIV_TOOLS_STATE=$escapedSchedulerDir\kaliv-tools-state.json"
set "KALIV_TOOLS_DIR=$escapedSchedulerDir\tools"
set "KALIV_SCHEDULER_APPROVAL_SECRET=$escapedSecret"
"@
    if (-not [string]::IsNullOrWhiteSpace($WorkerLog)) {
        $resolvedWorkerLog = Resolve-RepoPath -Value $WorkerLog -Label "WorkerLog"
        $escapedLog = Escape-CmdValue $resolvedWorkerLog
        $workerCommand += " >> `"$escapedLog`" 2>&1"
    }
}
else {
    $schedulerEnv = @"
set "KALIV_SCHEDULER=$schedulerValue"
set "KALIV_SCHEDULER_APPROVAL_SECRET="
"@
}

@"
@echo off
cd /d "$escapedRepo"
set "PYTHONPATH=$escapedRepo\worker"
set "PYTHONDONTWRITEBYTECODE=1"
set "KALIV_AGENT3_ENABLED=1"
$taskUiEnv
set "KALIV_TOOLS_ENABLED=1"
set "KALIV_AGENT3_PLANNER_MODEL=$PlannerModel"
set "KALIV_AGENT3_VALIDATION_REPORT=$escapedReport"
$schedulerEnv
$consciousnessEnv
$liveSessionEnv
$e2eLatencyEnv
$visionRigEnv
$workerCommand
"@ | Set-Content -LiteralPath $workerCmd -Encoding ASCII

# cmd.exe started from this shell inherits this shell's environment; only the
# variables the worker cmd sets itself are overridden. A KALIV_* left in this
# window from an earlier attempt therefore reaches the worker. Name each one.
$setInWorkerCmd = @(Get-Content -LiteralPath $workerCmd | ForEach-Object {
    if ($_ -match '^set "([A-Za-z_][A-Za-z0-9_]*)=') { $Matches[1] }
})
$inheritedKaliv = @(Get-ChildItem Env: | Where-Object {
    $_.Name -like 'KALIV_*' -and $setInWorkerCmd -notcontains $_.Name
} | ForEach-Object { $_.Name } | Sort-Object)
if ($inheritedKaliv.Count -gt 0) {
    Write-Warning ("Arvet fra dette vindue og ikke sat af worker-cmd'en - naar workeren: " + ($inheritedKaliv -join ', ') + ". Start fra et nyt vindue, hvis det ikke er meningen.")
}

if ($WriteWorkerCmdOnly) {
    Write-Output ("INHERITED-KALIV: " + $(if ($inheritedKaliv.Count -gt 0) { $inheritedKaliv -join ',' } else { 'none' }))
    Write-Output "WORKER-CMD-BEGIN $workerCmd"
    Get-Content -LiteralPath $workerCmd | Write-Output
    Write-Output "WORKER-CMD-END"
    return
}

if ($WorkerOnly) {
    Wait-PortFree -Port 8099 -Label "worker"
    Write-Host "  Starter exact-head worker..." -ForegroundColor Cyan
    Start-WorkerCommand
    Wait-Endpoint -Url "http://127.0.0.1:8099/healthz"
    Write-Host "  Exact-head worker er klar." -ForegroundColor Green
    return
}

$resolvedPairingData = Find-PairingData
$escapedData = Escape-CmdValue $resolvedPairingData
$escapedHost = Escape-CmdValue $BackendHost
Wait-PortFree -Port 8080 -Label "backend"
Wait-PortFree -Port 8099 -Label "worker"

Write-Host "  Bygger exact-head backend..." -ForegroundColor Cyan
Push-Location (Join-Path $repoRoot "backend")
try {
    & go build -o $backendExe .\cmd\modelrig-server
    if ($LASTEXITCODE -ne 0) { throw "Backend-build fejlede." }
}
finally { Pop-Location }

# En backend bundet til 127.0.0.1 kan ikke naas af telefonen, og Stage A's
# voice- og agent-beviser har enheden med i loekken. Defaulten er stadig
# loopback -- at aabne en LAN-binding skal vaere et bevidst valg -- men den kan
# overstyres med -BackendHost eller MODELRIG_HOST, og den valgte adresse
# skrives ud, saa en uNaaelig backend fejler synligt i stedet for at se ud som
# om appen "holdt op med at virke".
Write-Host "  Backend bindes til $BackendHost`:8080" -ForegroundColor Cyan
if ($BackendHost -eq "127.0.0.1") {
    Write-Host "  BEMAERK: telefonen kan ikke naa en loopback-bundet backend. Brug -BackendHost 0.0.0.0 eller saet MODELRIG_HOST=0.0.0.0 foer start hvis enheden skal deltage." -ForegroundColor Yellow
}

@"
@echo off
cd /d "$runtimeDir"
set "MODELRIG_HOST=$escapedHost"
set "MODELRIG_PORT=8080"
set "MODELRIG_DATA=$escapedData"
set "KALIV_AGENT3_ENABLED=1"
$taskUiEnv
set "KALIV_SCHEDULER_API=$schedulerApiValue"
set "KALIV_SCHEDULER_APPROVAL_SECRET=$escapedSecret"
"$backendExe"
"@ | Set-Content -LiteralPath $backendCmd -Encoding ASCII

Write-Host "  Starter kandidatens backend og worker..." -ForegroundColor Cyan
Start-Console -Mode "/k" -Command $backendCmd -Directory $runtimeDir
Start-Sleep -Seconds 1
Start-WorkerCommand

Wait-Endpoint -Url "http://127.0.0.1:8080/healthz"
Wait-Endpoint -Url "http://127.0.0.1:8099/healthz"

Write-Host "  Exact-head validation-stack er klar." -ForegroundColor Green
Write-Host "  Backend-binding: $BackendHost"
Write-Host "  Pairing-data: $resolvedPairingData"
if ($EnableScheduler) {
    Write-Host "  Scheduler-data: $resolvedSchedulerDir"
    if ($resolvedWorkerLog) { Write-Host "  Worker-log: $resolvedWorkerLog" }
}
Write-Host "  Luk de nye konsolvinduer efter testen."
