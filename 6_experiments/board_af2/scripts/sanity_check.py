#!/usr/bin/env python3
"""Compare a sanity replay of earlier TGn-B board batches with the recorded outcomes.
usage: sanity_check.py <run dir> <weights: v3|mixed> [--out FILE]  -> writes <run dir>/sanity_check.json (or FILE)
An output inside the tracked part of the repository (e.g. a recorded session folder raw/<session>/) is refused: give
--out a file below work/, or --overwrite-recorded.
V3 reference : 5_board/per_campaign/board_per_batches.csv (per batch FCS_OK) and paired/paired_fcs_flags.csv (b000/b001 packets)
mixed ref    : 6_experiments/mixed_weights/per_mixed/board_per_batches.csv (per batch FCS_OK, m3_snr11 / m7_snr22 only)
Board-free: reads the CSV files of a finished session only.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
ap = argparse.ArgumentParser()
ap.add_argument("run", type=Path)
ap.add_argument("weights", choices=["v3", "mixed"])
ap.add_argument("--out", type=Path, default=None)
ap.add_argument("--overwrite-recorded", action="store_true", help="allow an output inside the tracked part of the repository")
a = ap.parse_args()
run, weights = a.run, a.weights
target = a.out or (run / "sanity_check.json")
place, tree = target.resolve(), REPO.resolve()
if not a.overwrite_recorded and place.is_relative_to(tree) and not place.is_relative_to(tree / "work"):
    ap.error("refusing to write into the tracked part of the repository: %s (give --out a file below work/, or pass "
             "--overwrite-recorded)" % place)
rows = list(csv.DictReader(open(run / "board_per_batches.csv", encoding="utf-8")))
ref_csv = REPO / ("5_board/per_campaign/board_per_batches.csv" if weights == "v3" else "6_experiments/mixed_weights/per_mixed/board_per_batches.csv")
ref = {r["case_id"]: r for r in csv.DictReader(open(ref_csv, encoding="utf-8-sig"))}
out = {"weights": weights, "reference_batches_csv": ref_csv.relative_to(REPO).as_posix(), "batches": [], "packet_level": None}
ok_all = True
for r in rows:
    k = r["case_id"]
    rr_ = ref.get(k)
    entry = {"case_id": k, "fcs_ok_now": int(r["fcs_ok"]), "pkts_now": int(r["packets"]), "underflow": int(r["underflow"]),
             "drops": int(r["drops"]), "fcs_ok_reference": int(rr_["fcs_ok"]) if rr_ else None}
    entry["match"] = bool(rr_) and entry["fcs_ok_now"] == entry["fcs_ok_reference"] and entry["pkts_now"] == 10 \
        and entry["underflow"] == 0 and entry["drops"] == 0
    ok_all &= entry["match"]
    out["batches"].append(entry)
if weights == "v3":
    pr = {}
    for r in csv.DictReader(open(REPO / "5_board/per_campaign/paired/paired_fcs_flags.csv", encoding="utf-8")):
        pr[(r["point"].split("_snr")[0].replace("mcs3_dense", "m3").replace("mcs7", "m7") + "_snr" + ("%g" % float(r["snr_db"])),
            int(r["batch"]), int(r["packet_ordinal"]))] = int(r["fcs_ok"])
    now = {}
    for r in csv.DictReader(open(run / "fcs_flags.csv", encoding="utf-8")):
        now[(r["point"], int(r["batch"]), int(r["packet_ordinal"]))] = int(r["fcs_ok"])
    shared = sorted(set(now) & set(pr))
    diff = [k for k in shared if now[k] != pr[k]]
    out["packet_level"] = {"shared_packets": len(shared), "differences": len(diff), "difference_keys": [list(k) for k in diff]}
    ok_all &= len(shared) > 0 and not diff
out["all_match"] = bool(ok_all)
target.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
print(json.dumps(out, indent=1))
