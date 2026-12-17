# DevApplianceLauncher.ps1 -- which process a dev-appliance state file may stop, and how.
#
# Dot-sourced by start-dev-appliance.ps1, and by tests/dev_appliance_launcher_windows.ps1, which
# runs these functions against harmless dummy launchers on a Windows runner (review 6391710635
# on #2621). Nothing here runs on its own.
#
# A PID from a state file names a process only while a native handle to that process is open:
# Windows does not reuse a PID while any handle to the process object is open. So every check
# and the stop happen through one OpenProcess handle, opened before the first check and closed
# only after the stop has been waited for (the caller closes it in finally). A .NET Process
# object is not such a handle: it opens short-lived ones per property (review 6391710635).

if (-not ('ModelRig.DevLauncherHandle' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace ModelRig {
    public sealed class DevLauncherHandle : IDisposable {
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, int processId);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetProcessTimes(IntPtr handle, out long creation, out long exit, out long kernel, out long user);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool QueryFullProcessImageNameW(IntPtr handle, int flags, StringBuilder name, ref int size);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);

        const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
        const uint SYNCHRONIZE = 0x00100000;
        const uint WAIT_OBJECT_0 = 0;
        const uint WAIT_TIMEOUT = 0x102;

        IntPtr handle;
        int processId;
        int openError;

        DevLauncherHandle() { }

        public static DevLauncherHandle Open(int processId) {
            DevLauncherHandle result = new DevLauncherHandle();
            result.processId = processId;
            result.handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, false, processId);
            if (result.handle == IntPtr.Zero) { result.openError = Marshal.GetLastWin32Error(); }
            return result;
        }

        public int ProcessId { get { return processId; } }
        public int OpenError { get { return openError; } }
        public bool IsOpen { get { return handle != IntPtr.Zero; } }

        void RequireOpen() {
            if (handle == IntPtr.Zero) { throw new InvalidOperationException("no process handle"); }
        }

        public long CreationTicksUtc() {
            RequireOpen();
            long creation, exit, kernel, user;
            if (!GetProcessTimes(handle, out creation, out exit, out kernel, out user)) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            return DateTime.FromFileTimeUtc(creation).Ticks;
        }

        public string ImagePath() {
            RequireOpen();
            StringBuilder name = new StringBuilder(32768);
            int size = name.Capacity;
            if (!QueryFullProcessImageNameW(handle, 0, name, ref size)) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            return name.ToString(0, size);
        }

        public bool WaitForExit(int milliseconds) {
            RequireOpen();
            uint result = WaitForSingleObject(handle, (uint)milliseconds);
            if (result == WAIT_OBJECT_0) { return true; }
            if (result == WAIT_TIMEOUT) { return false; }
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        public bool HasExited() { return WaitForExit(0); }

        public void Dispose() {
            if (handle != IntPtr.Zero) {
                CloseHandle(handle);
                handle = IntPtr.Zero;
            }
        }
    }
}
'@
}

# The only command lines a launcher of start-dev-appliance.ps1 can have: Start-Process runs
# cmd.exe with /k and the quoted .cmd path. Compared whole and case-insensitively, never as a
# pattern or a substring (review 6391484491: a looser pattern let
# `cmd.exe /k echo C:\x\cmd.exe /k "<target>"` through).
$launcherCommandForms = @('"{0}" /k "{1}"', '{0} /k "{1}"')
$cmdExe = if ($env:ComSpec) { $env:ComSpec } else { Join-Path $env:SystemRoot "System32\cmd.exe" }
$launcherExeNames = @($cmdExe, "cmd.exe", "cmd")

function Test-LauncherCommandLine {
    param([string]$CommandLine, [string]$Target)
    foreach ($form in $launcherCommandForms) {
        foreach ($exe in $launcherExeNames) {
            if ($CommandLine.Trim() -ieq [string]::Format($form, $exe, $Target)) { return $true }
        }
    }
    return $false
}

function Get-OpenFailureVerdict {
    # OpenProcess failed. Only ERROR_INVALID_PARAMETER (87) says there is no process with that
    # PID; anything else (access denied, ...) leaves it open whether the launcher still runs
    # (review 6391710635: a lookup failure is not proof of absence).
    param([int]$ErrorCode)
    if ($ErrorCode -eq 87) { return "gone" }
    return "unresolved"
}

