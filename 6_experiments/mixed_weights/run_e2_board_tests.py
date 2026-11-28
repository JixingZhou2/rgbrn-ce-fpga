#!/usr/bin/env python3
"""Run the board tests of the mixed-weight experiment once the mixed-weight bitstream exists.

Order
  1. verify that the build really carries the mixed A-F MEMs (verify_mixed_build.py; give --build-params <project>/cf_config/params
     to check the MEM files that your build used, otherwise the script's default, the shipped set, is compared with itself)
  2. board PER, 3 Model-B points x 200 packets, one hw_axi session
       per_mixed/run_per_campaign_mixed.py
     with the case list that make_mixed_per_cases.py wrote for your build
     (<repo>/work/mixed_weights/per_mixed/per_mixed_cases.json) when that file exists, else with the tracked
     list of the recorded run (which accepts only the bitstream of the first mixture build)
  3. board CE bit-exact under mixed weights (run_ce_mixed.py, 3 cases)
  4. analyses: analyze_mixed_per.py, analyze_mixed_ce.py (they read the tracked records of the recorded run)
Every step logs under <repo>/work/mixed_weights/logs/ and writes its products to
<repo>/work/mixed_weights/ (the recorded evidence tracked in this folder is not touched).

Needs: the board (ZCU102 over JTAG), Vivado 2025.2 with hw_server, your mixed bitstream
(not distributed; mw_paths.py) and the IQ cohort asset (5_board/per_campaign/iq_cohort).  Use --dry
to print the plan without touching any hardware.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

PY = sys.executable
LOGS = mw_paths.OUT_DIR / "logs"
OWN_CASES = mw_paths.OUT_DIR / "per_mixed" / "per_mixed_cases.json"    # written by make_mixed_per_cases.py (default --out)


def run(name, args, timeout, dry):
    log = LOGS / ("e2_" + name + ".log")
    cmd = [PY, "-B", *[str(a) for a in args]]
    if dry:
        print("[plan] %-14s %s" % (name, " ".join(cmd)), flush=True)
        return 0
    LOGS.mkdir(parents=True, exist_ok=True)
    started = time.time()
    print("[%s] START %s" % (time.strftime("%H:%M:%S"), name), flush=True)
    with log.open("w", encoding="utf-8") as fh:
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout)
    print("[%s] %-14s exit=%d wall=%.1fs log=%s" % (
        time.strftime("%H:%M:%S"), name, proc.returncode, time.time() - started, mw_paths.rel(log)), flush=True)
    return proc.returncode


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry", action="store_true", help="print the plan only; no board access")
    ap.add_argument("--build-params", type=Path, help="MEM directory of your build, passed on to verify_mixed_build.py")
    args = ap.parse_args(argv)
    bit = mw_paths.bitstream_mixed()
    if not args.dry and not bit.is_file():
        print("mixed bitstream missing:", bit)
        return 2
    per = [HERE / "per_mixed" / "run_per_campaign_mixed.py", "--timeout-s", "1800"]
    if OWN_CASES.is_file():                      # case list bound to your file; else the tracked list of the recorded run
        per += ["--cases", OWN_CASES]
    verify = [HERE / "verify_mixed_build.py"]
    if args.build_params:
        verify += ["--build-params", args.build_params]
    steps = [
        ("verify_build", verify, 600),
        ("per_mixed", per, 3600),
        ("ce_mixed", [HERE / "run_ce_mixed.py", "--timeout-s", "900"], 1800),
        ("analyze_per", [HERE / "analyze_mixed_per.py"], 600),
        ("analyze_ce", [HERE / "analyze_mixed_ce.py"], 600),
    ]
    failures = []
    for name, step_args, timeout in steps:
        rc = run(name, step_args, timeout, args.dry)
        if rc != 0:
            failures.append((name, rc))
            print("STEP FAILED:", name, rc, flush=True)
    print("E2-ORCHESTRATOR-%s failures=%s" % ("PASS" if not failures else "FAIL", failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
