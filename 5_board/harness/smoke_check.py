#!/usr/bin/env python
"""smoke_check.py -- run smoke_check.tcl against the 'smoke' bitstream with a
hard timeout and write a machine-readable smoke_result.json.

The board is a single shared resource: this wrapper starts one batch Vivado
process, redirects its console to <outdir>/<name>_vivado.log, and kills the
whole process tree (taskkill /F /T) if the wall-clock timeout expires.  A hung
hw_axi transaction is therefore reported as RESULT: TIMEOUT, never as a hang.

Usage:
  python smoke_check.py [--bit X.bit] [--ltx X.ltx] [--outdir DIR] [--name NAME]
         [--timeout-s 900] [--dry] [--no-program] [--url localhost:3121]
         [--cable <serial>] [--device "xczu9*"] [--status-base 0x00080000]
         [--iq-base 0x00000000] [--rec-base 0x00040000] [--max-beats 256]
         [--vivado PATH]

Exit codes: 0 PASS, 1 FAIL/ERROR, 2 TIMEOUT, 3 DRY_RUN.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hwaxi_run as H  # noqa: E402

import board_case as BC  # noqa: E402  (repository root, bitstream lookup, run directory)

# the smoke bitstream is not distributed (build it; see 5_board/bitstreams/ASSETS.md)
DEFAULT_BIT = BC.default_bitstream("zcu102_jtag_smoke.bit")
DEFAULT_LTX = BC.default_bitstream("zcu102_jtag_smoke.ltx")
HARNESS_RUNS = BC.HARNESS_RUNS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the PS-free JTAG-to-AXI smoke check.")
    ap.add_argument("--bit", default=DEFAULT_BIT)
    ap.add_argument("--ltx", default=DEFAULT_LTX)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--timeout-s", type=float, default=900.0)
    ap.add_argument("--dry", action="store_true", help="parse/validate only, no hardware access")
    ap.add_argument("--no-program", action="store_true", help="keep the current PL configuration")
    ap.add_argument("--url", default="localhost:3121")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, "
                         "empty = first/only cable)")
    ap.add_argument("--device", default="xczu9*")
    ap.add_argument("--status-base", default="0x00080000")
    ap.add_argument("--iq-base", default="0x00000000")
    ap.add_argument("--rec-base", default="0x00040000")
    ap.add_argument("--max-beats", default="256")
    ap.add_argument("--vivado", default=None)
    args = ap.parse_args(argv)

    name = args.name or (("smoke_dry_" if args.dry else "smoke_") + time.strftime("%Y%m%d_%H%M%S"))
    outdir = os.path.abspath(args.outdir or os.path.join(HARNESS_RUNS, name))
    os.makedirs(outdir, exist_ok=True)
    log_path = os.path.join(outdir, name + "_vivado.log")

    try:
        vivado = H.find_vivado(args.vivado)
    except FileNotFoundError as exc:
        print("ERROR: %s" % exc)
        return 1

    tcl_args = [
        "-bit", os.path.abspath(args.bit),
        "-ltx", os.path.abspath(args.ltx),
        "-outdir", outdir,
        "-name", name,
        "-status-base", args.status_base,
        "-iq-base", args.iq_base,
        "-rec-base", args.rec_base,
        "-url", args.url,
        "-device", args.device,
        "-max-beats", str(args.max_beats),
    ]
    if args.dry:
        tcl_args += ["-dry", "1"]
    if args.no_program:
        tcl_args += ["-no-program", "1"]
    if args.cable:
        tcl_args += ["-cable", args.cable]

    launcher = H.write_launcher(
        vivado=vivado,
        tcl_script=os.path.join(HERE, "smoke_check.tcl"),
        tcl_args=tcl_args,
        outdir=outdir,
        name=name,
        log_path=log_path,
    )
    print("bit      : %s (%s)" % (args.bit, "exists" if os.path.isfile(args.bit) else "MISSING"))
    print("ltx      : %s (%s)" % (args.ltx, "exists" if os.path.isfile(args.ltx) else "MISSING"))
    print("launcher : %s" % launcher)
    print("running batch Vivado (hard timeout %.0f s) ..." % args.timeout_s)
    t0 = time.time()
    run = H.run_launcher(launcher, args.timeout_s, log_path)
    log_text = H.read_text(log_path)
    result = H.parse_result_json(log_text)
    checks = H.parse_check_lines(log_text)

    status = "ERROR"
    error = ""
    if run["timed_out"]:
        status = "TIMEOUT"
        error = "batch Vivado exceeded the hard timeout of %.0f s and was killed" % args.timeout_s
    elif result is None:
        error = "no RESULT_JSON line in the Vivado log (exit code %r)" % (run["exit_code"],)
    else:
        status = str(result.get("status", "ERROR"))
        error = str(result.get("error", ""))

    summary = {
        "schema": "smoke.result/1",
        "name": name,
        "outdir": outdir,
        "status": status,
        "error": error,
        "bit": os.path.abspath(args.bit),
        "ltx": os.path.abspath(args.ltx),
        "dry": bool(args.dry),
        "elapsed_s": round(time.time() - t0, 2),
        "vivado": {
            "vivado": vivado,
            "launcher": launcher,
            "log": log_path,
            "exit_code": run["exit_code"],
            "timed_out": run["timed_out"],
            "elapsed_s": run["elapsed_s"],
            "timeout_s": args.timeout_s,
        },
        "tcl_result": result,
        "checks": checks,
    }
    H.write_json(os.path.join(outdir, "smoke_result.json"), summary)
    if result is not None:
        H.write_json(os.path.join(outdir, "smoke_hwaxi_result.json"), result)

    print("")
    print("RESULT: %s  (%s)" % (status, H.summary_from_result(result, checks)))
    for c in checks:
        print("  CHECK %-18s %-8s %s" % (c["id"], c["status"], c["detail"][:130]))
    if result is not None:
        for key in ("device", "device_part", "target", "hw_axi", "max_burst_beats",
                    "status_id", "status_ctrl", "sys_counter_first", "sys_counter_second",
                    "ce_counter_first", "ce_counter_second", "iq_words_checked",
                    "rec_records_halves_checked", "rec_records_pairs_checked"):
            if key in result:
                print("  %-24s %s" % (key, result[key]))
    print("smoke_result.json: %s" % os.path.join(outdir, "smoke_result.json"))
    if status == "PASS":
        return 0
    if status == "DRY_RUN":
        return 3
    if status == "TIMEOUT":
        print("---- last 25 lines of %s ----" % log_path)
        for line in H.tail(log_path, 25).splitlines():
            print("  " + line)
        return 2
    print("---- last 25 lines of %s ----" % log_path)
    for line in H.tail(log_path, 25).splitlines():
        print("  " + line)
    return 1


if __name__ == "__main__":
    sys.exit(main())