function Get-LauncherIdentity {
    # What the state file records for a launcher just started: its exact command line and its
    # creation time in UTC ticks, both read while one handle holds the PID, and only if the
    # command line is the launcher form for -Target. Otherwise $null: the state file then has no
    # identity for it, and -Stop refuses that PID (fails closed) instead of trusting it. Ticks as
    # a string of digits: ConvertFrom-Json in PowerShell 7 turns ISO strings into DateTimes.
    param([int]$ProcessId, [string]$Target)
    $handle = [ModelRig.DevLauncherHandle]::Open($ProcessId)
    try {
        if (-not $handle.IsOpen) { return $null }
        $ticks = [string]$handle.CreationTicksUtc()
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
        if ($null -eq $proc -or -not $proc.CommandLine) { return $null }
        $line = [string]$proc.CommandLine
        if (-not (Test-LauncherCommandLine -CommandLine $line -Target $Target)) { return $null }
        if ($handle.ImagePath() -ine $cmdExe) { return $null }
        if ($handle.HasExited()) { return $null }
        return @{ command_line = $line; created = $ticks }
    } catch {
        return $null
    } finally {
        $handle.Dispose()
    }
}

function Resolve-DevLauncher {
    # Whether a PID from a state file is still the very launcher that file recorded
    # (reviews 6390409546, 6390662329, 6391484491, 6391710635 on #2621). Returns a verdict and,
    # only for "verified", the open handle, which the CALLER stops through and disposes:
    # - "gone":       OpenProcess says there is no such process, or the process under the handle
    #                 has exited or is not cmd.exe, so it is not a launcher;
    # - "verified":   under one open handle: its command line is exactly one of the launcher
    #                 forms for <dir>\<leaf> and exactly the recorded one, its image is
    #                 %ComSpec%, and its creation time is the recorded one to the tick;
    # - "unresolved": anything else -- a live cmd.exe not proven to be it, a handle that could
    #                 not be opened for another reason, a check that threw. Never stopped,
    #                 never forgotten.
    param([int]$ProcessId, [string]$RuntimeDir, [string]$Leaf, [string]$CommandLine, [string]$Created)
    if ($ProcessId -le 0) { return @{ verdict = "gone"; handle = $null } }
    $handle = [ModelRig.DevLauncherHandle]::Open($ProcessId)
    $handOver = $false
    try {
        if (-not $handle.IsOpen) { return @{ verdict = (Get-OpenFailureVerdict -ErrorCode $handle.OpenError); handle = $null } }
        if ($handle.HasExited()) { return @{ verdict = "gone"; handle = $null } }
        $image = $handle.ImagePath()
        if ((Split-Path -Leaf $image) -ine "cmd.exe") { return @{ verdict = "gone"; handle = $null } }
        $unresolved = @{ verdict = "unresolved"; handle = $null }
        if ($image -ine $cmdExe) { return $unresolved }
        if (-not $CommandLine -or -not $Created) { return $unresolved }
        if (-not (Test-LauncherCommandLine -CommandLine $CommandLine -Target (Join-Path $RuntimeDir $Leaf))) { return $unresolved }
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
        if ($null -eq $proc -or [string]$proc.CommandLine -cne $CommandLine) { return $unresolved }
        $recordedTicks = [long]0
        if (-not [long]::TryParse($Created, [ref]$recordedTicks)) { return $unresolved }
        if ($handle.CreationTicksUtc() -ne $recordedTicks) { return $unresolved }
        $handOver = $true
        return @{ verdict = "verified"; handle = $handle }
    } catch {
        return @{ verdict = "unresolved"; handle = $null }
    } finally {
        if (-not $handOver) { $handle.Dispose() }
    }
}

