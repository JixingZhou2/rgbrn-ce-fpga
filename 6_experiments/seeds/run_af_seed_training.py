"""Wrapper that re-runs the A-F campaign training arms with additional seeds.

It imports the campaign's own launcher module (2_training/tgn_af/run_training.py) so that the
data paths, warm start, run_train.py entry point and the recipe are used UNCHANGED;
only `--seed` and `--out` are replaced.  Arms run strictly one after another (max one
training process).  Before every launch it waits until free RAM >= 6 GB (Windows).
Timestamps (local + UTC) of every run are appended to progress.jsonl.

    python -B 6_experiments/seeds/run_af_seed_training.py --dry-run                 # print the four commands, start nothing
    python -B 6_experiments/seeds/run_af_seed_training.py                           # seeds 12 and 13, both arms (about 1 h each on the recording GPU)
    python -B 6_experiments/seeds/run_af_seed_training.py --seeds 14 --arms mixed_af

Inputs: the TGn-B dataset in work/data/{train,val}/dataset.npz (release asset data_tgnb_v3) and the mixed A-F dataset in
work/tgn_af/data/mixed/{train,val}/dataset.npz (release asset tgn_af_data_mixed); another location with --tgnb-data / --mixed-data.
Output: --out (default work/af_seeds): runs/<arm>_s<seed>/, logs/.  An existing run directory is never overwritten
(an incomplete one stops the script with exit code 2).
"""
import argparse, ctypes, datetime as dt, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
sys.path.insert(0, str(REPO / "2_training" / "tgn_af"))
import run_training as rt  # campaign launcher (unchanged)  # noqa: E402

MIN_FREE_GB = 6.0
OUT = REPO / "work" / "af_seeds"     # replaced by --out in main()


class MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]


def free_gb():
    m = MEMSTAT(); m.dwLength = ctypes.sizeof(MEMSTAT)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2**30


def now():
    return dict(local=dt.datetime.now().isoformat(timespec="seconds"),
                utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))


def log(event, **kw):
    rec = dict(event=event, time=now(), free_ram_gb=round(free_gb(), 2), **kw)
    with (OUT / "logs" / "progress.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps(rec), flush=True)


def build_command(arm, seed, tgnb_data, mixed_data):
    spec = dict(rt.arm_specs(tgnb_data, mixed_data, OUT / "runs")[arm])
    out = OUT / "runs" / f"{arm}_s{seed}"
    spec["out"] = out
    recipe = dict(rt.RECIPE)
    assert recipe["--seed"] == "11"
    recipe["--seed"] = str(seed)
    return rt.command(spec, recipe), out


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", nargs="+", type=int, default=[12, 13])
    ap.add_argument("--arms", nargs="+", default=["b_only_control", "mixed_af"], choices=["b_only_control", "mixed_af"])
    ap.add_argument("--tgnb-data", default=str(REPO / "work" / "data"))
    ap.add_argument("--mixed-data", default=str(REPO / "work" / "tgn_af" / "data" / "mixed"))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    OUT = Path(a.out).resolve()
    plan = {f"{arm}_s{s}": build_command(arm, s, a.tgnb_data, a.mixed_data)[0] for s in a.seeds for arm in a.arms}
    if a.dry_run:
        print(json.dumps(plan, indent=2))
        return
    (OUT / "logs").mkdir(parents=True, exist_ok=True)
    plan_file = OUT / "logs" / "training_plan.json"
    if plan_file.exists():
        raise SystemExit("refusing to overwrite " + str(plan_file))
    plan_file.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    env = dict(os.environ, OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", PYTHONUNBUFFERED="1")
    for seed in a.seeds:
        for arm in a.arms:
            cmd, out = build_command(arm, seed, a.tgnb_data, a.mixed_data)
            name = f"{arm}_s{seed}"
            if out.exists():
                s = out / "summary.json"
                if s.exists():
                    log("skip_done", run=name); continue
                log("run_dir_exists_incomplete", run=name); raise SystemExit(2)
            while free_gb() < MIN_FREE_GB:
                log("waiting_for_ram", run=name, need_gb=MIN_FREE_GB)
                time.sleep(150)
            log("start", run=name, command=cmd)
            t0 = time.time()
            with (OUT / "logs" / f"train_{name}.stdout.log").open("w", encoding="utf-8") as so, \
                 (OUT / "logs" / f"train_{name}.stderr.log").open("w", encoding="utf-8") as se:
                rc = subprocess.run(cmd, cwd=str(rt.REPO), stdout=so, stderr=se, env=env).returncode
            log("end", run=name, returncode=rc, wall_seconds=round(time.time() - t0, 1))
            if rc != 0:
                raise SystemExit(f"{name} failed rc={rc}")
    log("all_done")


if __name__ == "__main__":
    main()
