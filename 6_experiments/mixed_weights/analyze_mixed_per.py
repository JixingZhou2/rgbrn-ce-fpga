#!/usr/bin/env python3
"""E2 analysis: board PER under the mixed A-F weights vs the V3-weight board PER.

Inputs (all tracked in the repository)
  mixed : 6_experiments/mixed_weights/per_mixed/board_per_batches.csv
  v3    : 5_board/per_campaign/board_per_batches.csv
  cpp   : 5_board/per_campaign/analysis/cpp_per_reference.json
Output (default <repo>/work/mixed_weights/, --out-dir to change; the tracked mixed_per_analysis.*
are the recorded result)
  mixed_per_analysis.json
  mixed_per_analysis.csv
"""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

MIXED_CSV = HERE / "per_mixed" / "board_per_batches.csv"
V3_CSV = mw_paths.PER_CAMPAIGN / "board_per_batches.csv"
CPP = mw_paths.PER_CAMPAIGN / "analysis" / "cpp_per_reference.json"
Z = 1.959964


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def wilson(errors, n, z=Z):
    if n <= 0:
        return (None, None)
    p = errors / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * ((p * (1.0 - p) / n + z * z / (4.0 * n * n)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def aggregate(path):
    points = {}
    with Path(path).open(encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            key = (int(row["mcs"]), float(row["snr_db"]))
            agg = points.setdefault(key, {"batches": 0, "packets": 0, "fcs_ok": 0,
                                          "underflow": 0, "drops": 0, "fail": 0})
            agg["batches"] += 1
            agg["packets"] += int(row["packets"])
            agg["fcs_ok"] += int(row["fcs_ok"])
            agg["underflow"] += int(row["underflow"])
            agg["drops"] += int(row["drops"])
            if row["status"] != "PASS":
                agg["fail"] += 1
    for agg in points.values():
        agg["errors"] = agg["packets"] - agg["fcs_ok"]
        agg["per"] = agg["errors"] / agg["packets"] if agg["packets"] else None
        agg["wilson"] = wilson(agg["errors"], agg["packets"])
    return points


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=mw_paths.OUT_DIR)
    args = ap.parse_args(argv)
    if not MIXED_CSV.is_file():
        raise SystemExit("mixed PER csv missing: %s" % MIXED_CSV)
    mixed = aggregate(MIXED_CSV)
    v3 = aggregate(V3_CSV)
    cpp = json.loads(CPP.read_text(encoding="utf-8"))
    rows = []
    for key in sorted(mixed):
        m = mixed[key]
        v = v3.get(key, {})
        c = (cpp.get("points") or {}).get("m%d_snr%g" % key, {})
        row = {
            "point": "m%d_snr%g" % key, "mcs": key[0], "snr_db": key[1],
            "mixed_batches": m["batches"], "mixed_packets": m["packets"],
            "mixed_fcs_ok": m["fcs_ok"], "mixed_per": m["per"],
            "mixed_wilson_low": m["wilson"][0], "mixed_wilson_high": m["wilson"][1],
            "v3_packets": v.get("packets"), "v3_fcs_ok": v.get("fcs_ok"),
            "v3_per": v.get("per"),
            "v3_wilson_low": (v.get("wilson") or [None, None])[0],
            "v3_wilson_high": (v.get("wilson") or [None, None])[1],
            "cpp_per": c.get("per"), "cpp_wilson_low": c.get("per_wilson95_lower"),
            "cpp_wilson_high": c.get("per_wilson95_upper"),
            "underflow": m["underflow"], "drops": m["drops"], "failing_batches": m["fail"],
        }
        row["mixed_minus_v3"] = (m["per"] - v.get("per")) if (m["per"] is not None and v.get("per") is not None) else None
        row["mixed_inside_v3_ci"] = (
            row["mixed_per"] is not None and row["v3_wilson_low"] is not None
            and row["v3_wilson_low"] <= row["mixed_per"] <= row["v3_wilson_high"])
        row["mixed_inside_cpp_ci"] = (
            row["mixed_per"] is not None and row["cpp_wilson_low"] is not None
            and row["cpp_wilson_low"] <= row["mixed_per"] <= row["cpp_wilson_high"])
        rows.append(row)
    ok = all(r["underflow"] == 0 and r["drops"] == 0 and r["failing_batches"] == 0
             and r["mixed_packets"] == 200 for r in rows)
    doc = {
        "schema": "tcas1_supp.mixed_per/1",
        "task": "E2: board PER with the mixed A-F adapted weights (3 Model-B points x 200 packets) vs the V3-weight board run of the identical packets and the C++ reference",
        "weights": "mixed A-F (6_experiments/tgn_af/runs/mixed_af; MEMs: hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af)",
        "mixed_csv": mw_paths.rel(MIXED_CSV), "mixed_csv_sha256": sha(MIXED_CSV),
        "v3_csv": mw_paths.rel(V3_CSV), "v3_csv_sha256": sha(V3_CSV),
        "cpp_reference": mw_paths.rel(CPP), "cpp_reference_sha256": sha(CPP),
        "points": rows,
        "criteria": {
            "three_points_200_packets": len(rows) == 3 and all(r["mixed_packets"] == 200 for r in rows),
            "no_harness_failures": all(r["underflow"] == 0 and r["drops"] == 0 and r["failing_batches"] == 0 for r in rows),
            "mixed_within_v3_ci_all": all(r["mixed_inside_v3_ci"] for r in rows),
            "mixed_within_cpp_ci_all": all(r["mixed_inside_cpp_ci"] for r in rows),
        },
        "status": "PASS" if ok and all(r["mixed_inside_v3_ci"] for r in rows) else "REVIEW",
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "mixed_per_analysis.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    fields = list(rows[0].keys())
    with (args.out_dir / "mixed_per_analysis.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    print(json.dumps({"status": doc["status"], "criteria": doc["criteria"],
                      "points": [{k: r[k] for k in ("point", "mixed_per", "v3_per", "cpp_per",
                                                    "mixed_minus_v3", "mixed_inside_v3_ci")} for r in rows]},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
