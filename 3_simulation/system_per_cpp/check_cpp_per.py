#!/usr/bin/env python3
"""Compare the packet error rates of a finished C++-in-RTL PER campaign with the recorded paper values.

A campaign (scripts/run_tgnb_*_system_campaign.py) writes `reports/cumulative<N>/summary.csv`.  This tool
reads one or more of those files and checks, for every (MCS, SNR, method) of expected_cpp_per.csv that they
contain, that the number of transmitted packets and of packet errors are identical (PER is an exact
count ratio, so the comparison is exact; it is meaningful when the run uses the released stimuli and the
V3 weights of the paper campaign).

    python -B 3_simulation/system_per_cpp/check_cpp_per.py RUN/reports/cumulative200/summary.csv [MORE.csv ...]

Exit code 0: every expected row found in the inputs matches and at least one row was found.
`--require-all` additionally demands that all 24 expected rows (8 SNR points x 3 methods) are present.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

EXPECTED = Path(__file__).resolve().parent / "expected_cpp_per.csv"


def read_rows(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def key(mcs, snr, method):
    return (int(float(mcs)), round(float(snr), 6), method)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("summaries", nargs="+", type=Path)
    ap.add_argument("--expected", type=Path, default=EXPECTED)
    ap.add_argument("--require-all", action="store_true")
    args = ap.parse_args(argv)
    expected = {key(r["mcs"], r["snr_db"], r["method"]): r for r in read_rows(args.expected)}
    found = {}
    for path in args.summaries:
        for row in read_rows(path):
            if row.get("status", "complete") != "complete":
                continue
            found[key(row["mcs"], row["snr_db"], row["method"])] = row
    checked = bad = 0
    for k, want in sorted(expected.items()):
        got = found.get(k)
        if got is None:
            if args.require_all:
                print("MISSING  mcs%d %5.1f dB %-18s" % (k[0], k[1], k[2]))
                bad += 1
            continue
        checked += 1
        ok = (int(got["transmitted_packets"]) == int(want["packets"])
              and int(got["packet_errors"]) == int(want["errors"]))
        if not ok:
            bad += 1
        print("%-8s mcs%d %5.1f dB %-18s errors %3s/%s  expected %3s/%s  PER %.4f" % (
            "OK" if ok else "MISMATCH", k[0], k[1], k[2], got["packet_errors"], got["transmitted_packets"],
            want["errors"], want["packets"], float(got["per"])))
    print("checked %d of %d expected rows, %d problem(s)" % (checked, len(expected), bad))
    return 0 if checked and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
