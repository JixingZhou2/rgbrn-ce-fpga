#!/usr/bin/env python3
"""Compare a fresh run of af_baselines.py with the recorded results (standard library only).

    python -B 6_experiments/af_baselines/compare_recorded.py --fresh work/af_baselines [--tol 1e-9]

Every numeric cell of macro_by_profile.csv, nmse_by_snr_with_ci.csv and class_comparison.csv (macro, high-SNR and per-SNR
NMSE in dB, the bootstrap interval ends, the paired differences) and the numeric leaves of summary.json that carry results
(per-profile / A-F / B-F macros, high-SNR values, class comparison, selected hyper-parameters, PCA rank search, reproduction
checks) are compared with the recorded file; text cells and row sets must be identical.  Prints the largest absolute
deviation and exits 0 when it is <= --tol.  Never writes anything.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSVS = {
    "macro_by_profile.csv": ("scope", "method"),
    "nmse_by_snr_with_ci.csv": ("scope", "method", "snr_db"),
    "class_comparison.csv": ("scope", "comparison", "band"),
}
SUMMARY_KEYS = ("n_test", "per_profile_macro_db", "af_macro_db", "bf_macro_db", "af_high25_db", "bf_high25_db",
                "per_profile_high25_db", "class_comparison_macro", "selection")
REPRO_KEYS = ("tgnb_baseline_run_macro_db", "ls_matches_retained_per_sample", "af_macro_ls_rgbrn_match_retained",
              "per_profile_macro_match_table_model_macro_csv")


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def walk(a, b, path, acc):
    """Compare two JSON values; numeric leaves update acc['max'], everything else must be equal."""
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            acc["errors"].append("%s: keys differ %s" % (path, sorted(set(a) ^ set(b))[:6]))
            return
        for k in a:
            walk(a[k], b[k], path + "/" + str(k), acc)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            acc["errors"].append("%s: length %d vs %d" % (path, len(a), len(b)))
            return
        for i, (x, y) in enumerate(zip(a, b)):
            walk(x, y, "%s[%d]" % (path, i), acc)
    elif isinstance(a, bool) or isinstance(b, bool) or isinstance(a, str) or isinstance(b, str) or a is None or b is None:
        if a != b:
            acc["errors"].append("%s: %r vs %r" % (path, a, b))
    else:
        d = abs(float(a) - float(b))
        acc["n"] += 1
        if d > acc["max"]:
            acc["max"], acc["where"] = d, path


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fresh", required=True, help="output directory of a run of af_baselines.py")
    ap.add_argument("--recorded", default=str(HERE / "recorded"))
    ap.add_argument("--tol", type=float, default=1e-9)
    args = ap.parse_args()
    fresh, rec = Path(args.fresh), Path(args.recorded)
    acc = {"max": 0.0, "where": "", "n": 0, "errors": []}
    for name, key in CSVS.items():
        a, b = read_csv(rec / name), read_csv(fresh / name)
        ka = {tuple(r[k] for k in key): r for r in a}
        kb = {tuple(r[k] for k in key): r for r in b}
        if len(ka) != len(a) or set(ka) != set(kb) or (a and list(a[0]) != list(b[0])):
            acc["errors"].append("%s: rows or columns differ (recorded %d rows, fresh %d rows)" % (name, len(a), len(b)))
            continue
        for kk, ra in ka.items():
            rb = kb[kk]
            for col, va in ra.items():
                vb = rb[col]
                try:
                    d = abs(float(va) - float(vb))
                except ValueError:
                    if va != vb:
                        acc["errors"].append("%s %s %s: %r vs %r" % (name, kk, col, va, vb))
                    continue
                acc["n"] += 1
                if d > acc["max"]:
                    acc["max"], acc["where"] = d, "%s %s %s" % (name, kk, col)
        same_bytes = (rec / name).read_bytes() == (fresh / name).read_bytes()
        print("%-26s rows %4d  byte-identical to the recorded file: %s" % (name, len(a), same_bytes))
    sa = json.loads((rec / "summary.json").read_text(encoding="utf-8"))
    sb = json.loads((fresh / "summary.json").read_text(encoding="utf-8"))
    for k in SUMMARY_KEYS:
        walk(sa[k], sb[k], "summary.json/" + k, acc)
    for k in REPRO_KEYS:
        walk(sa["reproduction_checks"][k], sb["reproduction_checks"][k], "summary.json/reproduction_checks/" + k, acc)
    print("compared %d numeric values" % acc["n"])
    print("max absolute deviation: %.3e (%s)" % (acc["max"], acc["where"] or "-"))
    for e in acc["errors"][:20]:
        print("MISMATCH", e)
    ok = not acc["errors"] and acc["max"] <= args.tol
    print("verdict:", "PASS (<= %g)" % args.tol if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
