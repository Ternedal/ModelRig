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
  Threat model and residual risks: docs/security/OLLAMA_EGRESS_LOCK.md.

  Modes:
    Apply  Inventory the Ollama executables (installation directory plus every
           running Ollama process and the process listening on -Port, with its
           children) and give each one an outbound block rule. Fail closed: new
           rules are created and verified BEFORE the old ones are removed; on
           any error the old rules stay. Needs an elevated PowerShell.
    Check  Verify the EFFECTIVE policy (ActiveStore): every inventoried
           executable is covered by an enabled, unrestricted block rule; no
           rule in the group is restricted; every firewall profile is on and
           honours local rules; the firewall service runs; no enabled outbound
           allow rule may override block rules. Exit 0 = locked, 1 = not.
    Pull   Pull a model WITHOUT unlocking the daemon Kaliv uses: a temporary
           copy of ollama.exe (outside the locked paths) serves on a random
           loopback port only for the pull, then is stopped and deleted. The
           lock must be in place before and is verified after.

  Every mode prints one JSON line. Exit 0 = ok, 1 = not ok, 2 = refused/error.

.EXAMPLE
  .\scripts\ollama-egress-lock.ps1 -Mode Apply
  .\scripts\ollama-egress-lock.ps1 -Mode Check
  .\scripts\ollama-egress-lock.ps1 -Mode Pull -Model qwen3:8b
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Apply', 'Check', 'Pull')][string]$Mode,
    [string]$OllamaDir = (Join-Path $env:LOCALAPPDATA 'Programs\Ollama'),
    [string]$Group = 'Kaliv Ollama egress lock',
    [ValidateRange(1, 65535)][int]$Port = 11434,
    [string]$Model
)
$ErrorActionPreference = 'Stop'
$RulePrefix = 'KalivOllamaLock-'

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

# 8.3 short names (C:\Users\RUNNER~1\...) and long names must map to one key.
Add-Type -Namespace Kaliv -Name Path -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern uint GetLongPathName(string shortPath, System.Text.StringBuilder longPath, uint size);
'@
function Get-LongPath([string]$path) {
    $full = [IO.Path]::GetFullPath($path)
    $buffer = New-Object System.Text.StringBuilder 32768
    $n = [Kaliv.Path]::GetLongPathName($full, $buffer, [uint32]$buffer.Capacity)
    if ($n -gt 0 -and $n -lt $buffer.Capacity) { return $buffer.ToString() }
    $full
}
function Get-Key([string]$path) { (Get-LongPath $path).ToLowerInvariant() }

function Assert-NoReparsePoints {
    if (-not (Test-Path -LiteralPath $OllamaDir -PathType Container)) {
        Write-Result @{ ok = $false; error = "Ollama directory not found: $OllamaDir" } 2
    }
    # The directory itself and every ancestor: a junction would make the paths in
    # the rules differ from the paths the processes really run from.
    $item = Get-Item -LiteralPath $OllamaDir -Force
    while ($item) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            Write-Result @{ ok = $false; error = "reparse point in the Ollama path: $($item.FullName)" } 2
        }
        $item = $item.Parent
    }
    $inside = @(Get-ChildItem -LiteralPath $OllamaDir -Recurse -Force -Attributes ReparsePoint -ErrorAction Stop)
    if ($inside.Count -gt 0) {
        Write-Result @{ ok = $false; error = 'reparse point inside the Ollama directory'; paths = @($inside | ForEach-Object { $_.FullName }) } 2
    }
}

# The executables that must be locked: what is installed, plus what actually runs.
function Get-Inventory {
    $paths = @{}
    Get-ChildItem -LiteralPath $OllamaDir -Recurse -File -Force -Filter '*.exe' |
        ForEach-Object { $paths[(Get-Key $_.FullName)] = (Get-LongPath $_.FullName) }

    $procs = @(Get-CimInstance Win32_Process)
    $wanted = @{}
    foreach ($p in $procs) { if ($p.Name -like 'ollama*') { $wanted[[int]$p.ProcessId] = $true } }
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
        ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique)
    foreach ($id in $listeners) { if ($id -gt 4) { $wanted[$id] = $true } }
    # Children (runners) of everything wanted, transitively.
    do {
        $added = $false
        foreach ($p in $procs) {
            if (-not $wanted.ContainsKey([int]$p.ProcessId) -and $wanted.ContainsKey([int]$p.ParentProcessId)) {
                $wanted[[int]$p.ProcessId] = $true; $added = $true
            }
        }
    } while ($added)

    $unknown = @()
    foreach ($p in $procs) {
        if (-not $wanted.ContainsKey([int]$p.ProcessId)) { continue }
        if ($p.ExecutablePath) { $paths[(Get-Key $p.ExecutablePath)] = (Get-LongPath $p.ExecutablePath) }
        else { $unknown += "pid $($p.ProcessId) ($($p.Name))" }
    }
    @{ paths = $paths; unknown = $unknown; listeners = $listeners }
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
    if (-not (Test-Any ($rule | Get-NetFirewallInterfaceFilter).InterfaceAlias)) { return 'interface restricted' }
    if (-not (Test-Any ($rule | Get-NetFirewallInterfaceTypeFilter).InterfaceType)) { return 'interface type restricted' }
    if (-not (Test-Any ($rule | Get-NetFirewallServiceFilter).Service)) { return 'service restricted' }
    $sec = $rule | Get-NetFirewallSecurityFilter
    foreach ($field in 'LocalUser', 'RemoteUser', 'RemoteMachine') {
        $value = "$($sec.$field)"
        if ($value -and $value -ne 'Any') { return "$field restricted" }
    }
    $program = ($rule | Get-NetFirewallApplicationFilter).Program
    if (-not $program -or $program -eq 'Any') { return 'no program' }
    $null
}

