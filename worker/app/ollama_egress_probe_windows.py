"""Live probes for the egress-lock admission (#2554), Windows only.

* ``listeners(port)``: every TCP listener on ``port`` in BOTH the IPv4 and the IPv6
  table, as (pid, address) -- wildcard and dual-stack sockets included, so the
  admission can require "only the attested daemon, on loopback only".
* ``process_created(pid)``: the creation FILETIME (GetProcessTimes), so a reused PID
  or a restarted daemon is not the attested one.
* ``processes()``: (pid, parent pid, image name, creation FILETIME) of every process, from one
  NtQuerySystemInformation snapshot. The time comes with the snapshot, so it is known for
  processes this user may not open, and it belongs to the same process as the numbers.
* ``image_path(pid)``: the full long Win32 image path (QueryFullProcessImageNameW +
  GetLongPathNameW), or None when either fails (a deleted or renamed image included).

Every API failure raises (or returns None where the caller refuses on None).
"""
from __future__ import annotations

import ctypes
import ipaddress
from ctypes import wintypes

AF_INET, AF_INET6 = 2, 23
TCP_TABLE_OWNER_PID_LISTENER = 3
ERROR_INSUFFICIENT_BUFFER = 122
NO_ERROR = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYSTEM_PROCESS_INFORMATION = 5
STATUS_SUCCESS = 0
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


class _ROW4(ctypes.Structure):
    _fields_ = [("dwState", wintypes.DWORD), ("dwLocalAddr", wintypes.DWORD), ("dwLocalPort", wintypes.DWORD),
                ("dwRemoteAddr", wintypes.DWORD), ("dwRemotePort", wintypes.DWORD), ("dwOwningPid", wintypes.DWORD)]


class _ROW6(ctypes.Structure):
    _fields_ = [("ucLocalAddr", ctypes.c_ubyte * 16), ("dwLocalScopeId", wintypes.DWORD),
                ("dwLocalPort", wintypes.DWORD), ("ucRemoteAddr", ctypes.c_ubyte * 16),
                ("dwRemoteScopeId", wintypes.DWORD), ("dwRemotePort", wintypes.DWORD),
                ("dwState", wintypes.DWORD), ("dwOwningPid", wintypes.DWORD)]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_uint16), ("MaximumLength", ctypes.c_uint16), ("Buffer", ctypes.c_void_p)]


class _PROCESS_INFO(ctypes.Structure):
    """The start of SYSTEM_PROCESS_INFORMATION; the rest of each entry is not read."""
    _fields_ = [("NextEntryOffset", ctypes.c_uint32), ("NumberOfThreads", ctypes.c_uint32),
                ("WorkingSetPrivateSize", ctypes.c_int64), ("HardFaultCount", ctypes.c_uint32),
                ("NumberOfThreadsHighWatermark", ctypes.c_uint32), ("CycleTime", ctypes.c_uint64),
                ("CreateTime", ctypes.c_int64), ("UserTime", ctypes.c_int64), ("KernelTime", ctypes.c_int64),
                ("ImageName", _UNICODE_STRING), ("BasePriority", ctypes.c_int32),
                ("UniqueProcessId", ctypes.c_void_p), ("InheritedFromUniqueProcessId", ctypes.c_void_p)]


def _port(raw: int) -> int:
    return ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)


def _table(family: int, row_type) -> list:
    iphlpapi = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
    size = wintypes.DWORD(0)
    result = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, family, TCP_TABLE_OWNER_PID_LISTENER, 0)
    buffer = None
    for _ in range(4):  # the table can grow between the two calls
        if result not in (ERROR_INSUFFICIENT_BUFFER, NO_ERROR):
            raise OSError(f"GetExtendedTcpTable({family}) failed ({result})")
        buffer = ctypes.create_string_buffer(size.value + 8192)
        size = wintypes.DWORD(len(buffer))
        result = iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, family, TCP_TABLE_OWNER_PID_LISTENER, 0)
        if result == NO_ERROR:
            break
    if result != NO_ERROR or buffer is None:
        raise OSError(f"GetExtendedTcpTable({family}) failed ({result})")
    count = wintypes.DWORD.from_buffer(buffer).value
    if count * ctypes.sizeof(row_type) + 4 > len(buffer):
        raise OSError("TCP table larger than its buffer")
    return list((row_type * count).from_buffer(buffer, 4))


