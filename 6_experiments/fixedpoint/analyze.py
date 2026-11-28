"""Aggregate float / C++ double / integer results into results.csv, summary.json and per_sample.npz.

usage (repository root):
  python -B 6_experiments/fixedpoint/analyze.py --run-dir work/fixedpoint [--out work/fixedpoint/analysis]

--run-dir holds integer_part0..4.npz (from run_integer.py / launch_integer_workers.ps1; the directory itself or its
logs/ sub-directory) and float_cpp/predictions.npz (from run_float_cpp.py). The outputs are written to --out (default:
--run-dir) and never into the tracked folder of the recorded results.
The recorded results of the paper run are results.csv / summary.json / per_sample.npz next to this script; a re-run on
the recorded raw outputs reproduces them except for the two path fields of summary.json (here repository-relative).
"""
import argparse
import csv
import glob
import json
import sys
sys.dont_write_bytecode = True
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DEFAULT_CKPT, DEFAULT_DATA, DEFAULT_OUT, PUBLISHED_CSV, PUBLISHED_METHOD, check_out,  # noqa: E402
                    load_test, nmse_ratio, rel, sha256_file)

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--run-dir", default=str(DEFAULT_OUT))
ap.add_argument("--out", default=None)
ap.add_argument("--data", default=str(DEFAULT_DATA))
ap.add_argument("--checkpoint", default=str(DEFAULT_CKPT))
ap.add_argument("--parts", type=int, default=5, help="number of integer_part*.npz files")
a = ap.parse_args()
RUN = Path(a.run_dir)
OUT = check_out(a.out or a.run_dir)
if any((OUT / n).exists() for n in ("results.csv", "summary.json", "per_sample.npz")):
    raise SystemExit(f"{OUT} already holds results; results are never overwritten (use a new --out)")

d = load_test(a.data)
N = len(d["h1"]); snr = d["snr_db"]; mask = d["mask"]

fc = np.load(RUN / "float_cpp" / "predictions.npz")
pred = {"float_pytorch_fp32": fc["torch_fp32"].astype(np.complex128),
        "float_pytorch_fp64": fc["torch_fp64"].astype(np.complex128),
        "cpp_double": fc["cpp_double"], "cpp_float": fc["cpp_float"],
        "cpp_double_int16_io": fc["cpp_double_io16"], "cpp_float_int16_io": fc["cpp_float_io16"]}

# integer model: assemble the parts
part_dir = RUN if (RUN / "integer_part0.npz").is_file() else RUN / "logs"
h_int = np.zeros((N, 64), np.complex128); extra = {k: np.zeros(N, np.int64) for k in ("noise", "snr_q4", "g_q15", "rms_q")}
seen = np.zeros(N, bool); secs = []
for k in range(a.parts):
    z = np.load(part_dir / f"integer_part{k}.npz")
    r = z["rows"]; h_int[r] = z["h"]; seen[r] = True; secs.append(float(z["seconds"]))
    for key in extra:
        extra[key][r] = z[key]
assert seen.all(), "integer parts do not cover the test set"
pred["integer_fixed_point"] = h_int

ratio = {k: nmse_ratio(v, d) for k, v in pred.items()}
levels = np.unique(snr)

# headline cross-check against the published per-SNR table (tracked in 7_paper_results/data)
pub = {}
with open(PUBLISHED_CSV, encoding="utf-8") as f:
    for row in csv.DictReader(f):
        if row["method"] == PUBLISHED_METHOD:
            pub[float(row["snr_db"])] = float(row["nmse_db"])
pub_macro = float(10 * np.log10(np.mean([10 ** (v / 10) for v in pub.values()])))


def macro(x):
    return float(10 * np.log10(np.mean([x[snr == s].mean() for s in levels])))


# deviation integer vs float (reference = floating-point PyTorch fp32 headline estimate)
def dev_ratio(a_, b_):
    num = np.sum(np.abs(a_[:, mask] - b_[:, mask]) ** 2, axis=1)
    den = np.sum(np.abs(b_[:, mask]) ** 2, axis=1)
    return num / den


dev = {"int_vs_float_fp32": dev_ratio(h_int, pred["float_pytorch_fp32"]),
       "int_vs_float_fp64": dev_ratio(h_int, pred["float_pytorch_fp64"]),
       "int_vs_cpp_double": dev_ratio(h_int, pred["cpp_double"]),
       "int_vs_cpp_double_int16io": dev_ratio(h_int, pred["cpp_double_int16_io"]),
       "cpp_double_int16io_vs_cpp_double": dev_ratio(pred["cpp_double_int16_io"], pred["cpp_double"]),
       "float_fp32_vs_fp64": dev_ratio(pred["float_pytorch_fp32"], pred["float_pytorch_fp64"])}

