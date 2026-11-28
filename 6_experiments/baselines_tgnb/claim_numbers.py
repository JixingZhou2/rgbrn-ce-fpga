"""Print the numbers the README quotes, computed from the recorded (or re-run) CSV tables.

    python -B 6_experiments/baselines_tgnb/claim_numbers.py [--dir work/baselines_tgnb]

Macro NMSE and the gap to RG-BRN V3 of every estimator (macro_summary_practical_baselines.csv), the
gap over the SNR range 0-20 dB (equal-weight mean of the five per-SNR linear means taken from
nmse_by_snr_practical_baselines.csv) and the per-SNR table.  Standard library only.
"""
import argparse
import csv
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = ("ls", "ws_smooth", "dft_window", "lowrank_pca", "linear_wiener", "lmmse_est_cov_est_noise", "rgbrn_v3")
ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
ap.add_argument("--dir", type=Path, default=HERE / "recorded")
ap.add_argument("--ref", type=Path, default=None, help="retained_reference_methods.csv (default: <dir>)")
a = ap.parse_args()

with (a.dir / "macro_summary_practical_baselines.csv").open(newline="", encoding="utf-8") as f:
    macro = {r["method"]: r for r in csv.DictReader(f)}
snr = {}
with (a.dir / "nmse_by_snr_practical_baselines.csv").open(newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        snr.setdefault(r["method"], {})[float(r["snr_db"])] = float(r["nmse_db"])


def macro_range(method, lo, hi):
    v = [10 ** (x / 10) for s, x in snr[method].items() if lo <= s <= hi]
    return 10 * math.log10(sum(v) / len(v))


rg = float(macro["rgbrn_v3"]["macro_nmse_db"])
print("macro NMSE (dB) over 0:5:40 dB, 13,824 test pairs; gap = estimator minus RG-BRN V3")
for m in ORDER:
    r = macro[m]
    print("  %-26s %9.3f  [%8.3f, %8.3f]  gap %+7.3f  high-SNR(>=25 dB) %8.3f" % (
        m, float(r["macro_nmse_db"]), float(r["macro_ci_low_db"]), float(r["macro_ci_high_db"]),
        float(r["macro_nmse_db"]) - rg, float(r["highsnr_ge25_macro_db"])))
l = macro_range("lmmse_est_cov_est_noise", 0, 20)
g = macro_range("rgbrn_v3", 0, 20)
print("macro over 0-20 dB: covariance LMMSE %.3f, RG-BRN %.3f, RG-BRN minus LMMSE %+.3f dB" % (l, g, g - l))
ref = a.ref or (a.dir / "retained_reference_methods.csv")
with ref.open(newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["method"] == "openwifi_lltf":
            ow = float(r["macro_nmse_db"])
            print("openwifi L-LTF smoother macro %.3f dB; RG-BRN is %.2f dB lower" % (ow, ow - rg))
print("per-SNR NMSE (dB)")
levels = sorted(next(iter(snr.values())))
print("  %-26s" % "SNR dB" + "".join("%8.0f" % s for s in levels))
for m in ORDER:
    print("  %-26s" % m + "".join("%8.2f" % snr[m][s] for s in levels))
