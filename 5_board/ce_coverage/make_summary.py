#!/usr/bin/env python3
"""Assemble the CE bit-exact summary.json from the per-case comparison JSONs.

Usage: python make_summary.py [--ce-h-dir DIR] [--out FILE]
  --ce-h-dir  directory with m7_*_ce_h.json (default: ce_h/ next to this script = recorded results)
  --out       output file (default: <repo>/work/ce_checks/summary.json; the recorded summary.json
              next to this script is never overwritten by default)
Step 2 of the CE chain (RTL CE == V3 golden) is evidence from the research workspace
(verification/v3_rtl_cf2r2_20261118/summary.json); it is read from $RGBRN_WS when set, otherwise
carried over from the recorded summary.json.
"""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CE_H_DIR = HERE / "ce_h"


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _mapping_summary():
    """Reference the word-level interface mapping analysis if it has been generated."""
    path = HERE / "mapping_analysis.json"
    if not path.is_file():
        return {"path": str(path), "present": False,
                "hint": "run analyze_ce_mapping.py --board CASE=PATH ..."}
    doc = json.loads(path.read_text(encoding="utf-8"))
    cases = {}
    for case, entry in doc.get("cases", {}).items():
        cases[case] = {
            "status": entry.get("status"),
            "verdicts": entry.get("verdicts"),
            "window_a_words": (entry.get("interface_1_window_a_vs_early_ls", {})
                               .get("compare", {}).get("compared_words")),
            "window_a_mismatches": (entry.get("interface_1_window_a_vs_early_ls", {})
                                    .get("compare", {}).get("mismatches")),
            "window_b_nonedge_words": (entry.get("interface_2_window_b_vs_ce_refined_h", {})
                                       .get("non_edge_bins_compare", {}).get("compared_words")),
            "window_b_nonedge_mismatches": (entry.get("interface_2_window_b_vs_ce_refined_h", {})
                                            .get("non_edge_bins_compare", {}).get("mismatches")),
            "window_b_ht_ltf_edge_mismatch_bins": (entry.get("interface_2_window_b_vs_ce_refined_h", {})
                                                   .get("mismatch_bin_histogram")),
        }
    return {"path": str(path), "sha256": sha(path), "present": True,
            "schema": doc.get("schema"), "summary": doc.get("summary"),
            "bitstream_parameter_binding": {
                k: (doc.get("bitstream_parameter_binding", {}).get(k))
                for k in ("bitstream", "weight_images", "injected_parameters_dir",
                          "all_six_byte_identical_to_v3_export")},
            "cases": cases}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ce-h-dir", default=str(CE_H_DIR))
    ap.add_argument("--out", default=str(REPO / "work" / "ce_checks" / "summary.json"))
    args = ap.parse_args(argv)
    cases = {}
    ok = True
    for path in sorted(Path(args.ce_h_dir).glob("m7_*_ce_h.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        case = data["case"]
        cases[case] = {
            "comparison_json": path.name,
            "comparison_json_sha256": sha(path),
            "status": data["status"],
            "board_csi_words": data["board_csi_words"],
            "rtl_reference_words": data["rtl_reference_words"],
            "payload_mismatches": data["payload_mismatches"],
            "sample_index_mismatches": data["sample_index_mismatches"],
            "full_stream_identical": data["full_stream_identical"],
            "board_stream_sha256": data["board_stream_sha256"],
            "rtl_stream_sha256": data["rtl_stream_sha256"],
            "board_records": data["board_records"],
            "board_records_sha256": data["board_records_sha256"],
            "rtl_reference": data["rtl_reference"],
            "rtl_reference_sha256": data["rtl_reference_sha256"],
        }
        ok = ok and data["status"] == "PASS"
    ws = os.environ.get("RGBRN_WS", "")
    v3 = Path(ws) / "verification/v3_rtl_cf2r2_20261118/summary.json" if ws else Path("/nonexistent")
    v3data = json.loads(v3.read_text(encoding="utf-8")) if v3.is_file() else {}
    recorded = HERE / "summary.json"
    prev_chain = {}
    if not v3data and recorded.is_file():
        prev_chain = json.loads(recorded.read_text(encoding="utf-8")).get("ce_chain", {})
    doc = {
        "schema": "p0_2.ce_bitexact.summary/1",
        "task": "CE bit-exact: board-read H vs RTL receiver H, word for word",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "what_is_compared": (
            "board bridge CSI records (ofdm_rx_dma_bridge type 5, csi = {lts_i_out,lts_q_out} at "
            "csi_valid) vs the RTL receiver capture new_lts.txt written by dot11_tb.v under exactly "
            "the csi_valid condition (iq_count, lts_i_out, lts_q_out)"
        ),
        "comparator": {"path": "compare_ce_h.py", "sha256": sha(HERE / "compare_ce_h.py")},
        "board_bitstream": {
            "path": "5_board/bitstreams/zcu102_jtag_full.bit",
            "sha256": "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1",
        },
        "ce_chain": {
            "step1_board_h_equals_rtl_h": "PASS" if ok else "FAIL",
            "step2_rtl_ce_equals_v3_golden": v3data.get("simulation_status") or prev_chain.get("step2_rtl_ce_equals_v3_golden"),
            "step2_evidence": ({
                "path": "verification/v3_rtl_cf2r2_20261118/summary.json",
                "sha256": sha(v3) if v3.is_file() else None,
                "frames": v3data.get("frames"),
                "traffic": v3data.get("traffic"),
                "checkpoint_sha256": v3data.get("checkpoint_sha256"),
            } if v3data else prev_chain.get("step2_evidence")),
            "note": (
                "the board bitstream carries byte-identical V3 MEM images (the build's injected "
                "cf_config/params directory equals the V3 export; see mapping_analysis.json "
                "bitstream_parameter_binding and verification/p0_1_v3_synth_20261120). The "
                "board-visible H interface is the bridge csi H read path: window A of every "
                "128-word packet is the pre-CE early least-squares H (bit-identical to the CE input "
                "capture) and window B is the post-CE refined H memory for 60 of 64 bins "
                "(bit-identical to the CE-done snapshot); the 4 HT-LTF edge tones are written after "
                "the CE-done snapshot and are not in ce_shadow_h. The CE core's own 64-word output "
                "is covered by the per-packet cf_rx_xcheck C++ comparison and by identical RTL + "
                "identical weights."
            ),
        },
        "interface_mapping": _mapping_summary(),
        "cases": cases,
        "status": "PASS" if ok and len(cases) >= 2 else "FAIL",
        "reproduce": [
            "python -B 5_board/ce_coverage/compare_ce_h.py --case <case> --board <records.txt> --json <out>.json",
            "python -B 5_board/ce_coverage/make_summary.py --ce-h-dir <dir> --out <file>",
        ],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"status": doc["status"], "cases": list(cases),
                      "step2": doc["ce_chain"]["step2_rtl_ce_equals_v3_golden"],
                      "out": str(out)}, indent=2))
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
