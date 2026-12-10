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
    Apply  Inventory the Ollama executables (installation directory plus every
           running Ollama process and the process listening on -Port, with its
           descendants) and give each one an outbound block rule. Fail closed:
           new rules are created and verified BEFORE the old ones are removed;
           on any error the old rules stay. Needs an elevated PowerShell.
    Check  Runtime check (the release gate): the installation is locked (see
           below) AND exactly the expected daemon (<OllamaDir>\ollama.exe)
           listens on -Port, on loopback only. Exit 0 = locked and running.
           -Offline checks the installation only and says so in the output.
    Pull   Download a model from the Ollama registry WITHOUT any Ollama
           process: PowerShell fetches the manifest and blobs, verifies every
           blob's SHA-256 and size, and writes them atomically into the models
           directory. Cloud-tagged names are refused. No inference server runs.

  "Installation locked" means, in the effective policy (ActiveStore): every
  inventoried executable is covered by an unrestricted block rule; no rule in
  the group is restricted in any filter; every firewall profile is on and
  honours local rules; the firewall service runs; no enabled outbound allow
  rule overrides block rules; no inventoried path has a reparse point.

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
    [switch]$Offline,
    [string]$Model,
    [string]$ModelsDir = $(if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $HOME '.ollama\models' }),
    [string]$Registry = 'https://registry.ollama.ai'
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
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

function Assert-InstallDir {
    if (-not (Test-Path -LiteralPath $OllamaDir -PathType Container)) {
        Write-Result @{ ok = $false; error = "Ollama directory not found: $OllamaDir" } 2
    }
    $hit = Find-ReparsePoint $OllamaDir
    if ($hit) { Write-Result @{ ok = $false; error = "reparse point in the Ollama path: $hit" } 2 }
    $inside = @(Get-ChildItem -LiteralPath $OllamaDir -Recurse -Force -Attributes ReparsePoint -ErrorAction Stop)
    if ($inside.Count -gt 0) {
        Write-Result @{ ok = $false; error = 'reparse point inside the Ollama directory'; paths = @($inside | ForEach-Object { $_.FullName }) } 2
    }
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
    $listen = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $Port })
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
    @{ paths = $paths; unknown = $script:inventoryUnknown; listen = $listen; byId = $byId }
}

