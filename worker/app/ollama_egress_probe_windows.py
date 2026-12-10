"""Live probes for the egress-lock admission (#2554), Windows only.

``listening_pids(port)``: the PIDs of every IPv4 TCP listener that would receive
Kaliv's connection to 127.0.0.1:port (bound to 127.0.0.1 or 0.0.0.0), read from
GetExtendedTcpTable. ``process_created(pid)``: the process creation FILETIME from
GetProcessTimes, so a reused PID or a restarted daemon is not the attested one.
Every API failure raises; the caller refuses.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

AF_INET = 2
TCP_TABLE_OWNER_PID_LISTENER = 3
ERROR_INSUFFICIENT_BUFFER = 122
NO_ERROR = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_LOOPBACK = 0x0100007F  # 127.0.0.1 as the DWORD the table stores (network byte order)
_ANY = 0


class _ROW(ctypes.Structure):
    _fields_ = [("dwState", wintypes.DWORD), ("dwLocalAddr", wintypes.DWORD), ("dwLocalPort", wintypes.DWORD),
                ("dwRemoteAddr", wintypes.DWORD), ("dwRemotePort", wintypes.DWORD), ("dwOwningPid", wintypes.DWORD)]


def listening_pids(port: int) -> set[int]:
    iphlpapi = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
    size = wintypes.DWORD(0)
    result = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0)
    for _ in range(4):  # the table can grow between the two calls
        if result not in (ERROR_INSUFFICIENT_BUFFER, NO_ERROR):
            raise OSError(f"GetExtendedTcpTable failed ({result})")
        buffer = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buffer))
        result = iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, AF_INET,
                                              TCP_TABLE_OWNER_PID_LISTENER, 0)
        if result == NO_ERROR:
            break
    else:
        raise OSError("GetExtendedTcpTable did not settle")
    if result != NO_ERROR:
        raise OSError(f"GetExtendedTcpTable failed ({result})")
    count = wintypes.DWORD.from_buffer(buffer).value
    if count * ctypes.sizeof(_ROW) + 4 > len(buffer):
        raise OSError("TCP table larger than its buffer")
    rows = (_ROW * count).from_buffer(buffer, 4)
    pids = set()
    for row in rows:
        local_port = ((row.dwLocalPort & 0xFF) << 8) | ((row.dwLocalPort >> 8) & 0xFF)
        if local_port == port and row.dwLocalAddr in (_LOOPBACK, _ANY):
            pids.add(int(row.dwOwningPid))
    return pids


def process_created(pid: int) -> int | None:
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            raise OSError(f"GetProcessTimes failed ({ctypes.get_last_error()})")
        return (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
    finally:
        kernel32.CloseHandle(handle)
