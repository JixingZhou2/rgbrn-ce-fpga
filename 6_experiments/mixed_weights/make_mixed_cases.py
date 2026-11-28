#!/usr/bin/env python3
"""Build the RTL case input of the mixed-weight reference run (3 cases).

Cases  : m7_snr22_b000, m3_snr11_b000, m3_snr13_b000 (the three CE bit-exact cases of the
         mixed-weight experiment; MCS7 and MCS3, SNR 22 / 11 / 13 dB, packet order b000).
Source : 5_board/per_campaign/cases_p0_2_per_200.json (the 160-batch board cohort; every case names
         its stimulus in the IQ cohort asset).  The per-case run options ("defaults") are the ones of
         the RTL campaign of 2026-11-19 and are stored in the shipped rtl_mixed_cases.json.
Output : <repo>/work/mixed_weights/rtl_mixed_cases.json (default) - same content as the tracked
         rtl_mixed_cases.json; paths are relative to the file's own directory, which is what
         3_simulation/full_receiver_per/run_rtl_per.py --cases expects.

The RTL reference itself is produced with the mixed checkpoint (6_experiments/tgn_af/runs/mixed_af)::

    python 3_simulation/full_receiver_per/run_rtl_per.py --cases 6_experiments/mixed_weights/rtl_mixed_cases.json \
        --checkpoint <mixed model.pt> --vivado <Vivado 2025.2 install dir> --out <new dir>

(see the README of 3_simulation/full_receiver_per for the full option list; the recorded result is
rtl_mixed_run_20261124/).
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

KEEP = ["m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, default=mw_paths.PER_CAMPAIGN / "cases_p0_2_per_200.json")
    ap.add_argument("--defaults-from", type=Path, default=HERE / "rtl_mixed_cases.json")
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("rtl_mixed_cases.json"))
    args = ap.parse_args(argv)

    board = json.loads(args.cases.read_text(encoding="utf-8-sig"))
    by_id = {c["case_id"]: c for c in board["cases"]}
    missing = [n for n in KEEP if n not in by_id]
    if missing:
        raise SystemExit("missing cases: %s" % missing)
    defaults = json.loads(args.defaults_from.read_text(encoding="utf-8-sig"))["defaults"]
    # paths in the output are relative to the output directory
    out_dir = args.out.resolve().parent
    cohort = mw_paths.PER_CAMPAIGN.resolve()
    try:
        prefix = Path(os.path.relpath(cohort, out_dir))
    except ValueError:                       # different drive: no relative path exists
        prefix = cohort
    rows = []
    for name in KEEP:
        stim_dir = Path(by_id[name]["stimulus"]).parent.as_posix()
        base = (prefix / stim_dir).as_posix()
        rows.append({"name": name, "packet_manifest": base + "/packet_manifest.json",
                     "stimulus": base + "/stimulus.txt", "snr_db": float(by_id[name]["snr_db"])})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"defaults": defaults, "cases": rows}, indent=1), encoding="utf-8")
    print(json.dumps({"out": mw_paths.rel(args.out), "cases": KEEP}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
