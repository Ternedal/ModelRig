# A Stage A start that fails, for real, on Windows. Run it from the repository root:
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests/stage_a_launch_windows.ps1
#
# It runs the real scripts/stage-a-phone-test.ps1 in a clone of this commit: the real
# backend is built and started, the consoles, ports, process table and firewall rule are
# real. Only the worker is a stand-in: a uvicorn.py that takes port 8099 and never gets
# healthy, which is a worker that hangs while it starts. Meanwhile another worker from the
# same checkout is started by hand, and has to survive.
#
# The same start is run once without the cleanup, to show that the worker then stays.
# For a CI runner, not for the rig: it uses ports 8080 and 8099. Needs administrator
# rights, go, git and python. The UAC prompt itself is not covered.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:passed = 0
$script:failed = 0
function Check([bool]$Ok, [string]$Label) {
    if ($Ok) { $script:passed++; Write-Output "  PASS: $Label" } else { $script:failed++; Write-Output "  FAIL: $Label" }
}

if ($env:GITHUB_ACTIONS -ne 'true') { throw 'This test takes ports 8080 and 8099 and is for a CI runner only.' }

$source = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$root = Join-Path $env:RUNNER_TEMP ("stage-a-" + [guid]::NewGuid().ToString('N'))
$repo = Join-Path $root 'repo'
New-Item -ItemType Directory -Path $root | Out-Null
& git clone --quiet --no-hardlinks $source $repo
if ($LASTEXITCODE -ne 0) { throw 'clone failed' }

Set-Content -LiteralPath (Join-Path $repo 'uvicorn.py') -Encoding ASCII -Value @'
import socket, time
s = socket.socket()
try:
    s.bind(("127.0.0.1", 8099)); s.listen(5)
except OSError:
    pass
time.sleep(1200)
'@

function Get-Owner([int]$Port) {
    $found = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $found) { return 0 }
    return [int]$found.OwningProcess
}

function Get-Workers {
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -eq 'python.exe' -and [string]$_.CommandLine -match 'app\.entrypoint:app'
    } | ForEach-Object { [int]$_.ProcessId })
}

