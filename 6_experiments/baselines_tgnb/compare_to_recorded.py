"""Compare a re-run of tgnb_practical_baselines.py with the recorded results of this folder.

    python -B 6_experiments/baselines_tgnb/compare_to_recorded.py --run work/baselines_tgnb [--tol-db 1e-9]

CSV tables: text columns must be equal (the `source` column is a provenance string and is skipped);
numeric columns (all in dB) are compared by absolute difference.  selection_and_diagnostics.json:
every number is compared (absolute difference for the dB values, relative difference for the rest).
run_info.json: everything except the wall time.  Exit code 0 only if every deviation is within the
tolerance; the maximum deviations are printed.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSVS = ("macro_summary_practical_baselines.csv", "nmse_by_snr_practical_baselines.csv", "retained_reference_methods.csv")
SKIP_TEXT = {"source"}


def num(s):
    try:
        return float(s)
    except ValueError:
        return None


def cmp_csv(a, b):
    worst, msgs, n = 0.0, [], 0
    with a.open(newline="", encoding="utf-8") as f:
        ra = list(csv.DictReader(f))
    with b.open(newline="", encoding="utf-8") as f:
        rb = list(csv.DictReader(f))
    if len(ra) != len(rb) or (ra and list(ra[0]) != list(rb[0])):
        return float("inf"), ["row/column layout differs"], 0
    for i, (x, y) in enumerate(zip(ra, rb)):
        for k in x:
            if k in SKIP_TEXT:
                continue
            u, v = num(x[k]), num(y[k])
            if u is None or v is None:
                if x[k] != y[k]:
                    msgs.append("row %d column %s: %r != %r" % (i + 2, k, x[k], y[k]))
                continue
            n += 1
            worst = max(worst, abs(u - v))
    return worst, msgs, n


def walk(a, b, path, acc):
    if isinstance(a, dict) and isinstance(b, dict):
        if list(a) != list(b):
            acc["msgs"].append("keys differ at " + path)
            return
        for k in a:
            walk(a[k], b[k], path + "/" + k, acc)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            acc["msgs"].append("length differs at " + path)
            return
        for i, (u, v) in enumerate(zip(a, b)):
            walk(u, v, "%s/%d" % (path, i), acc)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        d = abs(a - b)
        acc["n"] += 1
        if path.endswith("_db"):
            acc["abs_db"] = max(acc["abs_db"], d)
        acc["rel"] = max(acc["rel"], d / max(abs(a), abs(b), 1e-300) if d else 0.0)
    elif a != b:
        acc["msgs"].append("value differs at %s: %r != %r" % (path, a, b))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", type=Path, required=True, help="output directory of the re-run")
    ap.add_argument("--recorded", type=Path, default=HERE / "recorded")
    ap.add_argument("--tol-db", type=float, default=1e-9)
    args = ap.parse_args()
    ok = True
    for name in CSVS:
        worst, msgs, n = cmp_csv(args.run / name, args.recorded / name)
        good = worst <= args.tol_db and not msgs
        ok &= good
        print("%-44s %4d numbers  max |diff| = %.3e dB  %s" % (name, n, worst, "OK" if good else "DIFFERS"))
        for m in msgs[:10]:
            print("   ", m)
    ja = json.loads((args.run / "selection_and_diagnostics.json").read_text(encoding="utf-8"))
    jb = json.loads((args.recorded / "selection_and_diagnostics.json").read_text(encoding="utf-8"))
    acc = dict(n=0, abs_db=0.0, rel=0.0, msgs=[])
    walk(ja, jb, "", acc)
    good = acc["abs_db"] <= args.tol_db and acc["rel"] <= 1e-9 and not acc["msgs"]
    ok &= good
    print("%-44s %4d numbers  max |diff| (dB keys) = %.3e dB, max relative diff = %.3e  %s"
          % ("selection_and_diagnostics.json", acc["n"], acc["abs_db"], acc["rel"], "OK" if good else "DIFFERS"))
    for m in acc["msgs"][:10]:
        print("   ", m)
    ra = json.loads((args.run / "run_info.json").read_text(encoding="utf-8"))
    rb = json.loads((args.recorded / "run_info.json").read_text(encoding="utf-8"))
    ra.pop("wall_seconds", None)
    rb.pop("wall_seconds", None)
    good = ra == rb
    ok &= good
    print("%-44s %s" % ("run_info.json (without wall time)", "OK" if good else "DIFFERS"))
    print("VERDICT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
