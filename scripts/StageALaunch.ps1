# Cleanup after a Stage A start that failed. Dot-sourced by stage-a-phone-test.ps1.
#
# The state file is written only when both processes are up. A start that fails
# before that leaves nothing in it to stop, and the worker stayed behind on 8099
# (the 2.0.23 rig day). What belongs to the start is therefore taken from the
# consoles it opened itself: Start-Process returned them, and an open handle keeps
# their process ids from being reused. A command line proves nothing here, because
# another run from the same checkout has the same one.

function Get-HeldProcess {
    # The process behind an id, with its handle open: from here on the id cannot
    # pass to another process. $null when it is gone or may not be opened.
    param([int]$ProcessId)
    try {
        $process = [Diagnostics.Process]::GetProcessById($ProcessId)
        $null = $process.Handle
        $null = $process.StartTime
        return $process
    }
    catch {
        return $null
    }
}

function Stop-LaunchedStack {
    # Stops the processes $IsOurs names below the given consoles, and returns those
    # that would not stop. The consoles stay: the backend's shows why it failed.
    param(
        [System.Collections.ArrayList]$Consoles,
        [scriptblock]$IsOurs,
        [int]$TimeoutSeconds = 20
    )
    $held = @{}
    foreach ($console in $Consoles) { $held[[int]$console.Id] = $console }
    $consoleIds = @($held.Keys)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    # A console may be about to start its program. Three empty looks in a row end it.
    $quiet = 0
    $refused = @{}
    while ($quiet -lt 3 -and (Get-Date) -lt $deadline) {
        $quiet++
        $rows = @(Get-CimInstance Win32_Process -ErrorAction Stop)
        $queue = New-Object System.Collections.Queue
        foreach ($id in @($held.Keys)) { $queue.Enqueue($id) }
        while ($queue.Count -gt 0) {
            $parentId = [int]$queue.Dequeue()
            foreach ($row in $rows) {
                $id = [int]$row.ProcessId
                if ([int]$row.ParentProcessId -ne $parentId -or $held.ContainsKey($id)) { continue }
                $process = Get-HeldProcess -ProcessId $id
                if ($null -eq $process) { continue }
                # The row may be about an earlier owner of the id. Ask again, now
                # that the id is held. And a real child is never older than its
                # parent; an older one had an earlier owner of the parent's id.
                $now = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction Stop
                if ($null -eq $now -or [int]$now.ParentProcessId -ne $parentId -or
                    $process.StartTime -lt $held[$parentId].StartTime) {
                    $process.Dispose()
                    continue
                }
                $held[$id] = $process
                $queue.Enqueue($id)
            }
        }
        foreach ($id in @($held.Keys)) {
            if ($consoleIds -contains $id -or $held[$id].HasExited) { continue }
            if (-not (& $IsOurs $id)) { continue }
            $quiet = 0
            if (-not $refused.ContainsKey($id)) {
                Write-Host "  Stopper proces $id fra den mislykkede start." -ForegroundColor Yellow
            }
            try {
                $held[$id].Kill()
                [void]$held[$id].WaitForExit(5000)
            }
            catch {
                if (-not $refused.ContainsKey($id)) {
                    Write-Warning "Proces $id kunne ikke stoppes: $($_.Exception.Message)"
                }
                $refused[$id] = $true
            }
        }
        Start-Sleep -Milliseconds 500
    }
    return @($held.Keys | Where-Object {
        $consoleIds -notcontains $_ -and -not $held[$_].HasExited -and (& $IsOurs $_)
    })
}