# exactness statistics (integer vs round-to-int16 of the double-precision C++ estimate)
ref_io = pred["cpp_double_int16_io"]
comp_diff = np.stack([(h_int - ref_io)[:, mask].real, (h_int - ref_io)[:, mask].imag], axis=2)  # (N,52,2)
comp_absmax = np.abs(comp_diff).max(axis=(1, 2))
exact_sample = comp_absmax == 0
within1 = comp_absmax <= 1
comp_exact_rate = float(np.mean(comp_diff == 0))

# paired bootstrap over physical channels of (macro_int - macro_float)
cid = d["channel_id"]; groups, inv = np.unique(cid, return_inverse=True)
rng = np.random.default_rng(20261125)
cnt = {s: np.bincount(inv[snr == s], minlength=len(groups)).astype(float) for s in levels}


def sums(x, s):
    return np.bincount(inv[snr == s], weights=x[snr == s], minlength=len(groups))


S_f = {s: sums(ratio["float_pytorch_fp32"], s) for s in levels}
S_i = {s: sums(ratio["integer_fixed_point"], s) for s in levels}
boots = []
for _ in range(1000):
    ids = rng.integers(0, len(groups), len(groups))
    w = np.bincount(ids, minlength=len(groups)).astype(float)
    mf = np.mean([(w * S_f[s]).sum() / (w * cnt[s]).sum() for s in levels])
    mi = np.mean([(w * S_i[s]).sum() / (w * cnt[s]).sum() for s in levels])
    boots.append(10 * np.log10(mi) - 10 * np.log10(mf))
boot_lo, boot_hi = np.quantile(boots, [.025, .975])

# ---- results.csv (one row per SNR + MACRO row)
cols = ["float_pytorch_fp32", "float_pytorch_fp64", "cpp_double", "cpp_float", "cpp_double_int16_io", "integer_fixed_point"]
rows = []
for j, s in enumerate(levels):
    sel = snr == s
    r = {"snr_db": float(s), "n_pairs": int(sel.sum()), "published_float_nmse_db": pub[float(s)]}
    for c in cols:
        r[f"nmse_db_{c}"] = float(10 * np.log10(ratio[c][sel].mean()))
    r["diff_integer_minus_float_db"] = r["nmse_db_integer_fixed_point"] - r["nmse_db_float_pytorch_fp32"]
    r["diff_integer_minus_cpp_double_db"] = r["nmse_db_integer_fixed_point"] - r["nmse_db_cpp_double"]
    r["diff_integer_minus_cpp_double_int16io_db"] = r["nmse_db_integer_fixed_point"] - r["nmse_db_cpp_double_int16_io"]
    r["dev_int_vs_float_mean_db"] = float(10 * np.log10(dev["int_vs_float_fp32"][sel].mean()))
    r["dev_int_vs_float_max_db"] = float(10 * np.log10(dev["int_vs_float_fp32"][sel].max()))
    r["identical_to_rounded_double_frac"] = float(exact_sample[sel].mean())
    r["within_1lsb_of_rounded_double_frac"] = float(within1[sel].mean())
    rows.append(r)
macro_row = {"snr_db": "MACRO", "n_pairs": N, "published_float_nmse_db": pub_macro}
for c in cols:
    macro_row[f"nmse_db_{c}"] = macro(ratio[c])
