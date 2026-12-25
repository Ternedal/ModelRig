<#
.SYNOPSIS
  Keep the Ollama daemon off the network (#2545, decision F option A).

.DESCRIPTION
  A local Ollama daemon also serves Ollama Cloud models by forwarding the prompt
  upstream. Kaliv proves a model local before it sends a conversation (#2546),
  but a model name can be rebound between the proof and the request. This is a
  second, independent barrier: Windows Firewall blocks every Ollama executable
  from every address except loopback, so a cloud model cannot reach its
  upstream. Kaliv talks to Ollama on 127.0.0.1 and is unaffected.
  Threat model, evidence and residual risks: docs/security/OLLAMA_EGRESS_LOCK.md.

  Modes:
    Apply        Inventory the Ollama executables (installation directory plus
                 every running Ollama process and the process on the Ollama
                 port, with its descendants) and give each one an outbound block
                 rule. Fail closed: new rules are created and verified BEFORE
                 the old ones are removed; on any error the old rules stay.
    Check        Release-gate result: the installation is locked AND exactly
                 <OllamaDir>\ollama.exe listens on the Ollama port, on loopback
                 only. With -EnvFile the port comes from Kaliv's own
                 MODELRIG_OLLAMA_URL. -Offline checks the installation only and
                 says so in the output.
    Watch        One watchdog pass (run by the SYSTEM task, from its protected
                 copy): verify its own trust chain; Check against -EnvFile; if
                 the lock is broken, re-Apply the installation; write
                 attestation.json naming the endpoint, the running daemon (PID +
                 creation time) and the installation fingerprint. Kaliv
                 (KALIV_OLLAMA_EGRESS_LOCK=required) admits a call only if that
                 attestation is fresh, protected, "locked" (never idle) and the
                 SAME daemon and installation are live at the call. The watchdog
                 never stops or kills a process.
    InstallWatch Install the watchdog in the dedicated directory
                 <ProgramData>\Kaliv\ollama-egress-lock (created protected, or
                 verified if it exists; nothing is ever deleted), copy and verify
                 the script and helper, register the SYSTEM task (startup + every
                 minute).
    RemoveWatch  Remove the task and the watchdog's own files; anything else in
                 the directory is reported and left in place.
    Pull         Pull one model through a watchdog-coordinated maintenance window
                 (#2555). One window at a time (machine-wide mutex), only with
                 THIS enabled, alive watchdog. Write a protected lease with an
                 owner nonce and an expiry, wait until no watchdog pass is
                 running, attest "maintenance" (Kaliv refuses new inference),
                 drain connections to the Ollama port, remove the block rules,
                 run `ollama pull -Model` against the verified endpoint, then
                 re-Apply, drop the own lease and let the watchdog attest again. While a valid lease
                 exists the watchdog attests "maintenance" and does not re-lock; an
                 expired or unprotected lease is ignored and removed, so a crash in
                 the window re-locks within a minute of the expiry. Needs the
                 installed watchdog.

  Apply, Watch, InstallWatch, RemoveWatch and Pull need an elevated PowerShell.
  Every mode prints one JSON line. Exit 0 = ok, 1 = not ok, 2 = refused/error.

.EXAMPLE
  .\scripts\ollama-egress-lock.ps1 -Mode Apply
  .\scripts\ollama-egress-lock.ps1 -Mode InstallWatch -EnvFile ..\ModelRig-appliance\modelrig.env
  .\scripts\ollama-egress-lock.ps1 -Mode Check -EnvFile ..\ModelRig-appliance\modelrig.env
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Apply', 'Check', 'Watch', 'InstallWatch', 'RemoveWatch', 'Pull')][string]$Mode,
    [string]$OllamaDir = (Join-Path $env:LOCALAPPDATA 'Programs\Ollama'),
    [string]$Group = 'Kaliv Ollama egress lock',
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$EnvFile,
    [switch]$Offline,
    [string]$TaskName = 'Kaliv Ollama egress watchdog',
    [string]$WatchDir = (Join-Path $env:ProgramData 'Kaliv\ollama-egress-lock'),
    # Pull only: the model to pull, and how long the window may stay open.
    [string]$Model,
    [ValidateRange(1, 240)][int]$WindowMinutes = 60,
    # Pull only: how long Kaliv's connections to Ollama may take to drain before the window opens.
    [ValidateRange(5, 600)][int]$DrainTimeoutSeconds = 60,
    # Test only: make Apply fail after this many new rules, to prove the old rules survive.
    [ValidateRange(0, 1000)][int]$FailAfterRules = 0,
    # Test only: make Pull's connection inspection fail, to prove the drain fails closed.
    [switch]$FailTcpInspection,
    # Test only: delay Pull between opening the window and starting the client, to prove
    # the client is held to the ABSOLUTE deadline, not to a limit counted from its start.
    [ValidateRange(0, 120)][int]$TestDelayBeforeClientSeconds = 0
)
$ErrorActionPreference = 'Stop'
if ($FailAfterRules -gt 0 -and $Mode -ne 'Apply') {
    Write-Output (@{ ok = $false; mode = $Mode; error = '-FailAfterRules is a test parameter for Apply only' } | ConvertTo-Json -Compress)
    exit 2
}
if ($TestDelayBeforeClientSeconds -gt 0 -and $Mode -ne 'Pull') {
    Write-Output (@{ ok = $false; mode = $Mode; error = '-TestDelayBeforeClientSeconds is a test parameter for Pull only' } | ConvertTo-Json -Compress)
    exit 2
}
if ($FailTcpInspection -and $Mode -ne 'Pull') {
    Write-Output (@{ ok = $false; mode = $Mode; error = '-FailTcpInspection is a test parameter for Pull only' } | ConvertTo-Json -Compress)
    exit 2
}
$RulePrefix = 'KalivOllamaLock-'
$DefaultOllamaUrl = 'http://127.0.0.1:11434'   # the backend's default Ollama endpoint

# Every address except loopback (127.0.0.0/8 and ::1). A block rule normally wins
# over allow rules, but not over everything: Group Policy can ignore local rules,
# a profile can be off, and an authenticated allow rule can override blocks.
# Check verifies those conditions instead of assuming them.
$NonLoopback = @(
    '0.0.0.0-126.255.255.255',
    '128.0.0.0-255.255.255.255',
    '::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'
)

function Write-Result([hashtable]$value, [int]$code) {
    $value['mode'] = $Mode
    $value['group'] = $Group
    Write-Output ($value | ConvertTo-Json -Compress -Depth 5)
    exit $code
}

function Test-Elevated {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# The Ollama endpoint Kaliv actually uses: MODELRIG_OLLAMA_URL from the env file
# the stack starts with (same parser as the appliance), else the backend default.
function Resolve-Endpoint {
    if (-not $EnvFile) {
        if ($script:Port -eq 0) { $script:Port = 11434 }
        return @{ source = 'parameter/default'; url = $null }
    }
    if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { return @{ error = "env file not found: $EnvFile" } }
    . (Join-Path $PSScriptRoot 'Read-KalivEnvFile.ps1')
    $values = Read-KalivEnvFile -Path $EnvFile
    $url = if ($values.ContainsKey('MODELRIG_OLLAMA_URL') -and $values['MODELRIG_OLLAMA_URL']) { $values['MODELRIG_OLLAMA_URL'] } else { $DefaultOllamaUrl }
    # Exactly http://127.0.0.1:<port> (the same rule as Kaliv's admission): 'localhost' or
    # '::1' could resolve elsewhere, so they are refused rather than guessed.
    $m = [regex]::Match($url, '^http://127\.0\.0\.1:([1-9][0-9]{0,4})/?$')
    if (-not $m.Success) { return @{ error = "MODELRIG_OLLAMA_URL is not a loopback Ollama endpoint (http://127.0.0.1:<port>): $url"; url = $url } }
    $p = [int]$m.Groups[1].Value
    if ($p -lt 1 -or $p -gt 65535) { return @{ error = "MODELRIG_OLLAMA_URL has an invalid port: $url"; url = $url } }
    if ($script:Port -ne 0 -and $script:Port -ne $p) { return @{ error = "-Port $($script:Port) disagrees with MODELRIG_OLLAMA_URL ($url)"; url = $url } }
    $script:Port = $p
    $enforced = $values.ContainsKey('KALIV_OLLAMA_EGRESS_LOCK') -and ("$($values['KALIV_OLLAMA_EGRESS_LOCK'])".Trim().ToLowerInvariant() -eq 'required')
    @{ source = $EnvFile; url = $url; canonical = "http://127.0.0.1:$p"; kaliv_enforces = $enforced }
}

# 8.3 short names (C:\Users\RUNNER~1\...) and long names must map to one key.
Add-Type -Namespace Kaliv -Name Path -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern uint GetLongPathName(string shortPath, System.Text.StringBuilder longPath, uint size);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern System.IntPtr OpenProcess(uint access, bool inherit, uint pid);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool GetProcessTimes(System.IntPtr h, out long created, out long exited, out long kernel, out long user);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool CloseHandle(System.IntPtr h);
[DllImport("ntdll.dll")]
public static extern int NtQueryInformationProcess(System.IntPtr h, int kind, byte[] data, int size, out int returned);
// PROCESS_TELEMETRY_ID_INFORMATION (kind 64): two numbers that Windows only counts up until a
// restart: the process's sequence number, and the interrupt time at which it was made, which does
// not follow the wall clock. null unless both are given and every part of the answer agrees: long
// enough, about this process, and the start key carries the same number.
// Same reading as read_generation in worker/app/ollama_egress_probe_windows.py.
public static long[] ReadGeneration(byte[] data, int returned, uint pid) {
    const int head = 64;
    if (returned < head || returned > data.Length) return null;
    uint headerSize = System.BitConverter.ToUInt32(data, 0);
    if (headerSize < head || headerSize > returned || System.BitConverter.ToUInt32(data, 4) != pid) return null;
    long number = System.BitConverter.ToInt64(data, 40), made = System.BitConverter.ToInt64(data, 24);
    if (number <= 0 || number >= (1L << 48) || made <= 0) return null;
    if ((System.BitConverter.ToInt64(data, 8) & 0xFFFFFFFFFFFFL) != number) return null;
    return new long[] { number, made };
}
public static long[] Generation(uint pid) {
    System.IntPtr h = OpenProcess(0x1000, false, pid);
    if (h == System.IntPtr.Zero) return null;
    try {
        byte[] data = new byte[1 << 17];
        int returned;
        if (NtQueryInformationProcess(h, 64, data, data.Length, out returned) != 0) return null;
        return ReadGeneration(data, returned, pid);
    } finally { CloseHandle(h); }
}
'@
# The process creation FILETIME (what Kaliv's admission compares), or $null.
function Get-ProcessCreated([int]$processId) {
    $h = [Kaliv.Path]::OpenProcess(0x1000, $false, [uint32]$processId)
    if ($h -eq [IntPtr]::Zero) { return $null }
    try {
        $c = 0L; $e = 0L; $k = 0L; $u = 0L
        if (-not [Kaliv.Path]::GetProcessTimes($h, [ref]$c, [ref]$e, [ref]$k, [ref]$u)) { return $null }
        return $c
    } finally { [void][Kaliv.Path]::CloseHandle($h) }
}

# sha256 over 'relpath|size|ticks' of every *.exe (the same algorithm as
# installation_fingerprint in worker/app/ollama_egress_lock.py; ordinal sort).
function Get-InstallationFingerprint([string]$dir) {
    $root = (Get-LongPath $dir).TrimEnd('\') + '\'
    $lines = New-Object System.Collections.Generic.List[string]
    # -Filter also matches 8.3 short names (a.exe1 -> A~1.EXE); -like does not.
    foreach ($f in @(Get-ChildItem -LiteralPath $dir -Recurse -File -Force -Filter '*.exe' | Where-Object { $_.Name -like '*.exe' })) {
        $full = Get-LongPath $f.FullName
        $rel = $full.Substring($root.Length).ToLowerInvariant()
        $lines.Add(('{0}|{1}|{2}' -f $rel, $f.Length, $f.LastWriteTimeUtc.Ticks))
    }
    $array = $lines.ToArray()
    [Array]::Sort($array, [StringComparer]::Ordinal)
    $text = -join ($array | ForEach-Object { "$_`n" })
    $sha = [Security.Cryptography.SHA256]::Create()
    $hex = -join ($sha.ComputeHash((New-Object Text.UTF8Encoding($false)).GetBytes($text)) | ForEach-Object { $_.ToString('x2') })
    @{ dir = $root.TrimEnd('\'); fingerprint = $hex; count = $array.Count }
}
# The canonical long path, or $null when it cannot be resolved (never a guess).
function Get-LongPath([string]$path) {
    try { $full = [IO.Path]::GetFullPath($path) } catch { return $null }
    $buffer = New-Object System.Text.StringBuilder 32768
    $n = [Kaliv.Path]::GetLongPathName($full, $buffer, [uint32]$buffer.Capacity)
    if ($n -gt 0 -and $n -lt $buffer.Capacity) { return $buffer.ToString() }
    $null
}

# The first reparse point on the path (the item itself or an ancestor), or $null.
function Find-ReparsePoint([string]$path) {
    try { $item = Get-Item -LiteralPath $path -Force } catch { return "unreadable: $path" }
    while ($item) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $item.FullName }
        $item = if ($item -is [IO.FileInfo]) { $item.Directory } else { $item.Parent }
    }
    $null
}

# $null when the installation directory is usable; otherwise why not.
function Get-InstallDirProblem {
    if (-not (Test-Path -LiteralPath $OllamaDir -PathType Container)) { return "Ollama directory not found: $OllamaDir" }
    $hit = Find-ReparsePoint $OllamaDir
    if ($hit) { return "reparse point in the Ollama path: $hit" }
    $inside = @(Get-ChildItem -LiteralPath $OllamaDir -Recurse -Force -Attributes ReparsePoint -ErrorAction Stop)
    if ($inside.Count -gt 0) { return "reparse point inside the Ollama directory: $($inside[0].FullName)" }
    $null
}

# The processes in $roots and their descendants by parent number, as @{ pid = $true }.
# Windows keeps ParentProcessId after the parent has ended, and gives the number out again: a
# daemon that got a dead parent's number would inherit that parent's whole tree (seen in CI
# 24/12: lsass.exe and svchost.exe). $generation (@{ pid = @(number, made) }) holds two numbers
# per process that Windows only counts up until a restart. Whatever the daemon started, directly
# or through others that have ended, was made after it. So a process that BOTH numbers put
# before the daemon itself (every one in $roots) is no descendant of it. That is the only ground
# for leaving one out: no wall clock, no path, no name, and no guess about who held a number in
# between. Same rule as daemon_family in worker/app/ollama_egress_lock.py.
function Get-DaemonFamily($procs, [int[]]$roots, [hashtable]$generation) {
    $older = @{}
    foreach ($id in $generation.Keys) {
        $before = @($roots | Where-Object {
            $generation.ContainsKey($_) -and $generation[$id][0] -lt $generation[$_][0] -and $generation[$id][1] -lt $generation[$_][1] })
        if ($before.Count -gt 0 -and $before.Count -eq @($roots).Count) { $older[$id] = $true }
    }
    $family = @{}
    foreach ($id in $roots) { $family[$id] = $true }
    do {
        $added = $false
        foreach ($p in $procs) {
            $id = [int]$p.ProcessId
            if ($family.ContainsKey([int]$p.ParentProcessId) -and -not $family.ContainsKey($id) -and -not $older.ContainsKey($id)) {
                $family[$id] = $true; $added = $true
            }
        }
    } while ($added)
    $family
}

# The generations that hold for a process list taken between two readings: a number whose
# generation is the same before and after belonged to one process all along.
function Get-KnownGenerations([hashtable]$before, [hashtable]$after) {
    $known = @{}
    foreach ($id in $before.Keys) {
        $a = $before[$id]; $b = $after[$id]
        if ($a -and $b -and $a[0] -eq $b[0] -and $a[1] -eq $b[1]) { $known[$id] = $a }
    }
    $known
}

function Get-Generations($procs) {
    $all = @{}
    foreach ($p in $procs) { $all[[int]$p.ProcessId] = Get-Generation ([int]$p.ProcessId) }
    $all
}
function Get-Generation([int]$id) { , [Kaliv.Path]::Generation([uint32]$id) }
function Get-InstalledExecutables { Get-ChildItem -LiteralPath $OllamaDir -Recurse -File -Force -Filter '*.exe' | Where-Object { $_.Name -like '*.exe' } }

function Get-Listening { @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $script:Port }) }
function Get-ListeningKey($listen) { @($listen | ForEach-Object { "$([int]$_.OwningProcess)@$($_.LocalAddress)" } | Sort-Object -Unique) -join ',' }

# The executables that must be locked: what is installed, plus what actually runs. By the
# parent numbers alone first. If that finds a process from outside the installation, look
# again: a new process list and new listeners, between two readings of the generations. The new
# answer is used only if the same processes, shown to be the same all along, hold the port on the
# same addresses. It carries what it rests on (.second), and whoever attests from it must ask
# Get-SecondLookProblems last, when everything else has been read.
function Get-Inventory {
    $procs = @(Get-CimInstance Win32_Process)
    $listen = @(Get-Listening)
    $first = Get-InventoryFrom $procs $listen @{}
    $root = ((Get-LongPath $OllamaDir) + '').TrimEnd('\') + '\'
    $foreign = @($first.paths.Values | Where-Object { -not $_.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
    if ($foreign.Count -eq 0 -and @($first.unknown).Count -eq 0) { return $first }
    $before = Get-Generations $procs
    $procs = @(Get-CimInstance Win32_Process)
    $listenAgain = @(Get-Listening)
    $known = Get-KnownGenerations $before (Get-Generations $procs)
    $key = Get-ListeningKey $listen
    if (-not $key -or (Get-ListeningKey $listenAgain) -ne $key) { return $first }
    foreach ($c in $listenAgain) { if (-not $known.ContainsKey([int]$c.OwningProcess)) { return $first } }
    $again = Get-InventoryFrom $procs $listenAgain $known
    $again.second = @{ key = $key; known = $known }
    $again
}

# The last word on an inventory from a second look, asked after everything else that the answer
# is made of: the port is still held by the same processes on the same addresses, each is still
# the process whose numbers the second look used, the attested daemon is one of them with the
# creation time that was read, and no program has been added to the installation. Anything else
# is a problem, so the refusal that led to the second look stands.
function Get-SecondLookProblems($inv, $daemon) {
    if (-not $inv.second) { return @() }
    $problems = @()
    foreach ($f in @(Get-InstalledExecutables)) {
        $long = Get-LongPath $f.FullName
        if (-not $long -or -not $inv.paths.ContainsKey($long.ToLowerInvariant())) { $problems += "a program was added to the installation: $($f.FullName)" }
    }
    $listen = @(Get-Listening)
    if ((Get-ListeningKey $listen) -ne $inv.second.key) { $problems += "the port changed hands or addresses" }
    $held = @($listen | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique)
    if ($daemon) {
        if ($held -notcontains [int]$daemon.pid) { $problems += "the attested daemon (pid $($daemon.pid)) no longer holds the port" }
        elseif ((Get-ProcessCreated $daemon.pid) -ne $daemon.created) { $problems += "the attested daemon (pid $($daemon.pid)) has been replaced" }
    }
    foreach ($id in $held) {
        $was = $inv.second.known[$id]; $now = Get-Generation $id
        if (-not $was -or -not $now -or $was[0] -ne $now[0] -or $was[1] -ne $now[1]) { $problems += "pid $id on the port is not shown to be the same process" }
    }
    @($problems | ForEach-Object { "during the second look at the processes: $_" })
}

# One inventory from one process list and its listeners.
function Get-InventoryFrom($procs, $listen, [hashtable]$generation) {
    $paths = @{}
    $script:inventoryUnknown = @()
    $add = {
        param([string]$raw, [string]$label)
        $long = Get-LongPath $raw
        if (-not $long) { $script:inventoryUnknown += "$label (path not resolvable)"; return }
        $hit = Find-ReparsePoint $long
        if ($hit) { $script:inventoryUnknown += "$label (reparse point: $hit)"; return }
        $paths[$long.ToLowerInvariant()] = $long
    }
    Get-InstalledExecutables | ForEach-Object { & $add $_.FullName $_.FullName }

    $byId = @{}
    foreach ($p in $procs) { $byId[[int]$p.ProcessId] = $p }
    # What must be covered: every ollama* process, and the process on the port with ALL
    # its descendants (the runners). Not the descendants of other ollama* processes:
    # the tray app ("ollama app.exe") hosts a WebView2 UI and may open a browser, which
    # never carry Ollama's cloud forwarding (measured on the rig 10/12: msedgewebview2.exe).
    # The console host (System32\conhost.exe) Windows attaches to a console process is
    # not a network client either. Same rule as worker/app/ollama_egress_lock.py.
    $wanted = @{}
    foreach ($p in $procs) { if ($p.Name -like 'ollama*') { $wanted[[int]$p.ProcessId] = $true } }
    $roots = @()
    foreach ($c in $listen) {
        $id = [int]$c.OwningProcess
        if (-not $byId.ContainsKey($id)) { $script:inventoryUnknown += "listener pid $id (not in the process snapshot)" }
        elseif ($id -gt 4) { $wanted[$id] = $true; $roots += $id }
    }
    $family = Get-DaemonFamily $procs $roots $generation
    $consoleHost = (Join-Path ([Environment]::SystemDirectory) 'conhost.exe').ToLowerInvariant()
    foreach ($id in @($family.Keys)) {
        $p = $byId[$id]
        if ($p -and $p.ExecutablePath -and ((Get-LongPath $p.ExecutablePath) + '').ToLowerInvariant() -eq $consoleHost) { continue }
        $wanted[$id] = $true
    }
    foreach ($id in @($wanted.Keys)) {
        $p = $byId[$id]
        if ($p.ExecutablePath) { & $add $p.ExecutablePath "pid $id ($($p.Name))" }
        else { $script:inventoryUnknown += "pid $id ($($p.Name)) (path not readable)" }
    }
    @{ paths = $paths; unknown = $script:inventoryUnknown; listen = $listen; byId = $byId; pids = @($wanted.Keys); second = $null }
}

# Runtime: exactly the expected daemon listens on the port, on loopback only.
function Get-RuntimeProblems($inv) {
    $problems = @()
    $expected = Get-LongPath (Join-Path $OllamaDir 'ollama.exe')
    if (-not $expected -or -not (Test-Path -LiteralPath $expected -PathType Leaf)) {
        return @("expected daemon not found: $(Join-Path $OllamaDir 'ollama.exe')")
    }
    $script:daemonIdentity = $null
    if ($inv.listen.Count -eq 0) { return @("no daemon is listening on port $($script:Port)") }
    foreach ($c in $inv.listen) {
        if (@('127.0.0.1', '::1') -notcontains "$($c.LocalAddress)") {
            $problems += "listening on a non-loopback address: $($c.LocalAddress)"
        }
        $p = $inv.byId[[int]$c.OwningProcess]
        $path = if ($p -and $p.ExecutablePath) { Get-LongPath $p.ExecutablePath } else { $null }
        if (-not $path -or $path -ne $expected) {
            $problems += "port $($script:Port) is held by pid $($c.OwningProcess) ($path), not $expected"
        }
    }
    $pids = @($inv.listen | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique)
    if ($problems.Count -eq 0 -and $pids.Count -eq 1) {
        $created = Get-ProcessCreated $pids[0]
        if ($created) { $script:daemonIdentity = [ordered]@{ pid = $pids[0]; created = $created; path = $expected } }
        else { $problems += "the daemon's creation time cannot be read (pid $($pids[0]))" }
    } elseif ($problems.Count -eq 0) { $problems += "more than one process listens on port $($script:Port)" }
    $problems
}

function Test-Any($values) {
    $v = @($values | ForEach-Object { "$_" })
    ($v.Count -eq 1) -and ($v[0] -eq 'Any')
}

# $null when the rule blocks the program completely; otherwise why not.
function Get-RuleGap($rule) {
    if ("$($rule.Enabled)" -ne 'True') { return 'disabled' }
    if ("$($rule.Action)" -ne 'Block') { return 'not a block rule' }
    if ("$($rule.Direction)" -ne 'Outbound') { return 'not outbound' }
    $profile = "$($rule.Profile)"
    if ($profile -ne 'Any' -and -not ($profile -match 'Domain' -and $profile -match 'Private' -and $profile -match 'Public')) {
        return "profile restricted ($profile)"
    }
    if ("$($rule.Platform)" -ne '') { return "platform restricted ($($rule.Platform))" }
    if ("$($rule.Owner)" -ne '') { return "owner (package) restricted ($($rule.Owner))" }
    if ("$($rule.LocalOnlyMapping)" -eq 'True' -or "$($rule.LooseSourceMapping)" -eq 'True') { return 'mapping flags set' }
    $addr = $rule | Get-NetFirewallAddressFilter
    if (-not (Test-Any $addr.LocalAddress)) { return 'local address restricted' }
    $remote = @($addr.RemoteAddress | ForEach-Object { "$_" })
    foreach ($want in $NonLoopback) {
        if (-not ($remote | Where-Object { $_ -ieq $want })) { return "remote range missing ($want)" }
    }
    $port = $rule | Get-NetFirewallPortFilter
    if (-not (Test-Any $port.Protocol)) { return "protocol restricted ($($port.Protocol))" }
    if (-not (Test-Any $port.LocalPort)) { return 'local port restricted' }
    if (-not (Test-Any $port.RemotePort)) { return 'remote port restricted' }
    if (-not (Test-Any $port.IcmpType)) { return 'ICMP type restricted' }
    if (-not (Test-Any $port.DynamicTarget)) { return "dynamic target restricted ($($port.DynamicTarget))" }
    if (-not (Test-Any ($rule | Get-NetFirewallInterfaceFilter).InterfaceAlias)) { return 'interface restricted' }
    if (-not (Test-Any ($rule | Get-NetFirewallInterfaceTypeFilter).InterfaceType)) { return 'interface type restricted' }
    if (-not (Test-Any ($rule | Get-NetFirewallServiceFilter).Service)) { return 'service restricted' }
    $sec = $rule | Get-NetFirewallSecurityFilter
    if ("$($sec.Authentication)" -ne 'NotRequired') { return "authentication condition ($($sec.Authentication))" }
    if ("$($sec.Encryption)" -ne 'NotRequired') { return "encryption condition ($($sec.Encryption))" }
    foreach ($field in 'LocalUser', 'RemoteUser', 'RemoteMachine') {
        $value = "$($sec.$field)"
        if ($value -and $value -ne 'Any') { return "$field restricted" }
    }
    $app = $rule | Get-NetFirewallApplicationFilter
    if ("$($app.Package)" -ne '' -and "$($app.Package)" -ne 'Any') { return "package restricted ($($app.Package))" }
    if (-not $app.Program -or $app.Program -eq 'Any') { return 'no program' }
    $null
}

# The effective (ActiveStore) state. With -Generation only that Apply run's rules count.
function Get-Status([string]$Generation, [switch]$InstallationOnly) {
    $inv = Get-Inventory
    $covered = @{}
    $gaps = @()
    foreach ($rule in @(Get-NetFirewallRule -PolicyStore ActiveStore -Group $Group -ErrorAction SilentlyContinue)) {
        if ($Generation -and -not $rule.Name.StartsWith("$RulePrefix$Generation-")) { continue }
        $gap = Get-RuleGap $rule
        if ($gap) { $gaps += "$($rule.Name): $gap"; continue }
        $program = Get-LongPath ($rule | Get-NetFirewallApplicationFilter).Program
        if ($program) { $covered[$program.ToLowerInvariant()] = $true }
    }
    $uncovered = @($inv.paths.Keys | Where-Object { -not $covered.ContainsKey($_) } | ForEach-Object { $inv.paths[$_] })

    $profileProblems = @()
    foreach ($p in @(Get-NetFirewallProfile -PolicyStore ActiveStore)) {
        if ("$($p.Enabled)" -ne 'True') { $profileProblems += "$($p.Name): firewall off" }
        if ("$($p.AllowLocalFirewallRules)" -eq 'False') { $profileProblems += "$($p.Name): policy ignores local rules" }
    }
    $service = "$((Get-Service -Name mpssvc).Status)"

    $overrides = @()
    $overrideError = $null
    try {
        $overrides = @(Get-NetFirewallSecurityFilter -PolicyStore ActiveStore -All |
            Where-Object { $_.OverrideBlockRules -eq $true } | Get-NetFirewallRule |
            Where-Object { "$($_.Enabled)" -eq 'True' -and "$($_.Direction)" -eq 'Outbound' -and "$($_.Action)" -eq 'Allow' } |
            ForEach-Object { $_.Name })
    } catch { $overrideError = "$_" }

    $installOk = ($inv.paths.Count -gt 0) -and ($uncovered.Count -eq 0) -and ($gaps.Count -eq 0) -and
                 ($inv.unknown.Count -eq 0) -and ($profileProblems.Count -eq 0) -and ($service -eq 'Running') -and
                 ($overrides.Count -eq 0) -and (-not $overrideError)
    $script:daemonIdentity = $null
    $runtime = @(if (-not $InstallationOnly) { Get-RuntimeProblems $inv })
    $installation = $null
    try { $installation = Get-InstallationFingerprint $OllamaDir } catch { $runtime += "installation fingerprint unreadable: $_" }
    # Last: nothing that the answer rests on may be read after this.
    $changed = @(Get-SecondLookProblems $inv $script:daemonIdentity)
    if ($changed.Count -gt 0) { $installOk = $false; $runtime += $changed }
    @{
        daemon = $script:daemonIdentity; installation = $installation
        ok = $installOk -and ($runtime.Count -eq 0)
        scope = $(if ($InstallationOnly) { 'installation only (offline; not a release-gate result)' } else { 'installation and running daemon' })
        installation_locked = $installOk; runtime_problems = [object[]]$runtime
        second_look_problems = [object[]]$changed
        executables = $inv.paths.Count; inventory = [object[]]@($inv.paths.Values | Sort-Object)
        uncovered = $uncovered; restricted_rules = $gaps
        unknown_processes = $inv.unknown; port = $script:Port; pids = $inv.pids
        profile_problems = $profileProblems; firewall_service = $service
        override_block_rules = $overrides; override_check_error = $overrideError
    }
}

# Returns @{ result; code } and never exits, so Watch can reuse it.
function Invoke-Apply {
    $problem = Get-InstallDirProblem
    if ($problem) { return @{ result = @{ ok = $false; error = $problem }; code = 2 } }
    $inv = Get-Inventory
    if ($inv.unknown.Count -gt 0) {
        return @{ result = @{ ok = $false; error = 'an Ollama process cannot be resolved to a safe path'; unknown_processes = $inv.unknown }; code = 2 }
    }
    # Rules only for executables inside the installation: a process elsewhere (another
    # install, or a foreign program on the port) is never given rules by this script;
    # it stays uncovered, Check stays "not locked" and Kaliv's admission refuses.
    $root = (Get-LongPath $OllamaDir).TrimEnd('\') + '\'
    $targets = @($inv.paths.Values | Where-Object { $_.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
    $outside = @($inv.paths.Values | Where-Object { -not $_.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
    if ($targets.Count -eq 0) { return @{ result = @{ ok = $false; error = 'no executables found' }; code = 2 } }
    $generation = [guid]::NewGuid().ToString('N').Substring(0, 12)
    $old = @(Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
    $i = 0
    try {
        foreach ($exe in $targets) {
            if ($FailAfterRules -gt 0 -and $i -ge $FailAfterRules) { throw "simulated failure after $i rules (-FailAfterRules)" }
            $i++
            New-NetFirewallRule -Name ("$RulePrefix$generation-$i") `
                -DisplayName ("Kaliv: Ollama loopback only ({0})" -f [IO.Path]::GetFileName($exe)) `
                -Group $Group -Direction Outbound -Action Block -Program $exe `
                -RemoteAddress $NonLoopback -Profile Any -Enabled True | Out-Null
        }
    } catch {
        # The old rules were never touched; drop only this run's partial rules.
        Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue |
            Where-Object { $_.Name.StartsWith("$RulePrefix$generation-") } | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        return @{ result = @{ ok = $false; error = "creating rules failed; existing rules kept: $_"; kept_rules = $old.Count }; code = 1 }
    }
    $new = Get-Status -Generation $generation -InstallationOnly
    # Anything uncovered INSIDE the installation, also a program that came after $targets was read:
    # an old rule may be the only one that covers it. Outside it, see above.
    $missing = @(@($new.uncovered) | Where-Object { $_.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
    $newOk = ($missing.Count -eq 0) -and (@($new.restricted_rules).Count -eq 0) -and (@($new.profile_problems).Count -eq 0) -and
             ($new.firewall_service -eq 'Running') -and (@($new.override_block_rules).Count -eq 0) -and (-not $new.override_check_error) -and
             (@($new.unknown_processes).Count -eq 0) -and (@($new.second_look_problems).Count -eq 0)
    if (-not $newOk) {
        $new['error'] = 'new rules do not give a verified lock; old and new rules both kept'
        return @{ result = $new; code = 1 }
    }
    foreach ($name in $old) { Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue }
    # Apply verifies the installation; the daemon may legitimately be stopped while
    # rules are written. Check (without -Offline) is the release-gate result.
    $final = Get-Status -InstallationOnly
    $final['rules'] = $i
    $final['removed_old_rules'] = $old.Count
    $final['not_covered_outside_installation'] = [object[]]$outside
    @{ result = $final; code = $(if ($final.ok) { 0 } else { 1 }) }
}

$TrustedSids = @('S-1-5-18', 'S-1-5-32-544')   # SYSTEM, Administrators
$WriteRights = [Security.AccessControl.FileSystemRights]'WriteData, AppendData, WriteExtendedAttributes, WriteAttributes, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
$WatchFiles = @('ollama-egress-lock.ps1', 'Read-KalivEnvFile.ps1', 'attestation.json', 'watch.jsonl', 'maintenance.json')
$LeaseSchema = 'kaliv-ollama-egress-maintenance/v1'
$MaxLeaseMinutes = 250   # WindowMinutes (max 240) + margin; a longer lease is not trusted
# The machine marker Kaliv reads (HKLM, 64-bit view; administrators only). Fixed, not a
# parameter: no process's configuration can hide an installed lock (P1.13).
$MarkerKey = 'HKLM:\SOFTWARE\Kaliv\OllamaEgressLock'
$RegistryWriteRights = [Security.AccessControl.RegistryRights]'SetValue, CreateSubKey, CreateLink, Delete, ChangePermissions, TakeOwnership'

# An HKLM key in the 64-bit view, opened read-only through .NET. Get-Acl -LiteralPath on a
# registry path fails in Windows PowerShell 5.1 ("Cannot find path"), which is what the
# watchdog task runs (#2584, seen on the Windows runner): this works in 5.1 and 7 alike.
function Open-HklmKey([string]$path) {
    $sub = $path -replace '^HKLM:\\', ''
    $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    try { $key = $base.OpenSubKey($sub, $false) } finally { $base.Dispose() }
    if (-not $key) { throw "registry key not found: $path" }
    $key
}

function Get-RegistryProtectionProblem([string]$path) {
    try { $key = Open-HklmKey $path; try { $acl = $key.GetAccessControl() } finally { $key.Dispose() } } catch { return "ACL unreadable: $_" }
    # The owner as a SID straight from the descriptor (no ETS Owner property on a .NET-read ACL).
    try { $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value } catch { return "owner unresolvable: $_" }
    if ($TrustedSids -notcontains $owner) { return "owned by $owner" }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -ne 'Allow' -or ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly)) { continue }
        $sid = $rule.IdentityReference.Value
        if ($TrustedSids -contains $sid) { continue }
        if ($rule.RegistryRights -band $RegistryWriteRights) { return "$sid may change it ($($rule.RegistryRights))" }
    }
    $null
}

# $null when only SYSTEM and Administrators own or can change $path; otherwise why not.
function Get-ProtectionProblem([string]$path) {
    $hit = Find-ReparsePoint $path
    if ($hit) { return "reparse point: $hit" }
    try { $acl = Get-Acl -LiteralPath $path } catch { return "ACL unreadable: $_" }
    try { $owner = ([Security.Principal.NTAccount]$acl.Owner).Translate([Security.Principal.SecurityIdentifier]).Value } catch { return "owner unresolvable: $($acl.Owner)" }
    if ($TrustedSids -notcontains $owner) { return "owned by $($acl.Owner)" }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        $sid = $rule.IdentityReference.Value
        if ($TrustedSids -contains $sid -or $sid -eq 'S-1-3-4') { continue }
        if ($rule.FileSystemRights -band $WriteRights) { return "$sid may change it ($($rule.FileSystemRights))" }
    }
    $null
}

# The watchdog lives in a DEDICATED directory: <ProgramData>\<parent>\<dir>. $null if
# that is the shape, otherwise why not.
function Get-WatchDirShapeProblem {
    $programData = Get-LongPath $env:ProgramData
    $full = [IO.Path]::GetFullPath($WatchDir).TrimEnd('\')
    $parent = Split-Path -Parent $full
    if (-not $programData -or -not $parent -or (Split-Path -Parent $parent) -ne $programData.TrimEnd('\')) {
        return "the watchdog directory must be <ProgramData>\<name>\<name> (got $WatchDir)"
    }
    $null
}

# A protected directory: owner Administrators; SYSTEM and Administrators full control;
# Users read and execute; inheritance from above cut.
function New-ProtectedSecurity {
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]'S-1-5-32-544')
    $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    $none = [Security.AccessControl.PropagationFlags]::None
    foreach ($entry in @(@('S-1-5-18', 'FullControl'), @('S-1-5-32-544', 'FullControl'), @('S-1-5-32-545', 'ReadAndExecute'))) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
            [Security.Principal.SecurityIdentifier]$entry[0], [Security.AccessControl.FileSystemRights]$entry[1], $inherit, $none, 'Allow')))
    }
    $acl
}

# Create the directory WITH its protected descriptor in one call (CreateDirectory with
# security attributes): there is no moment in which it carries the inherited, user-
# writable ACL of ProgramData. If something else created it first, this does nothing
# and the verification after it refuses that directory.
function New-ProtectedDirectory([string]$path) {
    $acl = New-ProtectedSecurity
    $info = New-Object IO.DirectoryInfo($path)
    if ($PSVersionTable.PSEdition -eq 'Core') { [IO.FileSystemAclExtensions]::Create($info, $acl) }
    else { $info.Create($acl) }
}

# Problems with what is already in the watchdog directory (never deleted, only refused).
function Get-WatchContentProblems {
    $problems = @()
    foreach ($item in @(Get-ChildItem -LiteralPath $WatchDir -Force)) {
        $known = ($WatchFiles -contains $item.Name) -or ($item.Name -like '.attestation.json.*.tmp')
        if (-not $known) { $problems += "unexpected item: $($item.FullName)"; continue }
        if ($item.PSIsContainer) { $problems += "not a file: $($item.FullName)"; continue }
        $p = Get-ProtectionProblem $item.FullName
        if ($p) { $problems += "$($item.Name): $p" }
    }
    $problems
}

# Create or verify the dedicated chain <ProgramData>\<parent>\<dir>. Nothing is ever
# deleted: an existing parent or directory must already be protected, and existing
# content must be the watchdog's own protected files. Returns $null or the problem.
function Initialize-WatchDir {
    $shape = Get-WatchDirShapeProblem
    if ($shape) { return $shape }
    $hit = Find-ReparsePoint $env:ProgramData
    if ($hit) { return "reparse point at or above ProgramData: $hit" }
    $parent = Split-Path -Parent ([IO.Path]::GetFullPath($WatchDir).TrimEnd('\'))
    foreach ($dir in @($parent, $WatchDir)) {
        if (Test-Path -LiteralPath $dir) {
            if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return "not a directory: $dir" }
            $p = Get-ProtectionProblem $dir
            if ($p) { return "existing $dir is not protected ($p); remove it as an administrator after checking it" }
        } else {
            try { New-ProtectedDirectory $dir } catch { return "could not create $dir protected: $_" }
            $p = Get-ProtectionProblem $dir
            if ($p) { return "could not protect $dir ($p)" }
        }
    }
    # The dedicated parent holds the watchdog directory and nothing else.
    $leaf = Split-Path -Leaf ([IO.Path]::GetFullPath($WatchDir).TrimEnd('\'))
    $extra = @(Get-ChildItem -LiteralPath $parent -Force | Where-Object { $_.Name -ne $leaf } | ForEach-Object { $_.FullName })
    if ($extra.Count -gt 0) { return "unexpected content in ${parent}: $($extra -join '; ')" }
    $content = @(Get-WatchContentProblems)
    if ($content.Count -gt 0) { return "existing content refused: $($content -join '; ')" }
    $null
}

# Write $text to $name inside the protected directory, replacing it in one rename.
function Write-Protected([string]$name, [string]$text) {
    $target = Join-Path $WatchDir $name
    $temp = Join-Path $WatchDir ".$name.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($temp, $text, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $temp -Destination $target -Force
}

function Get-FileSha256([string]$path) { (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash }

# The one task action the watchdog is installed with. InstallWatch registers it and
# Pull requires it EXACTLY (#2562 review P1.2): executable and arguments, nothing else.
function Get-WatchExecutable { "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" }
function Get-WatchArguments([string]$envPath, [string]$ollamaPath) {
    $scriptCopy = Join-Path $WatchDir 'ollama-egress-lock.ps1'
    "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptCopy`" -Mode Watch -EnvFile `"$envPath`" -OllamaDir `"$ollamaPath`" -Group `"$Group`" -WatchDir `"$WatchDir`" -TaskName `"$TaskName`""
}

# The task's own security descriptor (#2584): who may change the task. Owned by
# Administrators, and only SYSTEM and Administrators may hold a right that changes it;
# InstallWatch sets exactly that (the owner can rewrite the DACL, so it is part of it).
$TaskSddl = 'O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)'
$TaskWriteMask = 0x2 -bor 0x4 -bor 0x10 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x10000000 -bor 0x40000000
function Get-TaskComObject {
    $svc = New-Object -ComObject Schedule.Service
    $svc.Connect()
    $svc.GetFolder('\').GetTask($TaskName)
}
function Get-TaskSecurityProblem {
    # Owner and DACL (OWNER_SECURITY_INFORMATION 1 | DACL_SECURITY_INFORMATION 4): the owner
    # may rewrite the DACL without any ACE, so an untrusted owner is a problem by itself
    # (review 6422318164, P1.2).
    try { $sddl = (Get-TaskComObject).GetSecurityDescriptor(5) } catch { return "the task's security descriptor is unreadable: $_" }
    try { $sd = New-Object Security.AccessControl.RawSecurityDescriptor($sddl) } catch { return "the task's security descriptor does not parse: $sddl" }
    if (-not $sd.Owner) { return "the task's security descriptor has no owner: $sddl" }
    if ($TrustedSids -notcontains $sd.Owner.Value) { return "the watchdog task is owned by $($sd.Owner.Value), who may rewrite its DACL ($sddl)" }
    if (-not $sd.DiscretionaryAcl) { return "the task has no DACL (anyone may change it): $sddl" }
    foreach ($ace in $sd.DiscretionaryAcl) {
        # Deny ACEs only take rights away. Every other ACE must be a plain allow (object and
        # callback allows included, via AceQualifier) and is judged by its mask; anything
        # not recognisable is refused rather than guessed at.
        if ($ace -isnot [Security.AccessControl.KnownAce]) { return "an unrecognised ACE in the task's DACL ($sddl)" }
        if ($ace.AceQualifier -eq [Security.AccessControl.AceQualifier]::AccessDenied) { continue }
        if ($ace.AceQualifier -ne [Security.AccessControl.AceQualifier]::AccessAllowed) { return "an unexpected $($ace.AceQualifier) ACE in the task's DACL ($sddl)" }
        $sid = $ace.SecurityIdentifier.Value
        if ($TrustedSids -contains $sid) { continue }
        if ($ace.AccessMask -band $TaskWriteMask) { return "$sid may change the watchdog task ($sddl)" }
    }
    $null
}

# Everything about the installed task that InstallWatch decides (#2584; Pull's P1.2):
# present, SYSTEM at the highest run level, exactly one action with exactly the
# registered executable and arguments, no working directory, only SYSTEM and
# Administrators may change it. Pull also requires it enabled; Watch is the task.
function Get-WatchTaskProblems([string]$envPath, [string]$ollamaPath, [switch]$RequireEnabled) {
    $problems = @()
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) { return @("watchdog task '$TaskName' is not installed") }
    if ($RequireEnabled -and ($task.State -eq 'Disabled' -or -not $task.Settings.Enabled)) { $problems += 'the watchdog task is disabled' }
    if ($task.Principal.UserId -notin @('SYSTEM', 'NT AUTHORITY\SYSTEM', 'S-1-5-18')) { $problems += "the watchdog task does not run as SYSTEM ($($task.Principal.UserId))" }
    if ("$($task.Principal.RunLevel)" -ne 'Highest') { $problems += "the watchdog task does not run at the highest level ($($task.Principal.RunLevel))" }
    # Exactly one action: the Windows PowerShell executable with exactly the arguments
    # InstallWatch registers, compared whole, not by substring.
    # The reference is what InstallWatch RECORDED in the protected HKLM marker, not only
    # what this run's own parameters give: a task whose arguments were changed runs Watch
    # with the changed parameters, and would otherwise agree with itself (#2584).
    $recorded = $null
    $mp = Get-RegistryProtectionProblem $MarkerKey
    if ($mp) { $problems += "marker ${MarkerKey}: $mp" }
    else {
        try { $key = Open-HklmKey $MarkerKey; try { $recorded = [string]$key.GetValue('TaskArguments') } finally { $key.Dispose() } } catch { }
        if (-not $recorded) { $problems += 'the HKLM marker does not record the task arguments (run InstallWatch)' }
    }
    $expected = Get-WatchArguments $envPath $ollamaPath
    if ($recorded -and $recorded -ne $expected) { $problems += 'this run''s parameters are not the ones InstallWatch recorded' }
    $actions = @($task.Actions)
    if ($actions.Count -ne 1) { $problems += "the watchdog task has $($actions.Count) actions, expected exactly 1" }
    else {
        $a = $actions[0]
        if ("$($a.Execute)" -ne (Get-WatchExecutable)) { $problems += "the watchdog task runs '$($a.Execute)', not Windows PowerShell" }
        if ("$($a.Arguments)" -ne $expected) { $problems += 'the watchdog task arguments are not exactly the ones InstallWatch registers' }
        elseif ($recorded -and "$($a.Arguments)" -ne $recorded) { $problems += 'the watchdog task arguments are not the ones InstallWatch recorded' }
        if ($a.WorkingDirectory) { $problems += 'the watchdog task sets a working directory InstallWatch does not' }
    }
    $sec = Get-TaskSecurityProblem
    if ($sec) { $problems += $sec }
    $problems
}

# The dedicated parent of the watchdog directory (#2584): protected, and holding the
# watchdog directory and nothing else -- what InstallWatch verified, verified every pass.
function Get-WatchParentProblems {
    $full = [IO.Path]::GetFullPath($WatchDir).TrimEnd('\')
    $parent = Split-Path -Parent $full
    $problems = @()
    $p = Get-ProtectionProblem $parent
    if ($p) { $problems += "watchdog parent ${parent}: $p" }
    $leaf = Split-Path -Leaf $full
    try {
        $extra = @(Get-ChildItem -LiteralPath $parent -Force -ErrorAction Stop | Where-Object { $_.Name -ne $leaf } | ForEach-Object { $_.FullName })
        if ($extra.Count -gt 0) { $problems += "unexpected content in ${parent}: $($extra -join '; ')" }
    } catch { $problems += "watchdog parent ${parent} unreadable: $_" }
    $problems
}

# Established connections to the Ollama port from processes OUTSIDE the installation.
# Any failure to inspect throws (#2562 review P1.1): an unknown state is never "quiet".
function Get-ForeignOllamaClients([string]$root) {
    if ($FailTcpInspection) { throw 'connection inspection failed (-FailTcpInspection)' }
    # All established connections, filtered here: asking the cmdlet for a port with no
    # match is an error, which would be indistinguishable from a real failure.
    $all = @(Get-NetTCPConnection -State Established -ErrorAction Stop)
    @($all | Where-Object { $_.RemotePort -eq $script:Port } | Where-Object {
        $path = $null
        try { $path = (Get-Process -Id $_.OwningProcess -ErrorAction Stop).Path } catch { }
        $long = $(if ($path) { Get-LongPath $path } else { $null })
        # A process whose image cannot be resolved counts as foreign (fail closed).
        -not ($long -and $long.StartsWith($root, [StringComparison]::OrdinalIgnoreCase))
    })
}

function Get-UtcStamp([datetime]$t) { $t.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'") }

function ConvertTo-UtcTime($value) {
    if ($value -is [datetime]) { return $value.ToUniversalTime() }
    try { [datetime]::ParseExact("$value", "yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]'AssumeUniversal, AdjustToUniversal') }
    catch { $null }
}

function ConvertTo-Stamp($value) { $t = ConvertTo-UtcTime $value; if ($t) { Get-UtcStamp $t } else { $null } }

# The maintenance lease (#2555). Returns @{ active = $bool; lease = ...; problem = ... }.
# Only a protected, well-formed lease that has not expired (and does not reach
# implausibly far ahead) is active; anything else is reported and NOT honoured.
function Get-MaintenanceLease {
    $path = Join-Path $WatchDir 'maintenance.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return @{ active = $false; present = $false } }
    $p = Get-ProtectionProblem $path
    if ($p) { return @{ active = $false; present = $true; problem = "lease unprotected: $p" } }
    try { $lease = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return @{ active = $false; present = $true; problem = "lease unreadable: $_" } }
    if ($lease.schema -ne $LeaseSchema) { return @{ active = $false; present = $true; problem = 'lease has an unknown schema' } }
    # PowerShell 7's ConvertFrom-Json turns ISO strings into [datetime]; 5.1 (the task) does not.
    $expires = ConvertTo-UtcTime $lease.expires_at
    if (-not $expires) { return @{ active = $false; present = $true; problem = 'lease has no valid expires_at' } }
    $now = (Get-Date).ToUniversalTime()
    if ($expires -le $now) { return @{ active = $false; present = $true; problem = "lease expired at $($lease.expires_at)" } }
    if ($expires -gt $now.AddMinutes($MaxLeaseMinutes)) { return @{ active = $false; present = $true; problem = 'lease reaches too far ahead' } }
    @{ active = $true; present = $true; lease = $lease }
}

function Write-MaintenanceAttestation($lease, [string]$endpointCanonical) {
    $line = [ordered]@{
        schema = 'kaliv-ollama-egress-attestation/v2'; locked = $false; state = 'maintenance'
        checked_at = (Get-UtcStamp (Get-Date)); endpoint = $endpointCanonical; port = $script:Port
        daemon = $null; installation = $null; covered = @(); action = 'none'
        maintenance = [ordered]@{ model = "$($lease.model)"; started_at = (ConvertTo-Stamp $lease.started_at); expires_at = (ConvertTo-Stamp $lease.expires_at) }
        errors = @(); runtime_problems = @(); uncovered = @(); restricted_rules = @(); profile_problems = @()
    } | ConvertTo-Json -Compress -Depth 6
    Write-Protected 'attestation.json' $line
    Add-Content -LiteralPath (Join-Path $WatchDir 'watch.jsonl') -Value $line -Encoding UTF8
    $line
}

switch ($Mode) {
    'Check' {
        $endpoint = Resolve-Endpoint
        if ($endpoint.error) { Write-Result @{ ok = $false; error = $endpoint.error } 2 }
        $problem = Get-InstallDirProblem
        if ($problem) { Write-Result @{ ok = $false; error = $problem } 2 }
        $s = Get-Status -InstallationOnly:$Offline
        $s['endpoint'] = $endpoint
        if ($EnvFile -and -not $endpoint.kaliv_enforces) {
            # The barrier alone is not the release gate: Kaliv must refuse without it.
            $s['runtime_problems'] = [object[]](@($s.runtime_problems) + 'Kaliv does not enforce the lock (KALIV_OLLAMA_EGRESS_LOCK=required is missing in the env file)')
            $s['ok'] = $false
        }
        $s.Remove('pids')
        Write-Result $s ($(if ($s.ok) { 0 } else { 1 }))
    }
    'Apply' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'Apply needs an elevated PowerShell' } 2 }
        if ($EnvFile) {
            $endpoint = Resolve-Endpoint
            if ($endpoint.error) { Write-Result @{ ok = $false; error = $endpoint.error } 2 }
        } elseif ($script:Port -eq 0) { $script:Port = 11434 }
        $r = Invoke-Apply
        $r.result.Remove('pids')
        Write-Result $r.result $r.code
    }
    'Watch' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'Watch needs an elevated PowerShell or SYSTEM' } 2 }
        if (-not $EnvFile) { Write-Result @{ ok = $false; error = 'Watch needs -EnvFile (the endpoint Kaliv really uses)' } 2 }
        # Trust chain first: the directory, this script and the helper it is about to load.
        $chain = @()
        foreach ($p in @((Get-WatchDirShapeProblem), (Get-ProtectionProblem $WatchDir), (Get-ProtectionProblem $PSCommandPath),
                         (Get-ProtectionProblem (Join-Path $PSScriptRoot 'Read-KalivEnvFile.ps1')))) { if ($p) { $chain += $p } }
        if ((Split-Path -Parent $PSCommandPath) -ne ([IO.Path]::GetFullPath($WatchDir).TrimEnd('\'))) { $chain += 'Watch must run from the protected copy in the watchdog directory' }
        # The dedicated parent and the task itself, every pass (#2584): what InstallWatch
        # verified once can have been changed since.
        $chain += @(Get-WatchParentProblems)
        $watchEnv = $null
        try { $watchEnv = (Resolve-Path -LiteralPath $EnvFile -ErrorAction Stop).Path } catch { $chain += "env file unresolvable: $EnvFile" }
        if ($watchEnv) { $chain += @(Get-WatchTaskProblems $watchEnv (Get-LongPath $OllamaDir)) }
        if ($chain.Count -gt 0) {
            # Nothing written here could be trusted, and nothing is written or removed: a
            # privileged write or delete through a path whose protection just failed could
            # land somewhere else (review 6422318164, P1.1). The pass exits 1 without
            # renewing the attestation, so Kaliv refuses it once it is stale (150 s).
            Write-Result @{ ok = $false; state = 'watchdog-chain-unprotected'; errors = [object[]]$chain } 1
        }
        $errors = @()
        # A maintenance window (#2555): attest "maintenance" (Kaliv refuses) and do NOT
        # re-lock. A lease that is not active is removed and the pass re-locks as usual.
        $m = Get-MaintenanceLease
        if ($m.active) {
            $ep = Resolve-Endpoint
            $line = Write-MaintenanceAttestation $m.lease $(if ($ep.error) { $null } else { $ep.canonical })
            Write-Output $line
            exit 1
        }
        if ($m.present) {
            $errors += "maintenance lease ignored and removed: $($m.problem)"
            try { Remove-Item -LiteralPath (Join-Path $WatchDir 'maintenance.json') -Force -ErrorAction Stop } catch { $errors += "lease not removed: $_" }
        }
        $endpoint = Resolve-Endpoint
        $action = 'none'
        $state = 'locked'
        $s = $null
        if ($endpoint.error) {
            $state = 'endpoint-not-covered'; $errors += $endpoint.error
        } else {
            $problem = Get-InstallDirProblem
            if ($problem) { $state = 'not-locked'; $errors += $problem }
            else {
                $s = Get-Status
                if (-not $s.installation_locked) {
                    $r = Invoke-Apply
                    $action = 'reapplied'
                    if ($r.result.error) { $errors += "re-Apply: $($r.result.error)" }
                    $s = Get-Status
                }
                if (-not $s.installation_locked) { $state = 'not-locked' }
                elseif (@($s.runtime_problems).Count -gt 0) {
                    $idle = (@($s.runtime_problems).Count -eq 1) -and ("$(@($s.runtime_problems)[0])" -like 'no daemon is listening*')
                    $state = $(if ($idle) { 'locked-idle' } else { 'wrong-daemon' })
                } elseif (-not $s.daemon -or -not $s.installation) { $state = 'wrong-daemon'; $errors += 'daemon or installation identity missing' }
            }
        }
        # Only "locked" (verified with THE running daemon) admits; idle does not (P1.10).
        $locked = ($state -eq 'locked')
        $at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        $attestation = [ordered]@{
            schema = 'kaliv-ollama-egress-attestation/v2'; locked = $locked; state = $state; checked_at = $at
            endpoint = $endpoint.canonical; port = $script:Port; kaliv_enforces = [bool]$endpoint.kaliv_enforces
            daemon = $(if ($locked) { $s.daemon } else { $null })
            installation = $(if ($s -and $s.installation) { $s.installation } else { $null })
            # The executables the verified rules cover: Kaliv requires every live Ollama
            # image to be one of these (P1.14), whatever its extension.
            covered = $(if ($locked) { [object[]]@($s.inventory) } else { @() })
            action = $action; errors = [object[]]$errors
            runtime_problems = $(if ($s) { [object[]]@($s.runtime_problems) } else { @() })
            uncovered = $(if ($s) { [object[]]@($s.uncovered) } else { @() })
            restricted_rules = $(if ($s) { [object[]]@($s.restricted_rules) } else { @() })
            profile_problems = $(if ($s) { [object[]]@($s.profile_problems) } else { @() })
        }
        $line = $attestation | ConvertTo-Json -Compress -Depth 6
        $writeError = $null
        try {
            Write-Protected 'attestation.json' $line
            if ($action -ne 'none' -or -not $locked) { Add-Content -LiteralPath (Join-Path $WatchDir 'watch.jsonl') -Value $line -Encoding UTF8 }
        } catch { $writeError = "$_" }
        if ($writeError) {
            # Kaliv then sees a stale attestation and refuses: fail closed, but say so.
            Write-Result @{ ok = $false; state = $state; error = "attestation not written: $writeError" } 1
        }
        Write-Output $line
        exit $(if ($locked) { 0 } else { 1 })
    }
    'InstallWatch' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'InstallWatch needs an elevated PowerShell' } 2 }
        if (-not [Environment]::Is64BitProcess) { Write-Result @{ ok = $false; error = 'InstallWatch needs 64-bit PowerShell (the marker lives in the 64-bit registry view)' } 2 }
        if (-not $EnvFile -or -not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { Write-Result @{ ok = $false; error = 'InstallWatch needs an existing -EnvFile' } 2 }
        $envPath = (Resolve-Path -LiteralPath $EnvFile).Path
        $ollamaPath = Get-LongPath $OllamaDir
        if (-not $ollamaPath -or -not (Test-Path -LiteralPath $ollamaPath -PathType Container)) { Write-Result @{ ok = $false; error = "Ollama directory not found: $OllamaDir" } 2 }
        # Existing marker keys are verified BEFORE anything is changed (P2.9).
        foreach ($k in @((Split-Path -Parent $MarkerKey), $MarkerKey)) {
            if (Test-Path -LiteralPath $k) {
                $p = Get-RegistryProtectionProblem $k
                if ($p) { Write-Result @{ ok = $false; error = "existing marker ${k} refused: $p" } 2 }
            }
        }
        # The task runs as SYSTEM, so what it runs must not be writable by users.
        $problem = Initialize-WatchDir
        if ($problem) { Write-Result @{ ok = $false; error = "watchdog directory refused: $problem" } 2 }
        foreach ($f in 'ollama-egress-lock.ps1', 'Read-KalivEnvFile.ps1') {
            $source = $(if ($f -eq 'ollama-egress-lock.ps1') { $PSCommandPath } else { Join-Path $PSScriptRoot $f })
            $target = Join-Path $WatchDir $f
            Copy-Item -LiteralPath $source -Destination $target -Force
            $p = Get-ProtectionProblem $target
            if ($p) { Write-Result @{ ok = $false; error = "${f}: $p" } 2 }
            if ((Get-FileSha256 $target) -ne (Get-FileSha256 $source)) { Write-Result @{ ok = $false; error = "${f}: the copy differs from its source" } 2 }
        }
        $taskAction = New-ScheduledTaskAction -Execute (Get-WatchExecutable) -Argument (Get-WatchArguments $envPath $ollamaPath)
        $triggers = @(
            (New-ScheduledTaskTrigger -AtStartup),
            (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1))
        )
        $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $TaskName -Action $taskAction -Trigger $triggers -Principal $principal -Settings $settings -Force | Out-Null
        # Who may change the task: SYSTEM and Administrators only (#2584).
        try { (Get-TaskComObject).SetSecurityDescriptor($TaskSddl, 0) } catch { Write-Result @{ ok = $false; error = "could not set the watchdog task's security descriptor: $_" } 2 }
        # Last: the marker that makes the lock "required" in every Kaliv process.
        New-Item -Path $MarkerKey -Force | Out-Null
        New-ItemProperty -Path $MarkerKey -Name 'AttestationPath' -PropertyType String -Value (Join-Path $WatchDir 'attestation.json') -Force | Out-Null
        # The reference every Watch pass and Pull compare the task against (#2584).
        New-ItemProperty -Path $MarkerKey -Name 'TaskArguments' -PropertyType String -Value (Get-WatchArguments $envPath $ollamaPath) -Force | Out-Null
        foreach ($k in @((Split-Path -Parent $MarkerKey), $MarkerKey)) {
            $p = Get-RegistryProtectionProblem $k
            if ($p) { Write-Result @{ ok = $false; error = "marker ${k}: $p" } 2 }
        }
        $taskProblems = @(Get-WatchTaskProblems $envPath $ollamaPath)
        if ($taskProblems.Count -gt 0) { Write-Result @{ ok = $false; error = "the registered watchdog task is not what InstallWatch registers: $($taskProblems -join '; ')" } 2 }
        Start-ScheduledTask -TaskName $TaskName
        Write-Result @{ ok = $true; task = $TaskName; watch_dir = $WatchDir; env_file = $envPath; ollama_dir = $ollamaPath; marker = $MarkerKey } 0
    }
    'RemoveWatch' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'RemoveWatch needs an elevated PowerShell' } 2 }
        if (-not [Environment]::Is64BitProcess) { Write-Result @{ ok = $false; error = 'RemoveWatch needs 64-bit PowerShell (the marker lives in the 64-bit registry view)' } 2 }
        $errors = @()
        try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch { if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { $errors += "task: $_" } }
        # Only the watchdog's own files are deleted; anything else is reported, never removed.
        $left = @()
        if (Test-Path -LiteralPath $WatchDir) {
            if (Find-ReparsePoint $WatchDir) { $errors += "reparse point at $WatchDir; nothing deleted" }
            else {
                foreach ($item in @(Get-ChildItem -LiteralPath $WatchDir -Force)) {
                    $own = (-not $item.PSIsContainer) -and (($WatchFiles -contains $item.Name) -or ($item.Name -like '.attestation.json.*.tmp'))
                    if ($own) { try { Remove-Item -LiteralPath $item.FullName -Force -ErrorAction Stop } catch { $errors += "$($item.Name): $_" } }
                    else { $left += $item.FullName }
                }
                if ($left.Count -eq 0) { try { Remove-Item -LiteralPath $WatchDir -Force -ErrorAction Stop } catch { $errors += "directory: $_" } }
            }
        }
        # The marker last, and only when everything else is gone: removing it is the
        # administrator's explicit off switch. If the uninstall is incomplete the marker
        # stays, so Kaliv keeps refusing (no attestation) instead of switching off (P2.9).
        $markerKept = $false
        if ($errors.Count -eq 0 -and $left.Count -eq 0 -and -not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
            try { if (Test-Path -LiteralPath $MarkerKey) { Remove-Item -LiteralPath $MarkerKey -Recurse -Force -ErrorAction Stop } } catch { $errors += "marker: $_" }
        } elseif (Test-Path -LiteralPath $MarkerKey) { $markerKept = $true }
        $gone = (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) -and -not (Test-Path -LiteralPath $WatchDir) -and -not (Test-Path -LiteralPath $MarkerKey)
        Write-Result @{ ok = $gone; task = $TaskName; errors = [object[]]$errors; left_in_place = [object[]]$left; marker_kept = $markerKept } ($(if ($gone) { 0 } else { 1 }))
    }
    'Pull' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'Pull needs an elevated PowerShell' } 2 }
        if (-not [Environment]::Is64BitProcess) { Write-Result @{ ok = $false; error = 'Pull needs 64-bit PowerShell (the marker lives in the 64-bit registry view)' } 2 }
        if (-not $EnvFile -or -not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { Write-Result @{ ok = $false; error = 'Pull needs an existing -EnvFile (the endpoint Kaliv really uses)' } 2 }
        # A model reference, never an option or a path: name[:tag], optionally namespace/.
        if (-not $Model -or $Model -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*){0,2}(:[A-Za-z0-9][A-Za-z0-9._-]{0,127})?$' -or $Model.Length -gt 200 -or $Model.Contains('..')) {
            Write-Result @{ ok = $false; error = 'Pull needs -Model as a plain model reference (name[:tag])' } 2
        }
        $endpoint = Resolve-Endpoint
        if ($endpoint.error) { Write-Result @{ ok = $false; error = $endpoint.error } 2 }
        $problem = Get-InstallDirProblem
        if ($problem) { Write-Result @{ ok = $false; error = $problem } 2 }
        $ollamaPath = Get-LongPath $OllamaDir
        $exe = Join-Path $ollamaPath 'ollama.exe'
        if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { Write-Result @{ ok = $false; error = "ollama.exe not found in $OllamaDir" } 2 }

        # One window at a time, machine-wide (P1.1): a second Pull waits for nothing and
        # refuses. An abandoned mutex (a Pull that died) is acquired, not trusted: the
        # lease check below still decides.
        $mutex = New-Object Threading.Mutex($false, 'Global\KalivOllamaEgressPull')
        $owned = $false
        try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
        if (-not $owned) { Write-Result @{ ok = $false; error = 'another Pull holds the maintenance window' } 2 }

        # The watchdog that will re-lock after a crash must be THIS one, enabled and alive (P1.2).
        $chain = @()
        foreach ($p in @((Get-WatchDirShapeProblem), (Get-ProtectionProblem $WatchDir))) { if ($p) { $chain += $p } }
        # The watchdog's task exactly as InstallWatch registers it, enabled (P1.2, #2584).
        $envPath = (Resolve-Path -LiteralPath $EnvFile).Path
        $chain += @(Get-WatchTaskProblems $envPath $ollamaPath -RequireEnabled)
        $chain += @(Get-WatchParentProblems)
        $copy = Join-Path $WatchDir 'ollama-egress-lock.ps1'
        $p = Get-ProtectionProblem $copy
        if ($p) { $chain += "watchdog script: $p" }
        elseif ((Get-FileSha256 $copy) -ne (Get-FileSha256 $PSCommandPath)) { $chain += 'the installed watchdog script differs from this one (run InstallWatch first)' }
        $attPath = Join-Path $WatchDir 'attestation.json'
        $markerPath = $null
        try { $markerPath = (Get-ItemProperty -LiteralPath $MarkerKey -Name 'AttestationPath' -ErrorAction Stop).AttestationPath } catch { }
        if ($markerPath -ne $attPath) { $chain += "the HKLM marker does not name this watchdog's attestation ($markerPath)" }
        else { foreach ($k in @((Split-Path -Parent $MarkerKey), $MarkerKey)) { $p = Get-RegistryProtectionProblem $k; if ($p) { $chain += "marker ${k}: $p" } } }
        # Alive: its last pass is recent (Kaliv's own freshness bound).
        try {
            $last = Get-Content -LiteralPath $attPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $at = ConvertTo-UtcTime $last.checked_at
            if (-not $at -or ((Get-Date).ToUniversalTime() - $at).TotalSeconds -gt 150) { $chain += 'the watchdog has not attested within 150 s' }
        } catch { $chain += 'no readable attestation from the watchdog' }
        $existing = Get-MaintenanceLease
        if ($existing.active) { $chain += "a maintenance window is already open (model $($existing.lease.model), expires $($existing.lease.expires_at))" }
        if ($chain.Count -gt 0) {
            $mutex.ReleaseMutex(); $mutex.Dispose()
            Write-Result @{ ok = $false; error = 'Pull needs the installed, enabled, matching watchdog'; errors = [object[]]$chain } 2
        }

        $started = Get-Date
        $nonce = [guid]::NewGuid().ToString('N')
        # Expiry = the pull's own limit + 2 min for re-Apply; a crash re-locks soon after.
        $lease = [ordered]@{ schema = $LeaseSchema; owner = $nonce; model = $Model; started_at = (Get-UtcStamp $started)
                             expires_at = (Get-UtcStamp $started.AddMinutes($WindowMinutes + 2)) }
        $result = [ordered]@{ ok = $false; model = $Model; window_minutes = $WindowMinutes; opened = $false }
        $leasePath = Join-Path $WatchDir 'maintenance.json'
        $ownLease = {
            $m = Get-MaintenanceLease
            $m.active -and "$($m.lease.owner)" -eq $nonce
        }
        try {
            Write-Protected 'maintenance.json' ($lease | ConvertTo-Json -Compress)
            if (-not (& $ownLease)) { throw 'the lease is not this Pull''s after writing it' }
            # A pass that started BEFORE the lease may still write "locked": wait it out.
            # Every pass that starts later sees the lease (the task never runs twice at once).
            $deadline = (Get-Date).AddSeconds(150)
            while ((Get-ScheduledTask -TaskName $TaskName).State -eq 'Running') {
                if ((Get-Date) -gt $deadline) { throw 'a watchdog pass did not finish within 150 s' }
                Start-Sleep -Milliseconds 500
            }
            $null = Write-MaintenanceAttestation $lease $endpoint.canonical
            # Drain (P1.3): Kaliv admits per call. Wait until no process outside the
            # installation has a connection to the Ollama port for 5 s in a row. This is
            # evidence of quiescence, not proof: a call admitted just before the change that
            # has not connected yet is the documented residual (D6).
            $root = $ollamaPath.TrimEnd('\') + '\'
            $quietSince = $null
            $drainDeadline = (Get-Date).AddSeconds($DrainTimeoutSeconds)
            while ($true) {
                $busy = Get-ForeignOllamaClients $root   # throws on any inspection failure
                if ($busy.Count -eq 0) {
                    if (-not $quietSince) { $quietSince = Get-Date }
                    elseif (((Get-Date) - $quietSince).TotalSeconds -ge 5) { break }
                } else { $quietSince = $null }
                if ((Get-Date) -gt $drainDeadline) { throw "connections to the Ollama port did not drain within $DrainTimeoutSeconds s ($($busy.Count) open)" }
                Start-Sleep -Milliseconds 500
            }
            if (-not (& $ownLease)) { throw 'the lease is no longer this Pull''s; the window was not opened' }
            # No pass may be running as the rules go: one that started before the lease
            # was waited out above; one that started after it attests "maintenance".
            $deadline = (Get-Date).AddSeconds(150)
            while ((Get-ScheduledTask -TaskName $TaskName).State -eq 'Running') {
                if ((Get-Date) -gt $deadline) { throw 'a watchdog pass did not finish within 150 s' }
                Start-Sleep -Milliseconds 500
            }
            # ONE ABSOLUTE deadline (#2562 review P1.3), set after every wait: the lease is
            # renewed now, and the client must be gone by lease expiry minus the re-lock
            # budget. Everything after this point -- removing the rules, starting the
            # client, waiting -- is measured against that instant, never against a
            # duration counted from wherever the client happened to start.
            $relockBudget = 120
            $lease.expires_at = (Get-UtcStamp (Get-Date).AddMinutes($WindowMinutes + 2))
            Write-Protected 'maintenance.json' ($lease | ConvertTo-Json -Compress)
            if (-not (& $ownLease)) { throw 'the renewed lease is not this Pull''s; the window was not opened' }
            $null = Write-MaintenanceAttestation $lease $endpoint.canonical
            $openedAt = (Get-Date).ToUniversalTime()
            $leaseEnd = ConvertTo-UtcTime $lease.expires_at
            $clientDeadline = $leaseEnd.AddSeconds(-$relockBudget)
            $windowEnd = $openedAt.AddMinutes($WindowMinutes)
            if ($windowEnd -lt $clientDeadline) { $clientDeadline = $windowEnd }
            if (($clientDeadline - $openedAt).TotalSeconds -lt 30) { throw "the lease leaves too little time for the pull and the re-lock; the window was not opened" }
            $result.lease_expires_at = $lease.expires_at
            $result.opened_at = (Get-UtcStamp $openedAt)
            $result.client_deadline = (Get-UtcStamp $clientDeadline)
            $result.relock_budget_seconds = $relockBudget
            $result.opened = $true
            Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            if ($TestDelayBeforeClientSeconds -gt 0) { Start-Sleep -Seconds $TestDelayBeforeClientSeconds }
            # Re-measured right before the start: past the deadline, the client never starts.
            $remainingMs = [long][math]::Floor(($clientDeadline - (Get-Date).ToUniversalTime()).TotalMilliseconds)
            if ($remainingMs -le 0) { throw 'the client deadline passed before the client could start; it was not started' }
            $pi = New-Object Diagnostics.ProcessStartInfo
            $pi.FileName = $exe
            $pi.Arguments = "pull $Model"
            $pi.WorkingDirectory = $ollamaPath
            $pi.UseShellExecute = $false
            # The CLI talks to the daemon Pull verified, not to whatever OLLAMA_HOST says.
            $pi.EnvironmentVariables['OLLAMA_HOST'] = "127.0.0.1:$($script:Port)"
            $proc = [Diagnostics.Process]::Start($pi)
            $result.client_started_at = (Get-UtcStamp (Get-Date))
            $result.client_pid = $proc.Id   # evidence: lets a check confirm this exact process is gone
            # The wait is re-derived from the absolute deadline AFTER the start, so the
            # start's own cost is not added on top.
            $remainingMs = [long][math]::Max(0, [math]::Floor(($clientDeadline - (Get-Date).ToUniversalTime()).TotalMilliseconds))
            if ($proc.WaitForExit([int][math]::Min($remainingMs, [int]::MaxValue))) { $result.pull_exit = $proc.ExitCode }
            else {
                # Only the pull client this mode started; the daemon is never touched.
                try { $proc.Kill(); $null = $proc.WaitForExit(10000) } catch { }
                $result.pull_exit = $null; $result.pull_error = "stopped at the client deadline $($result.client_deadline)"
            }
            $result.client_ended_at = (Get-UtcStamp (Get-Date))
        } catch {
            $result.error = "$_"
        } finally {
            if ($result.opened) {
                $r = Invoke-Apply
                $result.relocked = ($r.code -eq 0)
                if ($r.code -ne 0) { $result.relock_error = "$($r.result.error)" }
            } else { $result.relocked = $true }   # the rules were never removed
            # Only this Pull's own lease is removed. Dropping it hands control back to the
            # watchdog: if re-Apply failed, its next pass re-applies; Kaliv refuses until a
            # pass attests "locked".
            try {
                $m = Get-MaintenanceLease
                if ($m.present -and "$($m.lease.owner)" -eq $nonce) { Remove-Item -LiteralPath $leasePath -Force -ErrorAction Stop }
                elseif ($m.present -and $m.lease) { $result.lease_error = 'the lease belongs to someone else; left in place' }
            } catch { $result.lease_error = "$_" }
            try { Start-ScheduledTask -TaskName $TaskName } catch { $result.task_error = "$_" }
            try { $mutex.ReleaseMutex() } catch { }
            $mutex.Dispose()
        }
        $result.ok = ($result.opened -and $result.relocked -and ($result.pull_exit -eq 0) -and -not $result.error -and -not $result.lease_error)
        $out = @{}; foreach ($k in $result.Keys) { $out[$k] = $result[$k] }
        Write-Result $out ($(if ($result.ok) { 0 } elseif ($result.opened) { 1 } else { 2 }))
    }
}
