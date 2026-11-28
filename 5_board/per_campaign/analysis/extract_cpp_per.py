#!/usr/bin/env python3
"""extract_cpp_per.py -- extract the C++ behavioural PER reference for the 8 board PER points.

The board PER campaign (5_board/per_campaign) runs 8 SNR points, 200 packets per
point, on the PS-free ZCU102 design.  Its reference is the C++ behavioural full-PHY campaign with
the TGn-B V3 model (method "binary_cpp", method_label "TGn-B V3"):

  MCS7 18/20/22/25 dB : results/iscas2027_system_tgnb300_20261008/reports/cumulative200
  MCS3 10 dB          : results/iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200
  MCS3 9/11/13 dB     : results/iscas2027_system_tgnb_mcs3_dense200_20261010/reports/cumulative200

Writes cpp_per_reference.json (this directory) with, per point:
transmitted packets, packet errors/successes, PER, the campaign's Wilson 95% interval, a
recomputation of that interval with the standard Wilson score formula (z = 1.959964) as a
cross-check, the per-stage (10-packet batch) success counts for all 20 stages, the per-packet
success flags of stages 1-2 (the batches b000/b001 that overlap the 2026-11-19 RTL campaign), and
the path + sha256 of every source file.

Usage: python extract_cpp_per.py [--workspace ROOT] [--json OUT]

ROOT holds the three campaign folders directly (release asset cpp_per_results:
--workspace work/cpp_per_results) or below ROOT/results/ (research workspace).
"""
import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
import os  # noqa: E402
# regeneration tool: reads the three C++ PER campaign result trees, which are not tracked in git (release asset
# cpp_per_results, or the research workspace); the recorded output is cpp_per_reference.json
DEFAULT_WORKSPACE = os.environ.get("RGBRN_WS", "")
Z95 = 1.959964

POINTS = [
    # (mcs, snr_db, tree key)
    (3, 9.0, "mcs3_dense"),
    (3, 10.0, "mcs3_200"),
    (3, 11.0, "mcs3_dense"),
    (3, 13.0, "mcs3_dense"),
    (7, 18.0, "tgnb300"),
    (7, 20.0, "tgnb300"),
    (7, 22.0, "tgnb300"),
    (7, 25.0, "tgnb300"),
]
TREES = {
    "tgnb300": "results/iscas2027_system_tgnb300_20261008/reports/cumulative200",
    "mcs3_200": "results/iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200",
    "mcs3_dense": "results/iscas2027_system_tgnb_mcs3_dense200_20261010/reports/cumulative200",
}
METHOD = "binary_cpp"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wilson(k, n, z=Z95):
    """Wilson score interval for k failures out of n trials (two-sided z)."""
    if n <= 0:
        return None
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def point_key(mcs, snr_db):
    return "m%d_snr%s" % (mcs, ("%g" % float(snr_db)))


