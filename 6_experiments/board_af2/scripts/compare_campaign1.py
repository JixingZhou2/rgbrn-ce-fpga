#!/usr/bin/env python3
"""Replay consistency: packets that are bit-identical to campaign 1 (D and F, MCS3, SNR 10/12/14/15/16 dB, same packet index) must give
the same FCS outcome on the same bitstream.  Reads the packet outcomes of campaign 1 (pilot_campaign1/analysis/packet_outcomes_v3_mixed.csv of this
folder; read-only) and this campaign's {S,M}_packet_outcomes.csv.  Output replay_vs_campaign1.csv + .json
(SNR points 10 and 12 dB of D and F exist in both stages; the other points of campaign 1 are only compared where they were selected.)

    python -B 6_experiments/board_af2/scripts/compare_campaign1.py --analysis 6_experiments/board_af2/analysis --out work/board_af2_check
--analysis is the folder with S_packet_outcomes.csv and M_packet_outcomes.csv (default work/board_af2/analysis), --out the output folder
(default: --analysis; never the recorded analysis folder).
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
RECORDED = HERE.parent
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--analysis", type=Path, default=REPO / "work" / "board_af2" / "analysis")
ap.add_argument("--campaign1", type=Path, default=RECORDED / "pilot_campaign1" / "analysis" / "packet_outcomes_v3_mixed.csv")
ap.add_argument("--out", type=Path, default=None)
args = ap.parse_args()
OUT = (args.out or args.analysis).resolve()
if OUT == (RECORDED / "analysis").resolve():
    raise SystemExit("refusing to write into the recorded analysis folder; use another --out")
OUT.mkdir(parents=True, exist_ok=True)
old = {}
for r in csv.DictReader(open(args.campaign1, encoding="utf-8")):
    old[(r["point"], int(r["packet_index"]))] = (int(r["v3_ok"]), int(r["mixed_ok"]))
rows = []
for stage in ("S", "M"):
    f = args.analysis / f"{stage}_packet_outcomes.csv"
    if not f.exists():
        continue
    per = {}
    for r in csv.DictReader(open(f, encoding="utf-8")):
        prof, m, s = r["point"].split("_")
        if m != "m3":
            continue
        key = (f"{prof}_{s}", int(r["packet_index"]))
        if key in old:
            d = per.setdefault(r["point"], dict(n=0, v3_diff=0, mixed_diff=0))
            d["n"] += 1
            d["v3_diff"] += int(r["v3_ok"]) != old[key][0]
            d["mixed_diff"] += int(r["mixed_ok"]) != old[key][1]
    for pt, d in sorted(per.items()):
        rows.append(dict(stage=stage, point=pt, shared_packets=d["n"], v3_outcome_differences=d["v3_diff"],
                         mixed_outcome_differences=d["mixed_diff"]))
with open(OUT / "replay_vs_campaign1.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=["stage", "point", "shared_packets", "v3_outcome_differences", "mixed_outcome_differences"])
    w.writeheader()
    w.writerows(rows)
tot = dict(shared_packets=sum(r["shared_packets"] for r in rows), v3_differences=sum(r["v3_outcome_differences"] for r in rows),
           mixed_differences=sum(r["mixed_outcome_differences"] for r in rows))
(OUT / "replay_vs_campaign1.json").write_text(json.dumps(dict(rows=rows, total=tot), indent=1) + "\n", encoding="utf-8")
for r in rows:
    print(r)
print(tot)
