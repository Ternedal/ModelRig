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
    Watch        One watchdog pass (run by the SYSTEM task): Check against
                 -EnvFile; if the lock is broken, re-Apply the installation;
                 then write attestation.json. Kaliv (KALIV_OLLAMA_EGRESS_LOCK=
                 required) sends nothing to Ollama unless that attestation is
                 fresh, locked, for its own port and writable only by SYSTEM and
                 Administrators. The watchdog never stops or kills a process:
                 refusal happens in Kaliv's admission, not by termination.
    InstallWatch Install the watchdog: a copy of this script in a directory only
                 SYSTEM and Administrators can change (ACL replaced, owner set,
                 verified), run as SYSTEM at startup and every minute.
    RemoveWatch  Remove the watchdog task and its directory.

  Apply, Watch, InstallWatch and RemoveWatch need an elevated PowerShell.
  Every mode prints one JSON line. Exit 0 = ok, 1 = not ok, 2 = refused/error.

.EXAMPLE
  .\scripts\ollama-egress-lock.ps1 -Mode Apply
  .\scripts\ollama-egress-lock.ps1 -Mode InstallWatch -EnvFile ..\ModelRig-appliance\modelrig.env
  .\scripts\ollama-egress-lock.ps1 -Mode Check -EnvFile ..\ModelRig-appliance\modelrig.env
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Apply', 'Check', 'Watch', 'InstallWatch', 'RemoveWatch')][string]$Mode,
    [string]$OllamaDir = (Join-Path $env:LOCALAPPDATA 'Programs\Ollama'),
    [string]$Group = 'Kaliv Ollama egress lock',
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$EnvFile,
    [switch]$Offline,
    [string]$TaskName = 'Kaliv Ollama egress watchdog',
    [string]$WatchDir = (Join-Path $env:ProgramData 'Kaliv\ollama-egress-lock'),
    # Test only: make Apply fail after this many new rules, to prove the old rules survive.
    [ValidateRange(0, 1000)][int]$FailAfterRules = 0
)
$ErrorActionPreference = 'Stop'
if ($FailAfterRules -gt 0 -and $Mode -ne 'Apply') {
    Write-Output (@{ ok = $false; mode = $Mode; error = '-FailAfterRules is a test parameter for Apply only' } | ConvertTo-Json -Compress)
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
    $m = [regex]::Match($url, '^http://(127\.0\.0\.1|localhost|\[::1\])(?::(\d{1,5}))?/?$')
    if (-not $m.Success) { return @{ error = "MODELRIG_OLLAMA_URL is not a loopback Ollama endpoint: $url"; url = $url } }
    $p = if ($m.Groups[2].Success) { [int]$m.Groups[2].Value } else { 80 }
    if ($p -lt 1 -or $p -gt 65535) { return @{ error = "MODELRIG_OLLAMA_URL has an invalid port: $url"; url = $url } }
    if ($script:Port -ne 0 -and $script:Port -ne $p) { return @{ error = "-Port $($script:Port) disagrees with MODELRIG_OLLAMA_URL ($url)"; url = $url } }
    $script:Port = $p
    $enforced = $values.ContainsKey('KALIV_OLLAMA_EGRESS_LOCK') -and ("$($values['KALIV_OLLAMA_EGRESS_LOCK'])".Trim().ToLowerInvariant() -eq 'required')
    @{ source = $EnvFile; url = $url; kaliv_enforces = $enforced }
}

# 8.3 short names (C:\Users\RUNNER~1\...) and long names must map to one key.
Add-Type -Namespace Kaliv -Name Path -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern uint GetLongPathName(string shortPath, System.Text.StringBuilder longPath, uint size);
'@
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

