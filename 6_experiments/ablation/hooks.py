"""Post-job hook loop (separate from the training scheduler; idempotent).

Every 60 s:
  * for each finished run (runs/<name>/result.json) without runs/<name>/phase_stress.csv, run the common-phase
    stress evaluation (inference only, ~1-2 min on the GPU) when free RAM >= 5 GB; the deployed-V3 reference stress
    (checked against the common-phase table of 6_experiments/gate_diag) is done once;
  * when any result changed, rebuild the CSV deliverables (build_summary.py).
Never launches a training process.  Run directory: work/ablation (ablation_common.py).

    python -B 6_experiments/ablation/hooks.py                 # keep it running in the background; logs/hooks.log in the run directory
"""
from __future__ import annotations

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
PY = C.python_exe()
LOG = C.LOGS / "hooks.log"
MIN_FREE_GB = 5.0


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now(timezone.utc).isoformat()} {msg}\n")


def free_gb():
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"], capture_output=True, text=True)
    return float(r.stdout.strip()) / 1048576.0


def signature():
    sig = []
    for d in sorted(RUNS.iterdir()):
        for n in ("result.json", "phase_stress.csv"):
            f = d / n
            if f.exists():
                sig.append((d.name, n, f.stat().st_mtime_ns))
    return sig


def run_py(args, timeout):
    return subprocess.run([PY, "-B", "-u", *args], capture_output=True, text=True, timeout=timeout, cwd=str(ROOT))


def main():
    log("hooks start")
    RUNS.mkdir(parents=True, exist_ok=True)
    prev = None
    fails = {}
    while True:
        try:
            queue = json.loads(C.queue_path().read_text(encoding="utf-8-sig"))
            names = [j["name"] for j in queue]
            need = [n for n in names if (RUNS / n / "result.json").exists() and not (RUNS / n / "phase_stress.csv").exists()
                    and fails.get(n, 0) < 2]
            need_v3 = (not (RUNS / "_harness_check_v3/phase_stress.csv").exists()) and fails.get("_v3", 0) < 2 \
                and (RUNS / "_harness_check_v3/eval/eval_result.json").exists()
            if (need or need_v3):
                g = free_gb()
                if g >= MIN_FREE_GB:
                    args = [str(HERE / "stress_phase.py")]
                    if need_v3:
                        args.append("--v3")
                    if need:
                        args += ["--runs", *need]
                    log(f"stress eval start: v3={need_v3} runs={need} free={g:.2f} GB")
                    r = run_py(args, 1800)
                    log(f"stress eval rc={r.returncode}\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
                    if r.returncode != 0:
                        for n in need + (["_v3"] if need_v3 else []):
                            fails[n] = fails.get(n, 0) + 1
                else:
                    log(f"stress eval deferred: free RAM {g:.2f} GB < {MIN_FREE_GB}")
            sig = signature()
            if sig != prev:
                r = run_py([str(HERE / "build_summary.py")], 600)
                log(f"build_summary rc={r.returncode} {r.stderr[-500:]}")
                prev = sig
        except Exception as e:  # noqa: BLE001
            log(f"hook error {type(e).__name__}: {e}")
        time.sleep(60)


if __name__ == "__main__":
    main()
