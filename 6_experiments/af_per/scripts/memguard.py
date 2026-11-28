"""Memory-pressure guard for the simulation master: SUSPEND (never kill) its simulators when physical memory is short.

Another team's Vivado campaign shares this PC and periodically takes >20 GB.  When the available physical memory falls
below SUSPEND_BELOW_GB the guard suspends every xsim/xsimk process that descends from the master python process and trims its
working set (EmptyWorkingSet) so that the physical pages are released; when availability recovers above RESUME_ABOVE_GB the
simulators are resumed one at a time.  Simulation state is preserved, nothing is re-run.

usage: memguard.py <master_pid>        (Windows; needs psutil; the log goes to <run directory>/logs/memguard.log,
                                        run directory = $RGBRN_AF_PER_OUT, else work/af_per, as in af_per.py)
"""
import ctypes
from ctypes import wintypes
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

SUSPEND_BELOW_GB = 1.1
RESUME_ABOVE_GB = 1.7
LOG = Path(os.environ.get("RGBRN_AF_PER_OUT") or (rr.repo_root(HERE) / "work" / "af_per")).resolve() / "logs" / "memguard.log"
LOG.parent.mkdir(parents=True, exist_ok=True)
ntdll = ctypes.WinDLL("ntdll")
psapi = ctypes.WinDLL("psapi")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = wintypes.HANDLE
PROCESS_ALL = 0x1F0FFF


class MS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]


def avail():
    s = MS()
    s.dwLength = ctypes.sizeof(MS)
    kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return s.ullAvailPhys / 2 ** 30


def log(msg):
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {msg}\n")


def sims(master):
    try:
        kids = psutil.Process(master).children(recursive=True)
    except psutil.NoSuchProcess:
        return None
    return [p for p in kids if p.name().lower() in ("xsim.exe", "xsimk.exe")]


def op(pid, fn):
    h = kernel32.OpenProcess(PROCESS_ALL, False, pid)
    if not h:
        return
    try:
        fn(h)
    finally:
        kernel32.CloseHandle(h)


def soften(procs, trim):
    """Lowest CPU class, VERY_LOW memory priority (pages are the first to be reclaimed by other jobs), optional trim."""
    for p in procs:
        try:
            op(p.pid, lambda h: kernel32.SetPriorityClass(h, 0x20))     # NORMAL_PRIORITY_CLASS (BELOW_NORMAL halved the speed on this oversubscribed PC)
            info = ctypes.c_ulong(1)                                    # MEMORY_PRIORITY_VERY_LOW
            op(p.pid, lambda h: kernel32.SetProcessInformation(h, 0, ctypes.byref(info), 4))
            if trim:
                op(p.pid, lambda h: psapi.EmptyWorkingSet(h))
        except Exception:
            pass


def main():
    master = int(sys.argv[1])
    suspended = set()
    log(f"guard start master={master} suspend<{SUSPEND_BELOW_GB} resume>{RESUME_ABOVE_GB}")
    while True:
        time.sleep(5)
        procs = sims(master)
        if procs is None:
            log("master gone; exit")
            return
        a = avail()
        soften([p for p in procs if p.pid not in suspended], trim=(a < 6.0))
        if a < SUSPEND_BELOW_GB:
            todo = [p for p in procs if p.pid not in suspended]
            # suspend newest first, re-check availability after each
            for p in sorted(todo, key=lambda q: -q.create_time()):
                op(p.pid, lambda h: ntdll.NtSuspendProcess(h))
                suspended.add(p.pid)
                op(p.pid, lambda h: psapi.EmptyWorkingSet(h))
                time.sleep(1)
                if avail() >= SUSPEND_BELOW_GB + 0.8:
                    break
            log(f"SUSPEND -> {len(suspended)} suspended; avail {avail():.2f} GB (was {a:.2f})")
        elif a > RESUME_ABOVE_GB and suspended:
            live = {p.pid for p in procs}
            suspended &= live
            if suspended:
                pid = sorted(suspended)[0]
                op(pid, lambda h: ntdll.NtResumeProcess(h))
                suspended.discard(pid)
                log(f"RESUME pid {pid}; {len(suspended)} still suspended; avail {avail():.2f} GB")
                time.sleep(20)


if __name__ == "__main__":
    main()
