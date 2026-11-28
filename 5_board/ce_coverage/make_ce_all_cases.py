#!/usr/bin/env python3
"""Table VI data: combine the 3 P0-2 CE cases (MCS7 b000) with the 3 E8 cases
(MCS3, b000/b001) into one per-case table with the window-A/window-B mapping.

Inputs : 5_board/ce_coverage/summary.json + mapping_analysis.json   (3 x MCS7)
         5_board/ce_coverage/ce_coverage_summary.json + ce_mapping_mcs3.json   (3 x MCS3)
Output : <out-dir>/ce_all_cases_summary.json and <out-dir>/ce_all_cases.csv
         (default <repo>/work/ce_checks; the recorded copies are shipped next to this script, and
         the per-case numbers of a fresh run equal them)

Usage: python make_ce_all_cases.py [--out-dir DIR]
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CE = HERE


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def mapping_rows(mapping_json):
    out = {}
    doc = json.loads(Path(mapping_json).read_text(encoding="utf-8"))
    for case, info in (doc.get("cases") or {}).items():
        ifaces = [v for k, v in info.items() if k.startswith("interface_")]
        wa = wb = None
        ce_core = None
        for iface in ifaces:
            payload = iface.get("payload") or {}
            text = "%s/%s" % (payload.get("left_words"), payload.get("right_words"))
            if iface.get("label") == "window A" or "windowA" in str(iface).lower():
                pass
        # the original script names the interfaces by role; fall back to explicit fields
        for key in ("interface_1_window_a", "interface_2_window_b", "ce_core"):
            pass
        out[case] = info
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", default=str(ROOT / "work" / "ce_checks"))
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = json.loads((CE / "summary.json").read_text(encoding="utf-8"))
    base_map = json.loads((CE / "mapping_analysis.json").read_text(encoding="utf-8"))
    e8 = json.loads((HERE / "ce_coverage_summary.json").read_text(encoding="utf-8"))
    e8_map = json.loads((HERE / "ce_mapping_mcs3.json").read_text(encoding="utf-8"))

    rows = []
    for case, info in base["cases"].items():
        rows.append({
            "case": case, "mcs": 7, "batch": "b000", "weights": "V3 TGn-B",
            "board_words": info["board_csi_words"],
            "payload_mismatches": info["payload_mismatches"],
            "sample_index_mismatches": info["sample_index_mismatches"],
            "board_stream_sha256": info["board_stream_sha256"],
            "rtl_stream_sha256": info["rtl_stream_sha256"],
            "rtl_reference_file_sha256": info["rtl_reference_sha256"],
            "board_records_sha256": info["board_records_sha256"],
            "source": "5_board/ce_coverage/summary.json",
        })
    for case, info in e8["new_cases"].items():
        ce = info["ce_h"]
        rows.append({
            "case": case, "mcs": 3,
            "batch": "b" + case.rsplit("_b", 1)[-1], "weights": "V3 TGn-B",
            "board_words": ce["board_csi_words"],
            "payload_mismatches": ce["payload_mismatches"],
            "sample_index_mismatches": ce["sample_index_mismatches"],
            "board_stream_sha256": ce["board_stream_sha256"],
            "rtl_stream_sha256": ce["rtl_stream_sha256"],
            "rtl_reference_file_sha256": ce["rtl_reference_sha256"],
            "board_records_sha256": info.get("records_sha256"),
            "source": "5_board/ce_coverage/ce_coverage_summary.json",
        })

    # mapping summary per case (window A / window B numbers) from the two mapping docs
    def map_case(doc, case):
        block = (doc.get("cases") or {}).get(case) or {}
        out = {"window_a": None, "window_b": None, "ce_core": None}
        for key, value in block.items():
            low = key.lower()
            if "window" in low and "a" in low:
                out["window_a"] = value.get("payload") if isinstance(value, dict) else value
            if "window" in low and "b" in low:
                out["window_b"] = value.get("payload") if isinstance(value, dict) else value
            if "ce" in low and "core" in low:
                out["ce_core"] = value
        return out

    for row in rows:
        doc = base_map if row["mcs"] == 7 else e8_map
        block = (doc.get("cases") or {}).get(row["case"]) or {}
        # both mapping docs carry the window-A/B evidence under interface_0/1/2 with
        # 'payload' compare dicts; report the two key compare results if present.
        detail = {}
        for key, value in block.items():
            if isinstance(value, dict) and "payload" in value:
                payload = value["payload"]
                if isinstance(payload, dict):
                    detail[key] = {"compared_words": payload.get("compared_words"),
                                   "mismatches": payload.get("mismatches"),
                                   "bit_identical": payload.get("bit_identical")}
        row["mapping"] = detail
        row["mapping_sha256"] = sha(CE / "mapping_analysis.json") if row["mcs"] == 7 else sha(HERE / "ce_mapping_mcs3.json")

    rows.sort(key=lambda r: (r["mcs"], r["case"]))
    doc = {
        "schema": "tcas1_supp.ce_all_cases/1",
        "task": "Table VI: CE bit-exact board readback vs RTL, 6 cases (3 x MCS7 + 3 x MCS3)",
        "bitstream_v3": "5_board/bitstreams/zcu102_jtag_full.bit",
        "bitstream_v3_sha256": "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1",
        "cases": rows,
        "totals": {
            "cases": len(rows),
            "csi_words": sum(r["board_words"] for r in rows),
            "payload_mismatches": sum(r["payload_mismatches"] for r in rows),
            "sample_index_mismatches": sum(r["sample_index_mismatches"] for r in rows),
            "streams_identical": sum(1 for r in rows if r["board_stream_sha256"] == r["rtl_stream_sha256"]),
        },
        "sources": {
            "p0_2_ce_summary": "5_board/ce_coverage/summary.json",
            "p0_2_ce_summary_sha256": sha(CE / "summary.json"),
            "p0_2_mapping": "5_board/ce_coverage/mapping_analysis.json",
            "p0_2_mapping_sha256": sha(CE / "mapping_analysis.json"),
            "e8_summary": "5_board/ce_coverage/ce_coverage_summary.json",
            "e8_summary_sha256": sha(HERE / "ce_coverage_summary.json"),
            "e8_mapping": "5_board/ce_coverage/ce_mapping_mcs3.json",
            "e8_mapping_sha256": sha(HERE / "ce_mapping_mcs3.json"),
        },
        "status": "PASS" if all(r["payload_mismatches"] == 0 and r["sample_index_mismatches"] == 0
                               and r["board_stream_sha256"] == r["rtl_stream_sha256"] for r in rows) else "FAIL",
    }
    (out_dir / "ce_all_cases_summary.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    with (out_dir / "ce_all_cases.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["case", "mcs", "batch", "weights", "board_words", "payload_mismatches",
                  "sample_index_mismatches", "board_stream_sha256", "rtl_stream_sha256",
                  "rtl_reference_file_sha256", "board_records_sha256", "source"]
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    print(json.dumps({"status": doc["status"], "cases": [r["case"] for r in rows],
                      "totals": doc["totals"]}, indent=1))
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())