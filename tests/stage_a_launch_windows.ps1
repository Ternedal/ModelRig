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
import json, os, socket, time
from http.server import BaseHTTPRequestHandler, HTTPServer

if os.path.exists("healthy.txt"):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"status": "ok", "configured": True, "running": True,
                               "resources_open": True, "last_error": None}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    HTTPServer(("127.0.0.1", 8099), Handler).serve_forever()

s = socket.socket()
try:
    s.bind(("127.0.0.1", 8099)); s.listen(5)
except OSError:
    pass
time.sleep(1200)
'@

function Test-Firewall { $null -ne (Get-NetFirewallRule -DisplayName 'ModelRig Stage A phone test 8080' -ErrorAction SilentlyContinue) }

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

function Invoke-FailedStart([string]$Label, [switch]$ForeignState) {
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
    # Somebody asks for a stop, or starts another, while this start is under way.
    $refused = $false
    if ($ForeignState) {
        $said = (& cmd.exe /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$script"" -Stop 2>&1") -join "`n"
        $refused = $LASTEXITCODE -ne 0 -and $said -match 'andet vindue' -and (Get-Owner 8099) -eq $worker -and (Test-Firewall)
    }

    # Another run's state file, naming a process that is not ours to stop.
    $state = Join-Path $repo 'validation\stage-a-runtime\phone-test-state.json'
    if ($ForeignState) {
        Set-Content -LiteralPath $state -Encoding UTF8 -Value (@{ launch_id = 'other'; backend_pid = 0; worker_pid = $other } | ConvertTo-Json)
    }
    [void]$run.WaitForExit(300000)
    $text = (Get-Content -Raw -LiteralPath $log) + (Get-Content -Raw -LiteralPath "$log.err")
    Write-Host "----- $Label (exit $($run.ExitCode)) -----"
    Write-Host $text
    return [pscustomobject]@{
        ExitCode = $run.ExitCode; Worker = $worker; Backend = $backend; Other = $other
        Workers = @(Get-Workers); Port8099 = (Get-Owner 8099); Port8080 = (Get-Owner 8080); Refused = $refused; State = (Test-Path -LiteralPath $state); Text = $text
    }
}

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

    # --- the job, with what a start can look like when it fails ---
    $sleeper = 'python -u -c "import time; time.sleep(600)"'
    function New-Batch([string]$Name, [string[]]$Lines) {
        $file = Join-Path $root $Name
        Set-Content -LiteralPath $file -Value (@('@echo off') + $Lines) -Encoding ASCII
        return $file
    }
    function Get-Sleepers {
        @(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -eq 'python.exe' -and [string]$_.CommandLine -match 'time\.sleep\(600\)'
        } | ForEach-Object { [int]$_.ProcessId })
    }
    function Wait-Sleepers([int]$Count) {
        $deadline = (Get-Date).AddSeconds(30)
        while (@(Get-Sleepers).Count -lt $Count -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
        return @(Get-Sleepers)
    }
    function Start-InJob($Job, [string]$Mode, [string]$File) {
        return $Job.Start(('"{0}" {1} "{2}"' -f $env:ComSpec, $Mode, $File), $root)
    }
    . (Join-Path $repo 'scripts\StageALaunch.ps1')

    $plain = New-Batch 'plain.cmd' @($sleeper)
    $job = New-Object Kaliv.StageALaunch
    $console = Start-InJob $job '/k' $plain
    [void](Wait-Sleepers 1)
    Start-Process -FilePath $env:ComSpec -ArgumentList '/c', "`"$plain`"" -WindowStyle Hidden
    $all = @(Wait-Sleepers 2)
    $left = @(Stop-LaunchedStack -Launch $job 3>&1)
    Start-Sleep -Seconds 1
    $now = @(Get-Sleepers)
    Check ($all.Count -eq 2 -and $left.Count -eq 0 -and $now.Count -eq 1 -and $null -ne (Get-Process -Id $console -ErrorAction SilentlyContinue)) "one of two with the same command line is stopped, and its console stays ($($all.Count), $($left.Count), $($now.Count))"
    Stop-Process -Id $now -Force

    # The launcher in between ends before anybody looks: no parent leads to the program.
    $middle = New-Batch 'middle.cmd' @("start /b $sleeper", 'exit')
    $outer = New-Batch 'outer.cmd' @("cmd /c `"$middle`"", 'exit')
    $job = New-Object Kaliv.StageALaunch
    $console = Start-InJob $job '/c' $outer
    $all = @(Wait-Sleepers 1)
    $deadline = (Get-Date).AddSeconds(20)
    while ($null -ne (Get-Process -Id $console -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 200 }
    $orphan = $null -eq (Get-Process -Id $console -ErrorAction SilentlyContinue)
    $left = @(Stop-LaunchedStack -Launch $job 3>&1)
    $now = @(Get-Sleepers)
    Check ($all.Count -eq 1 -and $orphan -and $left.Count -eq 0 -and $now.Count -eq 0) "a program whose launchers have all ended is stopped ($($all.Count), $orphan, $($left.Count), $($now.Count))"

    # The console has not come to its program when the cleanup runs.
    $late = New-Batch 'late.cmd' @('ping -n 5 127.0.0.1 >nul', $sleeper)
    $mark = Join-Path $root 'late.txt'
    $go = Join-Path $root 'go.txt'
    # It waits in cmd itself, with no process of its own for the cleanup to stop.
    $spin = New-Batch 'spin.cmd' @(':wait', "if not exist `"$go`" goto wait", "echo reached> `"$mark`"", $sleeper)
    $job = New-Object Kaliv.StageALaunch
    [void](Start-InJob $job '/c' $late)
    [void](Start-InJob $job '/k' $spin)
    Start-Sleep -Seconds 2
    $early = Test-Path -LiteralPath $mark
    $left = @(Stop-LaunchedStack -Launch $job 3>&1)
    Set-Content -LiteralPath $go -Value 'go' -Encoding ASCII
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Path -LiteralPath $mark) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    Start-Sleep -Seconds 6
    $reached = Test-Path -LiteralPath $mark
    $now = @(Get-Sleepers)
    Check (-not $early -and $reached -and $left.Count -eq 0 -and $now.Count -eq 0) "a console that comes to its program after the cleanup cannot start it ($early, $reached, $($left.Count), $($now.Count))"

    # More processes than the first question to the job has room for.
    $many = New-Batch 'many.cmd' (@(1..24 | ForEach-Object { "start /b $sleeper" }))
    $job = New-Object Kaliv.StageALaunch
    [void](Start-InJob $job '/k' $many)
    $all = @(Wait-Sleepers 24)
    $left = @(Stop-LaunchedStack -Launch $job 3>&1)
    $now = @(Get-Sleepers)
    Check ($all.Count -eq 24 -and $left.Count -eq 0 -and $now.Count -eq 0) "24 programs are all found and stopped ($($all.Count), $($left.Count), $($now.Count))"

    # The last resort, for a cleanup that cannot see what it has to stop.
    $job = New-Object Kaliv.StageALaunch
    $console = Start-InJob $job '/k' $plain
    [void](Wait-Sleepers 1)
    $job.Terminate()
    Start-Sleep -Seconds 2
    $now = @(Get-Sleepers)
    Check ($now.Count -eq 0 -and $job.Members().Count -eq 0) "ending the job ends its program and console ($($now.Count))"
    $job.Dispose()

    # A start that succeeds: its script ends, and the program runs on.
    $child = New-Batch 'child.ps1' @()
    Set-Content -LiteralPath $child -Encoding UTF8 -Value @"
. '$(Join-Path $repo 'scripts\StageALaunch.ps1')'
`$job = New-Object Kaliv.StageALaunch
[void]`$job.Start('"$env:ComSpec" /c "$plain"', '$root')
Start-Sleep -Seconds 3
"@
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $child
    Start-Sleep -Seconds 2
    $now = @(Get-Sleepers)
    Check ($now.Count -eq 1) "after a start that succeeds the program outlives the script ($($now.Count))"
    $now | ForEach-Object { Stop-Process -Id $_ -Force }

    # --- a start whose worker never gets healthy ---
    $with = Invoke-FailedStart 'with-cleanup' -ForeignState
    Check ($with.ExitCode -ne 0 -and $with.Worker -ne 0 -and $with.Backend -ne 0) 'the start failed after both programs were up'
    Check $with.Refused 'a stop from another window is refused meanwhile, and changes nothing'
    Check ($with.Text -match '8099/healthz') 'it failed because the worker was not healthy'
    Check ($with.Workers -notcontains $with.Worker -and $with.Port8099 -eq 0) 'its worker is gone and port 8099 is free'
    Check ($with.Port8080 -eq 0) 'its backend is gone and port 8080 is free'
    Check ($with.Other -ne 0 -and $with.Workers -contains $with.Other) "the other worker with the same command line still runs (process $($with.Other))"
    Check ($with.State -and (Test-Firewall)) "the other run's state file and the firewall rule are left"
    Stop-Leftovers
    Remove-Item -LiteralPath (Join-Path $repo 'validation\stage-a-runtime\phone-test-state.json') -Force -ErrorAction SilentlyContinue

    # --- the same start on its own ---
    $alone = Invoke-FailedStart 'alone'
    Check ($alone.ExitCode -ne 0 -and $alone.Port8099 -eq 0 -and $alone.Port8080 -eq 0 -and -not (Test-Firewall)) 'a failed start on its own frees both ports and removes the firewall rule'
    Stop-Leftovers

    # --- a start that succeeds, with the backend and a worker that answers ---
    Set-Content -LiteralPath (Join-Path $repo 'healthy.txt') -Value 'yes' -Encoding ASCII
    $script = Join-Path $repo 'scripts\stage-a-phone-test.ps1'
    $good = Start-Process -FilePath 'powershell.exe' -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root 'good.log') `
        -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"", '-PlannerModel', 'none', '-EnableSchedulerPilot'
    $null = $good.Handle
    [void]$good.WaitForExit(300000)
    Write-Host (Get-Content -Raw -LiteralPath (Join-Path $root 'good.log'))
    Start-Sleep -Seconds 3
    $backendOk = (Invoke-RestMethod -Uri 'http://127.0.0.1:8080/healthz' -TimeoutSec 10).status
    $workerOk = (Invoke-RestMethod -Uri 'http://127.0.0.1:8099/healthz' -TimeoutSec 10).status
    Check ($good.HasExited -and $good.ExitCode -eq 0 -and $backendOk -eq 'ok' -and $workerOk -eq 'ok' -and (Test-Firewall)) "after a whole start that succeeds, backend and worker still answer ($($good.ExitCode), $backendOk, $workerOk)"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script -Stop | Out-Null
    Start-Sleep -Seconds 1
    Check ((Get-Owner 8080) -eq 0 -and (Get-Owner 8099) -eq 0 -and -not (Test-Firewall)) 'and the ordinary stop still ends them'
    Remove-Item -LiteralPath (Join-Path $repo 'healthy.txt') -Force
    Stop-Leftovers

    # --- a start refused early, in a PowerShell that stays open ---
    $busy = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::Loopback), 8080
    $busy.Start()
    New-NetFirewallRule -DisplayName 'ModelRig Stage A phone test 8080' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8080 -RemoteAddress LocalSubnet | Out-Null
    $seen = Join-Path $root 'early.txt'
    $hostScript = Join-Path $root 'host.ps1'
    Set-Content -LiteralPath $hostScript -Encoding UTF8 -Value @"
try { & '$script' -PlannerModel none; 'started' | Set-Content -LiteralPath '$seen' }
catch { `$_.Exception.Message | Set-Content -LiteralPath '$seen' }
Start-Sleep -Seconds 120
"@
    $open = Start-Process -FilePath 'powershell.exe' -PassThru -WindowStyle Hidden -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$hostScript`""
    $null = $open.Handle
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Path -LiteralPath $seen) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
    Start-Sleep -Seconds 1
    $why = if (Test-Path -LiteralPath $seen) { Get-Content -Raw -LiteralPath $seen } else { '' }
    Check ($why -match 'port 8080' -and (Test-Firewall)) 'a start refused by a busy port leaves the firewall rule that is there'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script -Stop | Out-Null
    Check ($LASTEXITCODE -eq 0 -and -not $open.HasExited) "and it does not lock out a stop while its PowerShell stays open (exit $LASTEXITCODE)"
    $open.Kill()
    $busy.Stop()

    # --- a start that cannot get its job ---
    $phone = Join-Path $repo 'scripts\stage-a-phone-test.ps1'
    $original = [IO.File]::ReadAllText($phone)
    $line = '$launch = New-Object Kaliv.StageALaunch'
    if (($original.Split([string[]]@($line), [StringSplitOptions]::None)).Count -ne 2) { throw 'the job moved' }
    [IO.File]::WriteAllText($phone, $original.Replace($line, "throw 'no job here'"), (New-Object Text.UTF8Encoding $true))
    $said = (& cmd.exe /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$phone"" -PlannerModel none 2>&1") -join "`n"
    Check ($LASTEXITCODE -ne 0 -and $said -match 'no job here' -and -not (Test-Firewall) -and (Get-Owner 8080) -eq 0) 'a start that cannot get its job leaves no firewall rule and starts nothing'
    [IO.File]::WriteAllText($phone, $original, (New-Object Text.UTF8Encoding $true))

    # --- the same start without the cleanup: this is what the rig day saw ---
    $phone = Join-Path $repo 'scripts\stage-a-phone-test.ps1'
    $text = [IO.File]::ReadAllText($phone)
    $line = '        Stop-FailedStart -Launch $launch -LaunchId $launchId'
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
if ($script:failed -gt 0 -or $script:passed -ne 22) { exit 1 }
exit 0
