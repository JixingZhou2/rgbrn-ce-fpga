#!/usr/bin/env python
"""run_ce_mixed.py -- E2: CE bit-exact under the mixed A-F adapted weights.

Runs the PS-free board over JTAG-to-AXI with a mixed-weight bitstream (not distributed:
your own build, see mw_paths.py; its SHA-256 is written to the summary, that of the
recorded first build is in mixed_build_provenance.json) for
three cases (m7_snr22_b000, m3_snr11_b000, m3_snr13_b000), exports the bridge CSI
record streams (REC_MASK=0xBE) with 5_board/harness/board_case.py, and compares each
board CSI stream word-for-word against the mixed-weight RTL capture new_lts.txt of the
same case (rtl_mixed_run_20261124/cases/<case>/new_lts.txt) with
5_board/ce_coverage/compare_ce_h.py.

Needs the board, a JTAG cable, hw_server/Vivado 2025.2 and the IQ cohort asset
(5_board/per_campaign/iq_cohort).  Board safety: the harness writes to PL BRAM only.

Outputs (default <repo>/work/mixed_weights/):
  board_ce_mixed/<case>_records.txt, <case>_result.json, <case>_board_result.json, board_result.json
  board_ce_mixed/<case>_ce_h.json (compare_ce_h.py output)
  ce_mixed_summary.json
A board run first moves the products of an earlier run of each case to board_ce_mixed/earlier/, so that only files of
this run are compared and listed; <case>_board_result.json is the board_result.json that this run's board_case.py
wrote (absent when it wrote none).  --skip-run runs nothing on the board: it compares the record streams of an earlier
run and lists its <case>_board_result.json files, marked reused_from_earlier_run, and names no bitstream.
The recorded run of 2026-11-24 is tracked in ./board_ce_mixed and ./ce_mixed_summary.json.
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
sys.path.insert(0, HERE)
import mw_paths  # noqa: E402  (repository-relative locations, no machine paths)

MIXED_RTL = os.path.join(HERE, "rtl_mixed_run_20261124", "cases")      # mixed-weight RTL captures (tracked)
HARNESS = str(mw_paths.HARNESS)                                          # 5_board/harness (board_case.py)
CE_DIR = str(mw_paths.CE_COVERAGE)                                       # 5_board/ce_coverage (compare_ce_h.py)
# Run products go to <repo>/work/mixed_weights/board_ce_mixed (git-ignored); the recorded evidence of this
# experiment is tracked in ./board_ce_mixed and is never overwritten by a re-run.
OUT = os.path.join(str(mw_paths.OUT_DIR), "board_ce_mixed")
LOGS = os.path.join(str(mw_paths.OUT_DIR), "logs")
PORT = 3121
CASES = ("m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000")
BIT = str(mw_paths.bitstream_mixed())
LTX = str(mw_paths.ltx_of(BIT))
BIT_SHA = ""  # filled from the file at run time


def _find_hw_server():
    """hw_server.bat: $HW_SERVER_BAT, then PATH, then bin/ of the Vivado of $VIVADO / $CF_VIVADO / $HWAXI_VIVADO
    (install directory, vivado.bat or bin folder; tools/repo_root.py)."""
    env = os.environ.get("HW_SERVER_BAT", "").strip().strip('"')
    if env:
        return env
    found = shutil.which("hw_server.bat") or shutil.which("hw_server")
    if found:
        return found
    sys.path.append(str(mw_paths.REPO / "tools"))
    import repo_root
    try:
        candidate = repo_root.vivado_root() / "bin" / "hw_server.bat"
    except repo_root.ToolNotFound:
        return "hw_server.bat"
    return str(candidate) if candidate.is_file() else "hw_server.bat"


HW_SERVER_BAT = _find_hw_server()


def sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def port_open(port=PORT):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.5)
        s.close()
        return True
    except OSError:
        return False


def ensure_hw_server(log_path):
    """Start hw_server if localhost:3121 is closed; return the Popen of the instance started here, else None."""
    if port_open():
        return None
    if not os.path.isfile(HW_SERVER_BAT) and not shutil.which(HW_SERVER_BAT):
        raise RuntimeError("hw_server.bat not found: %s (set HW_SERVER_BAT)" % HW_SERVER_BAT)
    log = open(log_path, "ab")
    flags = 0x08000000 if os.name == "nt" else 0
    # one command string: with /s cmd removes only the outer quotes, so both paths may contain spaces
    proc = subprocess.Popen('cmd.exe /d /s /c ""%s" -L "%s""' % (HW_SERVER_BAT, log_path),
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=flags)
    for _ in range(120):
        if port_open():
            return proc
        time.sleep(0.5)
    stop_hw_server(proc)
    raise RuntimeError("hw_server did not open localhost:%d" % PORT)


def stop_hw_server(proc):
    """Stop the process tree of the hw_server started here; one that was already running is never touched."""
    if proc is not None:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except Exception:
            pass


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


def set_aside(paths):
    """Move existing products of an earlier run to <OUT>/earlier/ (replacing an older copy there)."""
    for path in paths:
        if os.path.isfile(path):
            keep = os.path.join(OUT, "earlier")
            os.makedirs(keep, exist_ok=True)
            os.replace(path, os.path.join(keep, os.path.basename(path)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="CE bit-exact under the mixed A-F weights (board vs mixed-weight RTL)")
    ap.add_argument("--timeout-s", type=float, default=900.0)
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default $RGBRN_JTAG_SERIAL; empty = first cable)")
    ap.add_argument("--skip-run", action="store_true")
    args = ap.parse_args(argv)
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    global BIT_SHA
    BIT_SHA = sha256_file(BIT) if os.path.isfile(BIT) else ""
    log_path = os.path.join(LOGS, "ce_mixed_run.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    summary = {
        "schema": "tcas1_supp.ce_mixed/1",
        "bit_expected": BIT,
        "task": "E2 CE bit-exact under mixed A-F adapted weights (board vs mixed-weight RTL)",
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "bit": BIT,
        "bit_sha256": BIT_SHA,
        "rec_mask": "0x000000be",
        "task_id": "E2",
        "weights": "mixed A-F (6_experiments/tgn_af/runs/mixed_af; MEMs in hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af)",
        "rtl_reference_dir": MIXED_RTL,
        "new_cases": {},
        "status": "ERROR",
        "error": "",
        "mode": "skip-run" if args.skip_run else "board",
    }
    if args.skip_run:       # nothing runs on the board: the bitstream of the reused records is not known here
        summary["bit"] = summary["bit_sha256"] = ""
        summary["note"] = "--skip-run: record streams and board results of an earlier run (reused), compared again"
    try:
        hw = None
        if not args.skip_run:
            hw = ensure_hw_server(os.path.join(LOGS, "hw_server_ce_mixed.log"))
            log("hw_server ready; running %d MCS3 cases" % len(CASES))
        try:
            for case in CASES:
                case_json = os.path.join(HERE, "cases_mixed", case + ".json")
                console_log = os.path.join(LOGS, "%s_console.log" % case)
                info = {"case": case}
                br_src = os.path.join(OUT, "board_result.json")     # board_case.py writes it for its last case only
                br_dst = os.path.join(OUT, case + "_board_result.json")
                rec = os.path.join(OUT, case + "_records.txt")
                ce_json = os.path.join(OUT, case + "_ce_h.json")
                if args.skip_run:
                    info["reused_from_earlier_run"] = True
                    set_aside((ce_json,))
                else:       # nothing of an earlier run may be copied or compared as the product of this one
                    set_aside((br_src, br_dst, rec, ce_json, os.path.join(OUT, case + "_result.json")))
                    cmd = [sys.executable, os.path.join(HARNESS, "board_case.py"),
                           "--case", case_json, "--outdir", OUT, "--name", case,
                           "--bit", BIT, "--ltx", LTX, "--cable", args.cable, "--timeout-s", str(int(args.timeout_s)),
                           "--no-compare"]
                    log("running board_case %s ..." % case)
                    ts = time.time()
                    with open(console_log, "w", encoding="utf-8") as fh:
                        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                              timeout=args.timeout_s + 180)
                    info["run_exit"] = proc.returncode
                    info["run_wall_s"] = round(time.time() - ts, 1)
                    log("  %s exit=%d wall=%.1fs" % (case, proc.returncode, info["run_wall_s"]))
                    if os.path.isfile(br_src):          # written by this run (an earlier one was moved away above)
                        shutil.copyfile(br_src, br_dst)
                # board result of this case: copied above, or (--skip-run) the copy that an earlier run left
                if os.path.isfile(br_dst):
                    with open(br_dst, "r", encoding="utf-8") as fh:
                        br = json.load(fh)
                    if br.get("name") != case:
                        info["error"] = "%s holds the result of %r, not of this case" % (br_dst, br.get("name"))
                    else:
                        info["board_result"] = br_dst
                        info["board_status"] = br.get("status")
                        info["expect_checks"] = br.get("checks")
                        info["tcl_summary"] = {k: (br.get("tcl_result") or {}).get(k) for k in (
                            "status", "records", "reg_bridge_pkts", "reg_bridge_fcs_ok",
                            "reg_bridge_drops", "reg_bridge_underflow", "reg_bridge_samples",
                            "s2mm_length", "iq_verify_mismatches")}
                elif not args.skip_run:
                    info["error"] = "board_case.py wrote no board_result.json in this run"
                if not os.path.isfile(rec):
                    missing = "no record stream %s%s" % (rec, "" if args.skip_run else " from this run")
                    info["error"] = "%s; %s" % (info["error"], missing) if "error" in info else missing
                    summary["new_cases"][case] = info
                    log("  %s: %s" % (case, info["error"]))
                    continue
                info["records_file"] = rec
                info["records_sha256"] = sha256_file(rec)
                info["record_counts"] = record_counts(rec)
                # CE bit-exact comparator against the RTL campaign capture
                cmd = [sys.executable, os.path.join(CE_DIR, "compare_ce_h.py"),
                       "--case", case, "--board", rec, "--campaign", MIXED_RTL,
                       "--json", ce_json]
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
            if not args.skip_run:
                stop_hw_server(hw)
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
        out = os.path.join(str(mw_paths.OUT_DIR), "ce_mixed_summary.json")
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
        with open(os.path.join(str(mw_paths.OUT_DIR), "ce_mixed_summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        print("ERROR:", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())