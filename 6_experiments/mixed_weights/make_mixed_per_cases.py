#!/usr/bin/env python3
"""Build the mixed-weight board PER case list (3 Model-B points x 200 packets).

Source   : 5_board/per_campaign/cases_p0_2_per_200_resolved.json (160 batches, per-batch samples
           derived from the stimuli of the IQ cohort asset)
Filter   : points m3_snr11, m7_snr20, m7_snr22 -> 60 batches = 600 packets
Bitstream: the mixed A-F weight rebuild (not distributed, mw_paths.bitstream_mixed()); its SHA-256 is
           written into the case list and enforced by per_mixed/run_per_campaign_mixed.py
Output   : <repo>/work/mixed_weights/per_mixed/per_mixed_cases.json (default).  The tracked
           per_mixed/per_mixed_cases.json is the list used for the recorded run.
"""
import argparse
import datetime
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

KEEP_POINTS = {"m3_snr11", "m7_snr20", "m7_snr22"}


def point_of(case):
    return case["case_id"].rsplit("_b", 1)[0]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", type=Path, default=mw_paths.PER_CAMPAIGN / "cases_p0_2_per_200_resolved.json")
    ap.add_argument("--bit", type=Path, default=None, help="mixed bitstream (default: mw_paths.bitstream_mixed())")
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("per_mixed") / "per_mixed_cases.json")
    args = ap.parse_args(argv)
    bit = args.bit or mw_paths.bitstream_mixed()
    ltx = mw_paths.ltx_of(bit)
    if not bit.is_file():
        raise SystemExit("mixed bitstream missing: %s (not distributed: build it and set RGBRN_BITSTREAM_MIXED)" % bit)
    if not ltx.is_file():
        raise SystemExit("mixed ltx missing: %s" % ltx)
    sha = hashlib.file_digest(bit.open("rb"), "sha256").hexdigest()
    src = json.loads(args.source.read_text(encoding="utf-8-sig"))
    cases = [c for c in src["cases"] if point_of(c) in KEEP_POINTS]
    kept_points = sorted({point_of(c) for c in cases})
    if kept_points != sorted(KEEP_POINTS):
        raise SystemExit("points not found: %s" % (sorted(KEEP_POINTS - set(kept_points))))
    out = {
        "schema": "p0_2.board_per_cases/1",
        "purpose": ("mixed A-F weights board PER: 3 Model-B points x 20 batches x 10 packets "
                    "(200 packets/point), one hw_axi session, REC_MASK=0 END-only"),
        "generated": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "derived_from": mw_paths.rel(args.source),
        "derived_from_sha256": hashlib.file_digest(args.source.open("rb"), "sha256").hexdigest(),
        "bitstream": mw_paths.rel(bit),
        "bitstream_sha256": sha,
        "ltx": mw_paths.rel(ltx),
        "points": kept_points,
        "batches_per_point": 20,
        "total_batches": len(cases),
        "cases": cases,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({"out": mw_paths.rel(args.out), "bitstream_sha256": sha, "batches": len(cases),
                      "points": kept_points, "packets": 10 * len(cases)}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
