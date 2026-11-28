"""PER vs SNR with Wilson 95 % bars (summary.csv).

    python -B 6_experiments/af_per/scripts/plot_per.py --out work/af_per_summary [--summary-dir <dir with summary.csv>]
--summary-dir defaults to this folder (the recorded summary.csv); writes per_vs_snr.png into --out (never the recorded folder).
"""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RECORDED = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--summary-dir", default=str(RECORDED))
a = ap.parse_args()
OUT = Path(a.out).resolve()
if OUT == RECORDED:
    raise SystemExit("refusing to write into the folder of the recorded results; use another --out")
OUT.mkdir(parents=True, exist_ok=True)
rows = list(csv.DictReader((Path(a.summary_dir) / "summary.csv").open(encoding="utf-8")))
style = {"original": ("Original openwifi CE", "tab:gray", "s"), "ls": ("LS", "tab:blue", "o"),
         "v3": ("RG-BRN, TGn-B weights", "tab:orange", "^"), "mixed": ("RG-BRN, mixed A-F weights", "tab:green", "D")}
fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True)
for ax, prof in zip(axes, ("F", "D")):
    for m, (lab, col, mk) in style.items():
        pts = sorted((float(r["snr_db"]), float(r["per"]), float(r["wilson95_low"]), float(r["wilson95_high"]), int(r["packets"]))
                     for r in rows if r["profile"] == prof and r["method"] == m)
        if not pts:
            continue
        off = {"original": -0.18, "ls": -0.06, "v3": 0.06, "mixed": 0.18}[m]
        x = [p[0] + off for p in pts]
        ax.errorbar(x, [p[1] for p in pts], yerr=[[p[1] - p[2] for p in pts], [p[3] - p[1] for p in pts]], color=col, marker=mk,
                    ms=4, lw=1, capsize=2, label=lab)
    ax.set_title(f"TGn-{prof}, MCS3 (n = 15-25 packets/point)")
    ax.set_xlabel("SNR (dB)")
    ax.grid(alpha=.3)
axes[0].set_ylabel("PER (Wilson 95 %)")
axes[0].legend(fontsize=7)
fig.tight_layout()
fig.savefig(OUT / "per_vs_snr.png", dpi=150)
print("ok")