macro_row["diff_integer_minus_float_db"] = macro_row["nmse_db_integer_fixed_point"] - macro_row["nmse_db_float_pytorch_fp32"]
macro_row["diff_integer_minus_cpp_double_db"] = macro_row["nmse_db_integer_fixed_point"] - macro_row["nmse_db_cpp_double"]
macro_row["diff_integer_minus_cpp_double_int16io_db"] = macro_row["nmse_db_integer_fixed_point"] - macro_row["nmse_db_cpp_double_int16_io"]
macro_row["dev_int_vs_float_mean_db"] = float(10 * np.log10(np.mean([dev["int_vs_float_fp32"][snr == s].mean() for s in levels])))
macro_row["dev_int_vs_float_max_db"] = float(10 * np.log10(dev["int_vs_float_fp32"].max()))
macro_row["identical_to_rounded_double_frac"] = float(exact_sample.mean())
macro_row["within_1lsb_of_rounded_double_frac"] = float(within1.mean())
rows.append(macro_row)
with open(OUT / "results.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)

# per-sample file
np.savez_compressed(OUT / "per_sample.npz", snr_db=snr, sample_id=d["sample_id"], channel_id=d["channel_id"],
                    **{f"nmse_{k}": v for k, v in ratio.items()}, **{f"dev_{k}": v for k, v in dev.items()},
                    comp_absmax_vs_rounded_double=comp_absmax,
                    **{f"int_{k}": v for k, v in extra.items()}, integer_h=h_int.astype(np.complex64))

# gate / SNR-feature sanity (integer fixed-point vs C++ double diagnostics)
try:
    pdbl = sorted(glob.glob(str(RUN / "float_cpp" / "cpp" / "cpp_double_*" / "predictions.npz")))[-1]
    z = np.load(pdbl)
    diag = {"snr_feature_abs_err_db_max": float(np.abs(extra["snr_q4"] / 16.0 - z["snr_feature_db"]).max()),
            "gate_abs_err_max": float(np.abs(extra["g_q15"] / 32768.0 - z["gate"]).max()),
            "rms_rel_err_max": float(np.max(np.abs(extra["rms_q"] / 65536.0 - z["rms"]) / z["rms"]))}
except Exception as e:  # noqa: BLE001
    diag = {"error": str(e)}


def stats(x):
    return {"mean_linear": float(np.mean(x)), "mean_db": float(10 * np.log10(np.mean(x))),
            "max_linear": float(np.max(x)), "max_db": float(10 * np.log10(np.max(x))) if np.max(x) > 0 else None,
            "p99_db": float(10 * np.log10(np.quantile(x, .99))), "median_db": float(10 * np.log10(np.median(x))),
            "n_zero": int(np.sum(x == 0))}


per_snr_json = {str(int(r["snr_db"])): {k: v for k, v in r.items() if k != "snr_db"} for r in rows[:-1]}
summary = {
    "n_pairs": N, "scope": "full", "pairs_per_snr": 1536,
    "checkpoint": rel(a.checkpoint), "checkpoint_sha256": sha256_file(a.checkpoint),
    "dataset": rel(a.data), "dataset_sha256": sha256_file(a.data),
    "macro_db": {c: macro(ratio[c]) for c in cols},
    "published_float_macro_db": pub_macro,
    "headline_reproduction": {"float_fp32_minus_published_db": macro(ratio["float_pytorch_fp32"]) - pub_macro,
                              "max_abs_per_snr_dev_vs_published_csv_db": float(max(abs(r["nmse_db_float_pytorch_fp32"] - r["published_float_nmse_db"]) for r in rows[:-1]))},
    "diff_integer_minus_float_db": macro_row["diff_integer_minus_float_db"],
    "diff_integer_minus_float_db_paired_bootstrap95_over_channels": [float(boot_lo), float(boot_hi)],
    "diff_integer_minus_cpp_double_db": macro_row["diff_integer_minus_cpp_double_db"],
    "diff_integer_minus_cpp_double_int16io_db": macro_row["diff_integer_minus_cpp_double_int16io_db"],
    "max_abs_per_snr_diff_integer_minus_float_db": float(max(abs(r["diff_integer_minus_float_db"]) for r in rows[:-1])),
    "deviation_nmse_of_estimates": {k: stats(v) for k, v in dev.items()},
    "exactness_vs_rounded_double_cpp": {"samples_all_52x2_components_identical": int(exact_sample.sum()),
                                        "fraction_samples_identical": float(exact_sample.mean()),
                                        "fraction_samples_within_1_lsb": float(within1.mean()),
                                        "fraction_components_identical": comp_exact_rate,
                                        "max_abs_component_diff_lsb": float(comp_absmax.max())},
    "integer_model_internal_vs_cpp_double": diag,
    "per_snr": per_snr_json,
    "integer_model_cpu_seconds_sum_over_workers": float(sum(secs)),
    "integer_model_seconds_per_pair_single_process": float(sum(secs) / N),
}
(OUT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("macro_db", "diff_integer_minus_float_db", "headline_reproduction",
                                          "diff_integer_minus_float_db_paired_bootstrap95_over_channels",
                                          "exactness_vs_rounded_double_cpp")}, indent=2))
for r in rows:
    print(r["snr_db"], round(r["nmse_db_float_pytorch_fp32"], 4), round(r["nmse_db_cpp_double"], 4), round(r["nmse_db_integer_fixed_point"], 4),
          round(r["diff_integer_minus_float_db"], 5), round(r["dev_int_vs_float_mean_db"], 2), round(r["dev_int_vs_float_max_db"], 2))
