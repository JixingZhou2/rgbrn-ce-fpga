"""Pooled paired comparisons over the SNR points of one profile (identical packets across methods) -> pooled_paired.csv.

    python -B 6_experiments/af_per/scripts/pooled.py --out work/af_per_summary [--root <dir with results/main1, results/main2>]
--root defaults to this folder (the recorded results); the output directory is never the recorded folder.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from summarize import load, wilson, sign_test_p, OUT as RECORDED  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--root", default=None)
a = ap.parse_args()
out = Path(a.out).resolve()
if out == RECORDED:
    raise SystemExit("refusing to write into the folder of the recorded results; use another --out")
out.mkdir(parents=True, exist_ok=True)

rows = load(["main1", "main2"], a.root)
if not rows:
    raise SystemExit("pooled: no result file results/{main1,main2}/*.json below %s" % (a.root or RECORDED))
succ = {}
for r in rows:
    for p in r["per_packet"]:
        succ[(r["profile"], p["snr_db"], p["packet_id"], r["method"])] = p["success"]
pairs = [("mixed", "v3"), ("mixed", "ls"), ("v3", "ls"), ("original", "ls"), ("mixed", "original"), ("v3", "original")]
groups = {"F 12+15 dB (waterfall)": ("F", {12.0, 15.0}), "F 12-21 dB (all)": ("F", {12.0, 15.0, 18.0, 21.0}),
          "D 12+15 dB (all)": ("D", {12.0, 15.0})}
with (out / "pooled_paired.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["group", "method_a", "method_b", "packets_common", "errors_a", "errors_b", "per_a", "per_b", "only_a_fails",
                "only_b_fails", "sign_test_p", "per_a_wilson95", "per_b_wilson95"])
    for name, (prof, snrs) in groups.items():
        ids = lambda m: {(k[1], k[2]) for k in succ if k[0] == prof and k[3] == m and k[1] in snrs}
        for a_, b in pairs:
            common = sorted(ids(a_) & ids(b))
            if not common:
                continue
            ea = sum(not succ[(prof, s, i, a_)] for s, i in common)
            eb = sum(not succ[(prof, s, i, b)] for s, i in common)
            oa = sum((not succ[(prof, s, i, a_)]) and succ[(prof, s, i, b)] for s, i in common)
            ob = sum(succ[(prof, s, i, a_)] and (not succ[(prof, s, i, b)]) for s, i in common)
            n = len(common)
            la, ha = wilson(ea, n)
            lb, hb = wilson(eb, n)
            w.writerow([name, a_, b, n, ea, eb, f"{ea / n:.3f}", f"{eb / n:.3f}", oa, ob, f"{sign_test_p(oa, ob):.4g}",
                        f"[{la:.3f},{ha:.3f}]", f"[{lb:.3f},{hb:.3f}]"])
print("ok")
