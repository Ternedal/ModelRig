"""Trial, not for landing: can Windows' process sequence number prove who is NOT a child?"""
import ctypes, json, subprocess, sys, time
from ctypes import wintypes as w

k = ctypes.WinDLL("kernel32", use_last_error=True); nt = ctypes.WinDLL("ntdll")
k.OpenProcess.restype = w.HANDLE; k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k.CloseHandle.argtypes = [w.HANDLE]
nt.NtQueryInformationProcess.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.ULONG, ctypes.POINTER(w.ULONG)]
nt.NtQueryInformationProcess.restype = ctypes.c_uint32
k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]

class PE(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("u", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("mod", w.DWORD), ("thr", w.DWORD),
                ("ppid", w.DWORD), ("pri", w.LONG), ("fl", w.DWORD), ("name", w.WCHAR * 260)]

def table():
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PE)]
    s = k.CreateToolhelp32Snapshot(2, 0); e = PE(); e.size = ctypes.sizeof(e); out = []
    more = k.Process32FirstW(s, ctypes.byref(e))
    while more:
        out.append((e.pid, e.ppid, e.name)); more = k.Process32NextW(s, ctypes.byref(e))
    k.CloseHandle(s); return out

def facts(pid):
    """(sequence number, creation time, path) or the error for each."""
    h = k.OpenProcess(0x1000, False, pid)
    if not h: return {"open": f"error {ctypes.get_last_error()}"}
    try:
        n, got = ctypes.c_uint64(), w.ULONG()
        st = nt.NtQueryInformationProcess(h, 92, ctypes.byref(n), 8, ctypes.byref(got))
        t = [w.FILETIME() for _ in range(4)]; ok = k.GetProcessTimes(h, *map(ctypes.byref, t))
        buf = ctypes.create_unicode_buffer(1024); size = w.DWORD(1024)
        path = buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None
        path = buf.value or None
        return {"seq": n.value if st == 0 else f"0x{st:08x}", "len": got.value,
                "made": (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) if ok else None, "path": path}
    finally: k.CloseHandle(h)

def survey(label):
    rows = [(p, pp, n, facts(p)) for p, pp, n in table() if p > 4]
    good = [r for r in rows if isinstance(r[3].get("seq"), int)]
    print(f"[{label}] elevated={bool(ctypes.windll.shell32.IsUserAnAdmin())} processes={len(rows)} with a number={len(good)}")
    print("  cannot be opened:", sorted({f"{n} ({f['open']})" for _, _, n, f in rows if "open" in f}))
    print("  opened, but no number:", sorted({f"{n} {f.get('seq')}" for _, _, n, f in rows if "open" not in f and not isinstance(f.get("seq"), int)}))
    print("  a number, but no path:", sorted({n for _, _, n, f in good if not f["path"]}))
    print("  all numbers different:", len({f["seq"] for *_, f in good}) == len(good))
    order = sorted(good, key=lambda r: r[3]["seq"]); made = [r[3]["made"] for r in order]
    print("  creation times out of order along the numbers:", sum(a > b for a, b in zip(made, made[1:])))
    seq = {p: f["seq"] for p, _, _, f in good}
    print("  has a parent with a HIGHER number (so a reused pid):", [(n, p, pp) for p, pp, n, f in good if pp in seq and seq[pp] > f["seq"]][:12])

survey(sys.argv[1])
if len(sys.argv) > 2:
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    kids = [subprocess.Popen(sleep) for _ in range(30)]
    me = facts(__import__("os").getpid())["seq"]; ns = [facts(c.pid)["seq"] for c in kids]
    print("30 children in creation order: rising =", all(a < b for a, b in zip(ns, ns[1:])), "| all above the parent =", min(ns) > me)
    ps = lambda c: subprocess.run(["pwsh", "-NoProfile", "-Command", c], capture_output=True, text=True)
    a = subprocess.Popen(sleep); back = ps("Set-Date -Adjust (New-TimeSpan -Hours -2) | Out-Null")
    try: b = subprocess.Popen(sleep); time.sleep(0.5)
    finally: fwd = ps("Set-Date -Adjust (New-TimeSpan -Hours 2) | Out-Null")
    fa, fb = facts(a.pid), facts(b.pid)
    print(f"clock set back two hours (rc {back.returncode}/{fwd.returncode}): the later process looks older by time =", fb["made"] < fa["made"],
          "| but has the higher number =", fb["seq"] > fa["seq"])
    for c in [*kids, a, b]: c.kill()