# The executables that must be locked: what is installed, plus what actually runs.
function Get-Inventory {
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
    Get-ChildItem -LiteralPath $OllamaDir -Recurse -File -Force -Filter '*.exe' |
        ForEach-Object { & $add $_.FullName $_.FullName }

    $procs = @(Get-CimInstance Win32_Process)
    $byId = @{}
    foreach ($p in $procs) { $byId[[int]$p.ProcessId] = $p }
    $wanted = @{}
    foreach ($p in $procs) { if ($p.Name -like 'ollama*') { $wanted[[int]$p.ProcessId] = $true } }
    $listen = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $script:Port })
    foreach ($c in $listen) {
        $id = [int]$c.OwningProcess
        if (-not $byId.ContainsKey($id)) { $script:inventoryUnknown += "listener pid $id (not in the process snapshot)" }
        elseif ($id -gt 4) { $wanted[$id] = $true }
    }
    do {
        $added = $false
        foreach ($p in $procs) {
            if (-not $wanted.ContainsKey([int]$p.ProcessId) -and $wanted.ContainsKey([int]$p.ParentProcessId)) {
                $wanted[[int]$p.ProcessId] = $true; $added = $true
            }
        }
    } while ($added)
    foreach ($id in @($wanted.Keys)) {
        $p = $byId[$id]
        if ($p.ExecutablePath) { & $add $p.ExecutablePath "pid $id ($($p.Name))" }
        else { $script:inventoryUnknown += "pid $id ($($p.Name)) (path not readable)" }
    }
    @{ paths = $paths; unknown = $script:inventoryUnknown; listen = $listen; byId = $byId; pids = @($wanted.Keys) }
}

# Runtime: exactly the expected daemon listens on the port, on loopback only.
function Get-RuntimeProblems($inv) {
    $problems = @()
    $expected = Get-LongPath (Join-Path $OllamaDir 'ollama.exe')
    if (-not $expected -or -not (Test-Path -LiteralPath $expected -PathType Leaf)) {
        return @("expected daemon not found: $(Join-Path $OllamaDir 'ollama.exe')")
    }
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
    $runtime = @(if (-not $InstallationOnly) { Get-RuntimeProblems $inv })
    @{
        ok = $installOk -and ($runtime.Count -eq 0)
        scope = $(if ($InstallationOnly) { 'installation only (offline; not a release-gate result)' } else { 'installation and running daemon' })
        installation_locked = $installOk; runtime_problems = [object[]]$runtime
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
    $missing = @($targets | Where-Object { @($new.uncovered) -contains $_ })
    $newOk = ($missing.Count -eq 0) -and (@($new.restricted_rules).Count -eq 0) -and (@($new.profile_problems).Count -eq 0) -and
             ($new.firewall_service -eq 'Running') -and (@($new.override_block_rules).Count -eq 0) -and (-not $new.override_check_error) -and
             (@($new.unknown_processes).Count -eq 0)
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

# Replace the directory's ACL entirely (no inherited or stale explicit ACEs survive):
# owner Administrators; SYSTEM and Administrators full control; Users read and execute.
function Protect-WatchDir {
    $parent = Split-Path -Parent $WatchDir
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $hit = Find-ReparsePoint $parent
    if ($hit) { return "reparse point above the watchdog directory: $hit" }
    if (Test-Path -LiteralPath $WatchDir) {
        $hit = Find-ReparsePoint $WatchDir
        if ($hit) { return "reparse point: $hit" }
        if (-not (Test-Path -LiteralPath $WatchDir -PathType Container)) { return "not a directory: $WatchDir" }
    } else {
        New-Item -ItemType Directory -Path $WatchDir | Out-Null
    }
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]'S-1-5-32-544')
    $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    $none = [Security.AccessControl.PropagationFlags]::None
    foreach ($entry in @(@('S-1-5-18', 'FullControl'), @('S-1-5-32-544', 'FullControl'), @('S-1-5-32-545', 'ReadAndExecute'))) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
            [Security.Principal.SecurityIdentifier]$entry[0], [Security.AccessControl.FileSystemRights]$entry[1], $inherit, $none, 'Allow')))
    }
    Set-Acl -LiteralPath $WatchDir -AclObject $acl
    # Files already in the directory keep their own ACEs: remove them, they are rewritten.
    Get-ChildItem -LiteralPath $WatchDir -Force | Remove-Item -Recurse -Force
    Get-ProtectionProblem $WatchDir
}