# Runtime: exactly the expected daemon listens on -Port, on loopback only.
function Get-RuntimeProblems($inv) {
    $problems = @()
    $expected = Get-LongPath (Join-Path $OllamaDir 'ollama.exe')
    if (-not $expected -or -not (Test-Path -LiteralPath $expected -PathType Leaf)) {
        return @("expected daemon not found: $(Join-Path $OllamaDir 'ollama.exe')")
    }
    if ($inv.listen.Count -eq 0) { return @("no daemon is listening on port $Port") }
    foreach ($c in $inv.listen) {
        if (@('127.0.0.1', '::1') -notcontains "$($c.LocalAddress)") {
            $problems += "listening on a non-loopback address: $($c.LocalAddress)"
        }
        $p = $inv.byId[[int]$c.OwningProcess]
        $path = if ($p -and $p.ExecutablePath) { Get-LongPath $p.ExecutablePath } else { $null }
        if (-not $path -or $path -ne $expected) {
            $problems += "port $Port is held by pid $($c.OwningProcess) ($path), not $expected"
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
        executables = $inv.paths.Count; uncovered = $uncovered; restricted_rules = $gaps
        unknown_processes = $inv.unknown; port = $Port
        profile_problems = $profileProblems; firewall_service = $service
        override_block_rules = $overrides; override_check_error = $overrideError
    }
}

function Invoke-Pull {
    if (-not $Model) { Write-Result @{ ok = $false; error = '-Model is required' } 2 }
    $m = [regex]::Match($Model, '^(?:(?<ns>[a-z0-9][a-z0-9._-]{0,63})/)?(?<name>[a-z0-9][a-z0-9._-]{0,127})(?::(?<tag>[A-Za-z0-9][A-Za-z0-9._-]{0,127}))?$')
    if (-not $m.Success) { Write-Result @{ ok = $false; error = 'not a model name (namespace/name:tag)' } 2 }
    $ns = if ($m.Groups['ns'].Success) { $m.Groups['ns'].Value } else { 'library' }
    $name = $m.Groups['name'].Value
    $tag = if ($m.Groups['tag'].Success) { $m.Groups['tag'].Value } else { 'latest' }
    # Same rule as the worker's is_cloud_tagged (#2546 local-model proof).
    $lowTag = $tag.ToLowerInvariant()
    if ($lowTag -eq 'cloud' -or $lowTag.EndsWith('-cloud') -or $name.ToLowerInvariant().EndsWith('-cloud')) {
        Write-Result @{ ok = $false; error = 'cloud-tagged models are not pulled' } 2
    }
    if ($Registry -ne 'https://registry.ollama.ai' -and $Registry -notmatch '^http://127\.0\.0\.1:\d{1,5}$') {
        Write-Result @{ ok = $false; error = 'registry must be https://registry.ollama.ai (or a loopback test registry)' } 2
    }
    $blobDir = Join-Path $ModelsDir 'blobs'
    $manifestDir = Join-Path $ModelsDir (Join-Path 'manifests\registry.ollama.ai' (Join-Path $ns $name))
    New-Item -ItemType Directory -Force -Path $blobDir, $manifestDir | Out-Null
    $partials = @()
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri "$Registry/v2/$ns/$name/manifests/$tag" `
            -Headers @{ Accept = 'application/vnd.docker.distribution.manifest.v2+json' }
        $raw = $resp.RawContentStream.ToArray()
        $manifest = [Text.Encoding]::UTF8.GetString($raw) | ConvertFrom-Json
        $blobs = @($manifest.config) + @($manifest.layers)
        if ($manifest.schemaVersion -ne 2 -or $blobs.Count -lt 2) { throw 'unexpected manifest shape' }
        $bytes = 0
        foreach ($b in $blobs) {
            if ("$($b.digest)" -notmatch '^sha256:([0-9a-f]{64})$') { throw "bad digest: $($b.digest)" }
            $hex = $Matches[1]
            $size = [int64]$b.size
            if ($size -lt 0) { throw "bad size for $hex" }
            $target = Join-Path $blobDir "sha256-$hex"
            if ((Test-Path -LiteralPath $target) -and ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ieq $hex)) { continue }
            $part = "$target.partial-$([guid]::NewGuid().ToString('N'))"
            $partials += $part
            Invoke-WebRequest -UseBasicParsing -Uri "$Registry/v2/$ns/$name/blobs/sha256:$hex" -OutFile $part
            $got = (Get-Item -LiteralPath $part).Length
            if ($got -ne $size) { throw "size mismatch for $hex ($got != $size)" }
            if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ine $hex) { throw "digest mismatch for $hex" }
            Move-Item -LiteralPath $part -Destination $target -Force
            $bytes += $size
        }
        $manifestPath = Join-Path $manifestDir $tag
        $part = "$manifestPath.partial-$([guid]::NewGuid().ToString('N'))"
        $partials += $part
        [IO.File]::WriteAllBytes($part, $raw)
        Move-Item -LiteralPath $part -Destination $manifestPath -Force
        Write-Result @{ ok = $true; model = "$ns/$name`:$tag"; blobs = $blobs.Count; downloaded_bytes = $bytes; manifest = $manifestPath } 0
    } catch {
        $err = "$_"
        foreach ($p in $partials) { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
        $left = @($partials | Where-Object { Test-Path -LiteralPath $_ })
        Write-Result @{ ok = $false; error = $err; partial_files_left = $left } 1
    }
}

switch ($Mode) {
    'Check' {
        Assert-InstallDir
        $s = Get-Status -InstallationOnly:$Offline
        Write-Result $s ($(if ($s.ok) { 0 } else { 1 }))
    }
    'Apply' {
        if (-not (Test-Elevated)) { Write-Result @{ ok = $false; error = 'Apply needs an elevated PowerShell' } 2 }
        Assert-InstallDir
        $inv = Get-Inventory
        if ($inv.unknown.Count -gt 0) {
            Write-Result @{ ok = $false; error = 'an Ollama process cannot be resolved to a safe path'; unknown_processes = $inv.unknown } 2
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
        $new = Get-Status -Generation $generation -InstallationOnly
        if (-not $new.ok) {
            $new['error'] = 'new rules do not give a verified lock; old and new rules both kept'
            Write-Result $new 1
        }
        foreach ($name in $old) { Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue }
        # Apply verifies the installation; the daemon may legitimately be stopped
        # while rules are written. Run Check for the runtime (release-gate) result.
        $final = Get-Status -InstallationOnly
        $final['rules'] = $i
        $final['removed_old_rules'] = $old.Count
        Write-Result $final ($(if ($final.ok) { 0 } else { 1 }))
    }
    'Pull' { Invoke-Pull }
}
