"""TGn A-F full-PHY PER campaign driver (stimulus generation + parallel xsim/C++-DPI receiver runs).

Sub-commands
  make-cases --plan plan.json            build the shared stimuli + cases json for a plan (idempotent)
  run        --plan plan.json [--workers N]   run every (case, method) job; resumable; per-job result json
                                              exit 0 only when every queued job completed (3 or more workers
                                              serve all three back-end kinds; a kind without a slot is refused)
Both reuse, unmodified, the frozen receiver back end (scripts/system_error_rate_backend.py), the
initial-FFT-window guard (scripts/system_error_window_guard.py) and the PER decision code
(paper_experiments/system_error_metrics.analyze_case) of the TGn-B system campaigns, i.e. the
campaign root 3_simulation/system_per_cpp of this repository (read its README first: Vivado XSim 2025.2 with the
AMD Viterbi IP licence, `cesim_min/tools/prepare_cesim_min.py` once).

Locations
  run directory   --out, else $RGBRN_AF_PER_OUT, else work/af_per (git-ignored): plans/, stimuli/, backends/, results/, logs/, assets/
  mixed C++ header  <run directory>/assets/mixed_af_weights.h, made by
                  (cd 3_simulation; python -B -m paper_experiments.export_cpp --checkpoint ../2_training/checkpoints/tgn_af/mixed_af/best.pt --out ../work/af_per/assets/mixed_af_weights.h)
  V3 C++ header   3_simulation/cpp/receiver_checkpoint_weights.h (bound to 2_training/checkpoints/paper_model)
  plan files      the recorded plans of this folder (plans/main1.json, plans/main2.json, plans/smoke.json) or your own
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
import traceback
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
OUT = Path(os.environ.get("RGBRN_AF_PER_OUT") or (REPO / "work" / "af_per")).resolve()
ROOT = REPO / "3_simulation" / "system_per_cpp"          # campaign root: scripts/, paper_experiments/, cesim_min/
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))

V3_HEADER = REPO / "3_simulation" / "cpp" / "receiver_checkpoint_weights.h"
MIXED_HEADER = OUT / "assets/mixed_af_weights.h"
# method -> (backend kind, receiver mode)   mode -1 original openwifi CE, 0 LS, 1 binary C++ CE
METHODS = {"original": ("orig", -1), "ls": ("v3", 0), "v3": ("v3", 1), "mixed": ("mixed", 1)}
KINDS = {"orig": dict(estimator="original_openwifi", weights=None),
         "v3": dict(estimator="cpp", weights=V3_HEADER),
         "mixed": dict(estimator="cpp", weights=MIXED_HEADER)}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def snr_tag(snr):
    return f"{snr:g}".replace(".", "p").replace("-", "m")


def make_cases(plan_path):
    """Plan = {"name","set","jobs":[{"id","profile","mcs","segments":[{"snr","start","stop"}],"methods","priority","stage"}]}.
    One job = one stimulus file = one xsim run per method (xsim start-up costs ~200 s, so jobs are long)."""
    import af_stimuli as S
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
    name, set_name = plan["name"], plan["set"]
    banks, records, cases = {}, {}, []
    cases_path = OUT / "plans" / f"{name}_cases.json"
    if cases_path.exists():
        return json.loads(cases_path.read_text(encoding="utf-8"))
    for job in plan["jobs"]:
        profile, mcs = job["profile"], job["mcs"]
        if profile not in banks:
            banks[profile] = S.load_test_bank(profile)
        if mcs not in records:
            records[mcs] = S.waveform_records(mcs)
        recs, wsha = records[mcs]
        segments = [(float(s["snr"]), list(range(s["start"], s["stop"]))) for s in job["segments"]]
        case_id = f"{name}_{job['id']}"
        dest = OUT / "stimuli" / name / case_id
        if not dest.exists():
            S.build_case(dest, profile=profile, mcs=mcs, segments=segments, bank=banks[profile], records=recs,
                         set_name=set_name)
        man = dest / "packet_manifest.json"
        m = json.loads(man.read_text(encoding="utf-8"))
        cases.append(dict(case_id=case_id, plan=name, set=set_name, profile=profile, mcs=mcs, segments=job["segments"],
                          packet_count=len(m["packets"]), methods=job["methods"], priority=job.get("priority", 0),
                          stage=job.get("stage", 0), stimulus=m["stimulus_file"], stimulus_sha256=m["stimulus_sha256"],
                          manifest=str(man), manifest_sha256=S.file_sha256(man), stride_samples=m["stride_samples"],
                          waveform_manifest_sha256=wsha))
    (OUT / "plans").mkdir(parents=True, exist_ok=True)
    atomic(cases_path, cases)
    return cases

# ---------------------------------------------------------------------------------------------
COMPILE_SEM = threading.Semaphore(2)   # xelab needs ~1.2 GB each; never more than two at once


def ensure_backend(slot, kind, log):
    from scripts import system_error_rate_backend as backend
    from scripts.system_error_window_guard import apply_guard
    d = OUT / "backends" / f"s{slot:02d}_{kind}"
    spec = KINDS[kind]
    needs = (not d.exists()) or json.loads((d / "backend.json").read_text(encoding="utf-8"))["status"] != "compiled"
    if needs:
        with COMPILE_SEM:
            while available_gb() < MIN_FREE_GB + 1.5:
                time.sleep(20)
            t0 = time.time()
            if not d.exists():
                backend.prepare_backend(d, weights_header=spec["weights"], estimator=spec["estimator"])
                apply_guard(d)
            backend.compile_backend(d)
            log(f"backend {d.name} prepared+guarded+compiled in {time.time() - t0:.0f}s")
    return d


def parse_log(simulate_log):
    text = Path(simulate_log).read_text(errors="replace")
    info = {}
    for line in text.splitlines():
        if line.startswith("SYSTEM_WINDOW_GUARD_COUNTS"):
            info["guard"] = dict(kv.split("=") for kv in line.split()[1:])
        if line.startswith("SYSTEM_CASE_COMPLETE"):
            info["complete"] = line.strip()
    return info


def run_job(slot, case, method, log, timeout=21600):
    from scripts import system_error_rate_backend as backend
    from paper_experiments.system_error_metrics import analyze_case
    kind, mode = METHODS[method]
    d = ensure_backend(slot, kind, log)
    attempts = sorted(p for p in (d / "cases").glob(f"{case['case_id']}_{method}__a*")) if (d / "cases").exists() else []
    n = len(attempts) + 1
    name = f"{case['case_id']}_{method}__a{n:02d}"
    ACTIVE[slot] = dict(dir=d / "cases" / name, t=time.time())
    try:
        raw = backend.run_case(d, stimulus=case["stimulus"], case_name=name, mode=mode, timeout_seconds=timeout,
                               packet_stride_samples=case["stride_samples"])
    finally:
        ACTIVE.pop(slot, None)
    manifest = json.loads(Path(case["manifest"]).read_text(encoding="utf-8"))
    metrics = analyze_case(raw["output_dir"], manifest, bootstrap_replicates=0)
    info = parse_log(Path(raw["output_dir"]) / "simulate.log")
    meta = {p["packet_id"]: p for p in manifest["packets"]}
    per = [dict(packet_id=r["packet_id"], packet_index=meta[r["packet_id"]]["packet_index"],
                snr_db=meta[r["packet_id"]]["injected_snr_db"], channel_id=r["channel_id"],
                success=bool(r["packet_success"]), header_ok=r["header_ok"], psdu_complete=r["psdu_complete"],
                fcs_pass=r["fcs_pass"], detected=r["detected"], reasons=r["failure_reasons"])
           for r in metrics["per_packet"]]
    agg = metrics["aggregate"]
    return dict(status="completed", case_id=case["case_id"], method=method, mode=mode, backend=d.name,
                profile=case["profile"], mcs=case["mcs"], segments=case["segments"], set=case["set"],
                packets=agg["transmitted_packets"], errors=agg["packet_errors"],
                clipped=sum(p["clipped_components"] for p in manifest["packets"]),
                stimulus_sha256=case["stimulus_sha256"], manifest_sha256=case["manifest_sha256"],
                raw_case_json=str(Path(raw["output_dir"]) / "case.json"), wall_seconds=raw["wall_seconds"],
                finished_utc=now(), guard=info.get("guard"), complete=info.get("complete"),
                weights_sha256=raw["weights"]["source_sha256"] if raw.get("weights_used") else None,
                per_packet=per, diagnostics=metrics["diagnostics"])


MIN_FREE_GB = 1.8   # start a new job only if at least this much physical memory is available
KILL_BELOW_GB = 0.0  # watchdog: terminate the newest simulation (job is re-queued) if availability falls below this
ACTIVE, KILLED = {}, set()
# worker slot -> back-end kinds it may run (each kind = one compiled snapshot per slot; compiling is slow under load)
WORKER_KINDS = {0: {"v3"}, 3: {"v3"}, 4: {"v3"}, 5: {"v3"}, 6: {"v3"}, 9: {"v3"}, 1: {"mixed"}, 7: {"mixed"}, 8: {"mixed"},
                2: {"orig"}}


def available_gb():
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
    s = MS()
    s.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return s.ullAvailPhys / 2 ** 30


class JobQueue:
    """Priority-ordered job list; a worker prefers the first job whose back-end kind it has already compiled."""

    def __init__(self, jobs):
        self.jobs, self.lock = list(jobs), threading.Lock()

    def take(self, kinds):
        """First job (priority order) whose back-end kind this worker slot owns."""
        with self.lock:
            for j in self.jobs:
                if METHODS[j[1]][0] in kinds:
                    self.jobs.remove(j)
                    return j
            return None


def run(plan_path, workers, slots=None):
    cases = make_cases(plan_path)
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
    name = plan["name"]
    res_dir = OUT / "results" / name
    res_dir.mkdir(parents=True, exist_ok=True)
    (OUT / "logs").mkdir(parents=True, exist_ok=True)
    logf = (OUT / "logs" / f"run_{name}.log").open("a", encoding="utf-8", buffering=1)
    lock = threading.Lock()

    def log(msg):
        with lock:
            logf.write(f"{now()} {msg}\n")

    jobs = []
    for c in cases:
        for m in c["methods"]:
            if not (res_dir / f"{c['case_id']}__{m}.json").exists():
                jobs.append((c, m))
    jobs.sort(key=lambda cm: (cm[0]["stage"], cm[0]["priority"], cm[0]["case_id"], cm[1]))
    used = list(slots) if slots else list(range(workers))
    owned = set().union(*(WORKER_KINDS.get(s, {"v3", "mixed", "orig"}) for s in used))
    orphan = sorted({METHODS[m][0] for _c, m in jobs} - owned)
    if orphan:      # checked before any lock is removed or simulator started: these jobs would be skipped silently
        raise SystemExit("af_per run: no worker slot of %s runs the back-end kind(s) %s of queued jobs (WORKER_KINDS: "
                         "slot 2 = orig, 1/7/8 = mixed, 0/3/4/5/6/9 = v3); use --workers 3 or more, or --slots"
                         % (used or "none", ", ".join(orphan)))
    q = JobQueue(jobs)
    total, state = len(jobs), dict(done=0, failed=0, wall=0.0)
    log(f"START plan={name} jobs={total} workers={workers}")
    if not slots:   # a second master with an explicit slot list must never touch the locks of the first one
        for p in (OUT / "backends").glob("*/backend.lock"):
            p.unlink()

    def progress():
        atomic(OUT / "logs" / f"progress_{name}.json", dict(updated=now(), total=total, **state))

    start_lock = threading.Lock()

    def worker(slot):
        built = set()
        while True:
            while available_gb() < MIN_FREE_GB and q.jobs:
                time.sleep(20)
            if not any(METHODS[j[1]][0] in WORKER_KINDS.get(slot, {"v3", "mixed", "orig"}) for j in list(q.jobs)):
                return
            with start_lock:
                item = q.take(WORKER_KINDS.get(slot, {"v3", "mixed", "orig"}))
                if item is not None:
                    time.sleep(25)   # let the new simulator allocate before the next worker re-checks memory
            if item is None:
                return
            case, method = item
            built.add(METHODS[method][0])
            for attempt in (1, 2):
                try:
                    res = run_job(slot, case, method, log)
                    atomic(res_dir / f"{case['case_id']}__{method}.json", res)
                    with lock:
                        state["done"] += 1
                        state["wall"] += res["wall_seconds"]
                    log(f"DONE {case['case_id']} {method} errors={res['errors']}/{res['packets']} "
                        f"wall={res['wall_seconds']:.0f}s slot={slot} guard={res['guard']}")
                    break
                except Exception as exc:  # preserve evidence, retry once, never drop silently
                    if slot in KILLED:
                        KILLED.discard(slot)
                        with q.lock:
                            q.jobs.insert(0, item)
                        log(f"REQUEUE (memory watchdog) {case['case_id']} {method} slot={slot}")
                        time.sleep(60)
                        break
                    log(f"FAIL attempt={attempt} {case['case_id']} {method} slot={slot}: {exc}\n{traceback.format_exc()}")
                    if attempt == 2:
                        with lock:
                            state["failed"] += 1
                        print(f"FAILED {case['case_id']} {method}: {exc}", flush=True)
                        atomic(res_dir / f"{case['case_id']}__{method}.FAILED.json",
                               dict(case_id=case["case_id"], method=method, error=str(exc), utc=now()))
            progress()

    def monitor():
        import subprocess
        mem = OUT / "logs" / f"mem_{name}.csv"
        while True:
            try:
                n = subprocess.run(["tasklist", "/FI", "IMAGENAME eq xsimk.exe", "/NH"], capture_output=True, text=True).stdout.count("xsimk.exe")
                with mem.open("a", encoding="utf-8") as fh:
                    fh.write(f"{now()},{available_gb():.2f},{n}\n")
            except Exception:
                pass
            time.sleep(60)

    def watchdog():
        import subprocess
        while True:
            time.sleep(10)
            try:
                if available_gb() < KILL_BELOW_GB and ACTIVE:
                    slot = max(ACTIVE, key=lambda s: ACTIVE[s]["t"])
                    info = json.loads((ACTIVE[slot]["dir"] / "simulate.command.json").read_text(encoding="utf-8"))
                    KILLED.add(slot)
                    subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"], capture_output=True)
                    log(f"WATCHDOG killed slot {slot} ({ACTIVE[slot]['dir'].name}) at {available_gb():.2f} GB available")
                    time.sleep(60)
            except Exception as exc:
                log(f"watchdog error {exc}")

    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=monitor, daemon=True).start()
    threads = [threading.Thread(target=worker, args=(s,), daemon=False) for s in (slots if slots else range(workers))]
    for t in threads:
        t.start()
        time.sleep(2)
    for t in threads:
        t.join()
    progress()
    log(f"END plan={name} {state}")
    left = total - state["done"]
    print(f"af_per run {name}: {state['done']} of {total} queued jobs completed, {state['failed']} failed, "
          f"{left - state['failed']} not run; log {OUT / 'logs' / f'run_{name}.log'}", flush=True)
    return 1 if left else 0


def main():
    global OUT, MIXED_HEADER
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="run directory (default $RGBRN_AF_PER_OUT, else work/af_per)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("make-cases"); p.add_argument("--plan", required=True)
    p = sub.add_parser("run"); p.add_argument("--plan", required=True); p.add_argument("--workers", type=int, default=10); p.add_argument("--slots", default="")
    a = ap.parse_args()
    if a.out:
        OUT = Path(a.out).resolve()
        MIXED_HEADER = OUT / "assets/mixed_af_weights.h"
        KINDS["mixed"]["weights"] = MIXED_HEADER
    if a.cmd == "make-cases":
        c = make_cases(a.plan)
        print(len(c), "cases")
        return 0
    return run(a.plan, a.workers, [int(x) for x in a.slots.split(",") if x != ""])


if __name__ == "__main__":
    raise SystemExit(main())
