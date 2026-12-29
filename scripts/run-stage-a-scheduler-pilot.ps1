[CmdletBinding()]
param(
    [switch]$Elevated
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonScript = Join-Path $repoRoot "scripts\stage_a_scheduler_pilot_easy.py"

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Wait-ForOperator {
    # The elevated copy runs in a window of its own, and Windows closes that window
    # the moment this script ends. A stop has to stay readable until the operator
    # has seen it: on the 2.0.23 rig day the window closed together with the error.
    if (-not $Elevated) { return }
    Write-Host ""
    try {
        Write-Host "  Læs fejlen ovenfor. Tryk Enter for at lukke dette vindue."
        Read-Host | Out-Null
    }
    catch {
        # Nobody to ask. The time is enough to read it, and the exit code stands.
        Write-Host "  Vinduet lukker om et minut."
        Start-Sleep -Seconds 60
    }
}

if ($env:OS -ne "Windows_NT") {
    throw "Scheduler-piloten må kun køres på Windows-riggen."
}

if (-not (Test-IsAdministrator)) {
    if ($Elevated) {
        Write-Host "  STOP  Windows gav ikke administratoradgang til scheduler-piloten." -ForegroundColor Red
        Wait-ForOperator
        exit 1
    }
    $quotedScript = '"' + $PSCommandPath.Replace('"', '""') + '"'
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File $quotedScript -Elevated"
    try {
        $process = Start-Process `
            -FilePath "powershell.exe" `
            -Verb RunAs `
            -ArgumentList $arguments `
            -Wait `
            -PassThru
    }
    catch {
        throw "Administratorprompten blev afvist eller kunne ikke åbnes: $($_.Exception.Message)"
    }
    exit $process.ExitCode
}

$exitCode = 1
$inRepo = $false
try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "Git blev ikke fundet på PATH."
    }
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw "Python blev ikke fundet på PATH."
    }

    Push-Location $repoRoot
    $inRepo = $true
    $dirty = (& git status --porcelain --untracked-files=no) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw "Git-status kunne ikke læses." }
    if (-not [string]::IsNullOrWhiteSpace($dirty)) {
        throw "Tracked working tree er ikke ren:`n$dirty"
    }

    # Bind to the checked-out, frozen rig candidate. Never fetch/switch/pull a
    # branch: the scheduler proof must share the candidate's exact SHA with the
    # other Stage A proofs. The Python orchestrator enforces that HEAD is a
    # candidate branch; here we only require a clean tree and a valid exact head.
    $actual = (& git rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $actual -notmatch '^[0-9a-f]{40}$') {
        throw "Kunne ikke læse en gyldig exact HEAD for den udcheckede kandidat."
    }

    Write-Host ""
    Write-Host "Exact candidate-head: $actual" -ForegroundColor Cyan
    & python $pythonScript
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Host ""
    Write-Host "  STOP  $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    if ($inRepo) { Pop-Location }
}

if ($exitCode -ne 0) { Wait-ForOperator }
exit $exitCode
