#!/usr/bin/env python
"""run_ce_export.py -- CE bit-exact H export (REC_MASK=0xBE, CSI enabled).

Runs 5_board/harness/board_case.py for m7_snr22_b000 and m7_snr25_b000 with full
IQ readback, exports the record streams and the record-type counts/sha256s.

Outputs per case in <out-dir>/board/: <case>_records.txt, <case>_result.json,
board_result.json, plus <out-dir>/ce_export_summary.json overall.  <out-dir> defaults to
<repo>/work/ce_runs (git-ignored); the recorded exports of 2026-11-21 are shipped in
5_board/ce_coverage/board_records/ and ce_export_summary.json (this directory).
A board run first removes board_result.json and moves the records and Tcl result of an earlier run of a case to
<out-dir>/board/earlier/; the summary names a board_result.json only for the case it holds (with --skip-run the
last case of an earlier run, marked board_result_reused).

Needs your build of the bitstream (not distributed) and a ZCU102 with a JTAG cable (serial in
$RGBRN_JTAG_SERIAL or --cable; empty = first cable).  Without hardware:
  --dry          prepare every case (board_case.py --no-run), no Vivado, no hw_server
  --skip-run --records-dir 5_board/ce_coverage/board_records
                 re-verify the recorded record streams (counts, sha256) offline

Exit codes: 0 PASS, 1 FAIL, 2 ERROR/TIMEOUT, 3 DRY / PREPARED.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))            # repository root
JT = os.path.join(ROOT, "5_board", "harness")
sys.path.insert(0, JT)
import hwaxi_run as H  # noqa: E402
import run_per_campaign as RPC  # noqa: E402  (hw_server start/stop helpers)

OUT_DEFAULT = os.path.join(ROOT, "work", "ce_runs")
BOARD = os.path.join(OUT_DEFAULT, "board")                       # set from --out-dir in main()

CASES = ("m7_snr22_b000", "m7_snr25_b000")
EXPECTED_TYPES = {1: ("BYTE", 1370), 2: ("FCS", 10), 3: ("HDR", 10), 4: ("PHYLEN", 10),
                  5: ("CSI", 1280), 7: ("SYNC", 20), 15: ("END", 1)}
EXPECTED_COUNTS = {_name: count for (_name, count) in EXPECTED_TYPES.values()}
EXPECTED_TOTAL = sum(EXPECTED_COUNTS.values())
EXPECTED_SHA = {
    "m7_snr22_b000": "61fc5ef8eddab748cda4f5180cbf794fb9b08ad93340dfeaf868f3b2902028d1",
}
ensure_hw_server = RPC.ensure_hw_server
stop_hw_server = RPC.stop_hw_server


def sha256_file(path):
    return H.sha256_file(path)


def record_counts(path):
    counts = {}
    n = 0
    last = None
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            value = int(s, 16)
            rtype = (value >> 60) & 0xF
            counts[rtype] = counts.get(rtype, 0) + 1
            n += 1
            last = value
    named = {}
    for rtype, count in sorted(counts.items()):
        named[EXPECTED_TYPES.get(rtype, ("TYPE_%d" % rtype, count))[0]] = count
    return {"records": n, "counts_by_type": named, "counts_by_type_code": {str(k): v for k, v in sorted(counts.items())},
            "last_record": "%016x" % last if last is not None else ""}


def set_aside(folder, names):
    """Move existing files of an earlier run to <folder>/earlier/ (replacing an older copy there)."""
    for name in names:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            os.makedirs(os.path.join(folder, "earlier"), exist_ok=True)
            os.replace(path, os.path.join(folder, "earlier", name))


def main(argv=None):
    ap = argparse.ArgumentParser(description="CE bit-exact H export (REC_MASK=0xBE)")
    ap.add_argument("--timeout-s", type=float, default=300.0)
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, empty = first cable)")
    ap.add_argument("--vivado", default=None)
    ap.add_argument("--out-dir", default=OUT_DEFAULT, help="run products (default: <repo>/work/ce_runs)")
    ap.add_argument("--records-dir", default=None,
                    help="directory holding <case>_records.txt for --skip-run "
                         "(e.g. 5_board/ce_coverage/board_records)")
    ap.add_argument("--dry", action="store_true",
                    help="prepare the cases only (board_case.py --no-run); no Vivado, no hardware")
    ap.add_argument("--skip-run", action="store_true", help="post-process existing records only")
    args = ap.parse_args(argv)
    if args.dry:        # a plan run must not remove or replace the products of an earlier board run
        args.out_dir = os.path.join(args.out_dir, "dry")
    global BOARD
    outdir = os.path.abspath(args.out_dir)
    BOARD = os.path.abspath(args.records_dir) if args.records_dir else os.path.join(outdir, "board")
    run_board = os.path.join(outdir, "board")
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(BOARD if args.skip_run else run_board, exist_ok=True)
    if not args.skip_run:
        BOARD = run_board
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    t0 = time.time()
    summary = {
        "schema": "p0_2.ce_export_summary/1",
        "started": started,
        "case_dir": BOARD,
        "expected": {
            "records": EXPECTED_TOTAL,
            "counts_by_type": EXPECTED_COUNTS,
            "rec_mask": "0x000000be",
            "note": "REC_MASK=0xBE records all event types except EQ; CSI enabled",
        },
        "cases": {},
        "status": "ERROR",
        "error": "",
    }
    log_path = os.path.join(outdir, "ce_export_run.log")

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    try:
        hw = None
        if not args.skip_run and not args.dry:
            hw = ensure_hw_server(os.path.join(outdir, "hw_server.log"), args.vivado)
            log("hw_server ready; exporting %d cases (one programming per case)" % len(CASES))
        try:
            for case in CASES:
                case_json = os.path.join(HERE, "cases", case + ".json")
                case_log = os.path.join(outdir, case + "_console.log")
                info = {"case": case, "case_json": case_json, "console_log": case_log}
                br_path = os.path.join(BOARD, "board_result.json")     # board_case.py rewrites it for every case
                if not args.skip_run:
                    if os.path.isfile(br_path):     # the result of an earlier case or run must not pass for this one
                        os.remove(br_path)
                    if not args.dry:                # nor must its record stream or Tcl result: moved to earlier/
                        set_aside(BOARD, (case + "_records.txt", case + "_result.json", case + "_board_result.json"))
                    cmd = [sys.executable, os.path.join(JT, "board_case.py"), "--case", case_json,
                           "--outdir", BOARD, "--name", case, "--timeout-s", str(int(args.timeout_s))]
                    if args.cable:
                        cmd += ["--cable", args.cable]
                    if args.vivado:
                        cmd += ["--vivado", args.vivado]
                    if args.dry:
                        cmd += ["--no-run"]
                    log("running board_case for %s ..." % case)
                    ts = time.time()
                    with open(case_log, "w", encoding="utf-8") as fh:
                        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=args.timeout_s + 120)
                    info["run_exit"] = proc.returncode
                    info["run_wall_s"] = round(time.time() - ts, 1)
                    log("  %s board_case exit=%d wall=%.1fs" % (case, proc.returncode, info["run_wall_s"]))
                    if not args.dry and os.path.isfile(br_path):     # board_result.json holds the last case only
                        shutil.copyfile(br_path, os.path.join(BOARD, case + "_board_result.json"))
                rec_path = os.path.join(BOARD, case + "_records.txt")
                res_path = os.path.join(BOARD, case + "_result.json")
                if os.path.isfile(rec_path):
                    rc = record_counts(rec_path)
                    info.update({
                        "records_file": rec_path,
                        "records_sha256": sha256_file(rec_path),
                        "records": rc["records"],
                        "counts_by_type": rc["counts_by_type"],
                        "counts_by_type_code": rc["counts_by_type_code"],
                        "last_record": rc["last_record"],
                        "expected_counts_match": (rc["records"] == EXPECTED_TOTAL
                                                  and rc["counts_by_type"] == EXPECTED_COUNTS),
                    })
                    info["golden_sha_match"] = (EXPECTED_SHA.get(case) == info["records_sha256"]) if case in EXPECTED_SHA else None
                else:
                    info["error"] = "records file missing"
                if os.path.isfile(res_path):
                    with open(res_path, "r", encoding="utf-8") as fh:
                        tres = json.load(fh)
                    info["tcl_summary"] = {k: tres.get(k) for k in (
                        "status", "iq_verify_mode", "iq_verify_words", "iq_verify_mismatches",
                        "reg_bridge_samples", "reg_bridge_pkts", "reg_bridge_fcs_ok",
                        "reg_bridge_records", "reg_bridge_drops", "reg_bridge_underflow",
                        "s2mm_length", "end_record", "program_ms", "iq_write_ms",
                        "iq_verify_ms", "records_read_ms")}
                case_br = os.path.join(BOARD, case + "_board_result.json")
                if os.path.isfile(case_br):
                    br_path = case_br
                if os.path.isfile(br_path):
                    with open(br_path, "r", encoding="utf-8") as fh:
                        bres = json.load(fh)
                    if bres.get("name") == case:    # it holds one case: with --skip-run, the last one that was run
                        info["board_result"] = br_path
                        info["board_status"] = bres.get("status")
                        info["board_comparator"] = (bres.get("comparator") or {}).get("verdict")
                        if args.skip_run:
                            info["board_result_reused"] = True     # written by an earlier run
                summary["cases"][case] = info
                if info.get("records_sha256"):
                    log("  %s records=%d sha256=%s expected_counts_match=%s golden_sha_match=%s"
                        % (case, info["records"], info["records_sha256"],
                           info.get("expected_counts_match"), info.get("golden_sha_match")))
        finally:
            if not args.skip_run and not args.dry:
                stop_hw_server(hw)
        if args.dry:
            summary["status"] = "DRY_RUN"
            summary["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            out = os.path.join(outdir, "ce_export_summary.json")
            H.write_json(out, summary)
            print("RESULT: DRY_RUN (cases prepared, nothing executed): %s" % ", ".join(
                "%s exit=%s" % (c, i.get("run_exit")) for c, i in summary["cases"].items()))
            return 0 if all(i.get("run_exit") == 3 for i in summary["cases"].values()) else 1
        ok = True
        for case, info in summary["cases"].items():
            if not info.get("records_sha256"):
                ok = False
            elif not info.get("expected_counts_match"):
                ok = False
            if info.get("run_exit") not in (None, 0) or info.get("board_status") not in (None, "PASS") \
                    or (info.get("tcl_summary") or {}).get("status") not in (None, "PASS"):
                ok = False
        summary["status"] = "PASS" if ok else "FAIL"
        summary["wall_s"] = round(time.time() - t0, 1)
        summary["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        out = os.path.join(outdir, "ce_export_summary.json")
        H.write_json(out, summary)
        print("")
        print("RESULT: %s  wall=%.1fs  summary=%s" % (summary["status"], summary["wall_s"], out))
        for case, info in summary["cases"].items():
            print("  %-14s exit=%s records=%s sha256=%s counts_ok=%s golden_sha=%s"
                  % (case, info.get("run_exit"), info.get("records"),
                     (info.get("records_sha256") or "")[:16], info.get("expected_counts_match"),
                     info.get("golden_sha_match")))
            if info.get("counts_by_type"):
                print("     counts:", json.dumps(info["counts_by_type"]))
        return 0 if summary["status"] == "PASS" else 1
    except Exception as exc:
        import traceback
        summary["status"] = "ERROR"
        summary["error"] = str(exc)
        summary["traceback"] = traceback.format_exc()[-2500:]
        summary["wall_s"] = round(time.time() - t0, 1)
        H.write_json(os.path.join(outdir, "ce_export_summary.json"), summary)
        print("ERROR:", exc)
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())

