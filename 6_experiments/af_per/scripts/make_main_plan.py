"""Build a main-campaign plan from a compact spec.

spec.json = {"name": "main1", "combos": [{"profile": "F", "mcs": 3, "snrs": [12, 15], "start": 0, "stop": 100,
             "methods": ["original","ls","v3","mixed"], "priority": 0}, ...]}
One job = one (profile, MCS, packet range) stimulus holding every listed SNR; each method is a separate xsim run on it.
Packet index i maps to the same TEST-bank channel / payload / (per-SNR) noise whatever the grouping, so
stage-2 jobs (start=100, stop=200) extend, and never overlap, stage-1 jobs.

    python -B 6_experiments/af_per/scripts/make_main_plan.py 6_experiments/af_per/plans/main1_spec_v2.json     # -> work/af_per/plans/main1.json
The plan is written to <run directory>/plans (--out, else $RGBRN_AF_PER_OUT, else work/af_per); the recorded plans are in plans/ of this folder.
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("spec")
ap.add_argument("--out", default=os.environ.get("RGBRN_AF_PER_OUT") or str(rr.repo_root(HERE) / "work" / "af_per"))
a = ap.parse_args()
OUT = Path(a.out).resolve()
spec = json.loads(Path(a.spec).read_text(encoding="utf-8-sig"))
jobs = []
for c in spec["combos"]:
    jobs.append(dict(id=f"{c['profile']}_m{c['mcs']}_snr{'-'.join(f'{s:g}' for s in c['snrs'])}_p{c['start']}-{c['stop']}", profile=c["profile"], mcs=c["mcs"],
                     segments=[dict(snr=s, start=c["start"], stop=c["stop"]) for s in c["snrs"]],
                     methods=c.get("methods", ["original", "ls", "v3", "mixed"]), priority=c.get("priority", 0),
                     stage=c.get("stage", c["start"] // 100)))
plan = dict(name=spec["name"], set="main", jobs=jobs)
(OUT / "plans").mkdir(parents=True, exist_ok=True)
target = OUT / "plans" / f"{spec['name']}.json"
if target.exists():
    raise SystemExit("refusing to overwrite " + str(target))
target.write_text(json.dumps(plan, indent=1), encoding="utf-8")
print(spec["name"], len(jobs), "jobs,", sum(len(j["methods"]) for j in jobs), "method runs")
