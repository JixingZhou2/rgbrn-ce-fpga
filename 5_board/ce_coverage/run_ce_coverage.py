#!/usr/bin/env python
"""run_ce_coverage.py -- E8: CE bit-exact coverage expansion with MCS3 cases.

Runs the PS-free board over JTAG-to-AXI (bitstream zcu102_jtag_full.bit, sha256
B355228F...) for three MCS3 cases that were not covered by the original
CE bit-exact set (which was 3 x MCS7 b000), exports the bridge CSI record
streams (REC_MASK=0xBE), and compares each board CSI stream word-for-word
against the RTL campaign capture new_lts.txt of the same case.

Existing coverage (5_board/ce_coverage/summary.json, run_ce_export.py):
  m7_snr20_b000, m7_snr22_b000, m7_snr25_b000 (3 x MCS7 b000).
New coverage here: m3_snr9_b000 (4/10 FCS-OK), m3_snr11_b001 (9/10),
m3_snr13_b000 (10/10) -- MCS3 and both b000/b001 packet orders.

Outputs under --out-dir (default <repo>/work/ce_runs/coverage, git-ignored; the recorded results
of 2026-11-24 are shipped in board_records/, ce_h/ and ce_coverage_summary.json):
  board_ce/<case>_records.txt, <case>_result.json, board_result.json
  board_ce/<case>_ce_h.json (compare_ce_h.py output)
  ce_coverage_summary.json
A board run first removes the board_result.json files and moves the record stream and comparison
of an earlier run of each case to board_ce/earlier/, so that only products of this run are listed.
The summary of a run names the bitstream file that board_case.py used and its SHA-256 (empty when
the file is absent); expected_bit_sha256 is that of the paper bitstream.  --skip-run hashes nothing:
on the shipped records the summary names the paper bitstream, on other records no bitstream.

Without hardware:
  --dry       prepare the three cases (board_case.py --no-run); no Vivado, no hw_server
  --skip-run --records-dir 5_board/ce_coverage/board_records
              re-run the comparator on the recorded record streams (offline re-verification)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))            # repository root
HARNESS = os.path.join(ROOT, "5_board", "harness")
CE_DIR = HERE                                                    # compare_ce_h.py lives here
sys.path.insert(0, HARNESS)
import run_per_campaign as RPC  # noqa: E402  (hw_server start/stop helpers)

OUT_ROOT = os.path.join(ROOT, "work", "ce_runs", "coverage")
OUT = os.path.join(OUT_ROOT, "board_ce")                         # set from --out-dir in main()
PORT = 3121
CASES = ("m3_snr9_b000", "m3_snr11_b001", "m3_snr13_b000")
BIT_SHA = "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1"     # recorded paper bitstream


def sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


ensure_hw_server = RPC.ensure_hw_server
stop_hw_server = RPC.stop_hw_server


def _shown(path):
    """Repository-relative form of a path inside the repository, else the path itself ('' stays '')."""
    if not path:
        return ""
    absolute = os.path.abspath(path)
    inside = os.path.normcase(absolute).startswith(os.path.normcase(ROOT + os.sep))
    return os.path.relpath(absolute, ROOT).replace(os.sep, "/") if inside else absolute


def record_counts(path):
    counts = {}
    total = 0
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            value = int(s, 16)
            rtype = (value >> 60) & 0xF
            counts[rtype] = counts.get(rtype, 0) + 1
            total += 1
    names = {1: "BYTE", 2: "FCS", 3: "HDR", 4: "PHYLEN", 5: "CSI", 6: "EQ", 7: "SYNC", 15: "END"}
    return {"records": total,
            "counts_by_type": {names.get(k, "TYPE_%d" % k): v for k, v in sorted(counts.items())}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="E8 CE coverage expansion (MCS3 cases)")
    ap.add_argument("--timeout-s", type=float, default=900.0)
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, empty = first cable)")
    ap.add_argument("--vivado", default=None)
    ap.add_argument("--out-dir", default=OUT_ROOT, help="run products (default: <repo>/work/ce_runs/coverage)")
    ap.add_argument("--records-dir", default=None,
                    help="directory holding <case>_records.txt for --skip-run "
                         "(e.g. 5_board/ce_coverage/board_records)")
    ap.add_argument("--dry", action="store_true",
                    help="prepare the cases only (board_case.py --no-run); no Vivado, no hardware")
    ap.add_argument("--skip-run", action="store_true")
    args = ap.parse_args(argv)
    if args.dry:        # a plan run must not remove or replace the products of an earlier board run
        args.out_dir = os.path.join(args.out_dir, "dry")
    global OUT
    out_root = os.path.abspath(args.out_dir)
    OUT = os.path.join(out_root, "board_ce")
    os.makedirs(OUT, exist_ok=True)
    rec_dir = os.path.abspath(args.records_dir) if args.records_dir else OUT
    t0 = time.time()
    log_path = os.path.join(out_root, "logs", "ce_coverage_run.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    shipped_records = args.skip_run and os.path.normcase(rec_dir) == os.path.normcase(os.path.join(HERE, "board_records"))
    summary = {
        "schema": "tcas1_supp.ce_coverage/1",
        "task": "E8 CE bit-exact coverage expansion (MCS3 cases, board vs RTL)",
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "bit": "5_board/bitstreams/zcu102_jtag_full.bit" if shipped_records else "",
        "bit_sha256": BIT_SHA if shipped_records else "",
        "expected_bit_sha256": BIT_SHA,
        "rec_mask": "0x000000be",
        "existing_coverage": {
            "set": "5_board/ce_coverage/summary.json",
            "cases": ["m7_snr20_b000", "m7_snr22_b000", "m7_snr25_b000"],
        },
        "new_cases": {},
        "status": "ERROR",
        "error": "",
    }
    try:
        hw = None
        if not args.skip_run and not args.dry:
            hw = ensure_hw_server(os.path.join(out_root, "logs", "hw_server_ce_cov.log"), args.vivado)
            log("hw_server ready; running %d MCS3 cases" % len(CASES))
        try:
            for case in CASES:
                case_json = os.path.join(HERE, "cases", case + ".json")
                console_log = os.path.join(out_root, "logs", "%s_console.log" % case)
                info = {"case": case}
                br_src = os.path.join(OUT, "board_result.json")
                br_dst = os.path.join(OUT, case + "_board_result.json")
                if not args.skip_run:
                    for stale in (br_src, br_dst):      # a result of an earlier run must not pass for this one
                        if os.path.isfile(stale):
                            os.remove(stale)
                    for name in () if args.dry else (case + "_records.txt", case + "_ce_h.json"):
                        stale = os.path.join(OUT, name)     # nor must its records and comparison: moved to earlier/
                        if os.path.isfile(stale):
                            os.makedirs(os.path.join(OUT, "earlier"), exist_ok=True)
                            os.replace(stale, os.path.join(OUT, "earlier", name))
                    cmd = [sys.executable, os.path.join(HARNESS, "board_case.py"),
                           "--case", case_json, "--outdir", OUT, "--name", case,
                           "--timeout-s", str(int(args.timeout_s)), "--no-compare"]
                    if args.cable:
                        cmd += ["--cable", args.cable]
                    if args.vivado:
                        cmd += ["--vivado", args.vivado]
                    if args.dry:
                        cmd += ["--no-run"]
                    log("running board_case %s ..." % case)
                    ts = time.time()
                    with open(console_log, "w", encoding="utf-8") as fh:
                        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                              timeout=args.timeout_s + 180)
                    info["run_exit"] = proc.returncode
                    info["run_wall_s"] = round(time.time() - ts, 1)
                    log("  %s exit=%d wall=%.1fs" % (case, proc.returncode, info["run_wall_s"]))
                # board result json (board_case writes board_result.json for the last case only;
                # copy it per case right after each run)
                if not args.skip_run and os.path.isfile(br_src):
                    with open(br_src, "r", encoding="utf-8") as fh:
                        br = json.load(fh)
                    with open(br_dst, "w", encoding="utf-8") as fh:
                        json.dump(br, fh, indent=1)
                if os.path.isfile(br_dst):
                    with open(br_dst, "r", encoding="utf-8") as fh:
                        br = json.load(fh)
                    if not args.skip_run:       # the bitstream file of this run
                        bit = str(br.get("bit") or "")
                        info["bit"] = _shown(bit)
                        info["bit_sha256"] = sha256_file(bit) if os.path.isfile(bit) else ""
                    info["board_result"] = br_dst
                    info["board_status"] = br.get("status")
                    info["expect_checks"] = br.get("checks")
                    info["tcl_summary"] = {k: (br.get("tcl_result") or {}).get(k) for k in (
                        "status", "records", "reg_bridge_pkts", "reg_bridge_fcs_ok",
                        "reg_bridge_drops", "reg_bridge_underflow", "reg_bridge_samples",
                        "s2mm_length", "iq_verify_mismatches")}
                if args.dry:
                    summary["new_cases"][case] = info
                    continue
                rec = os.path.join(rec_dir, case + "_records.txt")
                if os.path.isfile(rec):
                    info["records_file"] = rec
                    info["records_sha256"] = sha256_file(rec)
                    info["record_counts"] = record_counts(rec)
                # CE bit-exact comparator against the RTL campaign capture
                ce_json = os.path.join(OUT, case + "_ce_h.json")
                if not os.path.isfile(rec):
                    info["error"] = "records file missing: %s" % rec
                    summary["new_cases"][case] = info
                    continue
                cmd = [sys.executable, os.path.join(CE_DIR, "compare_ce_h.py"),
                       "--case", case, "--board", rec, "--json", ce_json]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                info["compare_exit"] = proc.returncode
                if os.path.isfile(ce_json):
                    with open(ce_json, "r", encoding="utf-8") as fh:
                        cj = json.load(fh)
                    info["ce_h"] = {
                        "status": cj.get("status"),
                        "board_csi_words": cj.get("board_csi_words"),
                        "rtl_reference_words": cj.get("rtl_reference_words"),
                        "payload_mismatches": cj.get("payload_mismatches"),
                        "sample_index_mismatches": cj.get("sample_index_mismatches"),
                        "full_stream_identical": cj.get("full_stream_identical"),
                        "board_stream_sha256": cj.get("board_stream_sha256"),
                        "rtl_stream_sha256": cj.get("rtl_stream_sha256"),
                        "rtl_reference_sha256": cj.get("rtl_reference_sha256"),
                    }
                summary["new_cases"][case] = info
                log("  %s CE status=%s words=%s mismatches=%s" % (
                    case, (info.get("ce_h") or {}).get("status"),
                    (info.get("ce_h") or {}).get("board_csi_words"),
                    (info.get("ce_h") or {}).get("payload_mismatches")))
        finally:
            if not args.skip_run and not args.dry:
                stop_hw_server(hw)
        used = {(i.get("bit", ""), i.get("bit_sha256", "")) for i in summary["new_cases"].values()}
        if not args.skip_run and len(used) == 1:       # one file for all cases (else see new_cases)
            summary["bit"], summary["bit_sha256"] = used.pop()
        if args.dry:
            summary["status"] = "DRY_RUN"
            with open(os.path.join(out_root, "ce_coverage_summary.json"), "w", encoding="utf-8") as fh:
                json.dump(summary, fh, indent=1)
            print("RESULT: DRY_RUN (cases prepared, nothing executed): %s" % ", ".join(
                "%s exit=%s" % (c, i.get("run_exit")) for c, i in summary["new_cases"].items()))
            return 0 if all(i.get("run_exit") == 3 for i in summary["new_cases"].values()) else 1
        ok = len(summary["new_cases"]) == len(CASES)
        for case, info in summary["new_cases"].items():
            if info.get("run_exit") not in (None, 0) or info.get("board_status") not in (None, "PASS"):
                ok = False
            ce = info.get("ce_h") or {}
            if ce.get("status") != "PASS" or ce.get("payload_mismatches") != 0:
                ok = False
            if ce.get("board_csi_words") != 1280:
                ok = False
        summary["status"] = "PASS" if ok else "FAIL"
        summary["wall_s"] = round(time.time() - t0, 1)
        summary["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        out = os.path.join(out_root, "ce_coverage_summary.json")
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        print("")
        print("RESULT: %s wall=%.1fs -> %s" % (summary["status"], summary["wall_s"], out))
        for case, info in summary["new_cases"].items():
            ce = info.get("ce_h") or {}
            print("  %-14s board_exit=%s CE=%s words=%s mismatches=%s sha=%s" % (
                case, info.get("run_exit"), ce.get("status"), ce.get("board_csi_words"),
                ce.get("payload_mismatches"), (ce.get("board_stream_sha256") or "")[:16]))
        return 0 if summary["status"] == "PASS" else 1
    except Exception as exc:
        import traceback
        summary["status"] = "ERROR"
        summary["error"] = str(exc)
        summary["traceback"] = traceback.format_exc()[-2500:]
        with open(os.path.join(out_root, "ce_coverage_summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        print("ERROR:", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