def listeners(port: int) -> list[tuple[int, str]]:
    found = []
    for row in _table(AF_INET, _ROW4):
        if _port(row.dwLocalPort) == port:
            found.append((int(row.dwOwningPid), str(ipaddress.IPv4Address(int(row.dwLocalAddr).to_bytes(4, "little")))))
    for row in _table(AF_INET6, _ROW6):
        if _port(row.dwLocalPort) == port:
            found.append((int(row.dwOwningPid), str(ipaddress.IPv6Address(bytes(row.ucLocalAddr)))))
    return found


def _kernel32():
    k = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    return k


def process_created(pid: int) -> int | None:
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                 ctypes.byref(kernel), ctypes.byref(user)):
            raise OSError(f"GetProcessTimes failed ({ctypes.get_last_error()})")
        return (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
    finally:
        k.CloseHandle(handle)


def parse_processes(data: bytes, base: int) -> list[tuple[int, int, str, int | None]]:
    """The entries in one snapshot. ``base`` is the address the buffer had when it was filled:
    the names are pointers into it. Anything that points outside the snapshot raises."""
    out, at, head = [], 0, ctypes.sizeof(_PROCESS_INFO)
    while True:
        if at + head > len(data):
            raise OSError("process snapshot entry outside the snapshot")
        entry = _PROCESS_INFO.from_buffer_copy(data, at)
        name = ""
        if entry.ImageName.Length:
            start = (entry.ImageName.Buffer or 0) - base
            if start < 0 or start + entry.ImageName.Length > len(data):
                raise OSError("process name outside the snapshot")
            name = data[start:start + entry.ImageName.Length].decode("utf-16-le", "replace")
        out.append((int(entry.UniqueProcessId or 0), int(entry.InheritedFromUniqueProcessId or 0), name,
                    int(entry.CreateTime) or None))
        if not entry.NextEntryOffset:
            return out
        at += entry.NextEntryOffset


def processes() -> list[tuple[int, int, str, int | None]]:
    query = ctypes.WinDLL("ntdll.dll").NtQuerySystemInformation
    query.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    query.restype = ctypes.c_uint32
    size = 1 << 19
    for _ in range(8):  # the list can grow between the calls
        buffer = ctypes.create_string_buffer(size)
        needed = wintypes.ULONG(0)
        status = query(SYSTEM_PROCESS_INFORMATION, buffer, size, ctypes.byref(needed))
        if status == STATUS_SUCCESS:
            return parse_processes(buffer.raw, ctypes.addressof(buffer))
        if status != STATUS_INFO_LENGTH_MISMATCH:
            raise OSError(f"NtQuerySystemInformation failed (0x{status:08x})")
        size = max(size * 2, int(needed.value) + (1 << 16))
    raise OSError("the process list kept growing")


def image_path(pid: int) -> str | None:
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not k.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        path = buffer.value
        long_buffer = ctypes.create_unicode_buffer(32768)
        n = k.GetLongPathNameW(path, long_buffer, 32768)
        return long_buffer.value if 0 < n < 32768 else None  # unresolved -> the caller refuses
    finally:
        k.CloseHandle(handle)


def console_host_path() -> str:
    """<system directory>\\conhost.exe from GetSystemDirectoryW (not from the environment)."""
    k = _kernel32()
    buffer = ctypes.create_unicode_buffer(260)
    n = k.GetSystemDirectoryW(buffer, 260)
    if not 0 < n < 260:
        raise OSError(f"GetSystemDirectoryW failed ({ctypes.get_last_error()})")
    return buffer.value + "\\conhost.exe"