# The effective (ActiveStore) state. With -Generation only that Apply run's rules count.
function Get-Status([string]$Generation) {
    $inv = Get-Inventory
    $covered = @{}
    $gaps = @()
    foreach ($rule in @(Get-NetFirewallRule -PolicyStore ActiveStore -Group $Group -ErrorAction SilentlyContinue)) {
        if ($Generation -and -not $rule.Name.StartsWith("$RulePrefix$Generation-")) { continue }
        $gap = Get-RuleGap $rule
        if ($gap) { $gaps += "$($rule.Name): $gap"; continue }
        $covered[(Get-Key ($rule | Get-NetFirewallApplicationFilter).Program)] = $true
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

    $ok = ($inv.paths.Count -gt 0) -and ($uncovered.Count -eq 0) -and ($gaps.Count -eq 0) -and
          ($inv.unknown.Count -eq 0) -and ($profileProblems.Count -eq 0) -and ($service -eq 'Running') -and
          ($overrides.Count -eq 0) -and (-not $overrideError)
    @{
        ok = $ok; executables = $inv.paths.Count; uncovered = $uncovered; restricted_rules = $gaps
        unknown_processes = $inv.unknown; listeners_on_port = $inv.listeners; port = $Port
        profile_problems = $profileProblems; firewall_service = $service
        override_block_rules = $overrides; override_check_error = $overrideError
    }
}

switch ($Mode) {
    'Check' {
        Assert-NoReparsePoints
        $s = Get-Status
        Write-Result $s ($(if ($s.ok) { 0 } else { 1 }))
    }
    'Apply' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'Apply needs an elevated PowerShell' } 2 }
        Assert-NoReparsePoints
        $inv = Get-Inventory
        if ($inv.unknown.Count -gt 0) {
            Write-Result @{ ok = $false; error = 'cannot read the path of a running Ollama process'; unknown_processes = $inv.unknown } 2
        }
        if ($inv.paths.Count -eq 0) { Write-Result @{ ok = $false; error = 'no executables found' } 2 }
        $generation = [guid]::NewGuid().ToString('N').Substring(0, 12)
        $old = @(Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
        $i = 0
        try {
            foreach ($exe in $inv.paths.Values) {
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
            Write-Result @{ ok = $false; error = "creating rules failed; existing rules kept: $_"; kept_rules = $old.Count } 1
        }
        $new = Get-Status -Generation $generation
        if (-not $new.ok) {
            $new['error'] = 'new rules do not give a verified lock; old and new rules both kept'
            Write-Result $new 1
        }
        foreach ($name in $old) { Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue }
        $final = Get-Status
        $final['rules'] = $i
        $final['removed_old_rules'] = $old.Count
        Write-Result $final ($(if ($final.ok) { 0 } else { 1 }))
    }
    'Pull' {
        if (-not $Model) { Write-Result @{ ok = $false; error = '-Model is required' } 2 }
        Assert-NoReparsePoints
        $before = Get-Status
        if (-not $before.ok) {
            $before['ok'] = $false
            $before['error'] = 'the lock is not in place; run -Mode Apply first'
            Write-Result $before 1
        }
        $source = Join-Path $OllamaDir 'ollama.exe'
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { Write-Result @{ ok = $false; error = "not found: $source" } 2 }
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("kaliv-ollama-pull-" + [guid]::NewGuid().ToString('N'))
        $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
        $listener.Start(); $pullPort = $listener.LocalEndpoint.Port; $listener.Stop()
        $savedHost = $env:OLLAMA_HOST
        $serve = $null
        $pullExit = $null
        try {
            New-Item -ItemType Directory -Path $tmp | Out-Null
            $exe = Join-Path $tmp 'ollama.exe'
            Copy-Item -LiteralPath $source -Destination $exe
            $env:OLLAMA_HOST = "127.0.0.1:$pullPort"
            $serve = Start-Process -FilePath $exe -ArgumentList 'serve' -PassThru -WindowStyle Hidden
            $ready = $false
            for ($t = 0; $t -lt 60 -and -not $ready; $t++) {
                Start-Sleep -Milliseconds 500
                try { $c = [Net.Sockets.TcpClient]::new('127.0.0.1', $pullPort); $c.Close(); $ready = $true } catch { }
            }
            if (-not $ready) { throw 'temporary daemon did not start' }
            & $exe pull $Model
            $pullExit = $LASTEXITCODE
        } catch {
            $pullError = "$_"
        } finally {
            if ($serve) {
                $kids = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($serve.Id)")
                foreach ($k in $kids) { Stop-Process -Id $k.ProcessId -Force -ErrorAction SilentlyContinue }
                Stop-Process -Id $serve.Id -Force -ErrorAction SilentlyContinue
                $serve.WaitForExit(10000) | Out-Null
            }
            $env:OLLAMA_HOST = $savedHost
            Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
        }
        $after = Get-Status
        $after['pull_exit'] = $pullExit
        $after['temp_removed'] = -not (Test-Path -LiteralPath $tmp)
        if ($pullError) { $after['error'] = $pullError }
        $good = $after.ok -and ($pullExit -eq 0) -and $after.temp_removed -and -not $pullError
        $after['ok'] = $good
        Write-Result $after ($(if ($good) { 0 } else { 1 }))
    }
}
