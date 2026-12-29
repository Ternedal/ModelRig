"""Live probes for the egress-lock admission (#2554), Windows only.

* ``listeners(port)``: every TCP listener on ``port`` in BOTH the IPv4 and the IPv6
  table, as (pid, address) -- wildcard and dual-stack sockets included, so the
  admission can require "only the attested daemon, on loopback only".
* ``process_created(pid)``: the creation FILETIME (GetProcessTimes), so a reused PID
  or a restarted daemon is not the attested one.
* ``processes()``: (pid, parent pid, image name) of every process (Toolhelp snapshot).
* ``process_generation(pid)``: two numbers that Windows only counts up until a restart: the
  process's sequence number, and the interrupt time at which it was made, which does not follow
  the wall clock (NtQueryInformationProcess, ProcessTelemetryIdInformation). None unless Windows
  gives both and the answer checks out.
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
ERROR_NO_MORE_FILES = 18
PROCESS_TELEMETRY_ID_INFORMATION = 64
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _ROW4(ctypes.Structure):
    _fields_ = [("dwState", wintypes.DWORD), ("dwLocalAddr", wintypes.DWORD), ("dwLocalPort", wintypes.DWORD),
                ("dwRemoteAddr", wintypes.DWORD), ("dwRemotePort", wintypes.DWORD), ("dwOwningPid", wintypes.DWORD)]


class _ROW6(ctypes.Structure):
    _fields_ = [("ucLocalAddr", ctypes.c_ubyte * 16), ("dwLocalScopeId", wintypes.DWORD),
                ("dwLocalPort", wintypes.DWORD), ("ucRemoteAddr", ctypes.c_ubyte * 16),
                ("dwRemoteScopeId", wintypes.DWORD), ("dwRemotePort", wintypes.DWORD),
                ("dwState", wintypes.DWORD), ("dwOwningPid", wintypes.DWORD)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


class _TELEMETRY_ID(ctypes.Structure):
    """The fixed start of PROCESS_TELEMETRY_ID_INFORMATION; names and paths follow it."""
    _fields_ = [("HeaderSize", ctypes.c_uint32), ("ProcessId", ctypes.c_uint32),
                ("ProcessStartKey", ctypes.c_uint64), ("CreateTime", ctypes.c_uint64),
                ("CreateInterruptTime", ctypes.c_uint64), ("CreateUnbiasedInterruptTime", ctypes.c_uint64),
                ("ProcessSequenceNumber", ctypes.c_uint64), ("SessionCreateTime", ctypes.c_uint64),
                ("SessionId", ctypes.c_uint32), ("BootId", ctypes.c_uint32)]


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
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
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


def read_generation(data: bytes, returned: int, pid: int) -> tuple[int, int] | None:
    """(sequence number, interrupt time) in one answer from Windows, or None unless every part of
    it agrees: long enough, about ``pid``, both given, and the start key carries the same number."""
    head = ctypes.sizeof(_TELEMETRY_ID)
    if not head <= returned <= len(data):
        return None
    info = _TELEMETRY_ID.from_buffer_copy(data)
    number, made = int(info.ProcessSequenceNumber), int(info.CreateInterruptTime)
    if not head <= info.HeaderSize <= returned or info.ProcessId != pid:
        return None
    if not 0 < number < 1 << 48 or not 0 < made < 1 << 63 or int(info.ProcessStartKey) & 0xFFFFFFFFFFFF != number:
        return None
    return number, made


def process_generation(pid: int) -> tuple[int, int] | None:
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        query = ctypes.WinDLL("ntdll.dll").NtQueryInformationProcess
        query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        query.restype = ctypes.c_int32
        buffer = ctypes.create_string_buffer(1 << 17)
        returned = wintypes.ULONG(0)
        if query(handle, PROCESS_TELEMETRY_ID_INFORMATION, buffer, len(buffer), ctypes.byref(returned)) != 0:
            return None
        return read_generation(buffer.raw, int(returned.value), int(pid))
    finally:
        k.CloseHandle(handle)


def processes() -> list[tuple[int, int, str]]:
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        raise OSError(f"CreateToolhelp32Snapshot failed ({ctypes.get_last_error()})")
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        out = []
        if not k.Process32FirstW(snap, ctypes.byref(entry)):
            raise OSError(f"Process32FirstW failed ({ctypes.get_last_error()})")
        while True:
            out.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
            if not k.Process32NextW(snap, ctypes.byref(entry)):
                error = ctypes.get_last_error()
                if error != ERROR_NO_MORE_FILES:  # a failure is not the end of the list
                    raise OSError(f"Process32NextW failed ({error})")
                break
        return out
    finally:
        k.CloseHandle(snap)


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
