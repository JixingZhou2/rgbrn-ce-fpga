"""Failure-reason census and per-job bookkeeping (clipping, guard counters, wall time) -> failure_reasons.csv, jobs.csv.

    python -B 6_experiments/af_per/scripts/failure_report.py --out work/af_per_summary main1 main2 [--root <dir with results/<plan>/*.json>]
--root defaults to this folder (the recorded results); the output directory is never the recorded folder.
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

RECORDED = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("plans", nargs="*", default=["main1"])
ap.add_argument("--out", required=True)
ap.add_argument("--root", default=str(RECORDED))
a = ap.parse_args()
out = Path(a.out).resolve()
if out == RECORDED:
    raise SystemExit("refusing to write into the folder of the recorded results; use another --out")
out.mkdir(parents=True, exist_ok=True)
rows, jobs = [], []
for plan in a.plans:
    for f in sorted((Path(a.root) / "results" / plan).glob("*.json")):
        if f.name.endswith(".FAILED.json"):
            continue
        r = json.loads(f.read_text(encoding="utf-8"))
        g = r["guard"] or {}
        jobs.append([plan, r["case_id"], r["method"], r["packets"], r["errors"], r["clipped"], g.get("rejects"), g.get("accepts"),
                     g.get("unknowns"), f"{r['wall_seconds']:.0f}", r["finished_utc"], r["backend"], r["stimulus_sha256"][:16]])
        c = Counter()
        for p in r["per_packet"]:
            if not p["success"]:
                c[(p["snr_db"], tuple(p["reasons"]))] += 1
        for (snr, reasons), n in sorted(c.items()):
            rows.append([r["profile"], r["mcs"], f"{snr:g}", r["method"], n, "+".join(reasons)])
if not jobs:
    raise SystemExit("failure_report: no result file results/<plan>/*.json below %s for: %s" % (a.root, ", ".join(a.plans)))
with (out / "failure_reasons.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["profile", "mcs", "snr_db", "method", "failed_packets", "reasons"])
    w.writerows(rows)
with (out / "jobs.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["plan", "case_id", "method", "packets", "errors", "clipped_components", "guard_rejects", "guard_accepts",
                "guard_unknowns", "wall_seconds", "finished_utc", "backend", "stimulus_sha256_16"])
    w.writerows(jobs)
print(len(jobs), "jobs;", sum(r[4] for r in rows), "failed packets across methods")
