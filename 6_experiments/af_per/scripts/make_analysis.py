"""Join PER summary with the A-F NMSE campaign numbers -> analysis_tables.md / alignment.csv (all DERIVED labels explicit).

NMSE (dB) at an arbitrary SNR is linearly interpolated between the campaign's 5-dB grid points (DERIVED).

    python -B 6_experiments/af_per/scripts/make_analysis.py --out work/af_per_summary [--summary-dir <dir with summary.csv, paired.csv>]
--summary-dir defaults to this folder (the recorded summary.csv and paired.csv; pass the --out of summarize.py to use a re-run);
the NMSE table is assets/nmse_af_test_per_snr.csv of this folder (--nmse-csv).  The output directory is never the recorded folder.
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

RECORDED = Path(__file__).resolve().parent.parent
METHODS = ["original", "ls", "v3", "mixed"]
LABEL = {"original": "Original CE", "ls": "LS", "v3": "TGn-B wts", "mixed": "Mixed A-F wts"}


def read_summary(path):
    rows = list(csv.DictReader(Path(path).open(encoding="utf-8")))
    d = {}
    for r in rows:
        d[(r["profile"], int(r["mcs"]), float(r["snr_db"]), r["method"])] = r
    return d


def nmse_table(path):
    t = defaultdict(dict)
    for r in csv.DictReader(Path(path).open(encoding="utf-8")):
        t[r["profile"]][float(r["snr_db"])] = {k: float(r[k]) for k in ("nmse_ls_db", "nmse_tgnb_db", "nmse_mixed_db")}
    return t


def interp(tab, prof, snr, key):
    xs = sorted(tab[prof])
    for a, b in zip(xs, xs[1:]):
        if a <= snr <= b:
            w = (snr - a) / (b - a)
            return tab[prof][a][key] * (1 - w) + tab[prof][b][key] * w
    raise ValueError(snr)


def eff(snr_db, nmse_db):
    """Effective SNR (dB) if the channel-estimation error acts as extra noise: 1/(1/SNR + NMSE). Simple MODEL, not a measurement."""
    return -10 * math.log10(10 ** (-snr_db / 10) + 10 ** (nmse_db / 10))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary-dir", default=str(RECORDED))
    ap.add_argument("--nmse-csv", default=str(RECORDED / "assets" / "nmse_af_test_per_snr.csv"))
    a = ap.parse_args()
    OUT = Path(a.out).resolve()
    if OUT == RECORDED:
        raise SystemExit("refusing to write into the folder of the recorded results; use another --out")
    OUT.mkdir(parents=True, exist_ok=True)
    src = Path(a.summary_dir)
    S = read_summary(src / "summary.csv")
    paired = {}
    for r in csv.DictReader((src / "paired.csv").open(encoding="utf-8")):
        paired[(r["profile"], int(r["mcs"]), float(r["snr_db"]), r["method_a"], r["method_b"])] = r
    nm = nmse_table(a.nmse_csv)
    points = sorted({k[:3] for k in S})
    lines = ["| profile | MCS | SNR (dB) | n | " + " | ".join(f"PER {LABEL[m]}" for m in METHODS) + " |", "|---|---|---|---|" + "---|" * len(METHODS)]
    for pt in points:
        cells = []
        n = None
        for m in METHODS:
            r = S.get(pt + (m,))
            if r is None:
                cells.append("n/a")
            else:
                n = r["packets"]
                cells.append(f"{int(r['errors'])}/{r['packets']} = {float(r['per']):.3f} [{float(r['wilson95_low']):.3f}, {float(r['wilson95_high']):.3f}]")
        lines.append(f"| {pt[0]} | {pt[1]} | {pt[2]:g} | {n} | " + " | ".join(cells) + " |")
    (OUT / "analysis_tables.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # alignment with NMSE
    with (OUT / "alignment_nmse_per.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["profile", "mcs", "snr_db", "per_ls", "per_v3", "per_mixed", "per_original",
                    "nmse_gain_v3_vs_ls_db_DERIVED", "nmse_gain_mixed_vs_ls_db_DERIVED", "nmse_gain_mixed_vs_v3_db_DERIVED",
                    "effsnr_gain_v3_vs_ls_db_MODEL", "effsnr_gain_mixed_vs_ls_db_MODEL", "effsnr_gain_mixed_vs_v3_db_MODEL",
                    "per_diff_mixed_minus_v3", "sign_test_p_mixed_vs_v3", "per_diff_v3_minus_ls", "sign_test_p_v3_vs_ls"])
        for pt in points:
            prof, mcs, snr = pt
            if prof not in nm or snr < 0 or snr > 40:
                continue
            g = lambda m: float(S[pt + (m,)]["per"]) if pt + (m,) in S else ""
            ls, v3, mx = (interp(nm, prof, snr, k) for k in ("nmse_ls_db", "nmse_tgnb_db", "nmse_mixed_db"))
            pmv = paired.get(pt + ("mixed", "v3"))
            pvl = paired.get(pt + ("v3", "ls"))
            w.writerow([prof, mcs, f"{snr:g}", g("ls"), g("v3"), g("mixed"), g("original"), f"{ls - v3:.2f}", f"{ls - mx:.2f}",
                        f"{v3 - mx:.2f}", f"{eff(snr, v3) - eff(snr, ls):.2f}", f"{eff(snr, mx) - eff(snr, ls):.2f}", f"{eff(snr, mx) - eff(snr, v3):.2f}",
                        "" if g("mixed") == "" or g("v3") == "" else f"{g('mixed') - g('v3'):.3f}", "" if pmv is None else pmv["sign_test_p"],
                        "" if g("v3") == "" or g("ls") == "" else f"{g('v3') - g('ls'):.3f}", "" if pvl is None else pvl["sign_test_p"]])
    print("wrote analysis_tables.md and alignment_nmse_per.csv;", len(points), "points")


if __name__ == "__main__":
    main()
