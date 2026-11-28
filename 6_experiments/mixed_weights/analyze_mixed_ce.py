#!/usr/bin/env python3
"""E2 analysis: CE bit-exactness under the mixed A-F weights.

Inputs (all tracked in the repository)
  mixed board CE export + mixed-weight RTL capture:
      6_experiments/mixed_weights/ce_mixed_summary.json
      6_experiments/mixed_weights/board_ce_mixed/<case>_records.txt
      6_experiments/mixed_weights/rtl_mixed_run_20261124/cases/<case>/new_lts.txt
  V3 board CE export (same cases, where one exists):
      5_board/ce_coverage/board_records/<case>_records.txt
Output
  <repo>/work/mixed_weights/mixed_ce_analysis.json (default; --out to change).  The tracked
  mixed_ce_analysis.json is the recorded result.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

MIXED_SUM = HERE / "ce_mixed_summary.json"
MIXED_RTL = HERE / "rtl_mixed_run_20261124" / "cases"
CASES = ("m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000")


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def csi_words(records_path):
    words = []
    if not Path(records_path).is_file():
        return words
    for line in Path(records_path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        value = int(line, 16)
        if ((value >> 60) & 0xF) == 5:
            words.append(((value >> 32) & 0xFFFFFF, value & 0xFFFFFFFF))
    return words


def v3_board_records(case):
    candidates = [
        mw_paths.CE_COVERAGE / "board_records" / (case + "_records.txt"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("mixed_ce_analysis.json"))
    args = ap.parse_args(argv)
    if not MIXED_SUM.is_file():
        raise SystemExit("mixed CE summary missing: %s" % MIXED_SUM)
    mixed = json.loads(MIXED_SUM.read_text(encoding="utf-8"))
    rows = []
    for case in CASES:
        info = (mixed.get("new_cases") or {}).get(case) or {}
        ce = info.get("ce_h") or {}
        mixed_rec = HERE / "board_ce_mixed" / (case + "_records.txt")
        mixed_words = csi_words(mixed_rec)
        v3_rec = v3_board_records(case)
        v3_words = csi_words(v3_rec) if v3_rec else []
        diff = None
        if mixed_words and v3_words and len(mixed_words) == len(v3_words):
            same_idx = all(a[0] == b[0] for a, b in zip(mixed_words, v3_words))
            diff = {
                "words": len(mixed_words),
                "sample_index_identical": same_idx,
                "payload_words_differing": sum(1 for a, b in zip(mixed_words, v3_words) if a[1] != b[1]),
            }
            if same_idx:
                diff["payload_differing_fraction"] = round(diff["payload_words_differing"] / len(mixed_words), 6)
        rows.append({
            "case": case,
            "mixed_board_words": len(mixed_words),
            "mixed_ce_status": ce.get("status"),
            "mixed_payload_mismatches": ce.get("payload_mismatches"),
            "mixed_sample_index_mismatches": ce.get("sample_index_mismatches"),
            "mixed_board_stream_sha256": ce.get("board_stream_sha256"),
            "mixed_rtl_stream_sha256": ce.get("rtl_stream_sha256"),
            "mixed_streams_identical": (ce.get("board_stream_sha256") == ce.get("rtl_stream_sha256")),
            "mixed_rtl_reference": mw_paths.rel(MIXED_RTL / case / "new_lts.txt"),
            "mixed_rtl_reference_sha256": ce.get("rtl_reference_sha256"),
            "mixed_records_file": mw_paths.rel(mixed_rec),
            "mixed_records_sha256": sha(mixed_rec),
            "v3_board_records": mw_paths.rel(v3_rec) if v3_rec else None,
            "v3_board_records_sha256": sha(v3_rec) if v3_rec else None,
            "mixed_vs_v3_h_diff": diff,
        })
    ok = all(r["mixed_streams_identical"] and r["mixed_payload_mismatches"] == 0
             and r["mixed_sample_index_mismatches"] == 0 and r["mixed_board_words"] == 1280
             for r in rows)
    doc = {
        "schema": "tcas1_supp.mixed_ce/1",
        "task": "E2: board H readback under the mixed A-F adapted weights is bit-identical to the mixed-weight RTL capture (same RTL, six MEMs replaced)",
        "mixed_bitstream": "5_board/bitstreams/zcu102_jtag_mixed.bit",
        "mixed_rtl_reference": mw_paths.rel(MIXED_RTL),
        "cases": rows,
        "summary": {
            "cases": len(rows),
            "words": sum(r["mixed_board_words"] for r in rows),
            "payload_mismatches": sum(r["mixed_payload_mismatches"] for r in rows),
            "sample_index_mismatches": sum(r["mixed_sample_index_mismatches"] for r in rows),
            "streams_identical": sum(1 for r in rows if r["mixed_streams_identical"]),
        },
        "status": "PASS" if ok else "FAIL",
        "source_summary": mw_paths.rel(MIXED_SUM),
        "source_summary_sha256": sha(MIXED_SUM),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps({"status": doc["status"], "summary": doc["summary"],
                      "h_diff": [r["mixed_vs_v3_h_diff"] for r in rows]}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
