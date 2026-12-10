<#
.SYNOPSIS
  Keep the Ollama daemon off the network (#2545, decision F option A).

.DESCRIPTION
  A local Ollama daemon also serves Ollama Cloud models by forwarding the prompt
  upstream. Kaliv proves a model local before it sends a conversation
  (docs/security/LOCAL_MODEL_PROOF.md), but a model name can be rebound between
  the proof and the request. This closes that whole class independently of
  Ollama's metadata: Windows Firewall blocks every Ollama executable from every
  address except loopback, so a cloud model cannot reach its upstream at all.
  Kaliv talks to Ollama on 127.0.0.1 and is unaffected.

  Modes:
    Apply  (Re)create one outbound block rule per Ollama executable. Idempotent.
    Check  Verify every Ollama executable is covered by an enabled block rule
           for all non-loopback addresses. Exit 0 = locked, 1 = not locked.
    Open   Maintenance: disable the rules (e.g. to pull a model). Do NOT use
           Kaliv while open.
    Close  Re-enable the rules after maintenance.

  Apply, Open and Close need an elevated PowerShell. Check does not.
  Every mode prints one JSON line with the result.

.EXAMPLE
  .\scripts\ollama-egress-lock.ps1 -Mode Apply
  .\scripts\ollama-egress-lock.ps1 -Mode Check
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Apply', 'Check', 'Open', 'Close')][string]$Mode,
    [string]$OllamaDir = (Join-Path $env:LOCALAPPDATA 'Programs\Ollama'),
    [string]$Group = 'Kaliv Ollama egress lock'
)
$ErrorActionPreference = 'Stop'

# Every address except loopback (127.0.0.0/8 and ::1). Windows Firewall: a block
# rule wins over any allow rule, so nothing else can reopen these addresses.
$NonLoopback = @(
    '0.0.0.0-126.255.255.255',
    '128.0.0.0-255.255.255.255',
    '::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'
)

function Write-Result([hashtable]$value, [int]$code) {
    $value['mode'] = $Mode
    $value['group'] = $Group
    Write-Output ($value | ConvertTo-Json -Compress -Depth 4)
    exit $code
}

function Get-OllamaExecutables {
    if (-not (Test-Path -LiteralPath $OllamaDir -PathType Container)) {
        Write-Result @{ ok = $false; error = "Ollama directory not found: $OllamaDir" } 2
    }
    @(Get-ChildItem -LiteralPath $OllamaDir -Recurse -File -Filter '*.exe' |
        ForEach-Object { $_.FullName } | Sort-Object -Unique)
}

function Get-LockRules {
    @(Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue)
}

switch ($Mode) {
    'Apply' {
        $exes = Get-OllamaExecutables
        if ($exes.Count -eq 0) { Write-Result @{ ok = $false; error = 'no executables found' } 2 }
        Get-LockRules | Remove-NetFirewallRule
        foreach ($exe in $exes) {
            New-NetFirewallRule -DisplayName ("Kaliv: Ollama loopback only ({0})" -f [IO.Path]::GetFileName($exe)) `
                -Group $Group -Direction Outbound -Action Block -Program $exe `
                -RemoteAddress $NonLoopback -Profile Any -Enabled True | Out-Null
        }
        Write-Result @{ ok = $true; rules = $exes.Count; executables = $exes } 0
    }
    'Check' {
        $exes = Get-OllamaExecutables
        $covered = @{}
        foreach ($rule in Get-LockRules) {
            if ($rule.Enabled -ne 'True' -or $rule.Action -ne 'Block' -or $rule.Direction -ne 'Outbound') { continue }
            $remote = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress)
            # Compared case-insensitively: Windows may echo addresses in another case.
            $missing = @($NonLoopback | Where-Object { $want = $_; -not ($remote | Where-Object { $_ -ieq $want }) })
            if ($missing.Count -gt 0) { continue }
            $program = ($rule | Get-NetFirewallApplicationFilter).Program
            if ($program) { $covered[$program.ToLowerInvariant()] = $true }
        }
        $uncovered = @($exes | Where-Object { -not $covered.ContainsKey($_.ToLowerInvariant()) })
        # A rule does nothing in a profile where the firewall is switched off.
        $profilesOff = @(Get-NetFirewallProfile | Where-Object { $_.Enabled -ne 'True' } | ForEach-Object { $_.Name })
        $ok = ($exes.Count -gt 0) -and ($uncovered.Count -eq 0) -and ($profilesOff.Count -eq 0)
        Write-Result @{ ok = $ok; executables = $exes.Count; uncovered = $uncovered; firewall_profiles_off = $profilesOff } ($(if ($ok) { 0 } else { 1 }))
    }
    'Open' {
        $rules = Get-LockRules
        if ($rules.Count -eq 0) { Write-Result @{ ok = $false; error = 'no lock rules; run -Mode Apply' } 2 }
        $rules | Disable-NetFirewallRule
        Write-Result @{ ok = $true; warning = 'Ollama can reach the network. Do not use Kaliv until -Mode Close.' } 0
    }
    'Close' {
        $rules = Get-LockRules
        if ($rules.Count -eq 0) { Write-Result @{ ok = $false; error = 'no lock rules; run -Mode Apply' } 2 }
        $rules | Enable-NetFirewallRule
        Write-Result @{ ok = $true; rules = $rules.Count } 0
    }
}
