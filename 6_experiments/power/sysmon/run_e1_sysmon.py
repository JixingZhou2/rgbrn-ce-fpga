#!/usr/bin/env python3
"""E1 partial: measure on-chip temperature and rail voltages with the ZCU102 SYSMON
through the Vivado hardware manager (idle vs full 160-batch PER load).

Vivado exposes the PL SYSMON (xczu9_0/SYSMON) and PS SYSMON (arm_dap_1/SYSMON) as
hw_sysmon nodes.  They provide measured die temperature and supply voltages.  They
have NO current channel, so they cannot produce a measured power number; the
paper's measured power comes from the INA226 rail monitors (../README.md).  This run
documents the measured operating point (idle vs load).

Needs the board (JTAG), Vivado 2025.2, the V3 bitstream and the IQ cohort asset.  The recorded run is
tracked here (sysmon.csv, e1_sysmon_measurement.json).  Run products go to <repo>/work/power/sysmon/
(git-ignored) so the recorded files are not overwritten.  The products of an earlier run in the output
folder are removed before Vivado starts; a Vivado exit code other than 0 ends the script without a
measurement.

Environment: $VIVADO / $CF_VIVADO / $HWAXI_VIVADO (Vivado install directory or vivado.bat; else vivado
on PATH), $RGBRN_JTAG_SERIAL (cable serial, optional).
Output: <out>/e1_sysmon_measurement.json, <out>/sysmon.csv, campaign CSV/JSONL
Exit status: 0 = 160 batches, all PASS; 1 otherwise.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _find_repo():
    env = os.environ.get("RGBRN_ROOT")
    if env:
        return Path(env).resolve()
    for parent in HERE.parents:
        if (parent / "tools" / "repo_root.py").is_file():
            return parent
    raise SystemExit("repository root not found; set RGBRN_ROOT")


def _find_vivado():
    sys.path.append(str(REPO / "tools"))
    import repo_root
    try:
        return str(repo_root.vivado_bat())
    except repo_root.ToolNotFound as exc:
        raise SystemExit("vivado not found: %s" % exc)


REPO = _find_repo()
PY = sys.executable
TCL = HERE / "e1_sysmon_per.tcl"
SRC_JOB = REPO / "work" / "board_per" / "harness" / "per_campaign_job.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=REPO / "work" / "power" / "sysmon")
    ap.add_argument("--job", type=Path, default=SRC_JOB,
                    help="campaign job (run 5_board/harness/run_per_campaign.py --prepare-only first)")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""))
    args = ap.parse_args(argv)
    OUT = args.out.resolve()
    if OUT == HERE or HERE in OUT.parents:
        raise SystemExit("run products do not go into the tracked experiment folder: choose another --out")
    OUT.mkdir(parents=True, exist_ok=True)
    if not args.job.is_file():
        raise SystemExit("campaign job missing: %s (run 5_board/harness/run_per_campaign.py --prepare-only)" % args.job)
    job = json.loads(args.job.read_text(encoding="utf-8"))
    job["csv_file"] = str(OUT / "board_per_batches.csv")
    job["jsonl_file"] = str(OUT / "board_per_runs.jsonl")
    job_path = OUT / "e1_sysmon_job.json"
    job_path.write_text(json.dumps(job, indent=1), encoding="utf-8")
    print("job:", job_path, "batches:", len(job.get("batches") or []),
          "bitstream:", job.get("bit"))
    log = OUT / "logs" / "e1_sysmon_console.log"
    log.parent.mkdir(exist_ok=True)
    cmd = [_find_vivado(), "-mode", "batch", "-nojournal", "-nolog", "-notrace", "-source", str(TCL),
           "-tclargs", "-job", str(job_path), "-outdir", str(OUT), "-name", "e1_sysmon_per"]
    if args.cable:
        cmd += ["-cable", args.cable]
    for name in ("sysmon.csv", "board_per_batches.csv", "board_per_runs.jsonl", "e1_sysmon_measurement.json"):
        (OUT / name).unlink(missing_ok=True)      # products of an earlier run must not pass for those of this one
    started = time.time()
    with log.open("w", encoding="utf-8") as fh:
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=1800)
    print("vivado exit=%d wall=%.1fs log=%s" % (proc.returncode, time.time() - started, log))
    if proc.returncode != 0:
        raise SystemExit("Vivado exited with %d: no measurement written (see %s)" % (proc.returncode, log))
    # parse sysmon.csv
    sm = OUT / "sysmon.csv"
    if not sm.is_file():
        raise SystemExit("sysmon.csv missing")
    import csv
    with sm.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise SystemExit("sysmon.csv empty")
    cols = [c for c in rows[0].keys() if c.endswith("_v") or c.endswith("_c")]
    groups = {"idle": [], "load": [], "post_run_idle": []}
    for row in rows:
        tag = row["tag"]
        if tag == "post-run-idle":      # tested first: it also starts with "post-", the tag of a finished batch
            groups["post_run_idle"].append(row)
        elif tag.startswith("pre-") or tag.startswith("post-"):
            groups["load"].append(row)
        elif tag == "idle":
            groups["idle"].append(row)

    def stats(rows_subset, col):
        vals = []
        for row in rows_subset:
            v = (row.get(col) or "").strip()
            if v:
                try:
                    vals.append(float(v))
                except ValueError:
                    pass
        if not vals:
            return None
        return {"n": len(vals), "mean": round(statistics.fmean(vals), 4),
                "min": min(vals), "max": max(vals)}

    def load_rows():
        with (OUT / "board_per_batches.csv").open(encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))

    per = load_rows()
    failed = [r for r in per if r.get("status") != "PASS"]
    doc = {
        "schema": "tcas1_supp.e1_sysmon/1",
        "task": ("E1 partial: measured on-chip SYSMON operating point (temperature and rail "
                 "voltages) idle vs under the full 160-batch PER load"),
        "important_limit": ("hw_sysmon has no current channel: this cannot produce measured "
                            "power. The measured power of the paper comes from the ZCU102 INA226 "
                            "rail monitors, read through the PS (6_experiments/power)."),
        "bitstream": job.get("bit"),
        "bitstream_sha256": job.get("bitstream_sha256"),
        "campaign_batches": len(per),
        "campaign_failures": len(failed),
        "sysmon_csv": "sysmon.csv",
        "samples": {name: len(rows_subset) for name, rows_subset in groups.items()},
        "idle": {col: stats(groups["idle"], col) for col in cols},
        "load": {col: stats(groups["load"], col) for col in cols},
        "post_run_idle": {col: stats(groups["post_run_idle"], col) for col in cols},
        "status": "PASS" if len(per) == 160 and not failed else "REVIEW",
    }
    (OUT / "e1_sysmon_measurement.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps({"status": doc["status"], "samples": doc["samples"],
                      "idle_temp": (doc["idle"].get("pl_temp_c") or {}),
                      "load_temp": (doc["load"].get("pl_temp_c") or {}),
                      "load_vccint": (doc["load"].get("pl_vccint_v") or {})}, indent=1))
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
