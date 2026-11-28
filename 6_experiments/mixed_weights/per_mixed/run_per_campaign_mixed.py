#!/usr/bin/env python3
"""Board PER campaign with the mixed A-F weights (3 Model-B points x 200 packets).

The measurement procedure is exactly the V3 one (5_board/harness/run_per_campaign.py: one
hw_axi session, REC_MASK = 0, END record only, 20 batches x 10 packets per point).  This
wrapper only swaps the three things that differ:

  * the case list     per_mixed_cases.json (points m3_snr11, m7_snr20, m7_snr22 = 60 batches),
  * the bitstream     the mixed-weight build (not distributed; resolved by mw_paths.bitstream_mixed()),
  * its SHA-256       the file must have the hash of the case list (field "bitstream_sha256"), or the one given
                      with --expect-bit-sha256 (your own build).

The default case list is the tracked one of the recorded run, bound to the first mixture build.  For your own build
pass the list that make_mixed_per_cases.py writes (--cases <repo>/work/mixed_weights/per_mixed/per_mixed_cases.json;
run_e2_board_tests.py does that when the file exists) or --expect-bit-sha256 <hash of your file>.

Usage (needs the board, a JTAG cable, Vivado 2025.2 and the IQ cohort asset):
    python per_mixed/run_per_campaign_mixed.py                    # run products -> work/mixed_weights/per_mixed
    python per_mixed/run_per_campaign_mixed.py --prepare-only     # validate stimuli, build job; no Vivado, no board
    python per_mixed/run_per_campaign_mixed.py --dry              # Vivado Tcl dry run, no hardware access
All options of run_per_campaign.py are accepted (--cohort-dir, --cable, --timeout-s, --expect-bit-sha256, ...).
The recorded run of 2026-11-24 is tracked next to this file (board_per_batches.csv, board_per_runs.jsonl,
summary.json) and is not overwritten unless --outdir points here.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mw_paths  # noqa: E402

sys.path.insert(0, str(mw_paths.HARNESS))
import run_per_campaign as RPC  # noqa: E402  (5_board/harness)

DEFAULT_CASES = os.path.join(HERE, "per_mixed_cases.json")


def _install(cases_path: str) -> None:
    """Point the V3 runner at the mixed bitstream recorded in the case list."""
    with open(cases_path, "r", encoding="utf-8") as fh:
        cases = json.load(fh)
    bit = mw_paths.bitstream_mixed()
    RPC.DEFAULT_BIT = str(bit)
    RPC.DEFAULT_LTX = str(mw_paths.ltx_of(bit))
    RPC.BIT_SHA256 = str(cases.get("bitstream_sha256", "")).lower()


def load_and_validate(cases_path: str, need_bitstream: bool = True) -> dict:
    with open(cases_path, "r", encoding="utf-8") as fh:
        cases = json.load(fh)
    if cases.get("schema") != "p0_2.board_per_cases/1":
        raise ValueError("unexpected case schema: %r" % cases.get("schema"))
    batches = cases.get("cases") or []
    if len(batches) != int(cases.get("total_batches", -1)):
        raise ValueError("case count %d != total_batches %r" % (len(batches), cases.get("total_batches")))
    want = str(cases.get("bitstream_sha256", "") or "").lower()
    if not want:
        raise ValueError("case list carries no bitstream_sha256")
    if need_bitstream:
        bit = RPC.DEFAULT_BIT
        if not os.path.isfile(bit):
            raise FileNotFoundError("mixed bitstream missing: %s (not distributed: build it and set RGBRN_BITSTREAM_MIXED, "
                                    "see 6_experiments/mixed_weights/README.md)" % bit)
        if not os.path.isfile(RPC.DEFAULT_LTX):
            raise FileNotFoundError("ltx missing: %s" % RPC.DEFAULT_LTX)
        got = RPC.sha256_file(bit).lower()
        expect = RPC.EXPECT_FILE_SHA256 or want          # --expect-bit-sha256 (own build), else the case list
        if got != expect:
            raise ValueError("%s %s != file %s (for your own build pass --expect-bit-sha256, or --cases with the list "
                             "written by make_mixed_per_cases.py)"
                             % ("--expect-bit-sha256" if RPC.EXPECT_FILE_SHA256 else "case list bitstream_sha256", expect, got))
    points = {}
    for b in batches:
        points.setdefault((int(b["mcs"]), float(b["snr_db"])), []).append(b)
    for key, blist in points.items():
        if len(blist) != int(cases.get("batches_per_point", 20)):
            raise ValueError("point %r has %d batches, expected %d"
                             % (key, len(blist), cases.get("batches_per_point", 20)))
    return cases


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--cases", default=DEFAULT_CASES)
    known, _ = pre.parse_known_args(argv)
    if "--cases" not in argv:
        argv = ["--cases", known.cases] + argv
    if "--outdir" not in argv:
        argv += ["--outdir", str(mw_paths.OUT_DIR / "per_mixed")]
    _install(known.cases)
    RPC.DEFAULT_CASES = known.cases
    RPC.load_and_validate = load_and_validate
    return RPC.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
