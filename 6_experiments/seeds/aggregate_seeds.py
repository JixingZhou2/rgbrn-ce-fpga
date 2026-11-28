"""Aggregate the A-F campaign table (table1_macro_nmse.csv from the campaign's build_paper_tables.py)
over training seeds.  Method names in the table are RG-BRN-Bonly-s<seed> and RG-BRN-MixedAF-s<seed>.

Outputs (in --out): per_seed_table.csv, seed_summary.csv, degradation_summary.csv, paired_gain_summary.csv, seed_summary.json
std = sample standard deviation (ddof=1) over the available seeds.
"""
import argparse, csv, json, re
from pathlib import Path
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("--table", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

rows = list(csv.DictReader(open(a.table, encoding="utf-8")))
ARM = {"RG-BRN-Bonly": "B-only control", "RG-BRN-MixedAF": "Mixed A-F"}
data = {}  # (arm, profile_key) -> {seed: (macro, hi25)}
letters = {}
for r in rows:
    m = re.fullmatch(r"(RG-BRN-Bonly|RG-BRN-MixedAF)-s(\d+)", r["method"])
    if not m:
        continue
    arm, seed = m.group(1), int(m.group(2))
    key = r["letter"]
    letters[key] = r["profile"]
    data.setdefault((arm, key), {})[seed] = (float(r["macro_linear_nmse_db"]), float(r["high_snr_linear_mean_nmse_db"]))
seeds = sorted({s for v in data.values() for s in v})
keys = ["A", "B", "C", "D", "E", "F", "A-F"]


def ms(x):
    x = np.asarray(x, float)
    return float(x.mean()), (float(x.std(ddof=1)) if len(x) > 1 else float("nan")), float(x.min()), float(x.max())


def write(name, rows_):
    with (out / name).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_[0])); w.writeheader(); w.writerows(rows_)


per_seed = []
for arm in ARM:
    for k in keys:
        for s in seeds:
            if s in data.get((arm, k), {}):
                mac, hi = data[(arm, k)][s]
                per_seed.append(dict(arm=ARM[arm], profile=k, seed=s, macro_nmse_db=mac, highsnr_ge25_nmse_db=hi))
write("per_seed_table.csv", per_seed)

summ = []
for arm in ARM:
    for k in keys:
        d = data.get((arm, k), {})
        ss = [s for s in seeds if s in d]
        mac = [d[s][0] for s in ss]; hi = [d[s][1] for s in ss]
        m1 = ms(mac); m2 = ms(hi)
        summ.append(dict(arm=ARM[arm], profile=k, n_seeds=len(ss), seeds=" ".join(map(str, ss)),
                         macro_mean_db=m1[0], macro_std_db=m1[1], macro_min_db=m1[2], macro_max_db=m1[3],
                         highsnr_mean_db=m2[0], highsnr_std_db=m2[1], highsnr_min_db=m2[2], highsnr_max_db=m2[3]))
write("seed_summary.csv", summ)

deg = []
for arm in ARM:
    for lo, hi_ in (("B", "F"), ("A", "F")):
        ss = [s for s in seeds if s in data[(arm, lo)] and s in data[(arm, hi_)]]
        dm = [data[(arm, hi_)][s][0] - data[(arm, lo)][s][0] for s in ss]
        dh = [data[(arm, hi_)][s][1] - data[(arm, lo)][s][1] for s in ss]
        m1, m2 = ms(dm), ms(dh)
        deg.append(dict(arm=ARM[arm], definition=f"NMSE({hi_}) - NMSE({lo}), dB; positive = worse on {hi_}", n_seeds=len(ss),
                        macro_deg_mean_db=m1[0], macro_deg_std_db=m1[1], highsnr_deg_mean_db=m2[0], highsnr_deg_std_db=m2[1],
                        per_seed_macro_deg_db=" ".join("%d:%.3f" % (s, v) for s, v in zip(ss, dm))))
write("degradation_summary.csv", deg)

gain = []
for k in keys:
    ss = [s for s in seeds if s in data[("RG-BRN-Bonly", k)] and s in data[("RG-BRN-MixedAF", k)]]
    g = [data[("RG-BRN-Bonly", k)][s][0] - data[("RG-BRN-MixedAF", k)][s][0] for s in ss]
    gh = [data[("RG-BRN-Bonly", k)][s][1] - data[("RG-BRN-MixedAF", k)][s][1] for s in ss]
    m1, m2 = ms(g), ms(gh)
    gain.append(dict(profile=k, n_seeds=len(ss), macro_gain_mixed_over_bonly_mean_db=m1[0], macro_gain_std_db=m1[1], macro_gain_min_db=m1[2], macro_gain_max_db=m1[3],
                     highsnr_gain_mean_db=m2[0], highsnr_gain_std_db=m2[1],
                     per_seed_macro_gain_db=" ".join("%d:%.3f" % (s, v) for s, v in zip(ss, g))))
write("paired_gain_summary.csv", gain)

(out / "seed_summary.json").write_text(json.dumps(dict(seeds=seeds, std_definition="sample std, ddof=1", summary=summ, degradation=deg, paired_gain=gain), indent=1), encoding="utf-8")
for r in summ:
    print("%-15s %-4s macro %8.3f +/- %5.3f   hi25 %8.3f +/- %5.3f  (n=%d)" % (r["arm"], r["profile"], r["macro_mean_db"], r["macro_std_db"], r["highsnr_mean_db"], r["highsnr_std_db"], r["n_seeds"]))
for r in deg:
    print(r["arm"], r["definition"], "macro %.3f +/- %.3f" % (r["macro_deg_mean_db"], r["macro_deg_std_db"]))
