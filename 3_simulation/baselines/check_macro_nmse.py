#!/usr/bin/env python3
"""Acceptance check of the TGn-B macro NMSE numbers (LS, openwifi L-LTF, RG-BRN V3).

Two uses, usable together:

  1. compare the macro_summary.csv written by any evaluator of this repository with expected_macro_nmse.json
         python -B check_macro_nmse.py --macro-csv RUN/macro_summary.csv [--macro-csv OTHER.csv]
     accepted layouts: `method,macro_linear_nmse_db,...` (baseline evaluators) and
     `split,metric,method,equal_snr_mean_db,...` (3_simulation/run_eval.py / the receiver evaluation, rows split=test, metric=nmse);

  2. recompute LS and the openwifi L-LTF smoothing directly from a TGn-B test dataset
         python -B check_macro_nmse.py --data work/data/test/dataset.npz
     (pure NumPy, seconds on a CPU; uses the same `predict_openwifi_lltf` and metric code as the as-run evaluator).

Exit code 0 only if every checked method is within `tolerance_db` (default 0.0005 dB, i.e. equal to 3 decimals).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                       # 3_simulation (holds paper_experiments/)
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from paper_experiments.metrics import db, nmse_per_sample  # noqa: E402
from evaluate_openwifi_nominal import predict_openwifi_lltf  # noqa: E402

EXPECTED = HERE / "expected_macro_nmse.json"


def macro_db(ratios, snr_db) -> float:
    """Equal-SNR linear mean, then dB (identical to paper_experiments.metrics.summarize)."""
    ratios, snr_db = np.asarray(ratios), np.asarray(snr_db)
    return float(db(np.mean([ratios[snr_db == s].mean() for s in np.unique(snr_db)])))


def ls_and_openwifi(dataset) -> dict:
    """Macro NMSE (dB) of dual-L-LTF LS and the openwifi L-LTF smoothing on a loaded test dataset."""
    h1, h2, href, mask = dataset["h1"], dataset["h2"], dataset["href"], dataset["mask"]
    ls = (np.asarray(h1, np.complex128) + np.asarray(h2, np.complex128)) * 0.5
    smoothed = predict_openwifi_lltf(h1, h2, mask)
    return {"ls": macro_db(nmse_per_sample(ls, href, mask), dataset["snr_db"]),
            "openwifi_lltf": macro_db(nmse_per_sample(smoothed, href, mask), dataset["snr_db"])}


def read_macro_csv(path) -> dict:
    values = {}
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            if "macro_linear_nmse_db" in row:
                values[row["method"]] = float(row["macro_linear_nmse_db"])
            elif "equal_snr_mean_db" in row and row.get("split") == "test" and row.get("metric", "nmse") == "nmse":
                values[row["method"]] = float(row["equal_snr_mean_db"])
    return values


def compare(measured: dict, expected: dict, tolerance: float) -> list:
    rows = []
    for method, value in sorted(measured.items()):
        if method not in expected["macro_nmse_db"]:
            continue
        reference = expected["macro_nmse_db"][method]
        rows.append({"method": method, "measured_db": value, "expected_db": reference,
                     "difference_db": value - reference, "ok": abs(value - reference) <= tolerance})
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--macro-csv", action="append", default=[], type=Path)
    ap.add_argument("--data", type=Path, help="TGn-B test dataset.npz to recompute LS and openwifi L-LTF from")
    ap.add_argument("--expected", type=Path, default=EXPECTED)
    ap.add_argument("--tolerance-db", type=float)
    ap.add_argument("--json", type=Path, help="write the comparison table")
    args = ap.parse_args(argv)
    expected = json.loads(args.expected.read_text(encoding="utf-8"))
    tolerance = args.tolerance_db if args.tolerance_db is not None else expected["tolerance_db"]
    measured = {}
    for path in args.macro_csv:
        measured.update(read_macro_csv(path))
    if args.data:
        from paper_experiments.data import load_dataset
        measured.update(ls_and_openwifi(load_dataset(args.data)))
    if not measured:
        ap.error("nothing to check: give --macro-csv and/or --data")
    rows = compare(measured, expected, tolerance)
    if not rows:
        print("no method of the input matches the expected list", sorted(expected["macro_nmse_db"]))
        return 2
    for r in rows:
        print("%-16s measured %.6f dB  expected %.6f dB  diff %+.2e dB  %s" % (
            r["method"], r["measured_db"], r["expected_db"], r["difference_db"], "OK" if r["ok"] else "MISMATCH"))
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
