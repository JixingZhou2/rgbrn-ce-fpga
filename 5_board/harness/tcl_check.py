#!/usr/bin/env python
"""tcl_check.py -- board-free Tcl checks for the harness (no Vivado, no hw_server, no board).

Uses the Tcl 8.6 interpreter that ships with Python (tkinter) and stubs only the Vivado
commands `version` and `exit`.

  1. syntax: every *.tcl below 5_board/ must be a complete Tcl script (`info complete`) and
     must byte-compile when wrapped in a proc body (`::tcl::unsupported::disassemble`);
  2. dry execution: board_per_batch.tcl and the per-case / smoke scripts are executed with
     "-dry 1" (the plan is printed, nothing is programmed).  The per-batch job is built
     from the six CE stimuli shipped in 5_board/ce_coverage/stimuli/, so no release asset
     is needed.

Usage:  python tcl_check.py [--keep]
Exit code 0 only if every check passes; 77 when tkinter/Tcl is not available.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_case as BC  # noqa: E402
import hwaxi_run as H  # noqa: E402
import run_per_campaign as RPC  # noqa: E402

REPO = BC.REPO
FAILS = []


def check(name, ok, detail=""):
    print("%-5s %-46s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        FAILS.append(name)


def new_interp():
    import tkinter

    t = tkinter.Tcl()
    t.eval('proc version {args} { return "2025.2" }')
    t.eval('proc ::exit {args} { set ::__exit_arg [lindex $args 0] }')
    return t


def syntax_checks(t):
    files = []
    for root, _dirs, names in os.walk(os.path.join(REPO, "5_board")):
        for n in sorted(names):
            if n.lower().endswith(".tcl"):
                files.append(os.path.join(root, n))
    for path in sorted(files):
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
        t.setvar("__src", text)
        complete = t.eval("info complete $__src") == "1"
        try:
            t.eval("proc ::__chk {} $__src")
            t.eval("::tcl::unsupported::disassemble proc ::__chk")
            compiled = True
            msg = ""
        except Exception as exc:  # noqa: BLE001
            compiled = False
            msg = str(exc)[:200]
        rel = os.path.relpath(path, REPO).replace("\\", "/")
        check("tcl syntax %s" % rel, complete and compiled, msg or "complete + compiles")


def run_dry(t, script, tcl_args, outdir, want_exit=0):
    os.makedirs(outdir, exist_ok=True)
    t.setvar("__lib", os.path.join(HERE, "hwaxi_lib.tcl"))
    t.eval("catch {namespace delete ::hwaxi ::hwjson}")
    t.eval("source $__lib")
    t.eval("set ::__exit_arg {}")
    # a real Tcl list (one element per argument): paths may contain spaces
    t.setvar("__argv", list(tcl_args) if not isinstance(tcl_args, str) else tcl_args.split())
    t.eval("set ::argv $__argv")
    t.setvar("__script", os.path.join(HERE, script))
    t.eval("source $__script")
    return t.eval("set ::__exit_arg")


def build_synthetic_job(tmp):
    cases = ["m7_snr20_b000", "m7_snr22_b000", "m7_snr25_b000",
             "m3_snr9_b000", "m3_snr11_b001", "m3_snr13_b000"]
    batches = []
    iqdir = os.path.join(tmp, "iq_words")
    os.makedirs(iqdir, exist_ok=True)
    for cid in cases:
        stim = os.path.join(REPO, "5_board", "ce_coverage", "stimuli", cid + ".txt")
        samples = BC.parse_stimulus(stim)
        iqf = os.path.join(iqdir, cid + ".hex")
        BC.write_iq_hex(iqf, samples)
        batches.append({
            "case_id": cid, "point": cid.rsplit("_b", 1)[0], "mcs": int(cid[1]),
            "snr_db": float(cid.split("snr")[1].split("_")[0]), "batch": int(cid[-3:]),
            "stimulus": stim, "stimulus_sha256": H.sha256_file(stim),
            "iq_words_file": iqf, "samples": len(samples), "iq_bytes": 4 * len(samples),
            "mm2s_bytes": 4 * len(samples), "expected_pkts": 10,
            "full_verify": 1 if cid == cases[0] else 0,
        })
    job = RPC.build_job(batches, tmp, 0)
    job["name"] = "tcl_check"
    job_path = os.path.join(tmp, "tcl_check_job.json")
    H.write_json(job_path, job)
    return job_path


def dry_checks(t, tmp):
    job_path = build_synthetic_job(tmp)
    out = os.path.join(tmp, "per_dry")
    code = run_dry(t, "board_per_batch.tcl",
                   ["-job", job_path.replace("\\", "/"), "-outdir", out.replace("\\", "/"),
                    "-name", "chk_per", "-dry", "1"], out)
    check("tcl dry board_per_batch.tcl exit", str(code) == "0", "exit_arg=%s" % code)
    res = os.path.join(out, "chk_per_result.json")
    status = ""
    if os.path.isfile(res):
        with open(res, "r", encoding="utf-8") as fh:
            status = json.load(fh).get("status")
    check("tcl dry board_per_batch.tcl status", status == "DRY_RUN", str(status))
    log = os.path.join(out, "chk_per_hwaxi.log")
    text = open(log, "r", encoding="utf-8", errors="replace").read() if os.path.isfile(log) else ""
    check("tcl dry board_per_batch.tcl plan printed", "DRY RUN plan" in text and "per-batch register sequence" in text)
    # no JTAG access in a dry run: the library must not have opened a hardware manager
    check("tcl dry opened no hardware", "open_hw_manager" not in text and "connect_hw_server" not in text)

    case = os.path.join(REPO, "5_board", "harness", "cases", "m7_snr22_b000.json")
    cdir = os.path.join(tmp, "case_dry")
    cmd = [sys.executable, os.path.join(HERE, "board_case.py"), "--case", case, "--outdir", cdir,
           "--name", "chk_case", "--no-run"]
    import subprocess

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    check("board_case.py --no-run (prepare only)", proc.returncode == 3, "exit %d" % proc.returncode)
    jobf = os.path.join(cdir, "chk_case_job.json")
    if os.path.isfile(jobf):
        out2 = os.path.join(tmp, "case_tcl_dry")
        code = run_dry(t, "board_case_hwaxi.tcl",
                       ["-dry", "1", "-case", jobf.replace("\\", "/"), "-outdir", out2.replace("\\", "/"),
                        "-name", "chk_case_tcl", "-bit", "dummy.bit", "-ltx", "dummy.ltx"], out2)
        check("tcl dry board_case_hwaxi.tcl exit", str(code) == "0", "exit_arg=%s" % code)
    else:
        check("tcl dry board_case_hwaxi.tcl exit", False, "job file missing")
    out3 = os.path.join(tmp, "smoke_dry")
    code = run_dry(t, "smoke_check.tcl",
                   ["-dry", "1", "-bit", "dummy.bit", "-ltx", "dummy.ltx", "-outdir", out3.replace("\\", "/"),
                    "-name", "chk_smoke"], out3)
    check("tcl dry smoke_check.tcl exit", str(code) == "0", "exit_arg=%s" % code)


def main(argv=None) -> int:
    keep = "--keep" in (argv if argv is not None else sys.argv[1:])
    try:
        t = new_interp()
    except Exception as exc:  # noqa: BLE001
        print("tkinter/Tcl not available: %s" % exc)
        return 77
    tmp = tempfile.mkdtemp(prefix="tcl_check_")
    print("scratch: %s" % tmp)
    syntax_checks(t)
    dry_checks(t, tmp)
    print("")
    print("RESULT: %s  (%d failed)" % ("PASS" if not FAILS else "FAIL", len(FAILS)))
    if not keep:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
