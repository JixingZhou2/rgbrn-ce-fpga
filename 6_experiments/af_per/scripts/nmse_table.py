"""Extract per-profile / per-SNR NMSE (dB) of LS, TGn-B weights and mixed weights from the A-F campaign (read-only).

    python -B 6_experiments/af_per/scripts/nmse_table.py --out work/af_per_summary/nmse_af_test_per_snr.csv
Source: 6_experiments/tgn_af/eval/af_test_analysis/table_model_snr.csv (tracked).  The output file must not exist; the recorded
copy is assets/nmse_af_test_per_snr.csv of this folder.
"""
import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True, type=Path)
ap.add_argument("--src", type=Path, default=rr.repo_root(HERE) / "6_experiments" / "tgn_af" / "eval" / "af_test_analysis" / "table_model_snr.csv")
a = ap.parse_args()
if a.out.exists():
    raise SystemExit("refusing to overwrite " + str(a.out))
rows = list(csv.DictReader(a.src.open(encoding="utf-8-sig")))
want = {"ls": "ls", "RG-BRN-TGnB": "tgnb", "RG-BRN-MixedAF": "mixed"}
tab = {}
for r in rows:
    m = r["method"]
    if m in want:
        tab.setdefault((r["model_letter"], float(r["snr_db"])), {})[want[m]] = float(r["linear_mean_nmse_db"])
a.out.parent.mkdir(parents=True, exist_ok=True)
with a.out.open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["profile", "snr_db", "nmse_ls_db", "nmse_tgnb_db", "nmse_mixed_db", "gain_tgnb_vs_ls_db",
                "gain_mixed_vs_ls_db", "gain_mixed_vs_tgnb_db"])
    for (p, s) in sorted(tab):
        d = tab[(p, s)]
        w.writerow([p, f"{s:g}", f"{d['ls']:.3f}", f"{d['tgnb']:.3f}", f"{d['mixed']:.3f}", f"{d['ls'] - d['tgnb']:.3f}",
                    f"{d['ls'] - d['mixed']:.3f}", f"{d['tgnb'] - d['mixed']:.3f}"])
print("wrote", a.out, len(tab), "rows")
