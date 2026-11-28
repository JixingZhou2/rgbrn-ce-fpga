"""Priority queue runner: at most MAXJOBS concurrent run_job.py processes, RAM-gated launches (Windows; needs psutil for the guard).

queue.json (the live copy in the run directory, work/ablation/queue.json, made from the tracked template on first start) is
re-read every cycle (a list of job dicts in priority order), so items can be appended without restarting.  A job is done when
runs/<name>/result.json exists; an unfinished runs/<name>/train is resumed by run_job.py (--resume restores last.pt exactly).
Launch rule: free physical RAM (Win32_OperatingSystem.FreePhysicalMemory) >= 6 GB.  Children are detached so they survive this process.
Guard: if free RAM drops below 2 GB, the newest of our running jobs is suspended (psutil) until >= 5 GB is
free again, so this campaign never pushes the shared machine below the agreed floor.

    python -B 6_experiments/ablation/scheduler.py            # keep it running in the background; logs/scheduler.log in the run directory
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablation_common as C  # noqa: E402

ROOT = C.OUT
RUNS = C.RUNS
LOG = C.LOGS / "scheduler.log"
PY = C.python_exe()
MAXJOBS = 2
MIN_FREE_GB = 6.0
WARN_FREE_GB = 3.0
SUSPENDED = set()


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def free_gb():
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                       capture_output=True, text=True)
    return float(r.stdout.strip()) / 1048576.0


def alive(pid):
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259


def pid_of(name):
    return json.loads((RUNS / name / "pid.json").read_text())["pid"]


def running_jobs(queue):
    live = []
    for j in queue:
        f = RUNS / j["name"] / "pid.json"
        if f.exists() and not (RUNS / j["name"] / "result.json").exists():
            if alive(pid_of(j["name"])):
                live.append(j["name"])
    return live


def launch(j):
    run = RUNS / j["name"]
    run.mkdir(parents=True, exist_ok=True)
    cmd = [PY, "-B", "-u", str(HERE / "run_job.py"), "--name", j["name"], "--model", j["model"],
           "--gate", j["gate"], "--channels", str(j.get("channels", 64)), "--blocks", str(j.get("blocks", 7)),
           "--seed", str(j["seed"])]
    out = open(run / "job.log", "ab")
    p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200, cwd=str(ROOT))
    (run / "pid.json").write_text(json.dumps({"pid": p.pid, "launched_utc": datetime.now(timezone.utc).isoformat(),
                                              "cmd": cmd}), encoding="utf-8")
    log(f"LAUNCH {j['name']} pid={p.pid}")


def guard(live, g):
    import psutil
    if g < 2.0:
        cands = [n for n in live if n not in SUSPENDED]
        if cands:
            n = max(cands, key=lambda x: json.loads((RUNS / x / "pid.json").read_text())["launched_utc"])
            try:
                psutil.Process(pid_of(n)).suspend()
                SUSPENDED.add(n)
                log(f"SUSPEND {n} free={g:.2f} GB")
            except Exception as e:  # noqa: BLE001
                log(f"suspend failed {n}: {e}")
    elif g >= 5.0 and SUSPENDED:
        for n in list(SUSPENDED):
            try:
                psutil.Process(pid_of(n)).resume()
                log(f"RESUME {n} free={g:.2f} GB")
            except Exception as e:  # noqa: BLE001
                log(f"resume failed {n}: {e}")
            SUSPENDED.discard(n)


def main():
    log("scheduler start (v2 with RAM guard)")
    last_warn = 0
    while True:
        try:
            queue = json.loads(C.queue_path().read_text(encoding="utf-8-sig"))
        except Exception as e:  # noqa: BLE001
            log(f"queue read error {e}")
            time.sleep(30)
            continue
        live = running_jobs(queue)
        pending = [j for j in queue if not (RUNS / j["name"] / "result.json").exists() and j["name"] not in live
                   and not (RUNS / j["name"] / "FAILED_GAVE_UP").exists()]
        g = free_gb()
        guard(live, g)
        if g < WARN_FREE_GB and time.time() - last_warn > 120:
            log(f"WARNING free RAM {g:.2f} GB < {WARN_FREE_GB}; running={live} suspended={sorted(SUSPENDED)}")
            last_warn = time.time()
        if pending and len(live) < MAXJOBS and not SUSPENDED:
            if g >= MIN_FREE_GB:
                j = pending[0]
                fails = RUNS / j["name"] / "fails.txt"
                if (RUNS / j["name"] / "pid.json").exists():  # previous process died without a result
                    n = int(fails.read_text()) + 1 if fails.exists() else 1
                    fails.write_text(str(n))
                    if n > 3:
                        (RUNS / j["name"] / "FAILED_GAVE_UP").write_text("3 relaunches failed; see job.log")
                        log(f"GIVE UP {j['name']}")
                        continue
                launch(j)
                time.sleep(150)  # let the new process allocate before measuring RAM again
                continue
            if time.time() - last_warn > 600:
                log(f"waiting for RAM: free {g:.2f} GB < {MIN_FREE_GB}; next={pending[0]['name']} running={live}")
                last_warn = time.time()
        elif not pending and not live:
            log("queue empty and nothing running; idling (append to queue.json to continue)")
            time.sleep(300)
        time.sleep(30)


if __name__ == "__main__":
    main()
