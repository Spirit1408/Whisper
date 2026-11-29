"""Read-only Windows physical RAM, process working set and device memory in MiB."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import subprocess


@dataclass
class Memory:
    ram_total: int | None = None
    ram_free: int | None = None
    process_rss: int | None = None
    gpu_total: int | None = None
    gpu_used: int | None = None


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (key, ctypes.c_ulonglong) for key in
        ("physical", "available", "page", "free_page", "virtual", "free_virtual", "extended")]


class _ProcessMemory(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (key, ctypes.c_size_t) for key in
        ("peak", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "page", "peak_page")]


def memory_snapshot():
    result = Memory()
    if os.name == "nt":
        state = _MemoryStatus()
        state.length = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            result.ram_total = state.physical >> 20
            result.ram_free = state.available >> 20
        counters = _ProcessMemory()
        counters.length = ctypes.sizeof(counters)
        if ctypes.windll.psapi.GetProcessMemoryInfo(
                wintypes.HANDLE(-1), ctypes.byref(counters), counters.length):
            result.process_rss = counters.working >> 20
    try:
        probe = subprocess.run(
            ["nvidia-smi", "--id=0", "--query-gpu=memory.total,memory.used",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, check=True,
            timeout=2, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result.gpu_total, result.gpu_used = map(int, probe.stdout.strip().split(","))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


def memory_error(exc):
    return isinstance(exc, MemoryError) or any(token in str(exc).lower() for token in
        ("out of memory", "out_of_memory", "cudaerrormemoryallocation", "insufficient memory",
         "not enough memory", "cannot allocate memory"))