function Stop-DevLauncher {
    # The verified launcher and what it started (/T), while the caller's handle still holds its
    # PID, so taskkill's PID is that process. Checked after: taskkill's exit code, and the
    # process under the same handle having exited.
    param([ModelRig.DevLauncherHandle]$Launcher)
    # Local to this function: under Windows PowerShell 5.1 with the caller's "Stop", taskkill's
    # stderr (e.g. "process not found") throws NativeCommandError even redirected, and the
    # exit code below would never be read (found by the Windows test on 5.1).
    $ErrorActionPreference = "Continue"
    $processId = $Launcher.ProcessId
    & taskkill.exe /PID $processId /T /F 2>$null | Out-Null
    $code = $LASTEXITCODE
    $exited = $Launcher.WaitForExit(5000)
    if ($code -ne 0 -or -not $exited) {
        Write-Host "  Kunne IKKE stoppe launcher pid $processId (taskkill exit $code, afsluttet: $exited)." -ForegroundColor Red
        return $false
    }
    return $true
}

function Test-LauncherStateShape {
    # The shape start-dev-appliance.ps1 has always written (the legacy in-checkout state
    # included): backend_pid and worker_pid positive integers, visionrig_pid present and either
    # null (-SkipVisionRig) or a positive integer. Anything else -- {}, a missing or null
    # backend/worker PID, a PID as a string -- is not a state this script wrote, so nothing can
    # be concluded from it (review 6392067166: {} was a false stop success).
    param($State)
    if ($null -eq $State -or $State -isnot [System.Management.Automation.PSCustomObject]) { return $false }
    foreach ($role in "backend", "worker", "visionrig") {
        $property = $State.PSObject.Properties["${role}_pid"]
        if ($null -eq $property) { return $false }
        $value = $property.Value
        if ($null -eq $value -and $role -eq "visionrig") { continue }
        if (-not ($value -is [int] -or $value -is [long])) { return $false }
        if ($value -le 0 -or $value -gt [int]::MaxValue) { return $false }
    }
    return $true
}

function Stop-RecordedLaunchers {
    # Every launcher recorded in <dir>\state.json for each of -Directories. Returns $false if one
    # this appliance may have started is still there: one that could not be stopped, a live
    # cmd.exe under a recorded PID that is not proven to be it, or an unreadable state file. That
    # state file is then kept, so the caller fails instead of starting something over it.
    param([string[]]$Directories)
    $allStopped = $true
    foreach ($dir in $Directories) {
        $candidate = Join-Path $dir "state.json"
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $keep = $false
        try {
            $state = Get-Content -LiteralPath $candidate -Raw | ConvertFrom-Json
            if (-not (Test-LauncherStateShape -State $state)) { throw "state.json har ikke den form, start-dev-appliance.ps1 skriver" }
            foreach ($role in "backend", "worker", "visionrig") {
                $pidProperty = $state.PSObject.Properties["${role}_pid"]
                if ($null -eq $pidProperty.Value) { continue }
                $processId = [int]$pidProperty.Value
                $lineProperty = $state.PSObject.Properties["${role}_command_line"]
                $createdProperty = $state.PSObject.Properties["${role}_created"]
                $line = if ($null -ne $lineProperty) { [string]$lineProperty.Value } else { "" }
                $created = if ($null -ne $createdProperty) { [string]$createdProperty.Value } else { "" }
                $found = Resolve-DevLauncher -ProcessId $processId -RuntimeDir $dir -Leaf "$role.cmd" -CommandLine $line -Created $created
                try {
                    if ($found.verdict -eq "verified") {
                        if (-not (Stop-DevLauncher -Launcher $found.handle)) { $keep = $true }
                    } elseif ($found.verdict -eq "gone") {
                        Write-Host "  pid $processId (${role}) koerer ikke laengere som launcher." -ForegroundColor DarkGray
                    } else {
                        $keep = $true
                        Write-Host "  pid $processId (${role} i $candidate) kan ikke bevises at vaere launcheren; den stoppes ikke." -ForegroundColor Red
                    }
                } finally {
                    if ($null -ne $found.handle) { $found.handle.Dispose() }
                }
            }
        } catch {
            $keep = $true
            Write-Host "  Kunne ikke laese eller behandle $candidate ($($_.Exception.Message)); intet mere derfra stoppes." -ForegroundColor Red
        }
        if ($keep) {
            $allStopped = $false
            Write-Host "  $candidate bevares. Luk launcher-vinduet selv, og slet filen, naar intet fra den koerer." -ForegroundColor Yellow
        } else {
            Remove-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue
        }
    }
    return $allStopped
}