# Write $text to $name inside the protected directory, replacing it in one rename.
function Write-Protected([string]$name, [string]$text) {
    $target = Join-Path $WatchDir $name
    $temp = Join-Path $WatchDir ".$name.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($temp, $text, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $temp -Destination $target -Force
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
        $errors = @()
        $dirProblem = Get-ProtectionProblem $WatchDir
        if ($dirProblem) {
            # Nothing written here could be trusted; Kaliv's own ACL check refuses a stale or
            # tampered attestation anyway. Report and write nothing.
            Write-Result @{ ok = $false; state = 'watchdog-directory-unprotected'; error = $dirProblem } 1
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
                }
            }
        }
        $locked = ($state -eq 'locked' -or $state -eq 'locked-idle')
        $at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        $attestation = [ordered]@{
            schema = 'kaliv-ollama-egress-attestation/v1'; locked = $locked; state = $state; checked_at = $at
            port = $script:Port; endpoint = $endpoint.url; kaliv_enforces = [bool]$endpoint.kaliv_enforces; ollama_dir = $OllamaDir
            action = $action; errors = [object[]]$errors
            runtime_problems = $(if ($s) { [object[]]@($s.runtime_problems) } else { @() })
            uncovered = $(if ($s) { [object[]]@($s.uncovered) } else { @() })
            restricted_rules = $(if ($s) { [object[]]@($s.restricted_rules) } else { @() })
            profile_problems = $(if ($s) { [object[]]@($s.profile_problems) } else { @() })
        }
        $line = $attestation | ConvertTo-Json -Compress -Depth 5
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
        if (-not $EnvFile -or -not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { Write-Result @{ ok = $false; error = 'InstallWatch needs an existing -EnvFile' } 2 }
        $envPath = (Resolve-Path -LiteralPath $EnvFile).Path
        $ollamaPath = Get-LongPath $OllamaDir
        if (-not $ollamaPath -or -not (Test-Path -LiteralPath $ollamaPath -PathType Container)) { Write-Result @{ ok = $false; error = "Ollama directory not found: $OllamaDir" } 2 }
        # The task runs as SYSTEM, so what it runs must not be writable by users.
        $problem = Protect-WatchDir
        if ($problem) { Write-Result @{ ok = $false; error = "watchdog directory not protected: $problem" } 2 }
        Copy-Item -LiteralPath $PSCommandPath -Destination (Join-Path $WatchDir 'ollama-egress-lock.ps1') -Force
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Read-KalivEnvFile.ps1') -Destination (Join-Path $WatchDir 'Read-KalivEnvFile.ps1') -Force
        foreach ($f in 'ollama-egress-lock.ps1', 'Read-KalivEnvFile.ps1') {
            $problem = Get-ProtectionProblem (Join-Path $WatchDir $f)
            if ($problem) { Write-Result @{ ok = $false; error = "${f}: $problem" } 2 }
        }
        $scriptCopy = Join-Path $WatchDir 'ollama-egress-lock.ps1'
        $arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptCopy`" -Mode Watch -EnvFile `"$envPath`" -OllamaDir `"$ollamaPath`" -Group `"$Group`" -WatchDir `"$WatchDir`""
        $taskAction = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $arguments
        $triggers = @(
            (New-ScheduledTaskTrigger -AtStartup),
            (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1))
        )
        $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $TaskName -Action $taskAction -Trigger $triggers -Principal $principal -Settings $settings -Force | Out-Null
        Start-ScheduledTask -TaskName $TaskName
        Write-Result @{ ok = $true; task = $TaskName; watch_dir = $WatchDir; env_file = $envPath; ollama_dir = $ollamaPath } 0
    }
    'RemoveWatch' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'RemoveWatch needs an elevated PowerShell' } 2 }
        $errors = @()
        try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch { if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { $errors += "task: $_" } }
        try { if (Test-Path -LiteralPath $WatchDir) { Remove-Item -LiteralPath $WatchDir -Recurse -Force -ErrorAction Stop } } catch { $errors += "directory: $_" }
        $gone = (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) -and -not (Test-Path -LiteralPath $WatchDir)
        Write-Result @{ ok = $gone; task = $TaskName; errors = [object[]]$errors } ($(if ($gone) { 0 } else { 1 }))
    }
}
