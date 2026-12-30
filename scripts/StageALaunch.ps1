# What one Stage A start has started, and the cleanup after it when it fails.
# Dot-sourced by stage-a-phone-test.ps1.
#
# The state file is written only when both processes are up. A start that fails
# before that leaves nothing in it to stop, and the worker stayed behind on 8099
# (the 2.0.23 rig day). So the start keeps its processes in a Windows job from the
# moment each console is created: the console is created suspended, put in the job
# and only then set going. Whatever it starts is in the job too, also when a
# launcher in between has ended, and no other run's process can be in it.
#
# The job has no kill-on-close: when a start succeeds and this script ends, the
# processes run on.

if (-not ('Kaliv.StageALaunch' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace Kaliv {
    public sealed class StageALaunch : IDisposable {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct StartupInfo {
            public int cb; public string reserved, desktop, title;
            public int x, y, xSize, ySize, xChars, yChars, fill, flags;
            public short show, reserved2Size; public IntPtr reserved2, stdIn, stdOut, stdErr;
        }
        [StructLayout(LayoutKind.Sequential)]
        struct ProcessInformation { public IntPtr process, thread; public int processId, threadId; }
        [StructLayout(LayoutKind.Sequential)]
        struct BasicLimits {
            public long processTime, jobTime; public uint flags;
            public UIntPtr minSet, maxSet; public uint activeProcesses;
            public UIntPtr affinity; public uint priority, scheduling;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateJobObjectW(IntPtr security, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetInformationJobObject(IntPtr job, int kind, ref BasicLimits info, int size);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool QueryInformationJobObject(IntPtr job, int kind, IntPtr info, int size, IntPtr returned);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateProcessW(string application, StringBuilder command, IntPtr processSecurity,
            IntPtr threadSecurity, bool inherit, uint flags, IntPtr environment, string directory,
            ref StartupInfo startup, out ProcessInformation created);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern uint ResumeThread(IntPtr thread);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool TerminateProcess(IntPtr process, uint code);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool TerminateJobObject(IntPtr job, uint code);
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr handle);

        const int MoreData = 234;
        const uint Suspended = 0x4, NewConsole = 0x10, ActiveProcessLimit = 0x8;
        IntPtr job;
        // The open handles keep Windows from giving a console's id to another process.
        readonly Dictionary<int, IntPtr> consoles = new Dictionary<int, IntPtr>();

        static Win32Exception Error() { return new Win32Exception(Marshal.GetLastWin32Error()); }

        public StageALaunch() {
            job = CreateJobObjectW(IntPtr.Zero, null);
            if (job == IntPtr.Zero) throw Error();
        }

        public int Start(string command, string directory) {
            StartupInfo startup = new StartupInfo();
            startup.cb = Marshal.SizeOf(typeof(StartupInfo));
            ProcessInformation created;
            if (!CreateProcessW(null, new StringBuilder(command), IntPtr.Zero, IntPtr.Zero, false,
                    Suspended | NewConsole, IntPtr.Zero, directory, ref startup, out created)) throw Error();
            try {
                if (!AssignProcessToJobObject(job, created.process) ||
                    ResumeThread(created.thread) == 0xFFFFFFFF) {
                    Win32Exception error = Error();
                    bool ended = TerminateProcess(created.process, 1);
                    CloseHandle(created.process);
                    if (ended) throw error;
                    throw new InvalidOperationException("Console " + created.processId +
                        " could not be started in the job, and not be ended: " + error.Message, error);
                }
            }
            finally { CloseHandle(created.thread); }
            consoles[created.processId] = created.process;
            return created.processId;
        }

        // From here on nothing in the job can start another process.
        public void Freeze() {
            BasicLimits limits = new BasicLimits();
            limits.flags = ActiveProcessLimit;
            limits.activeProcesses = 1;
            if (!SetInformationJobObject(job, 2, ref limits, Marshal.SizeOf(typeof(BasicLimits)))) throw Error();
        }

        public int[] Consoles() { return new List<int>(consoles.Keys).ToArray(); }

        public bool IsConsole(int id) { return consoles.ContainsKey(id); }

        public bool Contains(IntPtr process) {
            bool result;
            if (!IsProcessInJob(process, job, out result)) throw Error();
            return result;
        }

        public int[] Members() {
            for (int room = 16; ; room *= 2) {
                int size = 8 + room * IntPtr.Size;
                IntPtr buffer = Marshal.AllocHGlobal(size);
                try {
                    if (!QueryInformationJobObject(job, 3, buffer, size, IntPtr.Zero)) {
                        Win32Exception error = Error();
                        if (error.NativeErrorCode == MoreData && room < 1 << 20) continue;
                        throw error;
                    }
                    int[] ids = new int[Marshal.ReadInt32(buffer, 4)];
                    for (int i = 0; i < ids.Length; i++)
                        ids[i] = (int)Marshal.ReadIntPtr(buffer, 8 + i * IntPtr.Size).ToInt64();
                    return ids;
                }
                finally { Marshal.FreeHGlobal(buffer); }
            }
        }

        // Ends all in the job, the consoles too, without having to know the members.
        public void Terminate() {
            if (!TerminateJobObject(job, 1)) throw Error();
        }

        // Lets go of the handles. The processes run on.
        public void Dispose() {
            foreach (IntPtr console in consoles.Values) CloseHandle(console);
            consoles.Clear();
            if (job != IntPtr.Zero) CloseHandle(job);
            job = IntPtr.Zero;
        }
    }
}
'@
}

function Get-HeldProcess {
    # The process behind an id, with its handle open: from here on the id cannot
    # pass to another process. $null when it is gone or may not be opened.
    param([int]$ProcessId)
    try {
        $process = [Diagnostics.Process]::GetProcessById($ProcessId)
        $null = $process.Handle
        return $process
    }
    catch {
        return $null
    }
}

function Read-LaunchMembers {
    # The one place that asks the job who is in it. $Known.Ids is what may still run
    # by the latest answer; a question that fails throws and leaves it as it was.
    param($Launch, $Known)
    $Known.Ids = @($Launch.Members())
    return $Known.Ids
}

function Stop-LaunchedProgram {
    # Stops one member of the job. $true when nothing is left to do about it.
    param($Launch, [int]$Id, $Known)
    if ($Launch.IsConsole($Id)) { return $true }
    $process = Get-HeldProcess -ProcessId $Id
    # Gone, or not to be opened. The second kind is still in the job.
    if ($null -eq $process) { return @(Read-LaunchMembers -Launch $Launch -Known $Known) -notcontains $Id }
    try {
        # The id may have passed on between the list and the handle.
        if ($Launch.Contains($process.Handle)) {
            if (@('conhost', 'OpenConsole') -contains $process.ProcessName) { return $true }
            Write-Host "  Stopper proces $Id fra den mislykkede start." -ForegroundColor Yellow
            $process.Kill()
            if (-not $process.WaitForExit(5000)) { return $false }
        }
        $Known.Ids = @($Known.Ids | Where-Object { $_ -ne $Id })
        return $true
    }
    finally {
        $process.Dispose()
    }
}

function Stop-LaunchedStack {
    # Stops every program this start has running. The consoles stay, since the
    # backend's shows why the start failed, and one that had not come to its program
    # yet can no longer start it. When a step fails, the rest is still done, and in
    # the end the whole job is ended, consoles and all: nothing may be left behind
    # because the cleanup could not see it. What still runs is named. Throws only when
    # that cannot be found out; then all that may still run is named first.
    param($Launch)
    $whole = $false
    # The windows are known without asking.
    $known = [pscustomobject]@{ Ids = @($Launch.Consoles()) }
    try {
        $Launch.Freeze()
    }
    catch {
        Write-Warning "Starten kunne ikke låses for nye processer: $($_.Exception.Message)"
        $whole = $true
    }
    try {
        foreach ($id in @(Read-LaunchMembers -Launch $Launch -Known $known)) {
            $done = $false
            try {
                $done = Stop-LaunchedProgram -Launch $Launch -Id $id -Known $known
            }
            catch {
                Write-Warning "Proces $id kunne ikke stoppes: $($_.Exception.Message)"
            }
            if (-not $done) { $whole = $true }
        }
    }
    catch {
        Write-Warning "Startens processer kunne ikke læses: $($_.Exception.Message)"
        $whole = $true
    }
    if (-not $whole) { return }

    Write-Warning "Hele starten lukkes, også dens vinduer."
    $deadline = (Get-Date).AddSeconds(10)
    try {
        $Launch.Terminate()
    }
    catch {
        Write-Warning "Starten kunne ikke lukkes som helhed: $($_.Exception.Message)"
        $deadline = Get-Date
    }
    try {
        while (@(Read-LaunchMembers -Launch $Launch -Known $known).Count -gt 0 -and (Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 200
        }
    }
    catch {
        foreach ($id in $known.Ids) { Write-Warning "Proces $id fra den mislykkede start kører måske stadig." }
        throw "Startens processer kan ikke opgøres: $($_.Exception.Message)"
    }
    foreach ($id in $known.Ids) { Write-Warning "Proces $id fra den mislykkede start kører stadig." }
}