def report_tree(workspace: Path, key: str) -> Path:
    """<workspace>/results/<campaign>/reports/cumulative200 (research workspace), else the same without the results/
    level, which is the layout of the release asset cpp_per_results."""
    tree = workspace / TREES[key]
    return tree if tree.is_dir() else workspace / Path(TREES[key]).relative_to("results")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                    help="folder with the three campaign result trees (release asset: work/cpp_per_results) or "
                         "research workspace root with them below results/ (default: $RGBRN_WS)")
    ap.add_argument("--json", default=str(HERE.parents[2] / "work" / "per_analysis" / "cpp_per_reference.json"),
                    help="output (default: <repo>/work/per_analysis/; the recorded copy is shipped here)")
    args = ap.parse_args(argv)
    if not args.workspace:
        print("ERROR: needs the C++ PER result trees (--workspace work/cpp_per_results after extracting the release "
              "asset cpp_per_results, or --workspace ROOT / $RGBRN_WS for a research workspace)", file=sys.stderr)
        return 2
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(args.workspace).resolve()

    doc = {
        "schema": "p0_2.cpp_per_reference/1",
        "generator": "5_board/per_campaign/analysis/extract_cpp_per.py",
        "purpose": "C++ behavioural PER reference for the 8 PS-free board PER points (200 packets each)",
        "method": METHOD,
        "method_label": "TGn-B V3",
        "wilson": {
            "z": Z95,
            "formula": "p ~ Wilson score interval: (p + z^2/(2n) +- z*sqrt(p(1-p)/n + z^2/(4n^2))) "
                       "/ (1 + z^2/n), p = errors/n",
            "source_columns": ["per_wilson95_lower", "per_wilson95_upper"],
            "note": "the campaign columns are used directly for the C++ reference; this script "
                    "recomputes them with the formula above and records the cross-check",
        },
        "packets_per_stage": 10,
        "stages_per_point": 20,
        "points": {},
        "sources": {},
        "provenance": {
            "script": str(Path(__file__).resolve()),
            "script_sha256": sha256_file(Path(__file__)),
            "command": "python -B 5_board/per_campaign/analysis/extract_cpp_per.py --workspace <WS>",
        },
    }
    ok = True
    for mcs, snr, key in POINTS:
        tree = report_tree(workspace, key)
        summary_path = tree / "summary.csv"
        packet_path = tree / "per_packet.csv"
        if not summary_path.is_file() or not packet_path.is_file():
            raise SystemExit("missing C++ source for %s: %s" % ((mcs, snr), tree))
        rows = list(csv.DictReader(summary_path.open(encoding="utf-8-sig")))
        selected = [r for r in rows
                    if r["method"] == METHOD and int(r["mcs"]) == mcs
                    and abs(float(r["snr_db"]) - snr) < 1e-9]
        if len(selected) != 1:
            raise SystemExit("expected exactly one %s row for %s@%s, got %d"
                             % (METHOD, mcs, snr, len(selected)))
        row = selected[0]
        n = int(row["transmitted_packets"])
        errors = int(row["packet_errors"])
        ci = wilson(errors, n)
        given = [float(row["per_wilson95_lower"]), float(row["per_wilson95_upper"])]
        match = all(abs(a - b) < 1e-9 for a, b in zip(ci, given))
        ok = ok and match
        # per-packet rows: 200 packets; batch bNNN = the 10 packets with ids 10*NNN..10*NNN+9
        prows = [r for r in csv.DictReader(packet_path.open(encoding="utf-8-sig"))
                 if r["method"] == METHOD and int(r["mcs"]) == mcs
                 and abs(float(r["snr_db"]) - snr) < 1e-9]
        by_packet = {}
        for r in prows:
            pid = int(r["packet_id"].split(":")[1])
            by_packet[pid] = (int(r["packet_success"] == "True"),
                              int(r["fcs_pass"] == "True"),
                              r["waveform_id"])
        if sorted(by_packet) != list(range(len(by_packet))):
            raise SystemExit("packet ids of %s@%s are not contiguous" % (mcs, snr))
        if len(by_packet) != n:
            raise SystemExit("per_packet rows %d != summary transmitted_packets %d for %s@%s"
                             % (len(by_packet), n, mcs, snr))
        n_batches = n // 10
        stage_success = []
        for batch in range(n_batches):
            ids = list(range(10 * batch, 10 * batch + 10))
            stage_success.append(sum(by_packet[i][0] for i in ids))
        if len(stage_success) != doc["stages_per_point"]:
            raise SystemExit("expected 20 batches for %s@%s, got %d"
                             % (mcs, snr, len(stage_success)))
        if sum(stage_success) != int(row["packet_successes"]):
            raise SystemExit("batch successes do not sum to packet_successes for %s@%s" % (mcs, snr))
        paired = {}
        for batch in (0, 1):
            ids = list(range(10 * batch, 10 * batch + 10))
            paired["b%03d" % batch] = {
                "packet_ids": ids,
                "packet_success": [by_packet[i][0] for i in ids],
                "fcs_pass": [by_packet[i][1] for i in ids],
                "waveform_ids": [by_packet[i][2] for i in ids]} 
        doc["points"][point_key(mcs, snr)] = {
            "mcs": mcs,
            "snr_db": snr,
            "asset_tree": str(tree),
            "transmitted_packets": n,
            "packet_errors": errors,
            "packet_successes": int(row["packet_successes"]),
            "fcs_pass_packets": int(row["fcs_pass_packets"]),
            "detected_packets": int(row["detected_packets"]),
            "per": float(row["per"]),
            "per_wilson95_lower": given[0],
            "per_wilson95_upper": given[1],
            "per_wilson_recomputed": ci,
            "wilson_cross_check_match": match,
            "per_recomputed": errors / n,
            "stage_success_counts": stage_success,
            "paired_batches": paired,
            "source": {
                "summary_csv": {"path": str(summary_path), "sha256": sha256_file(summary_path),
                                "selector": "method=binary_cpp, mcs=%d, snr_db=%g" % (mcs, snr),
                                "row": {k: row[k] for k in (
                                    "method", "method_label", "transmitted_packets",
                                    "packet_errors", "packet_successes", "fcs_pass_packets",
                                    "detected_packets", "per", "per_wilson95_lower",
                                    "per_wilson95_upper")},
                                "row_sha256": hashlib.sha256(
                                    json.dumps(row, sort_keys=True).encode()).hexdigest()},
                "per_packet_csv": {"path": str(packet_path),
                                   "sha256": sha256_file(packet_path),
                                   "selector": "method=binary_cpp, mcs=%d, snr_db=%g, "
                                               "packet_id 0..199 (batch bNNN = packet ids "
                                               "10*NNN..10*NNN+9)" % (mcs, snr)},
            },
        }
        doc["sources"][str(summary_path)] = sha256_file(summary_path)
        doc["sources"][str(packet_path)] = sha256_file(packet_path)
        print("%-12s n=%d errors=%d per=%.3f wilson=[%.6f, %.6f] cross_check=%s stages=%s"
              % (point_key(mcs, snr), n, errors, errors / n, given[0], given[1], match,
                 stage_success))
    doc["status"] = "PASS" if ok else "WILSON_CROSS_CHECK_FAIL"
    doc["all_wilson_cross_checks_match"] = ok
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print("CPP-PER-REFERENCE-%s -> %s" % (doc["status"], out))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
