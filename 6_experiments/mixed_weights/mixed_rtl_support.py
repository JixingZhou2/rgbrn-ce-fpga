#!/usr/bin/env python3
"""E2 supporting evidence: mixed-weight RTL campaign + MEM binding to the board build.

Inputs (all tracked in the repository)
  6_experiments/mixed_weights/rtl_mixed_run_20261124/     (RTL campaign with the mixed checkpoint, 3 cases)
  6_experiments/mixed_weights/reference_v3/rtl_per_by_case.csv  (V3 RTL campaign, same cases)
  --build-params DIR   MEM copies used by the board build (default: the shipped params_mixed_af)
  hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af   (mixed export)
  hardware/openwifi-hw-cf2r2/channel_first/model/params_v3         (V3 export)
Output
  <repo>/work/mixed_weights/rtl_mixed_support.json (default; --out to change).  The tracked
  rtl_mixed_support.json is the recorded result.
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

MIXED_RUN = HERE / "rtl_mixed_run_20261124"
V3_CASE_CSV = mw_paths.V3_RTL_PER_BY_CASE
MIXED_EXPORT = mw_paths.PARAMS_MIXED
V3_EXPORT = mw_paths.PARAMS_V3
MEMS = mw_paths.MEMS


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def data_line_sha(path):
    p = Path(path)
    if not p.is_file():
        return None
    lines = [line.strip() for line in p.read_text(encoding="utf-8-sig").splitlines()
             if line.strip() and not line.lstrip().startswith("//")]
    return hashlib.sha256(("\n".join(lines) + "\n").encode("ascii")).hexdigest()


def load_case_rows(path):
    with Path(path).open(encoding="utf-8-sig") as fh:
        return {row["case"]: row for row in csv.DictReader(fh)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build-params", type=Path, default=mw_paths.PARAMS_MIXED)
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("rtl_mixed_support.json"))
    args = ap.parse_args(argv)
    BUILD_PARAMS = args.build_params
    summary = json.loads((MIXED_RUN / "summary.json").read_text(encoding="utf-8"))
    mixed_rows = load_case_rows(MIXED_RUN / "rtl_per_by_case.csv")
    v3_rows = load_case_rows(V3_CASE_CSV)
    cases = []
    for name in sorted(mixed_rows):
        mixed = mixed_rows[name]
        v3 = v3_rows.get(name, {})
        case_dir = MIXED_RUN / "cases" / name
        cases.append({
            "case": name,
            "mixed_rtl_trials": int(mixed["transmitted_packets"]),
            "mixed_rtl_errors": int(mixed["packet_errors"]),
            "mixed_rtl_per": float(mixed["per"]),
            "mixed_rtl_successes": int(float(mixed["packet_successes"])),
            "v3_rtl_trials": int(v3["transmitted_packets"]) if v3 else None,
            "v3_rtl_errors": int(v3["packet_errors"]) if v3 else None,
            "v3_rtl_per": float(v3["per"]) if v3 else None,
            "v3_rtl_successes": int(float(v3["packet_successes"])) if v3 else None,
            "new_lts": mw_paths.rel(case_dir / "new_lts.txt"),
            "new_lts_sha256": sha(case_dir / "new_lts.txt"),
            "new_lts_words": sum(1 for line in (case_dir / "new_lts.txt").read_text().splitlines() if line.strip()),
            "model_records_sha256": sha(case_dir / "model_records.txt"),
            "ce_y_in_sha256": sha(case_dir / "ce_y_in.txt"),
            "ce_shadow_h_sha256": sha(case_dir / "ce_shadow_h.txt"),
        })
    total_mixed_errors = sum(c["mixed_rtl_errors"] for c in cases)
    total_trials = sum(c["mixed_rtl_trials"] for c in cases)
    total_v3_errors = sum(c["v3_rtl_errors"] or 0 for c in cases)
    mems = {}
    for mem in MEMS:
        mems[mem] = {
            "build": mw_paths.rel(BUILD_PARAMS / mem),
            "build_sha256": sha(BUILD_PARAMS / mem),
            "build_data_line_sha256": data_line_sha(BUILD_PARAMS / mem),
            "mixed_export_sha256": sha(MIXED_EXPORT / mem),
            "mixed_export_data_line_sha256": data_line_sha(MIXED_EXPORT / mem),
            "v3_export_sha256": sha(V3_EXPORT / mem),
            "rtl_sim_data_line_sha256": (summary.get("parameter_word_sha256") or {}).get(mem),
        }
        mems[mem]["build_equals_mixed_export"] = (mems[mem]["build_sha256"] == mems[mem]["mixed_export_sha256"])
        mems[mem]["rtl_sim_equals_mixed_export"] = (
            mems[mem]["rtl_sim_data_line_sha256"] == mems[mem]["mixed_export_data_line_sha256"])
    doc = {
        "schema": "tcas1_supp.rtl_mixed_support/1",
        "task": "E2 support: mixed-weight RTL full-receiver campaign on the same three cases, and MEM binding to the rebuilt board bitstream",
        "checkpoint": "6_experiments/tgn_af/runs/mixed_af (best.pt)",
        "checkpoint_sha256": summary.get("checkpoint_sha256"),
        "rtl_run": mw_paths.rel(MIXED_RUN),
        "rtl_run_summary_sha256": sha(MIXED_RUN / "summary.json"),
        "cases": cases,
        "totals": {
            "cases": len(cases),
            "packets": total_trials,
            "mixed_rtl_errors": total_mixed_errors,
            "mixed_rtl_per": total_mixed_errors / total_trials if total_trials else None,
            "v3_rtl_errors": total_v3_errors,
            "v3_rtl_per": total_v3_errors / total_trials if total_trials else None,
        },
        "mems": mems,
        "status": "PASS" if (summary.get("status") == "PASS" and all(c["new_lts_sha256"] for c in cases)) else "FAIL",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps({"status": doc["status"], "totals": doc["totals"],
                      "mem_binding": {m: {k: v for k, v in r.items() if k.endswith("equals_mixed_export")
                                         or k.endswith("equals_mixed_export")} for m, r in mems.items()}},
                     indent=1)[:3000])
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