function Stop-Leftovers {
    # Only what this test can have started: everything from the clone.
    Get-CimInstance Win32_Process | Where-Object {
        ([string]$_.CommandLine).IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
        ($_.Name -eq 'python.exe' -and [string]$_.CommandLine -match 'app\.entrypoint:app')
    } | Where-Object { [int]$_.ProcessId -ne $PID } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

function Invoke-FailedStart([string]$Label) {
    $log = Join-Path $root "$Label.log"
    $script = Join-Path $repo 'scripts\stage-a-phone-test.ps1'
    $run = Start-Process -FilePath 'powershell.exe' -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err" `
        -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"", '-PlannerModel', 'none', '-EnableSchedulerPilot'
    $null = $run.Handle
    $deadline = (Get-Date).AddMinutes(8)
    while (((Get-Owner 8099) -eq 0 -or (Get-Owner 8080) -eq 0) -and -not $run.HasExited -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    $worker = Get-Owner 8099
    $backend = Get-Owner 8080

    # Another run from the same checkout, a moment later: the same worker.cmd, except that
    # it does not write to the first run's log, which Windows keeps locked.
    $before = @(Get-Workers)
    $cmdFile = Join-Path $repo 'validation\stage-a-runtime\other-worker.cmd'
    $other = 0
    if ($worker -ne 0) {
        (Get-Content -LiteralPath (Join-Path $repo 'validation\stage-a-runtime\worker.cmd')) -replace ' >> .*$', '' |
            Set-Content -LiteralPath $cmdFile -Encoding ASCII
        Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$cmdFile`"" -WorkingDirectory $repo -WindowStyle Hidden
        $deadline2 = (Get-Date).AddSeconds(30)
        while ($other -eq 0 -and (Get-Date) -lt $deadline2) {
            Start-Sleep -Milliseconds 500
            $other = [int](@(Get-Workers | Where-Object { $before -notcontains $_ }) + 0)[0]
        }
    }
    [void]$run.WaitForExit(300000)
    $text = (Get-Content -Raw -LiteralPath $log) + (Get-Content -Raw -LiteralPath "$log.err")
    Write-Host "----- $Label (exit $($run.ExitCode)) -----"
    Write-Host $text
    return [pscustomobject]@{
        ExitCode = $run.ExitCode; Worker = $worker; Backend = $backend; Other = $other
        Workers = @(Get-Workers); Port8099 = (Get-Owner 8099); Port8080 = (Get-Owner 8080); Text = $text
    }
}

function Test-Firewall { $null -ne (Get-NetFirewallRule -DisplayName 'ModelRig Stage A phone test 8080' -ErrorAction SilentlyContinue) }

try {
    Write-Output "PowerShell $($PSVersionTable.PSVersion)"

    # --- the entrypoint, in this PowerShell ---
    $tools = Join-Path $root 'tools'
    New-Item -ItemType Directory -Path $tools | Out-Null
    Set-Content -LiteralPath (Join-Path $tools 'git.cmd') -Encoding ASCII -Value "@if ""%1""==""status"" exit /b 0`r`n@echo $('a' * 40)"
    $entry = Join-Path $repo 'scripts\run-stage-a-scheduler-pilot.ps1'
    $oldPath = $env:PATH
    foreach ($code in 7, 0) {
        Set-Content -LiteralPath (Join-Path $tools 'python.cmd') -Encoding ASCII -Value "@echo PILOT-RAN`r`n@exit /b $code"
        $env:PATH = "$tools;$oldPath"
        try {
            $text = (& cmd.exe /c "echo.| powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$entry"" -Elevated") -join "`n"
            $exit = $LASTEXITCODE
        }
        finally { $env:PATH = $oldPath }
        Write-Host $text
        $ran = $text.IndexOf('PILOT-RAN')
        $asked = $text.IndexOf('Tryk Enter')
        if ($code -eq 7) {
            Check ($exit -eq 7 -and $ran -ge 0 -and $asked -gt $ran) "a stopped pilot asks for Enter after the error and keeps exit code 7 (got $exit)"
        }
        else {
            Check ($exit -eq 0 -and $ran -ge 0 -and $asked -lt 0) "a passed pilot does not ask (got $exit)"
        }
    }

    # --- a start whose worker never gets healthy ---
    $with = Invoke-FailedStart 'with-cleanup'
    Check ($with.ExitCode -ne 0 -and $with.Worker -ne 0 -and $with.Backend -ne 0) 'the start failed after both programs were up'
    Check ($with.Text -match '8099/healthz') 'it failed because the worker was not healthy'
    Check ($with.Workers -notcontains $with.Worker -and $with.Port8099 -eq 0) 'its worker is gone and port 8099 is free'
    Check ($with.Port8080 -eq 0) 'its backend is gone and port 8080 is free'
    Check ($with.Other -ne 0 -and $with.Workers -contains $with.Other) "the other worker with the same command line still runs (process $($with.Other))"
    Check (-not (Test-Firewall)) 'the firewall rule is removed'
    Stop-Leftovers

    # --- the same start without the cleanup: this is what the rig day saw ---
    $phone = Join-Path $repo 'scripts\stage-a-phone-test.ps1'
    $text = [IO.File]::ReadAllText($phone)
    $line = '    Stop-FailedStart -Consoles $launched'
    if (($text.Split([string[]]@($line), [StringSplitOptions]::None)).Count -ne 2) { throw 'the cleanup call moved' }
    [IO.File]::WriteAllText($phone, $text.Replace($line, ''), (New-Object Text.UTF8Encoding $true))
    $without = Invoke-FailedStart 'without-cleanup'
    Check ($without.Worker -ne 0 -and $without.Port8099 -eq $without.Worker) 'without the cleanup the worker stays on 8099'
}
finally {
    Stop-Leftovers
    Get-NetFirewallRule -DisplayName 'ModelRig Stage A phone test 8080' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Output "===== STAGE A LAUNCH ON WINDOWS: $script:passed passed, $script:failed failed ====="
if ($script:failed -gt 0 -or $script:passed -ne 9) { exit 1 }
exit 0
