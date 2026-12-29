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
    public sealed class StageALaunch {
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
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr handle);

        const uint Suspended = 0x4, NewConsole = 0x10, ActiveProcessLimit = 0x8;
        readonly IntPtr job;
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
                    TerminateProcess(created.process, 1);
                    CloseHandle(created.process);
                    throw error;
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

        public bool IsConsole(int id) { return consoles.ContainsKey(id); }

        public bool Contains(IntPtr process) {
            bool result;
            if (!IsProcessInJob(process, job, out result)) throw Error();
            return result;
        }

        public int[] Members() {
            const int room = 1024;
            int size = 8 + room * IntPtr.Size;
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try {
                if (!QueryInformationJobObject(job, 3, buffer, size, IntPtr.Zero)) throw Error();
                int[] ids = new int[Marshal.ReadInt32(buffer, 4)];
                for (int i = 0; i < ids.Length; i++)
                    ids[i] = (int)Marshal.ReadIntPtr(buffer, 8 + i * IntPtr.Size).ToInt64();
                return ids;
            }
            finally { Marshal.FreeHGlobal(buffer); }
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

function Get-LaunchedPrograms {
    # What runs in the job besides the consoles and their window hosts.
    param($Launch)
    foreach ($id in @($Launch.Members())) {
        if ($Launch.IsConsole($id)) { continue }
        $process = Get-HeldProcess -ProcessId $id
        if ($null -eq $process) {
            # Gone, or not to be opened. The second kind is still in the job.
            if (@($Launch.Members()) -contains $id) { [pscustomobject]@{ Id = $id; Process = $null } }
            continue
        }
        # The id may have passed on between the list and the handle.
        if (-not $Launch.Contains($process.Handle)) { continue }
        if (@('conhost', 'OpenConsole') -contains $process.ProcessName) { continue }
        [pscustomobject]@{ Id = $id; Process = $process }
    }
}

function Stop-LaunchedStack {
    # Stops every program this start has running, and returns the ids of those that
    # would not stop. The consoles stay: the backend's shows why the start failed.
    # A console that had not come to its program yet can no longer start it.
    param($Launch)
    $Launch.Freeze()
    foreach ($program in @(Get-LaunchedPrograms -Launch $Launch)) {
        if ($null -eq $program.Process) { continue }
        Write-Host "  Stopper proces $($program.Id) fra den mislykkede start." -ForegroundColor Yellow
        try {
            $program.Process.Kill()
            [void]$program.Process.WaitForExit(5000)
        }
        catch {
            Write-Warning "Proces $($program.Id) kunne ikke stoppes: $($_.Exception.Message)"
        }
    }
    return @(Get-LaunchedPrograms -Launch $Launch | ForEach-Object { $_.Id })
}
